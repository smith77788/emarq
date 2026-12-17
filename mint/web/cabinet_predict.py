"""Prediction markets in the MINT cabinet — Binodex Broker API.

Catalog: public REST (events mirrored from Polymarket). Prices: the public odds socket
(``bot.services.predict_odds``) — the docs say to draw prices only from it, since an order
fills at the live quote. The user's book: REST reads. Orders: socket only
(``user.<mode>.predict.place_order`` / ``cancel_order``) through the lead's broker session.

Market buys and sells only (a buy spends an amount of the account's currency, a sell cashes
out shares); resting limits placed on the site are shown and can be cancelled here. Nothing is
computed or embellished: probabilities are the book's prices as the feed sends them.
"""
from __future__ import annotations

import logging
import re
import time
from decimal import Decimal
from typing import Any

from bot.services import predict_odds
from bot.services.auth import with_token
from bot.services.broker_api import BrokerApi
from bot.services.broker_socket import ActionFailed
from web.cabinet_modes import TradeRejected, _json_num, _mode, _num, _session, _socket_refusal, once

logger = logging.getLogger("binodex.cabinet")

_VIEWS = ("all", "live", "ending", "new")
_LANGS = ("ru",)   # catalog translations the API has among the cabinet's languages (uk → English)
_EVENT_KEYS = ("id", "title", "neg_risk", "tags", "status", "live", "ended", "end_date",
               "volume_24h", "markets_count")
_MARKET_KEYS = ("id", "question", "title", "outcomes", "outcomes_localized", "status",
                "min_order_size", "tick_size", "accepting_orders", "resolution_status", "end_date",
                "game_start_time")
_POS_KEYS = ("id", "market_id", "event_id", "outcome", "status", "shares", "reserved_shares",
             "cost_basis", "avg_price", "realized_pnl", "opened_at", "closed_at")
_ORDER_KEYS = ("id", "position_id", "market_id", "event_id", "outcome", "side", "type", "status",
               "amount", "shares", "price", "limit_price", "profit", "timestamp", "filled_at")
_REASON = {"market_id": "e_pr_market", "outcome": "e_trade", "amount": "e_amount",
           "shares": "e_pr_shares", "limit_price": "e_trade", "order_id": "e_trade",
           "trading": "e_trading", "currency": "e_currency"}
_CACHE_S = 20
_cache: dict[tuple, tuple[float, Any]] = {}
_AMOUNT_RE = re.compile(r"\d{1,9}(\.\d{1,2})?")


def _lang(lang: str) -> str | None:
    base = (lang or "").split("-")[0].lower()
    return base if base in _LANGS else None


def _pick(raw: Any, keys: tuple[str, ...]) -> dict[str, Any] | None:
    return {k: raw[k] for k in keys if k in raw} if isinstance(raw, dict) else None


async def _cached(key: tuple, fetch) -> Any:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < _CACHE_S:
        return hit[1]
    if len(_cache) > 500:
        _cache.clear()
    data = await fetch()
    _cache[key] = (now, data)
    return data


async def events(_tg_id: int, body: dict[str, Any], lang: str) -> dict[str, Any]:
    view = body.get("view") if body.get("view") in _VIEWS else "all"
    q = str(body.get("q") or "").strip()[:80]
    try:
        offset = max(0, min(int(body.get("offset") or 0), 2000))
    except (TypeError, ValueError):
        offset = 0
    params: dict[str, Any] = {"view": view, "sort": "volume24h", "limit": 20, "offset": offset}
    if q:
        params["q"] = q
    if _lang(lang):
        params["lang"] = _lang(lang)

    async def fetch() -> Any:
        async with BrokerApi() as api:
            return await api.predict_events(**params)

    data = await _cached(("events", tuple(sorted(params.items()))), fetch)
    rows = data.get("events", []) if isinstance(data, dict) else []
    out = []
    for r in rows or []:
        ev = _pick(r, _EVENT_KEYS)
        if not ev or ev.get("id") is None:
            continue
        ev["markets"] = [m for m in (_pick(x, ("id", "question", "title", "outcomes", "outcomes_localized"))
                                     for x in r.get("markets") or []) if m]
        out.append(ev)
    return {"view": view, "offset": offset, "total": data.get("total") if isinstance(data, dict) else None,
            "events": out}


async def _event(event_id: int, lang: str) -> dict[str, Any] | None:
    async def fetch() -> Any:
        async with BrokerApi() as api:
            return await api.predict_event(event_id, _lang(lang))
    data = await _cached(("event", event_id, _lang(lang)), fetch)
    return data if isinstance(data, dict) else None


def _event_id(raw: Any) -> int:
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise TradeRejected("e_pr_market") from None
    if v <= 0:
        raise TradeRejected("e_pr_market")
    return v


async def event(_tg_id: int, body: dict[str, Any], lang: str) -> dict[str, Any]:
    eid = _event_id(body.get("event_id"))
    data = await _event(eid, lang)
    if data is None:
        raise TradeRejected("e_pr_market")
    quotes, live = await predict_odds.feed().read(eid)
    ev = _pick(data, _EVENT_KEYS) or {}
    ev["description"] = str(data.get("description") or "")[:4000] or None
    markets = []
    for r in data.get("markets") or []:
        m = _pick(r, _MARKET_KEYS)
        if m and m.get("id") is not None:
            m["quote"] = quotes.get(m["id"])   # outcome 0's live book; None → no price now
            markets.append(m)
    ev["markets"] = markets
    return {"event": ev, "live": live}


async def book(tg_id: int, body: dict[str, Any], _lang_: str) -> dict[str, Any]:
    is_demo = _mode(body) == "demo"

    async def fetch(token: str) -> Any:
        async with BrokerApi() as api:
            return (await api.predict_positions(token, is_demo=is_demo),
                    await api.predict_orders(token, is_demo=is_demo, limit=30))

    res = await with_token(tg_id, fetch)
    if res is None:
        return {"need": "login"}
    live, hist = res
    pos = [p for p in (_pick(r, _POS_KEYS) for r in (live or {}).get("positions") or []) if p]
    resting = [o for o in (_pick(r, _ORDER_KEYS) for r in (live or {}).get("orders") or []) if o]
    recent = [o for o in (_pick(r, _ORDER_KEYS) for r in (hist or {}).get("orders") or []) if o]
    names: dict[int, dict[str, Any]] = {}
    for eid in list(dict.fromkeys(r.get("event_id") for r in pos + resting + recent))[:10]:
        if not isinstance(eid, int):
            continue
        try:
            data = await _event(eid, _lang_)
        except Exception as exc:  # noqa: BLE001 — names are a nicety; the book stands without them
            logger.debug("predict names: event %s unavailable: %s", eid, exc)
            continue
        for m in (data or {}).get("markets") or []:
            if isinstance(m, dict) and isinstance(m.get("id"), int):
                names[m["id"]] = {"event": (data or {}).get("title"), "title": m.get("title") or m.get("question"),
                                  "outcomes": m.get("outcomes_localized") or m.get("outcomes")}
    for row in pos + resting + recent:
        row["market"] = names.get(row.get("market_id"))
    return {"positions": pos, "orders": resting, "recent": recent}


async def _market(event_id: int, market_id: int, lang: str) -> dict[str, Any]:
    data = await _event(event_id, lang)
    m = next((x for x in (data or {}).get("markets") or [] if isinstance(x, dict) and x.get("id") == market_id),
             None)
    if m is None or m.get("status") != "active" or m.get("accepting_orders") is False:
        raise TradeRejected("e_pr_market")
    return m


async def order(tg_id: int, body: dict[str, Any], lang: str) -> dict[str, Any]:
    """Market buy (an amount of the account's currency) or market sell (shares)."""
    mode = _mode(body)
    nonce = str(body.get("nonce") or "")[:64]
    side = body.get("side")
    outcome = body.get("outcome")
    if side not in ("buy", "sell") or outcome not in (0, 1) or isinstance(outcome, bool) or not nonce:
        raise TradeRejected("e_trade")
    eid = _event_id(body.get("event_id"))
    try:
        mid = int(body.get("market_id"))
    except (TypeError, ValueError):
        raise TradeRejected("e_pr_market") from None
    payload: dict[str, Any] = {"market_id": mid, "outcome": outcome, "side": side, "type": "market",
                               "request_id": nonce}
    if side == "buy":
        raw = str(body.get("amount") if body.get("amount") is not None else "").strip().replace(",", ".")
        if not _AMOUNT_RE.fullmatch(raw) or Decimal(raw) <= 0:
            raise TradeRejected("e_amount")
        payload["amount"] = _json_num(Decimal(raw))
    else:
        shares = _num(body.get("shares"))
        if shares is None:
            raise TradeRejected("e_pr_shares")
        payload["shares"] = _json_num(shares)
    await _market(eid, mid, lang)   # active and taking orders; the API checks again

    async def go() -> dict[str, Any]:
        s = await _session(tg_id)
        if s is None:
            return {"need": "login"}
        try:
            res = await s.sock.request(f"user.{mode}.predict.place_order", payload)
        except ActionFailed as exc:
            raise _socket_refusal(exc, _REASON) from exc
        res = res if isinstance(res, dict) else {}
        o = _pick(res.get("order"), _ORDER_KEYS)
        logger.info("cabinet predict %s tg=%s mode=%s market=%s order=%s", side, tg_id, mode, mid,
                    (o or {}).get("id"))
        return {"order": o, "position": _pick(res.get("position"), _POS_KEYS)}

    return await once(tg_id, nonce, go)


async def cancel(tg_id: int, body: dict[str, Any], _lang_: str) -> dict[str, Any]:
    mode = _mode(body)
    nonce = str(body.get("nonce") or "")[:64]
    oid = body.get("order_id")
    if not isinstance(oid, int) or isinstance(oid, bool) or oid <= 0:
        raise TradeRejected("e_trade")

    async def go() -> dict[str, Any]:
        s = await _session(tg_id)
        if s is None:
            return {"need": "login"}
        try:
            res = await s.sock.request(f"user.{mode}.predict.cancel_order", {"order_id": oid})
        except ActionFailed as exc:
            raise _socket_refusal(exc, _REASON) from exc
        res = res if isinstance(res, dict) else {}
        return {"order": _pick(res.get("order"), _ORDER_KEYS)}

    return await once(tg_id, nonce, go)
