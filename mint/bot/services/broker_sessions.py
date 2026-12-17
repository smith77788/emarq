"""One broker socket per lead who has the MINT trading screen open (Forex, Futures, Predictions).

A session opens on the first request from the mini app, keeps the book the socket pushes
(account, positions, pending orders, deals, quotes) and closes after ``IDLE_S`` without a
request — the mini app polls while the screen is open. Single replica, so in memory.

Token handling follows the docs: the access token comes from ``auth`` (the one place that
refreshes), a rejected ``user.auth`` refreshes once, a refused refresh means sign in again.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from bot.config import settings
from bot.db.database import get_lead
from bot.services.auth import ensure_fresh_token, force_refresh
from bot.services.broker_api import BrokerApi
from bot.services.broker_socket import BrokerSocket, SocketError

logger = logging.getLogger("binodex.sessions")

IDLE_S = 90
MODES = ("demo", "real")
_DONE_ORDER = {"filled", "cancelled", "canceled", "expired", "rejected"}
_MAX_DEALS = 200


def _rows(data: Any, key: str) -> list[dict[str, Any]]:
    rows = data.get(key) if isinstance(data, dict) else None
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("id") is not None]


class FxBook:
    """The forex book of one account, exactly as the socket reported it."""

    def __init__(self) -> None:
        self.account: dict[str, Any] | None = None
        self.positions: dict[Any, dict[str, Any]] = {}
        self.orders: dict[Any, dict[str, Any]] = {}
        self.deals: dict[Any, dict[str, Any]] = {}
        self.ready = False
        self.margin_call: dict[str, Any] | None = None

    def apply(self, event: str, data: Any) -> None:
        d = data if isinstance(data, dict) else {}
        if event == "account":
            acc = d.get("account", d)
            self.account = acc if isinstance(acc, dict) else None
        elif event == "positions":
            self.positions = {r["id"]: r for r in _rows(d, "positions")}
            self.orders = {r["id"]: r for r in _rows(d, "orders")}
            self.ready = True
        elif event == "deals.recent":
            self._add_deals(_rows(d, "deals"))
        elif event in ("position_opened", "position_update"):
            pos = d.get("position")
            if isinstance(pos, dict) and pos.get("id") is not None:
                self.positions[pos["id"]] = pos
            if d.get("order_id") is not None:
                self.orders.pop(d["order_id"], None)
        elif event in ("position_closed", "position_closed_part"):
            deal = d.get("deal")
            if isinstance(deal, dict):
                self._add_deals([deal])
            pos = d.get("position")
            if isinstance(pos, dict) and pos.get("id") is not None:
                self.positions[pos["id"]] = pos
            elif isinstance(deal, dict) and deal.get("position_id") is not None:
                self.positions.pop(deal["position_id"], None)
        elif event == "order_update":
            order = d.get("order")
            if isinstance(order, dict) and order.get("id") is not None:
                if str(order.get("status") or "").lower() in _DONE_ORDER:
                    self.orders.pop(order["id"], None)
                else:
                    self.orders[order["id"]] = order
        elif event == "margin_call":
            self.margin_call = d or None

    def _add_deals(self, deals: list[dict[str, Any]]) -> None:
        for r in deals:
            if r.get("id") is not None:
                self.deals[r["id"]] = r          # docs: deduplicate by id
        if len(self.deals) > _MAX_DEALS:
            keep = sorted(self.deals.values(), key=_deal_time, reverse=True)[:_MAX_DEALS]
            self.deals = {r["id"]: r for r in keep}

    def recent_deals(self, n: int = 30) -> list[dict[str, Any]]:
        return sorted(self.deals.values(), key=_deal_time, reverse=True)[:n]


class FutBook:
    """The futures book of one account (demo or real), exactly as the socket reported it.

    ``positions`` are OPEN positions, ``orders`` the pending limit OPENS (no position yet),
    ``closed`` the settled closing legs, deduplicated by id (docs: a reconnect replays them).
    """

    def __init__(self) -> None:
        self.positions: dict[Any, dict[str, Any]] = {}
        self.orders: dict[Any, dict[str, Any]] = {}
        self.closed: dict[Any, dict[str, Any]] = {}
        self.ready = False

    def apply(self, event: str, data: Any) -> None:
        d = data if isinstance(data, dict) else {}
        if event == "positions":
            self.positions = {r["id"]: r for r in _rows(d, "positions")}
            self.orders = {r["id"]: r for r in _rows(d, "orders")}
            self.ready = True
        elif event == "closed.recent":
            self._add_closed(_rows(d, "orders"))
        elif event in ("position_opened", "position_update", "position_closed_part"):
            pos = d.get("position")
            if isinstance(pos, dict) and pos.get("id") is not None:
                if str(pos.get("status") or "open").lower() == "open":
                    self.positions[pos["id"]] = pos
                else:
                    self.positions.pop(pos["id"], None)
            self._order(d.get("order"))
        elif event == "position_closed":
            order = d.get("order")
            if isinstance(order, dict) and order.get("position_id") is not None:
                self.positions.pop(order["position_id"], None)
            self._order(order)
        elif event == "order_update":
            self._order(d.get("order"))

    def _order(self, order: Any) -> None:
        if not isinstance(order, dict) or order.get("id") is None:
            return
        if order.get("is_closing") is True:
            if str(order.get("status") or "").lower() == "filled":
                self._add_closed([order])
            return
        if order.get("position_id") is None and str(order.get("status") or "").lower() not in _DONE_ORDER:
            self.orders[order["id"]] = order      # a resting limit OPEN
        else:
            self.orders.pop(order["id"], None)    # filled into a position, or cancelled

    def _add_closed(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            if r.get("id") is not None:
                self.closed[r["id"]] = r
        if len(self.closed) > _MAX_DEALS:
            keep = sorted(self.closed.values(), key=_deal_time, reverse=True)[:_MAX_DEALS]
            self.closed = {r["id"]: r for r in keep}

    def recent_closed(self, n: int = 30) -> list[dict[str, Any]]:
        return sorted(self.closed.values(), key=_deal_time, reverse=True)[:n]


def _deal_time(r: dict[str, Any]) -> int:
    for k in ("closed_at", "close_time", "time", "created_at", "timestamp"):
        v = r.get(k)
        if isinstance(v, (int, float)):
            return int(v)
    return 0


class LeadSession:
    def __init__(self, tg_id: int) -> None:
        self.tg_id = tg_id
        self.sock = _socket_factory(settings.broker_ws_url, listener=self._on_event)
        self.fx = {m: FxBook() for m in MODES}
        self.fut = {m: FutBook() for m in MODES}
        self.quotes: dict[int, dict[str, Any]] = {}
        self.fx_subs: set[int] = set()
        self.last_used = time.monotonic()

    def touch(self) -> None:
        self.last_used = time.monotonic()

    def _on_event(self, name: str, data: Any) -> None:
        if name == "forex.quotes":
            for q in (data or {}).get("quotes", []) if isinstance(data, dict) else []:
                if isinstance(q, dict) and isinstance(q.get("asset_id"), int):
                    self.quotes[q["asset_id"]] = q
            return
        parts = name.split(".", 3)
        if len(parts) == 4 and parts[0] == "user" and parts[1] in MODES:
            if parts[2] == "forex":
                self.fx[parts[1]].apply(parts[3], data)
            elif parts[2] == "futures":
                self.fut[parts[1]].apply(parts[3], data)

    async def wait_ready(self, mode: str, timeout: float = 4.0, product: str = "forex") -> bool:
        """The post-auth snapshot arrives right after ``user.auth``; give it a moment."""
        book = self.fut[mode] if product == "futures" else self.fx[mode]
        end = time.monotonic() + timeout
        while not book.ready and time.monotonic() < end and not self.sock.closed:
            await asyncio.sleep(0.1)
        return book.ready

    async def fx_subscribe(self, assets: list[int]) -> None:
        new = [a for a in assets if a not in self.fx_subs]
        if new:
            await self.sock.emit("forex.subscribe", {"assets": new})
            self.fx_subs.update(new)


_socket_factory = BrokerSocket
_sessions: dict[int, LeadSession] = {}
_open_locks: dict[int, asyncio.Lock] = {}


async def _reap() -> None:
    now = time.monotonic()
    for tg_id, s in list(_sessions.items()):
        if s.sock.closed or now - s.last_used > IDLE_S:
            _sessions.pop(tg_id, None)
            await s.sock.close()


async def _binodex_id(tg_id: int, token: str) -> int:
    lead = await get_lead(tg_id) or {}
    if lead.get("binodex_user_id"):
        return int(lead["binodex_user_id"])
    async with BrokerApi() as api:
        return int((await api.user(token))["id"])


async def _connect(tg_id: int, token: str) -> LeadSession:
    s = LeadSession(tg_id)
    await s.sock.connect(await _binodex_id(tg_id, token), token)
    return s


async def session(tg_id: int) -> LeadSession | None:
    """The lead's live socket session, opened if needed. None → sign in again."""
    await _reap()
    s = _sessions.get(tg_id)
    if s is not None and not s.sock.closed:
        s.touch()
        return s
    lock = _open_locks.setdefault(tg_id, asyncio.Lock())
    async with lock:
        s = _sessions.get(tg_id)
        if s is not None and not s.sock.closed:
            s.touch()
            return s
        token = await ensure_fresh_token(tg_id)
        if not token:
            return None
        try:
            s = await _connect(tg_id, token)
        except SocketError as exc:
            if exc.reason != "auth":
                raise
            token = await force_refresh(tg_id, token)
            if not token:
                return None
            try:
                s = await _connect(tg_id, token)
            except SocketError as exc2:
                if exc2.reason == "auth":
                    return None
                raise
        _sessions[tg_id] = s
        return s


async def close_all() -> None:
    for tg_id in list(_sessions):
        s = _sessions.pop(tg_id, None)
        if s is not None:
            await s.sock.close()
