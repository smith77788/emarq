"""Futures in the MINT cabinet — Binodex Broker API, socket ``user.<mode>.futures.*``.

Pairs: public REST (``GET /broker/pairs/futures``). Positions, pending opens and closed legs:
the lead's broker socket (post-auth snapshot plus pushes, ``broker_sessions.FutBook``).
Prices and the chart: Bybit linear (``bot.services.futures_quotes``) — the docs say Binodex
does not stream futures quotes and prices its engine on that feed.

What the screen does: a MARKET open with the collateral the lead types (account currency) and a
leverage they pick, closing a position whole, setting or clearing its TP/SL, cancelling a
pending limit open. Margin type is left to the account's own default. Nothing is computed or
embellished: every figure is the API's or Bybit's as sent.
"""
from __future__ import annotations

import logging
import re
import time
from decimal import Decimal
from typing import Any

from bot.services import futures_quotes
from bot.services.broker_api import BrokerApi
from bot.services.broker_socket import ActionFailed
from web.cabinet_modes import TradeRejected, _json_num, _mode, _num, _session, _socket_refusal, once

logger = logging.getLogger("binodex.cabinet")

_PAIR_KEYS = ("id", "symbol", "type", "digits", "tick_size", "max_leverage")
_TTL_S = 60
_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
_COLLATERAL_RE = re.compile(r"\d{1,9}(\.\d{1,2})?")
_REASON = {"asset_id": "e_asset", "side": "e_trade", "collateral": "e_fu_collateral",
           "balance": "e_fu_collateral", "amount": "e_trade", "leverage": "e_fu_leverage",
           "margin_type": "e_trade", "tp": "e_sltp", "sl": "e_sltp", "tp_percent": "e_sltp",
           "sl_percent": "e_sltp", "position_id": "e_trade", "order_id": "e_trade",
           "trading": "e_trading", "currency": "e_currency"}


async def pairs() -> list[dict[str, Any]]:
    global _cache
    ts, rows = _cache
    if rows and time.monotonic() - ts < _TTL_S:
        return rows
    async with BrokerApi() as api:
        raw = await api.pairs_futures()
    rows = [{k: r[k] for k in _PAIR_KEYS if k in r} for r in (raw or []) if isinstance(r, dict)]
    rows = [r for r in rows if isinstance(r.get("id"), int) and isinstance(r.get("symbol"), str)]
    _cache = (time.monotonic(), rows)
    return rows


async def _pair(raw_id: Any) -> dict[str, Any]:
    try:
        asset_id = int(raw_id)
    except (TypeError, ValueError):
        raise TradeRejected("e_asset") from None
    pair = next((p for p in await pairs() if p["id"] == asset_id), None)
    if pair is None:
        raise TradeRejected("e_asset")
    return pair


async def quote(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Bybit's ticker for the pair, plus 1-minute candles when asked (``chart: true``)."""
    pair = await _pair(body.get("asset_id"))
    out: dict[str, Any] = {"asset_id": pair["id"], "quote": await futures_quotes.ticker(pair["symbol"])}
    if body.get("chart") is True:
        out["candles"] = await futures_quotes.candles(pair["symbol"])
    return out


async def state(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    mode = _mode(body)
    s = await _session(tg_id)
    if s is None:
        return {"need": "login"}
    await s.wait_ready(mode, product="futures")
    book = s.fut[mode]
    return {"mode": mode, "ready": book.ready, "positions": list(book.positions.values()),
            "orders": list(book.orders.values()), "closed": book.recent_closed(30)}


def _collateral(raw: Any) -> Decimal | None:
    s = str(raw if raw is not None else "").strip().replace(",", ".")
    if not _COLLATERAL_RE.fullmatch(s):
        return None
    v = Decimal(s)
    return v if v > 0 else None


def _nonce(body: dict[str, Any]) -> str:
    nonce = str(body.get("nonce") or "")[:64]
    if not nonce:
        raise TradeRejected("e_trade")
    return nonce


def _id(raw: Any) -> int | str:
    if isinstance(raw, bool) or not isinstance(raw, (int, str)) or not str(raw).strip():
        raise TradeRejected("e_trade")
    return raw


async def _send(tg_id: int, mode: str, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    s = await _session(tg_id)
    if s is None:
        return {"need": "login"}
    try:
        res = await s.sock.request(f"user.{mode}.futures.{action}", payload)
    except ActionFailed as exc:
        raise _socket_refusal(exc, _REASON) from exc
    res = res if isinstance(res, dict) else {}
    book = s.fut[mode]
    if action == "open":
        book.apply("position_opened" if isinstance(res.get("position"), dict) else "order_update", res)
    elif action == "close":
        pos = res.get("position")
        if isinstance(pos, dict) and str(pos.get("status") or "").lower() == "open":
            book.apply("position_closed_part", res)
        else:
            book.positions.pop(payload["position_id"], None)
            book.apply("position_closed", {"order": res.get("order")})
    elif action == "set_tpsl":
        book.apply("position_update", res)
    elif action == "cancel_order":
        book.apply("order_update", res)
    return res


async def open_position(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """A MARKET open: collateral in the account's currency (required by the API), leverage picked."""
    mode = _mode(body)
    nonce = _nonce(body)
    side = body.get("side")
    if side not in ("long", "short"):
        raise TradeRejected("e_trade")
    pair = await _pair(body.get("asset_id"))
    collateral = _collateral(body.get("collateral"))
    if collateral is None:
        raise TradeRejected("e_fu_collateral")
    lev = body.get("leverage")
    max_lev = pair.get("max_leverage")
    if isinstance(lev, bool) or not isinstance(lev, int) or not isinstance(max_lev, int) or not 1 <= lev <= max_lev:
        raise TradeRejected("e_fu_leverage", extra={"max": max_lev} if isinstance(max_lev, int) else None)
    payload = {"asset_id": pair["id"], "side": side, "collateral": _json_num(collateral),
               "leverage": lev, "order_type": "market", "request_id": nonce}

    async def go() -> dict[str, Any]:
        res = await _send(tg_id, mode, "open", payload)
        if "need" in res:
            return res
        pos = res.get("position") if isinstance(res.get("position"), dict) else {}
        logger.info("cabinet futures open tg=%s mode=%s pos=%s", tg_id, mode, pos.get("id"))
        return {"position": res.get("position"), "order": res.get("order")}

    return await once(tg_id, nonce, go)


async def close_position(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Closes the WHOLE position at market (``amount`` omitted, as the docs describe)."""
    mode = _mode(body)
    nonce = _nonce(body)
    pid = _id(body.get("position_id"))

    async def go() -> dict[str, Any]:
        res = await _send(tg_id, mode, "close", {"position_id": pid, "request_id": nonce})
        if "need" in res:
            return res
        logger.info("cabinet futures close tg=%s mode=%s pos=%s", tg_id, mode, pid)
        return {"position": res.get("position"), "order": res.get("order")}

    return await once(tg_id, nonce, go)


async def set_tpsl(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Sets or clears TP/SL. Docs: ``null`` CLEARS a level, an absent key leaves it alone."""
    mode = _mode(body)
    nonce = _nonce(body)
    pid = _id(body.get("position_id"))
    payload: dict[str, Any] = {"position_id": pid, "request_id": nonce}
    for k in ("tp", "sl"):
        if k not in body:
            continue
        if body[k] is None or body[k] == "":
            payload[k] = None
            continue
        v = _num(body[k])
        if v is None:
            raise TradeRejected("e_sltp")
        payload[k] = _json_num(v)
    if len(payload) == 2:
        raise TradeRejected("e_sltp")

    async def go() -> dict[str, Any]:
        res = await _send(tg_id, mode, "set_tpsl", payload)
        return res if "need" in res else {"position": res.get("position")}

    return await once(tg_id, nonce, go)


async def cancel_order(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    mode = _mode(body)
    nonce = _nonce(body)
    oid = _id(body.get("order_id"))

    async def go() -> dict[str, Any]:
        res = await _send(tg_id, mode, "cancel_order", {"order_id": oid, "request_id": nonce})
        return res if "need" in res else {"order": res.get("order")}

    return await once(tg_id, nonce, go)
