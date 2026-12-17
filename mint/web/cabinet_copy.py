"""Copy trading in the MINT cabinet — Binodex Broker API, REST only.

The same copy trading the platform runs: the leaders, their statistics and the user's copies
come straight from ``/broker/user/copy/*``; nothing is ranked, computed or embellished here.
A copy always trades the REAL balance (the API has no demo copy), so starting or changing a
copy is confirmed in the mini app and goes through the per-tap nonce like any trade.
"""
from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Any

from bot.services.auth import with_token
from bot.services.broker_api import BrokerApi, BrokerError
from web.cabinet_modes import TradeRejected, _as_bool, _json_num, _num, once

logger = logging.getLogger("binodex.cabinet")

_PERIODS = ("7d", "30d", "90d")
_LEADER_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MODES = ("proportion", "fixed", "balance_percent")
_LEADER_KEYS = ("id", "display_name", "country_flag", "level", "active", "rank", "followers",
                "likes", "products", "copy_terms")
_STAT_KEYS = ("roi", "profit", "volume", "trades", "win_rate", "max_win", "win_streak",
              "max_drawdown", "binary", "futures")
_SUB_KEYS = ("leader_id", "status", "leader_paused", "sizing_mode", "proportion_percent",
             "fixed_amount", "balance_percent", "stop_balance", "min_trade_amount",
             "max_trade_amount", "copy_binary", "copy_futures", "copied_trades", "created_at",
             "updated_at", "profit", "turnover", "binary", "futures")
_REASON = {"trading": "e_trading", "leader_id": "e_leader", "balance": "e_copy_balance",
           "terms": "e_terms", "proportion_percent": "e_copy_range", "balance_percent": "e_copy_range",
           "sizing_mode": "e_copy_mode", "stop_balance": "e_copy_stop",
           "min_trade_amount": "e_copy_minmax", "max_trade_amount": "e_copy_minmax",
           "fixed_amount": "e_amount", "products": "e_copy_products"}
_EXTRA_KEYS = ("min", "max", "min_balance", "max_stop_balance")


def _leader_id(raw: Any) -> str:
    lid = str(raw or "")
    if not _LEADER_ID_RE.fullmatch(lid):
        raise TradeRejected("e_leader")
    return lid


def _leader_view(raw: Any, period: str | None) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not raw.get("id"):
        return None
    out = {k: raw[k] for k in _LEADER_KEYS if k in raw}
    stats = raw.get("stats")
    if isinstance(stats, dict):
        sel = {p: stats[p] for p in ((period,) if period else _PERIODS) if isinstance(stats.get(p), dict)}
        out["stats"] = {p: {k: v[k] for k in _STAT_KEYS if k in v} for p, v in sel.items()}
    else:
        out["stats"] = None   # followed leader no longer on the board
    return out


def _sub_view(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not raw.get("leader_id"):
        return None
    out = {k: raw[k] for k in _SUB_KEYS if k in raw}
    leader = raw.get("leader")
    if isinstance(leader, dict):
        out["leader"] = {k: leader[k] for k in ("id", "display_name", "country_flag", "level", "active")
                         if k in leader}
    return out


def _refusal(exc: BrokerError) -> TradeRejected | None:
    if exc.field == "rate_limit":
        return TradeRejected("e_rate", status=429)
    if exc.status in (400, 403, 404, 409, 422) and exc.field in _REASON:
        extra = {k: exc.details[k] for k in _EXTRA_KEYS if k in (exc.details or {})}
        return TradeRejected(_REASON[exc.field], extra=extra)
    if exc.status == 400:
        return TradeRejected("e_trade")
    return None


async def _call(tg_id: int, fn) -> Any:
    try:
        return await with_token(tg_id, fn)
    except BrokerError as exc:
        rej = _refusal(exc)
        if rej is not None:
            raise rej from exc
        raise


async def leaders(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    period = body.get("period") if body.get("period") in _PERIODS else "30d"
    try:
        offset = max(0, min(int(body.get("offset") or 0), 2000))
    except (TypeError, ValueError):
        offset = 0

    async def fetch(token: str) -> Any:
        async with BrokerApi() as api:
            return await api.copy_leaders(token, period=period, limit=30, offset=offset)

    data = await _call(tg_id, fetch)
    if data is None:
        return {"need": "login"}
    rows = data.get("leaders", []) if isinstance(data, dict) else []
    return {"period": period, "offset": offset,
            "leaders": [v for v in (_leader_view(r, period) for r in rows or []) if v]}


async def leader(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    lid = _leader_id(body.get("leader_id"))

    async def fetch(token: str) -> Any:
        async with BrokerApi() as api:
            return await api.copy_leader(token, lid)

    data = await _call(tg_id, fetch)
    if data is None:
        return {"need": "login"}
    return {"leader": _leader_view(data, None), "subscription": _sub_view(data.get("subscription"))}


async def mine(tg_id: int, _body: dict[str, Any]) -> dict[str, Any]:
    async def fetch(token: str) -> Any:
        async with BrokerApi() as api:
            return await api.copy_subscriptions(token)

    data = await _call(tg_id, fetch)
    if data is None:
        return {"need": "login"}
    rows = data.get("subscriptions", []) if isinstance(data, dict) else []
    return {"subscriptions": [v for v in (_sub_view(r) for r in rows or []) if v]}


def _money(raw: Any, *, zero_ok: bool) -> Decimal | None:
    """Amount in the account's currency, at most 2 decimals; '' / None = not sent."""
    s = str(raw if raw is not None else "").strip().replace(",", ".")
    if s == "":
        return None
    if zero_ok and re.fullmatch(r"0+(\.0{1,2})?", s):
        return Decimal(0)
    v = _num(s)
    if v is None or v != v.quantize(Decimal("0.01")):
        raise TradeRejected("e_amount")
    return v


def _percent(raw: Any) -> Decimal:
    v = _num(raw)
    if v is None or v > 100000:
        raise TradeRejected("e_copy_range")
    return v


async def start(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Start a copy, or change the terms of an existing one (the API's same call)."""
    lid = _leader_id(body.get("leader_id"))
    nonce = str(body.get("nonce") or "")[:64]
    mode = body.get("sizing_mode")
    if mode not in _MODES or not nonce:
        raise TradeRejected("e_trade")
    payload: dict[str, Any] = {"leader_id": lid, "sizing_mode": mode}
    if mode == "proportion":
        payload["proportion_percent"] = _json_num(_percent(body.get("proportion_percent")))
    elif mode == "balance_percent":
        payload["balance_percent"] = _json_num(_percent(body.get("balance_percent")))
    else:
        fixed = _money(body.get("fixed_amount"), zero_ok=False)
        if fixed is None:
            raise TradeRejected("e_amount")
        payload["fixed_amount"] = _json_num(fixed)
    for k in ("stop_balance", "min_trade_amount", "max_trade_amount"):
        v = _money(body.get(k), zero_ok=True)
        if v is not None:
            payload[k] = _json_num(v)
    for k in ("copy_binary", "copy_futures"):
        b = _as_bool(body.get(k))
        if b is not None:
            payload[k] = b

    async def send(token: str) -> Any:
        async with BrokerApi() as api:
            return await api.copy_subscribe(token, payload)

    async def go() -> dict[str, Any]:
        res = await _call(tg_id, send)
        if res is None:
            return {"need": "login"}
        logger.info("cabinet copy start tg=%s leader=%s mode=%s", tg_id, lid, mode)
        return {"subscription": _sub_view(res)}

    return await once(tg_id, nonce, go)


async def stop(tg_id: int, body: dict[str, Any]) -> dict[str, Any]:
    lid = _leader_id(body.get("leader_id"))
    nonce = str(body.get("nonce") or "")[:64]

    async def send(token: str) -> Any:
        async with BrokerApi() as api:
            return await api.copy_unsubscribe(token, lid)

    async def go() -> dict[str, Any]:
        res = await _call(tg_id, send)
        if res is None:
            return {"need": "login"}
        logger.info("cabinet copy stop tg=%s leader=%s", tg_id, lid)
        return {"subscription": _sub_view(res)}

    return await once(tg_id, nonce, go)
