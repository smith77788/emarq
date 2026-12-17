"""Live prediction-market odds from the Broker API's public odds socket (wss://<api-host>/predict).

Broker API: «Draw prices from the odds socket, never from these [catalog snapshots]: an order
always fills at the LIVE quote». One shared plain-JSON websocket for the whole process (no
token), events subscribed on demand while someone has them on screen and dropped after
``IDLE_S`` without a read. Quotes are outcome 0's book: ``bid``/``ask`` decimal strings or
None; outcome 1 is its mirror (bid₁ = 1 − ask₀, ask₁ = 1 − bid₀). Single replica, in memory.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from bot.config import settings

logger = logging.getLogger("binodex.predict")

IDLE_S = 60
MAX_EVENTS = 200    # per socket, as documented


def odds_url(api_url: str) -> str:
    host = urlsplit(api_url).netloc
    return f"wss://{host}/predict"


class OddsFeed:
    def __init__(self, url: str) -> None:
        self.url = url
        self.quotes: dict[int, dict[int, dict[str, Any]]] = {}   # event → market → quote
        self.updated: dict[int, float] = {}                       # event → last frame (monotonic)
        self.wanted: dict[int, float] = {}                        # event → last read (monotonic)
        self._http: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def _connect(self) -> None:
        await self.close()
        self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=8))
        self._ws = await self._http.ws_connect(self.url, heartbeat=25)
        self._reader = asyncio.create_task(self._read(self._ws))
        if self.wanted:
            await self._ws.send_str(json.dumps({"op": "sub", "events": list(self.wanted)[:MAX_EVENTS]}))

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        self._apply(json.loads(msg.data))
                    except (ValueError, TypeError) as exc:
                        logger.debug("odds frame skipped: %s", exc)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    break
        except Exception as exc:  # noqa: BLE001 — a dead feed only makes quotes stale
            logger.warning("odds socket read failed: %s", exc)

    def _apply(self, frame: Any) -> None:
        if not isinstance(frame, dict):
            return
        try:
            ev = int(frame.get("e"))
        except (TypeError, ValueError):
            return
        rows = frame.get("q")
        if not isinstance(rows, list):
            return
        book = self.quotes.setdefault(ev, {})
        if frame.get("t") == "snap":
            book.clear()
        for r in rows:
            if isinstance(r, list) and len(r) >= 3 and isinstance(r[0], int):
                book[r[0]] = {"bid": r[1], "ask": r[2], "ts": r[3] if len(r) > 3 else None}
        self.updated[ev] = time.monotonic()

    async def _drop_idle(self) -> None:
        now = time.monotonic()
        idle = [e for e, ts in self.wanted.items() if now - ts > IDLE_S]
        for e in idle:
            self.wanted.pop(e, None)
            self.quotes.pop(e, None)
            self.updated.pop(e, None)
        if idle and self.connected:
            await self._ws.send_str(json.dumps({"op": "unsub", "events": idle}))

    async def read(self, event_id: int) -> tuple[dict[int, dict[str, Any]], bool]:
        """(market → quote, live) for one event; subscribes on first read."""
        async with self._lock:
            new = event_id not in self.wanted
            self.wanted[event_id] = time.monotonic()
            await self._drop_idle()
            if new and len(self.wanted) > MAX_EVENTS:   # oldest read goes first
                oldest = min(self.wanted, key=self.wanted.get)
                self.wanted.pop(oldest, None)
                self.quotes.pop(oldest, None)
            try:
                if not self.connected:
                    await self._connect()
                elif new:
                    await self._ws.send_str(json.dumps({"op": "sub", "events": [event_id]}))
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                logger.warning("odds socket unavailable: %s", exc)
        if new:   # the first `snap` comes right after `sub`
            end = time.monotonic() + 2.0
            while event_id not in self.updated and time.monotonic() < end and self.connected:
                await asyncio.sleep(0.05)
        # frames come on every MOVE of the book, so a quiet market sends nothing: the quote holds
        # as long as the socket is up and the event's snapshot arrived.
        live = self.connected and event_id in self.updated
        return dict(self.quotes.get(event_id, {})), live

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
        if self._http is not None:
            await self._http.close()
            self._http = None


_feed: OddsFeed | None = None


def feed() -> OddsFeed:
    global _feed
    if _feed is None:
        _feed = OddsFeed(odds_url(settings.broker_api_url))
    return _feed


async def close() -> None:
    global _feed
    if _feed is not None:
        await _feed.close()
        _feed = None
