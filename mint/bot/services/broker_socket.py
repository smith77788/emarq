"""Server-side client of the Binodex broker socket (Broker API → «WebSocket (Socket.IO)»).

Forex, Futures and Prediction-market trading exist only on this socket: the REST API only
reads them. The access token never leaves our server — the mini app calls /api/cabinet/*
and this module holds one socket per active lead (see ``broker_sessions``).

A minimal Engine.IO v4 / Socket.IO v5 client over aiohttp's websocket, so no extra
dependency. What it speaks:

  engine packets:  0 open · 1 close · 2 ping → we answer 3 pong · 4 message
  socket packets:  0 connect · 1 disconnect · 2 event · 3 ack · 4 connect error
                   5 binary event · 6 binary ack (their buffers follow as binary frames)

Every data payload of the broker socket is a Buffer with UTF-8 JSON inside (docs), so
attachments are decoded back to JSON. A server event sent with an ack id is acknowledged
(``user.<mode>.close_trade.recent`` asks for it).
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

import aiohttp

logger = logging.getLogger("binodex.socket")

Listener = Callable[[str, Any], None]


class SocketError(Exception):
    """The socket refused or dropped us. ``reason`` is 'auth', 'closed', 'timeout' or 'connect'."""

    def __init__(self, reason: str, message: str = "") -> None:
        super().__init__(message or reason)
        self.reason = reason


class ActionFailed(Exception):
    """``<event>.fail`` — the API's array of ``{message, field}``."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        self.errors = [e for e in errors if isinstance(e, dict)] if isinstance(errors, list) else []
        first = self.errors[0] if self.errors else {}
        self.field = first.get("field")
        super().__init__(str(first.get("message") or "action failed"))


def engine_url(base: str) -> str:
    """https://broker-ws.binodex.app → wss://broker-ws.binodex.app/socket.io/?EIO=4&transport=websocket"""
    parts = urlsplit(base.strip())
    scheme = {"https": "wss", "http": "ws"}.get(parts.scheme, parts.scheme or "wss")
    return urlunsplit((scheme, parts.netloc, "/socket.io/", "EIO=4&transport=websocket", ""))


def _decode_buffer(raw: Any) -> Any:
    if isinstance(raw, dict) and raw.get("type") == "Buffer" and isinstance(raw.get("data"), list):
        raw = bytes(raw["data"])
    if isinstance(raw, (bytes, bytearray)):
        text = bytes(raw).decode("utf-8", errors="replace")
        try:
            return json.loads(text)
        except ValueError:
            return text
    return raw


def _fill(value: Any, attachments: list[bytes]) -> Any:
    if isinstance(value, dict):
        if value.get("_placeholder") is True and isinstance(value.get("num"), int):
            num = value["num"]
            return _decode_buffer(attachments[num]) if 0 <= num < len(attachments) else None
        return {k: _fill(v, attachments) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, attachments) for v in value]
    return value


def parse_packet(text: str) -> tuple[int, int, int | None, Any]:
    """Socket.IO packet → (type, attachments, ack_id, data). Raises ValueError if malformed."""
    if not text or not text[0].isdigit():
        raise ValueError("empty packet")
    kind, i, n = int(text[0]), 1, len(text)
    attachments = 0
    if kind in (5, 6):
        j = text.index("-", i)
        attachments = int(text[i:j])
        i = j + 1
    if i < n and text[i] == "/":       # namespace — we only use "/"
        j = text.find(",", i)
        i = n if j < 0 else j + 1
    j = i
    while j < n and text[j].isdigit():
        j += 1
    ack_id = int(text[i:j]) if j > i else None
    data = json.loads(text[j:]) if j < n else None
    return kind, attachments, ack_id, data


class BrokerSocket:
    """One authenticated connection. ``listen`` receives every server event (name, data)."""

    def __init__(self, base_url: str, *, listener: Listener | None = None) -> None:
        self._url = engine_url(base_url)
        self._listener = listener
        self._http: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._connected = asyncio.Event()
        self._closed = False
        self._waiters: dict[str, asyncio.Future] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._fail_suffix: dict[str, str] = {}
        self._pending: tuple[int, int | None, Any, list[bytes], int] | None = None
        self._connect_error: str | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    async def connect(self, user_id: int, token: str, *, timeout: float = 10.0) -> None:
        """Open the socket and run ``user.auth``. Raises SocketError('auth') on a bad token."""
        try:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=timeout))
            self._ws = await self._http.ws_connect(self._url, heartbeat=None, autoping=True,
                                                   max_msg_size=8 * 1024 * 1024)
            self._reader = asyncio.create_task(self._read())
            await self._send("40")
            await asyncio.wait_for(self._connected.wait(), timeout)
            if self._connect_error is not None:
                raise SocketError("connect", self._connect_error)
            await self.request("user.auth", {"id": int(user_id), "token": token},
                               timeout=timeout, fail_suffix="error")
        except ActionFailed as exc:
            await self.close()
            raise SocketError("auth", str(exc)) from None
        except asyncio.TimeoutError:
            await self.close()
            raise SocketError("timeout") from None
        except aiohttp.ClientError as exc:
            await self.close()
            raise SocketError("connect", str(exc)) from None
        except SocketError:
            await self.close()
            raise

    async def emit(self, event: str, payload: Any = None) -> None:
        args = [event] if payload is None else [event, payload]
        await self._send("42" + json.dumps(args, separators=(",", ":")))

    async def request(self, event: str, payload: Any, *, timeout: float = 15.0,
                      fail_suffix: str = "fail") -> Any:
        """Emit ``event`` and wait for ``event.success`` (its data) or ``event.<fail_suffix>``.

        One action per event name at a time: a ``.fail`` carries no request id, so two
        in-flight actions of the same kind could not be told apart.
        """
        lock = self._locks.setdefault(event, asyncio.Lock())
        async with lock:
            if self._closed:
                raise SocketError("closed")
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self._waiters[event] = fut
            self._fail_suffix[event] = fail_suffix
            try:
                await self.emit(event, payload)
                return await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError:
                raise SocketError("timeout") from None
            finally:
                self._waiters.pop(event, None)
                self._fail_suffix.pop(event, None)

    async def close(self) -> None:
        self._closed = True
        for fut in list(self._waiters.values()):
            if not fut.done():
                fut.set_exception(SocketError("closed"))
        if self._ws is not None and not self._ws.closed:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._reader is not None and self._reader is not asyncio.current_task():
            self._reader.cancel()
        if self._http is not None and not self._http.closed:
            await self._http.close()
        self._connected.set()

    # ───────────────────────────── internals ─────────────────────────────

    async def _send(self, text: str) -> None:
        if self._ws is None or self._ws.closed:
            raise SocketError("closed")
        await self._ws.send_str(text)

    async def _read(self) -> None:
        try:
            async for msg in self._ws:   # type: ignore[union-attr]
                if msg.type == aiohttp.WSMsgType.TEXT:
                    await self._on_text(msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    await self._on_binary(msg.data)
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                                  aiohttp.WSMsgType.ERROR):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a broken frame ends this socket, not the bot
            logger.warning("broker socket reader failed", exc_info=True)
        finally:
            if not self._closed:
                await self.close()

    async def _on_text(self, text: str) -> None:
        if not text:
            return
        head = text[0]
        if head == "2":
            await self._send("3" + text[1:])
            return
        if head == "1":
            await self.close()
            return
        if head != "4":          # 0 open, 3 pong, 6 noop
            return
        try:
            kind, n_att, ack_id, data = parse_packet(text[1:])
        except (ValueError, json.JSONDecodeError):
            logger.debug("broker socket: bad packet %.80r", text)
            return
        if kind == 0:
            self._connected.set()
        elif kind == 4:
            self._connect_error = str((data or {}).get("message") if isinstance(data, dict) else data)
            self._connected.set()
        elif kind == 1:
            await self.close()
        elif kind == 2:
            await self._dispatch(data, ack_id)
        elif kind == 5:
            self._pending = (kind, ack_id, data, [], n_att)
            if n_att == 0:
                await self._finish_binary()

    async def _on_binary(self, raw: bytes) -> None:
        if self._pending is None:
            return
        kind, ack_id, data, atts, need = self._pending
        atts.append(bytes(raw))
        if len(atts) >= need:
            await self._finish_binary()

    async def _finish_binary(self) -> None:
        kind, ack_id, data, atts, _need = self._pending  # type: ignore[misc]
        self._pending = None
        await self._dispatch(_fill(data, atts), ack_id)

    async def _dispatch(self, data: Any, ack_id: int | None) -> None:
        if ack_id is not None:
            await self._send(f"43{ack_id}[]")
        if not isinstance(data, list) or not data or not isinstance(data[0], str):
            return
        name = data[0]
        payload = _decode_buffer(data[1]) if len(data) > 1 else None
        base, _, suffix = name.rpartition(".")
        fut = self._waiters.get(base)
        if fut is not None and not fut.done():
            if suffix == "success":
                fut.set_result(payload)
            elif suffix == self._fail_suffix.get(base, "fail"):
                errors = payload if isinstance(payload, list) else [payload]
                fut.set_exception(ActionFailed(errors))
        if name == "user.disconnect_token_expired":   # docs: refresh and reconnect
            await self.close()
            return
        if self._listener is not None:
            try:
                self._listener(name, payload)
            except Exception:  # noqa: BLE001
                logger.exception("broker socket listener failed on %s", name)
