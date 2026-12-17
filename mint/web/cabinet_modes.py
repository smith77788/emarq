"""Trading modes of the MINT cabinet that live on the Binodex broker SOCKET.

Broker API: Forex (and Futures, Prediction markets) are traded only over Socket.IO — REST only
reads them. ``bot.services.broker_sessions`` holds one socket per lead with the screen open;
this module validates the mini app's requests and turns them into socket actions.

Everything shown comes from the socket's own pushes or from public instrument lists — nothing
is computed or embellished here. Shared helpers for every mode (a per-tap nonce so a trade is
never placed twice, refusal → text mapping) live here too.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable

from bot.services import broker_sessions
from bot.services.broker_api import BrokerApi
from bot.services.broker_socket import ActionFailed, SocketError

logger = logging.getLogger("binodex.cabinet")


class TradeRejected(Exception):
    """A trade request we (or Binodex) refused; ``reason`` maps to a localized text."""

    def __init__(self, reason: str, status: int = 400, extra: dict[str, Any] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.extra = extra or {}   # figures the API sent with the refusal (e.g. its min/max)


def _as_bool(v: Any) -> bool | None:
    return v if isinstance(v, bool) else None


# ───────────────────────── one action per tap ─────────────────────────

_DEDUP_S = 30
_open_locks: dict[int, asyncio.Lock] = {}
_recent_open: dict[tuple[int, str], tuple[float, dict[str, Any]]] = {}


async def once(tg_id: int, nonce: str, go: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """Run ``go`` once per (lead, nonce): a double tap or a retried request repeats nothing."""
    if not nonce:
        raise TradeRejected("e_trade")
    if len(_open_locks) > 50_000:   # bounded: drop idle locks only
        for k in [k for k, v in _open_locks.items() if not v.locked()]:
            _open_locks.pop(k, None)
    lock = _open_locks.setdefault(tg_id, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        for k in [k for k, (ts, _r) in _recent_open.items() if now - ts > _DEDUP_S]:
            _recent_open.pop(k, None)
        seen = _recent_open.get((tg_id, nonce))
        if seen is not None:
            return seen[1]
        result = await go()
        if "need" not in result:
            _recent_open[(tg_id, nonce)] = (now, result)
        return result


def _socket_refusal(exc: ActionFailed, mapping: dict[str, str]) -> TradeRejected:
    if exc.field == "rate_limit":
        return TradeRejected("e_rate", status=429)
    return TradeRejected(mapping.get(exc.field or "", "e_trade"))


def _mode(body: dict[str, Any]) -> str:
    is_demo = _as_bool(body.get("is_demo"))
    if is_demo is None:
        raise TradeRejected("e_trade")
    return "demo" if is_demo else "real"


def _num(raw: Any) -> Decimal | None:
    s = str(raw if raw is not None else "").strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,9}(\.\d{1,8})?", s):
        return None
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return v if v > 0 else None


def _json_num(v: Decimal) -> int | float:
    # JSON has no decimal type; a short Decimal round-trips exactly through float's repr.
    return int(v) if v == v.to_integral_value() else float(v)


# ───────────────────────────────── Forex ─────────────────────────────────

_FX_KEYS = ("id", "symbol", "base", "quote", "digits", "pip_size", "contract_size", "min_volume",
            "max_volume", "volume_step", "max_leverage", "stops_level", "swap_long", "swap_short",
            "commission_per_lot", "trade_mode", "is_open", "next_open_at", "next_close_at")
_FX_TTL_S = 30
_fx_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
_FX_DEVIATION_TICKS = 20     # docs' example: refuse a fill more than 2 pips worse than shown
_FX_REASON = {"asset_id": "e_asset", "volume": "e_volume", "price": "e_requote", "sl": "e_sltp",
              "tp": "e_sltp", "trading": "e_trading", "position_id": "e_trade",
              "leverage": "e_trade", "order_id": "e_trade"}


async def fx_pairs() -> list[dict[str, Any]]:
    global _fx_cache
    ts, rows = _fx_cache
    if rows and time.monotonic() - ts < _FX_TTL_S:
        return rows
    async with BrokerApi() as api:
        raw = await api.pairs_forex()
    rows = [{k: r[k] for k in _FX_KEYS if k in r} for r in (raw or []) if isinstance(r, dict)]
    rows = [r for r in rows if isinstance(r.get("id"), int)]
    _fx_cache = (time.monotonic(), rows)
    return rows


async def _session(tg_id: int) -> broker_sessions.LeadSession | None:
    return await broker_sessions.session(tg_id)


async def fx_state(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    mode = _mode(body)
    s = await _session(tg_id)
    if s is None:
        return {"need": "login"}
    try:
        asset_id = int(body["asset_id"]) if body.get("asset_id") is not None else None
    except (TypeError, ValueError):
        asset_id = None
    if asset_id is not None:
        await s.fx_subscribe([asset_id])
    await s.wait_ready(mode)
    book = s.fx[mode]
    return {
        "mode": mode,
        "ready": book.ready,
        "account": book.account,
        "positions": list(book.positions.values()),
        "orders": list(book.orders.values()),
        "deals": book.recent_deals(30),
        "margin_call": book.margin_call,
        "quote": s.quotes.get(asset_id) if asset_id is not None else None,
    }


def _fx_volume(raw: Any, pair: dict[str, Any]) -> Decimal | None:
    vol = _num(raw)
    if vol is None:
        return None
    try:
        lo = Decimal(str(pair.get("min_volume")))
        hi = Decimal(str(pair.get("max_volume")))
        step = Decimal(str(pair.get("volume_step")))
    except InvalidOperation:
        return None
    if step <= 0 or not (lo <= vol <= hi) or (vol / step) != (vol / step).to_integral_value():
        return None
    return vol


async def fx_order(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """A MARKET order at the price the user saw, refused (requote) if the fill is worse."""
    mode = _mode(body)
    side = body.get("side")
    nonce = str(body.get("nonce") or "")[:64]
    if side not in ("buy", "sell") or not nonce:
        raise TradeRejected("e_trade")
    try:
        asset_id = int(body.get("asset_id"))
    except (TypeError, ValueError):
        raise TradeRejected("e_asset") from None
    pair = next((p for p in await fx_pairs() if p["id"] == asset_id), None)
    if pair is None or pair.get("trade_mode") != "full" or pair.get("is_open") is not True:
        raise TradeRejected("e_asset")
    volume = _fx_volume(body.get("volume"), pair)
    if volume is None:
        raise TradeRejected("e_volume")
    payload: dict[str, Any] = {"asset_id": asset_id, "side": side, "volume": _json_num(volume),
                               "type": "market", "request_id": nonce}
    price = _num(body.get("price"))
    if price is not None:
        payload["price"] = _json_num(price)
        payload["deviation"] = _FX_DEVIATION_TICKS
    for k in ("sl", "tp"):
        if body.get(k) not in (None, ""):
            v = _num(body.get(k))
            if v is None:
                raise TradeRejected("e_sltp")
            payload[k] = _json_num(v)

    async def go() -> dict[str, Any]:
        s = await _session(tg_id)
        if s is None:
            return {"need": "login"}
        try:
            res = await s.sock.request(f"user.{mode}.forex.place_order", payload)
        except ActionFailed as exc:
            raise _socket_refusal(exc, _FX_REASON) from exc
        res = res if isinstance(res, dict) else {}
        s.fx[mode].apply("position_opened", res)
        pos = res.get("position") if isinstance(res.get("position"), dict) else {}
        logger.info("cabinet fx order tg=%s mode=%s pos=%s", tg_id, mode, pos.get("id"))
        return {"position": res.get("position"), "order": res.get("order")}

    return await once(tg_id, nonce, go)


async def fx_close(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    mode = _mode(body)
    pid = body.get("position_id")
    nonce = str(body.get("nonce") or "")[:64]
    if not isinstance(pid, (int, str)) or isinstance(pid, bool) or not str(pid).strip():
        raise TradeRejected("e_trade")

    async def go() -> dict[str, Any]:
        s = await _session(tg_id)
        if s is None:
            return {"need": "login"}
        try:
            res = await s.sock.request(f"user.{mode}.forex.close", {"position_id": pid})
        except ActionFailed as exc:
            raise _socket_refusal(exc, _FX_REASON) from exc
        res = res if isinstance(res, dict) else {}
        s.fx[mode].apply("position_closed", res)
        logger.info("cabinet fx close tg=%s mode=%s pos=%s", tg_id, mode, pid)
        return {"deal": res.get("deal")}

    return await once(tg_id, nonce, go)


# Socket failures (down, timed out) are reported like a Broker API outage.
SOCKET_ERRORS = (SocketError,)
