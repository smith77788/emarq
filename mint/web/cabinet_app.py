"""Кабинет MINT — Telegram Mini App поверх Binodex Broker API.

Разделы сайта Binodex (профиль, вывод, торговля, поддержка) внутри Telegram не открываются,
поэтому нужное лиду собрано здесь из официального Broker API (docs/references/broker-api):

GET  /cabinet                 — оболочка страницы, без данных (всё приходит через API).
POST /api/cabinet/{action}    — {tgdata, ...}: подпись initData на КАЖДЫЙ запрос.
     me                       — профиль и оба баланса (GET /broker/user) + итоги пополнений
                                (GET /broker/user/payments/summary) + ссылки на пополнение,
                                вывод (официальный виджет Binodex, /pay-app) и поддержку.
     pairs / chart            — цифровые опционы: GET /broker/pairs/binary, GET /broker/chart.
     trades                   — открытые сделки и история: GET /broker/user/trades.
     open                     — открыть сделку: POST /broker/user/trades (демо или реал).

     fx_pairs / fx_state / fx_order / fx_close — Forex через сокет Broker API (web.cabinet_modes,
                                 bot.services.broker_sessions): REST там только читает.
     copy_leaders / copy_leader / copy_mine / copy_start / copy_stop — копи-трейдинг
                                 (web.cabinet_copy): /broker/user/copy/*, только реальный счёт.
     pr_events / pr_event / pr_book / pr_order / pr_cancel — рынки предсказаний (web.cabinet_predict):
                                 каталог REST, цены — публичный сокет коэффициентов, сделки — сокет.
     fu_pairs / fu_quote / fu_state / fu_open / fu_close / fu_tpsl / fu_cancel — фьючерсы
                                 (web.cabinet_futures): пары REST, позиции и сделки — сокет, цены и
                                 график — Bybit linear (Binodex свои фьючерсные котировки не отдаёт).

Оформление MINT, с явной строкой, что счёт и деньги хранятся в Binodex. Только реальные данные
API этого лида: ничего не досчитываем и не приукрашиваем. Токен — только на сервере.
Зависимости из oauth_app — явно (DI), как у wheel_app/admin_app.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from aiohttp import web

from bot.config import settings
from bot.db.database import get_lead, log_action
from bot.services import bot_links, broker_sessions, predict_odds
from bot.services.auth import with_token
from bot.services.broker_api import BrokerApi, BrokerError
from web import cabinet_copy, cabinet_futures, cabinet_modes, cabinet_predict
from web.cabinet_modes import (  # noqa: F401 — _open_locks/_recent_open re-exported for tests
    TradeRejected, _as_bool, _open_locks, _recent_open, once,
)

logger = logging.getLogger("binodex.cabinet")

_INITDATA_MAX_AGE_S = 6 * 3600   # кабинет держат открытым; подпись проверяется на каждый запрос
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
             "Referrer-Policy": "no-referrer"}
_ACTIONS = {"me", "pairs", "chart", "trades", "open", "fx_pairs", "fx_state", "fx_order", "fx_close",
            "copy_leaders", "copy_leader", "copy_mine", "copy_start", "copy_stop",
            "pr_events", "pr_event", "pr_book", "pr_order", "pr_cancel",
            "fu_pairs", "fu_quote", "fu_state", "fu_open", "fu_close", "fu_tpsl", "fu_cancel"}
_UI = Path(__file__).with_name("cabinet_ui")
_LOCALES_PATH = Path(__file__).resolve().parent.parent / "bot" / "i18n" / "cabinet_locales.json"
_LOCALES: dict[str, dict[str, str]] = json.loads(_LOCALES_PATH.read_text(encoding="utf-8"))
_RTL = {"ar", "fa", "ur", "he"}


def texts(lang: str) -> dict[str, str]:
    """Тексты кабинета на языке лида; нет перевода → английский (ключ за ключом)."""
    base = (lang or "en").split("-")[0].lower()
    src = _LOCALES.get(lang) or _LOCALES.get(base) or {}
    return {**_LOCALES["en"], **src}


# Поля GET /broker/user, которые показываем. Всё остальное (что API добавит позже) не утекает
# на страницу молча. Значения передаём как есть: ни округлений, ни пересчётов на сервере.
_SIDE_KEYS = ("available", "held", "total", "currency", "rate", "usd")


def _side(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    out = {k: raw[k] for k in _SIDE_KEYS if k in raw}
    if isinstance(out.get("usd"), dict):
        out["usd"] = {k: out["usd"][k] for k in ("available", "held", "total") if k in out["usd"]}
    return out


def account_view(user: dict[str, Any], email: str | None) -> dict[str, Any]:
    level = user.get("level") if isinstance(user.get("level"), dict) else None
    return {
        "id": user.get("id"),
        "email": email or None,
        "level": {"code": level.get("code"), "rank": level.get("rank")} if level else None,
        "min_trade_amount": user.get("min_trade_amount"),
        "real": _side(user.get("real")),
        "demo": _side(user.get("demo")),
    }


def payments_view(summary: Any) -> dict[str, Any] | None:
    if not isinstance(summary, dict):
        return None

    def part(x: Any) -> dict[str, Any] | None:
        return {"count": x.get("count"), "total": x.get("total")} if isinstance(x, dict) else None

    last = summary.get("last_deposit")
    return {
        "deposits": part(summary.get("deposits")),
        "withdrawals": part(summary.get("withdrawals")),
        "last_deposit": ({"sum": last.get("sum"), "timestamp": last.get("timestamp")}
                         if isinstance(last, dict) else None),
    }


def links(lang: str) -> dict[str, str]:
    q = quote(lang)
    return {
        # Тот же официальный виджет Binodex (widget-sessions), что уже работает в Telegram.
        "deposit": f"/pay-app?mode=deposit&lang={q}",
        "withdraw": f"/pay-app?mode=withdraw&lang={q}",
        "mint_support": bot_links.manager_url() or "",
        "binodex_support": (settings.binodex_support_url or "").strip(),
        "login": f"/reg-app?lang={q}&m=1",
        "bot": settings.bot_public_url or "",
    }


async def me(tg_id: int, lang: str) -> dict[str, Any]:
    """Данные экрана «Профиль». Без сессии → need=login, без лида → need=bot."""
    lead = await get_lead(tg_id)
    base = {"lang": lang, "t": texts(lang), "links": links(lang)}
    if not lead:
        return base | {"need": "bot"}

    async def fetch(token: str) -> tuple[dict[str, Any], Any]:
        async with BrokerApi() as api:
            user = await api.user(token)
            try:
                summary = await api.payments_summary(token)
            except BrokerError as exc:
                if exc.status == 401:
                    raise
                logger.info("cabinet payments summary unavailable tg=%s: %s", tg_id, exc)
                summary = None
        return user, summary

    got = await with_token(tg_id, fetch)
    if got is None:
        return base | {"need": "login"}
    user, summary = got
    return base | {
        "account": account_view(user if isinstance(user, dict) else {}, lead.get("email")),
        "payments": payments_view(summary),
        "mode": lead.get("mode") or "demo",
    }


# ───────────────────────────── trading (digital options) ─────────────────────────────

_PAIR_KEYS = ("id", "symbol", "is_otc", "type", "digits", "payout", "max_payout",
              "min_timeframe", "max_timeframe", "scheduled_until")
_TRADE_KEYS = ("id", "asset_id", "action", "amount", "payout", "profit", "potential_profit",
               "open_price", "close_price", "open_timestamp", "close_timestamp", "is_demo",
               "currency", "rate", "amount_local", "profit_local", "potential_profit_local")
_CHART_INTERVALS = {"5s", "15s", "30s", "1m", "5m"}
_PAIRS_TTL_S = 20
_pairs_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
_AMOUNT_RE = re.compile(r"^\d{1,9}(\.\d{1,2})?$")
_CURRENCIES = ("USD", "EUR", "UAH", "RUB")   # Basics → Currency

# Broker API error ``field`` → our reason key (texts e_*). Anything else → e_trade.
_FIELD_REASON = {"amount": "e_amount", "trading": "e_trading", "rate_limit": "e_rate",
                 "duration": "e_duration", "close_timestamp": "e_duration", "asset_id": "e_asset",
                 "currency": "e_currency"}


async def pairs() -> list[dict[str, Any]]:
    """Binary pairs (public endpoint), trimmed to documented fields, cached briefly."""
    global _pairs_cache
    ts, rows = _pairs_cache
    if rows and time.monotonic() - ts < _PAIRS_TTL_S:
        return rows
    async with BrokerApi() as api:
        raw = await api.pairs_binary()
    rows = [{k: r[k] for k in _PAIR_KEYS if k in r} for r in (raw or []) if isinstance(r, dict)]
    rows = [r for r in rows if isinstance(r.get("id"), int)]
    _pairs_cache = (time.monotonic(), rows)
    return rows


def _trade_view(r: Any) -> dict[str, Any] | None:
    return {k: r[k] for k in _TRADE_KEYS if k in r} if isinstance(r, dict) else None


def parse_amount(raw: Any) -> Decimal | None:
    """Stake as typed: up to 2 decimals, positive. Decimal — no float arithmetic on money."""
    s = str(raw if raw is not None else "").strip().replace(",", ".")
    if not _AMOUNT_RE.match(s):
        return None
    try:
        amount = Decimal(s)
    except InvalidOperation:
        return None
    return amount if amount > 0 else None


def _json_amount(amount: Decimal) -> int | float:
    # JSON has no decimal type; an at-most-2-decimal Decimal round-trips exactly through repr.
    return int(amount) if amount == amount.to_integral_value() else float(amount)


async def open_trade(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    action = body.get("action")
    is_demo = _as_bool(body.get("is_demo"))
    amount = parse_amount(body.get("amount"))
    nonce = str(body.get("nonce") or "")[:64]
    currency = body.get("currency")
    if currency is not None and currency not in _CURRENCIES:
        raise TradeRejected("e_currency")
    try:
        asset_id = int(body.get("asset_id"))
        duration = int(body.get("duration"))
    except (TypeError, ValueError):
        raise TradeRejected("e_asset") from None
    if action not in ("up", "down") or is_demo is None or not nonce:
        raise TradeRejected("e_trade")
    if amount is None:
        raise TradeRejected("e_amount")
    pair = next((p for p in await pairs() if p["id"] == asset_id), None)
    if pair is None or int(pair.get("scheduled_until") or 0) != 0:
        raise TradeRejected("e_asset")
    lo, hi = int(pair.get("min_timeframe") or 0), int(pair.get("max_timeframe") or 0)
    if not (lo and hi and lo <= duration <= hi):
        raise TradeRejected("e_duration")

    payload = {"asset_id": asset_id, "amount": _json_amount(amount), "action": action,
               "duration": duration, "is_demo": is_demo}
    if currency:   # the currency the stake was typed in; a switched account is refused
        payload["currency"] = currency

    async def send(token: str) -> dict[str, Any]:
        async with BrokerApi() as api:
            return await api.open_trade(token, payload)

    async def go() -> dict[str, Any]:
        try:
            opened = await with_token(tg_id, send)
        except BrokerError as exc:
            if exc.status in (400, 403, 429) and exc.field in _FIELD_REASON:
                raise TradeRejected(_FIELD_REASON[exc.field],
                                    status=429 if exc.field == "rate_limit" else 400) from exc
            if exc.status == 400:
                raise TradeRejected("e_trade") from exc
            raise
        if opened is None:
            return {"need": "login"}
        logger.info("cabinet trade opened tg=%s id=%s demo=%s", tg_id, opened.get("id"), is_demo)
        return {"trade": _trade_view(opened)}

    return await once(tg_id, nonce, go)


async def trades(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    status = "open" if body.get("status") == "open" else "closed"
    is_demo = _as_bool(body.get("is_demo"))
    try:
        offset = max(0, min(int(body.get("offset") or 0), 5000))
    except (TypeError, ValueError):
        offset = 0
    params: dict[str, Any] = {"status": status, "limit": 30, "offset": offset}
    if is_demo is not None:
        params["is_demo"] = "true" if is_demo else "false"

    async def fetch(token: str) -> Any:
        async with BrokerApi() as api:
            return await api.trades(token, **params)

    data = await with_token(tg_id, fetch)
    if data is None:
        return {"need": "login"}
    rows = data.get("trades", []) if isinstance(data, dict) else data
    return {"status": status, "offset": offset,
            "trades": [v for v in (_trade_view(r) for r in (rows or [])) if v]}


async def chart(body: dict[str, Any]) -> dict[str, Any]:
    try:
        asset_id = int(body.get("asset_id"))
    except (TypeError, ValueError):
        raise TradeRejected("e_asset") from None
    interval = body.get("interval") if body.get("interval") in _CHART_INTERVALS else "5s"
    async with BrokerApi() as api:
        candles = await api.chart(asset_id, interval=interval, limit=90)
    rows = [c[:5] for c in (candles or []) if isinstance(c, list) and len(c) >= 5]
    return {"asset_id": asset_id, "interval": interval, "candles": rows}


async def handle(action: str, tg_id: int, lang: str, body: dict[str, Any]) -> dict[str, Any]:
    if action == "me":
        return await me(tg_id, lang)
    if action == "pairs":
        return {"pairs": await pairs()}
    if action == "chart":
        return await chart(body)
    if action == "trades":
        return await trades(tg_id, body)
    if action == "open":
        return await open_trade(tg_id, body)
    if action == "fx_pairs":
        return {"pairs": await cabinet_modes.fx_pairs()}
    if action == "fx_state":
        return await cabinet_modes.fx_state(tg_id, body)
    if action == "fx_order":
        return await cabinet_modes.fx_order(tg_id, body)
    if action == "fx_close":
        return await cabinet_modes.fx_close(tg_id, body)
    if action in _COPY:
        return await _COPY[action](tg_id, body)
    if action in _PREDICT:
        return await _PREDICT[action](tg_id, body, lang)
    if action == "fu_pairs":
        return {"pairs": await cabinet_futures.pairs()}
    if action in _FUTURES:
        return await _FUTURES[action](tg_id, body)
    raise KeyError(action)


_COPY = {"copy_leaders": cabinet_copy.leaders, "copy_leader": cabinet_copy.leader,
         "copy_mine": cabinet_copy.mine, "copy_start": cabinet_copy.start, "copy_stop": cabinet_copy.stop}
_PREDICT = {"pr_events": cabinet_predict.events, "pr_event": cabinet_predict.event,
            "pr_book": cabinet_predict.book, "pr_order": cabinet_predict.order,
            "pr_cancel": cabinet_predict.cancel}
_FUTURES = {"fu_quote": cabinet_futures.quote, "fu_state": cabinet_futures.state,
            "fu_open": cabinet_futures.open_position, "fu_close": cabinet_futures.close_position,
            "fu_tpsl": cabinet_futures.set_tpsl, "fu_cancel": cabinet_futures.cancel_order}


def register_cabinet_routes(
    app: web.Application, *,
    verify: Callable[..., dict | None],
    user_id: Callable[[dict], int | None],
    lead_lang: Callable[[int | None], Awaitable[str]],
) -> None:
    async def page(request: web.Request) -> web.Response:
        from bot.i18n import DEFAULT_LANG, SUPPORTED_LANGS
        raw = (request.query.get("lang") or DEFAULT_LANG).lower()
        lang = next((x for x in SUPPORTED_LANGS if x.lower() == raw), DEFAULT_LANG)
        return web.Response(text=render_page(lang), content_type="text/html", headers=_NO_STORE)

    async def api(request: web.Request) -> web.Response:
        action = request.match_info["action"]
        if action not in _ACTIONS:
            return web.json_response({"error": "not_found"}, status=404, headers=_NO_STORE)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, json.JSONDecodeError):
            return web.json_response({"error": "bad_request"}, status=400, headers=_NO_STORE)
        pairs = verify(str(body.get("tgdata", "")), settings.telegram_bot_token,
                       max_age=_INITDATA_MAX_AGE_S)
        tg_id = user_id(pairs) if pairs else None
        if tg_id is None:
            return web.json_response({"error": "auth"}, status=403, headers=_NO_STORE)
        lang = await lead_lang(tg_id)
        try:
            data = await handle(action, tg_id, lang, body)
        except TradeRejected as exc:
            out = {"error": "trade", "reason": exc.reason}
            if exc.extra:
                out["extra"] = exc.extra
            return web.json_response(out, status=exc.status, headers=_NO_STORE)
        except (BrokerError, *cabinet_modes.SOCKET_ERRORS) as exc:
            logger.warning("cabinet %s tg=%s broker error %s: %s", action, tg_id,
                           getattr(exc, "status", None) or getattr(exc, "reason", None), exc)
            return web.json_response({"error": "broker", "t": texts(lang), "links": links(lang)},
                                     status=502, headers=_NO_STORE)
        except Exception:  # noqa: BLE001 — кабинет не должен ронять веб-процесс
            logger.exception("cabinet %s failed tg=%s", action, tg_id)
            return web.json_response({"error": "server", "t": texts(lang), "links": links(lang)},
                                     status=500, headers=_NO_STORE)
        if action in ("me", "open", "fx_order", "fx_close", "copy_start", "copy_stop", "pr_order", "pr_cancel",
                      "fu_open", "fu_close", "fu_tpsl", "fu_cancel"):
            try:
                detail = None
                if action == "open" and isinstance(data.get("trade"), dict):
                    tr = data["trade"]
                    detail = (f"id={tr.get('id')} asset={tr.get('asset_id')} {tr.get('action')} "
                              f"amount={tr.get('amount')} demo={tr.get('is_demo')}")
                elif action == "fx_order" and isinstance(data.get("position"), dict):
                    pos = data["position"]
                    detail = (f"fx id={pos.get('id')} asset={pos.get('asset_id')} {pos.get('side')} "
                              f"volume={pos.get('volume')} demo={body.get('is_demo')}")
                elif action == "fx_close":
                    detail = f"fx close id={body.get('position_id')} demo={body.get('is_demo')}"
                elif action == "copy_start":
                    detail = f"copy leader={body.get('leader_id')} mode={body.get('sizing_mode')}"
                elif action == "copy_stop":
                    detail = f"copy stop leader={body.get('leader_id')}"
                elif action == "pr_order":
                    detail = (f"predict {body.get('side')} market={body.get('market_id')} "
                              f"outcome={body.get('outcome')} amount={body.get('amount')} "
                              f"shares={body.get('shares')} demo={body.get('is_demo')}")
                elif action == "pr_cancel":
                    detail = f"predict cancel order={body.get('order_id')} demo={body.get('is_demo')}"
                elif action == "fu_open" and isinstance(data.get("position"), dict):
                    pos = data["position"]
                    detail = (f"futures id={pos.get('id')} asset={pos.get('asset_id')} {pos.get('side')} "
                              f"collateral={body.get('collateral')} x{body.get('leverage')} "
                              f"demo={body.get('is_demo')}")
                elif action in ("fu_close", "fu_tpsl"):
                    detail = f"futures {action[3:]} id={body.get('position_id')} demo={body.get('is_demo')}"
                elif action == "fu_cancel":
                    detail = f"futures cancel order={body.get('order_id')} demo={body.get('is_demo')}"
                await log_action(tg_id, "app", f"cab:{action}", detail)
            except Exception as exc:  # noqa: BLE001 — трекинг не ломает кабинет
                logger.debug("cabinet track failed tg=%s: %s", tg_id, exc)
        return web.json_response(data, headers=_NO_STORE)

    async def _close_sockets(_app: web.Application) -> None:
        await broker_sessions.close_all()
        await predict_odds.close()

    app.on_cleanup.append(_close_sockets)
    app.router.add_get("/cabinet", page)
    app.router.add_post("/api/cabinet/{action}", api)


def render_page(lang: str) -> str:
    t = texts(lang)
    shell = (_UI / "index.html").read_text(encoding="utf-8")
    import html as _html
    return (shell
            .replace("/*__CSS__*/", (_UI / "cabinet.css").read_text(encoding="utf-8"))
            .replace("/*__JS__*/", (_UI / "cabinet.js").read_text(encoding="utf-8"))
            .replace("@@LANG@@", _html.escape(lang, quote=True))
            .replace("@@DIR@@", "rtl" if lang.split("-")[0] in _RTL else "ltr")
            .replace("@@TITLE@@", _html.escape(t["title"]))
            .replace("@@LOADING@@", _html.escape(t["loading"]))
            .replace("@@TJS@@", json.dumps(t, ensure_ascii=False).replace("</", "<\\/")))
