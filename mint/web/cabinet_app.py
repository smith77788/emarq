"""Кабинет MINT — Telegram Mini App поверх Binodex Broker API.

Разделы сайта Binodex (профиль, вывод, торговля, поддержка) внутри Telegram не открываются,
поэтому нужное лиду собрано здесь из официального Broker API (docs/references/broker-api):

GET  /cabinet                 — оболочка страницы, без данных (всё приходит через API).
POST /api/cabinet/{action}    — {tgdata, ...}: подпись initData на КАЖДЫЙ запрос.
     me                       — профиль и оба баланса (GET /broker/user) + итоги пополнений
                                (GET /broker/user/payments/summary) + ссылки на пополнение,
                                вывод (официальный виджет Binodex, /pay-app) и поддержку.

Оформление MINT, с явной строкой, что счёт и деньги хранятся в Binodex. Только реальные данные
API этого лида: ничего не досчитываем и не приукрашиваем. Токен — только на сервере.
Зависимости из oauth_app — явно (DI), как у wheel_app/admin_app.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from aiohttp import web

from bot.config import settings
from bot.db.database import get_lead, log_action
from bot.services import bot_links
from bot.services.auth import with_token
from bot.services.broker_api import BrokerApi, BrokerError

logger = logging.getLogger("binodex.cabinet")

_INITDATA_MAX_AGE_S = 6 * 3600   # кабинет держат открытым; подпись проверяется на каждый запрос
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
             "Referrer-Policy": "no-referrer"}
_ACTIONS = {"me"}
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
            data = await me(tg_id, lang)
        except BrokerError as exc:
            logger.warning("cabinet %s tg=%s broker error status=%s: %s", action, tg_id, exc.status, exc)
            return web.json_response({"error": "broker", "t": texts(lang), "links": links(lang)},
                                     status=502, headers=_NO_STORE)
        except Exception:  # noqa: BLE001 — кабинет не должен ронять веб-процесс
            logger.exception("cabinet %s failed tg=%s", action, tg_id)
            return web.json_response({"error": "server", "t": texts(lang), "links": links(lang)},
                                     status=500, headers=_NO_STORE)
        try:
            await log_action(tg_id, "app", f"cab:{action}")
        except Exception as exc:  # noqa: BLE001 — трекинг не ломает кабинет
            logger.debug("cabinet track failed tg=%s: %s", tg_id, exc)
        return web.json_response(data, headers=_NO_STORE)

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
