"""Binodex Broker API client (async) — OAuth + trading.

Base: https://api.binodex.app/v1
Auth: per-user Bearer access_token obtained via OAuth authorization_code.

Authorize URL (lead is sent here to approve):
  https://binodex.app/oauth/authorize?client_id=..&redirect_uri=..&state=..
"""
from __future__ import annotations

import asyncio

import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from bot.config import settings

logger = logging.getLogger(__name__)

_TIMEOUT_S = 20.0

_INTERVAL_SECONDS = {
    "250ms": 1, "1s": 1, "5s": 5, "15s": 15, "30s": 30, "1m": 60, "5m": 300,
    "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400,
    "1w": 604800, "1M": 2592000,
}


class BrokerError(RuntimeError):
    """Raised on a Broker API failure.

    Carries the HTTP ``status`` and the API ``field`` marker (e.g. ``rate_limit``,
    ``trading``) so callers can branch on the exact failure (wrong code vs rate
    limit vs mail delivery) instead of parsing message text.
    """

    def __init__(self, message: str, *, status: int | None = None, field: str | None = None,
                 code: str | None = None, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.field = field
        self.code = code          # stable ``error.details.code`` (e.g. DEMO_TOPUP_COOLDOWN)
        self.details = details or {}


def _error_parts(data: Any) -> tuple[str | None, str | None, str | None, dict[str, Any]]:
    """(message, field, code, details) from a Broker API error body.

    Documented envelope: ``{"error": {"message": "...", "details": {"field": "...", "code": "..."}}}``.
    Older/edge answers put ``field`` / ``message`` at the top level — still read as a fallback.
    """
    if not isinstance(data, dict):
        return None, None, None, {}
    err = data.get("error")
    msg = None
    details: dict[str, Any] = {}
    if isinstance(err, dict):
        msg = err.get("message")
        if isinstance(err.get("details"), dict):
            details = err["details"]
    elif isinstance(err, str):
        msg = err
    field = details.get("field") or data.get("field")
    code = details.get("code") or data.get("code")
    return msg or data.get("message"), field, code, details


@dataclass(slots=True)
class TokenBundle:
    access_token: str
    refresh_token: str
    user: dict[str, Any]
    expires_in: int = 0


_RETRY_AFTER_MAX_S = 5.0
_sleep = asyncio.sleep   # seam for tests


def _retry_after(resp: httpx.Response, data: Any) -> float:
    """Seconds to wait after a 429: `Retry-After` header, else `details.retry_after`, else 1 s."""
    details = _error_parts(data)[3] if isinstance(data, dict) else {}
    for raw in (resp.headers.get("Retry-After"), details.get("retry_after")):
        try:
            secs = float(raw)
        except (TypeError, ValueError):
            continue
        if secs >= 0:
            return min(secs, _RETRY_AFTER_MAX_S)
    return 1.0


def usd_side(snapshot: Any, side: str) -> dict[str, float]:
    """One side (`real`/`demo`) of an account snapshot as USD `available`/`held`/`total`.

    A USD account reports USD and carries nothing more. An EUR/UAH/RUB account reports its
    own currency plus `currency`, `rate` (units per 1 USD) and a `usd` copy of the figures —
    the bot sizes stakes in USD, so a RUB balance must never be read as dollars. No rate at
    all (`rate`/`usd` null) → the balance can't be valued: BrokerError, like a failed read.
    """
    raw = (snapshot or {}).get(side) if isinstance(snapshot, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    cur = str(raw.get("currency") or "USD").upper()
    keys = ("available", "held", "total")
    if cur == "USD":
        src, rate = raw, 1.0
    elif isinstance(raw.get("usd"), dict):
        src, rate = raw["usd"], 1.0
    else:
        try:
            rate = float(raw.get("rate") or 0)
        except (TypeError, ValueError):
            rate = 0.0
        if rate <= 0:
            raise BrokerError(f"{side} balance is in {cur} with no USD rate")
        src = raw
    out = {k: float(src.get(k, 0) or 0) / rate for k in keys}
    if "total" not in src:
        out["total"] = out["available"] + out["held"]
    return out


def build_authorize_url(state: str) -> str:
    """URL the lead opens to approve the bot on their Binodex account."""
    params = {
        "client_id": settings.broker_client_id,
        "redirect_uri": settings.oauth_redirect_uri,
        "state": state,
    }
    from bot.services.track_url import ref_code

    code = ref_code()
    if code:
        # pins a NEW user's signup to our campaign; ignored for existing accounts
        params["ref"] = code
    return f"{settings.broker_platform_url.rstrip('/')}/oauth/authorize?{urlencode(params)}"


class BrokerApi:
    def __init__(self) -> None:
        self._base = settings.broker_api_url.rstrip("/")
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "BrokerApi":
        self._client = httpx.AsyncClient(timeout=_TIMEOUT_S, headers={"Accept": "application/json"})
        return self

    async def __aexit__(self, *_exc: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _request(
        self, method: str, path: str, *, token: str | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        if self._client is None:
            raise BrokerError("BrokerApi used outside async context")
        headers = {"Authorization": f"Bearer {token}"} if token else None
        for attempt in range(2):
            try:
                resp = await self._client.request(method, f"{self._base}{path}", headers=headers, **kwargs)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise BrokerError(f"{path}: network error ({exc})") from exc
            try:
                data = resp.json()
            except ValueError:
                data = {"raw": resp.text}
            # 429 = rate limit (per-IP or per-user budget). A read is safe to repeat: wait what the
            # API asks (capped) and try once more. Never repeat a write — a trade, a top-up or a
            # login code must not be sent twice; those surface the 429 to the caller.
            if resp.status_code == 429 and method.upper() == "GET" and attempt == 0:
                await _sleep(_retry_after(resp, data))
                continue
            break
        if not resp.is_success:
            err, field, code, details = _error_parts(data)
            msg = err or field or code or f"HTTP {resp.status_code}"
            raise BrokerError(f"{path}: {msg}", status=resp.status_code, field=field,
                              code=code, details=details)
        return data

    # --- OAuth ---
    async def exchange_code(self, code: str) -> TokenBundle:
        data = await self._request(
            "POST",
            "/broker/oauth/token",
            json={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": settings.broker_client_id,
                "client_secret": settings.broker_client_secret,
                "redirect_uri": settings.oauth_redirect_uri,
            },
        )
        return TokenBundle(
            data["access_token"], data.get("refresh_token", ""),
            data.get("user", {}), int(data.get("expires_in") or 0),
        )

    # --- Email OTP (headless in-bot registration) ---
    async def send_email_code(self, email: str, ip: str | None = None) -> None:
        """Ask Binodex to email a 6-digit code to ``email``.

        Raises BrokerError with ``field='rate_limit'`` (429) when too many codes
        were requested for this mailbox/our IP within the hour, or status 502 when
        upstream mail delivery failed. Repeated sends within 30s re-deliver the
        same still-valid code.
        """
        payload: dict[str, Any] = {
            "client_id": settings.broker_client_id,
            "client_secret": settings.broker_client_secret,
            "email": email,
        }
        if ip:
            payload["ip"] = ip
        await self._request("POST", "/broker/user-auth/email/send-code", json=payload)

    async def email_login(
        self, email: str, code: str, *, partner_code: str | None = None, ip: str | None = None
    ) -> TokenBundle:
        """Verify the code → sign in, registering the user (attributed to us) if new.

        Raises BrokerError status 400 for an invalid/expired code and 403 when the
        account exists but is blocked.
        """
        payload: dict[str, Any] = {
            "client_id": settings.broker_client_id,
            "client_secret": settings.broker_client_secret,
            "email": email,
            "code": code,
        }
        if partner_code:
            payload["partner_code"] = partner_code
        if ip:
            payload["ip"] = ip
        data = await self._request("POST", "/broker/user-auth/email/login", json=payload)
        return TokenBundle(
            data["access_token"], data.get("refresh_token", ""),
            data.get("user", {}), int(data.get("expires_in") or 0),
        )

    async def refresh(self, refresh_token: str) -> TokenBundle:
        """Rotate an email-OTP session: new access + new refresh, +7 days.

        Endpoint verified live (2026-11-12): the Broker API refresh lives under
        the user-auth family, NOT the OAuth authorization-code endpoint.
        """
        data = await self._request(
            "POST",
            "/broker/user-auth/refresh",
            json={
                "client_id": settings.broker_client_id,
                "client_secret": settings.broker_client_secret,
                "refresh_token": refresh_token,
            },
        )
        return TokenBundle(
            data["access_token"], data.get("refresh_token", refresh_token),
            data.get("user", {}), int(data.get("expires_in") or 0),
        )

    # --- Read ---
    async def user(self, token: str) -> dict[str, Any]:
        return await self._request("GET", "/broker/user", token=token)

    async def profile(self, token: str) -> dict[str, Any]:
        return await self._request("GET", "/broker/user/profile", token=token)

    async def payments_summary(self, token: str) -> dict[str, Any]:
        """Lifetime deposits/withdrawals (USD, completed only) and the last deposit."""
        return await self._request("GET", "/broker/user/payments/summary", token=token)

    async def payments(self, token: str) -> dict[str, Any]:
        """Newest 20 deposits and newest 20 withdrawals (completed, USD)."""
        return await self._request("GET", "/broker/user/payments", token=token)

    async def pairs_binary(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/broker/pairs/binary")
        return data if isinstance(data, list) else data.get("pairs", data.get("data", []))

    async def pairs_forex(self) -> list[dict[str, Any]]:
        """Forex instruments (public): lots, volume bounds, session. Trading is socket-only."""
        data = await self._request("GET", "/broker/pairs/forex")
        return data if isinstance(data, list) else data.get("pairs", data.get("data", []))

    async def pairs_futures(self) -> list[dict[str, Any]]:
        """Futures-tradable pairs (public). Quotes are not served here: see futures_quotes."""
        data = await self._request("GET", "/broker/pairs/futures")
        return data if isinstance(data, list) else data.get("pairs", data.get("data", []))

    async def chart(
        self, asset_id: int | str, interval: str = "1m", limit: int = 200,
        start_time: int | None = None,
    ) -> Any:
        """Candle tuples [time, open, high, low, close] (last one is in-progress)."""
        if start_time is None:
            import time as _t
            # API отдаёт `limit` свечей ВПЕРЁД от start_time → окно должно заканчиваться
            # СЕЙЧАС. (Было limit+5 → последние 5 свечей обрезались: на 1m чтение рынка
            # отставало на ~7 минут — бот торговал по старому тренду. Фикс 21.11.)
            secs = _INTERVAL_SECONDS.get(interval, 60)
            start_time = int((_t.time() - secs * (limit - 1)) * 1000)
        return await self._request(
            "GET",
            f"/broker/chart?asset_id={asset_id}&interval={interval}&start_time={start_time}&limit={limit}",
        )

    async def trades(self, token: str, **params: Any) -> dict[str, Any]:
        return await self._request("GET", "/broker/user/trades", token=token, params=params)

    async def closed_trades(self, token: str, *, is_demo: bool, limit: int = 200,
                            offset: int = 0) -> list[dict[str, Any]]:
        """One page of settled trades of ONE account, newest settled first.

        ``is_demo`` is always sent: without it the endpoint mixes both accounts.
        Rows are the ``close_trade.success`` shape plus ``is_demo``.
        """
        data = await self.trades(token, status="closed", is_demo="true" if is_demo else "false",
                                 limit=max(1, min(int(limit), 200)), offset=max(0, int(offset)))
        rows = data.get("trades", []) if isinstance(data, dict) else data
        return [r for r in (rows or []) if isinstance(r, dict)]

    async def closed_trades_since(self, token: str, *, is_demo: bool, since_ts: int,
                                  max_pages: int = 25) -> list[dict[str, Any]]:
        """Every settled trade of one account that closed at/after ``since_ts`` (unix s).

        Pages newest-first and stops at the first page that reaches older trades, so a day
        costs one or two requests. ``max_pages`` bounds a runaway history (25 × 200 rows).
        """
        since_ms = int(since_ts) * 1000
        out: list[dict[str, Any]] = []
        for page in range(max_pages):
            rows = await self.closed_trades(token, is_demo=is_demo, limit=200, offset=page * 200)
            out.extend(rows)
            oldest = min((int(r.get("close_timestamp") or 0) for r in rows), default=0)
            if len(rows) < 200 or oldest < since_ms:
                break
        return out

    # --- Trade ---
    async def open_trade(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/broker/user/trades", token=token, json=payload)

    # --- Prediction markets (catalog is public; the book is per user; trading is socket-only) ---
    async def predict_events(self, **params: Any) -> dict[str, Any]:
        return await self._request("GET", "/broker/predict/events", params=params)

    async def predict_event(self, event_id: int, lang: str | None = None) -> dict[str, Any]:
        return await self._request("GET", f"/broker/predict/events/{int(event_id)}",
                                   params={"lang": lang} if lang else None)

    async def predict_positions(self, token: str, *, is_demo: bool) -> dict[str, Any]:
        return await self._request("GET", "/broker/user/predict/positions", token=token,
                                   params={"is_demo": "true" if is_demo else "false"})

    async def predict_orders(self, token: str, *, is_demo: bool, limit: int = 30) -> dict[str, Any]:
        return await self._request("GET", "/broker/user/predict/orders", token=token,
                                   params={"is_demo": "true" if is_demo else "false", "limit": limit})

    # --- Copy trading (REST, real account only) ---
    async def copy_leaders(self, token: str, *, period: str = "30d", limit: int = 30,
                           offset: int = 0) -> dict[str, Any]:
        return await self._request("GET", "/broker/user/copy/leaders", token=token,
                                   params={"period": period, "limit": limit, "offset": offset})

    async def copy_leader(self, token: str, leader_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/broker/user/copy/leaders/{quote(leader_id, safe='')}",
                                   token=token)

    async def copy_subscriptions(self, token: str) -> dict[str, Any]:
        return await self._request("GET", "/broker/user/copy/subscriptions", token=token)

    async def copy_subscribe(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/broker/user/copy/subscriptions", token=token, json=payload)

    async def copy_unsubscribe(self, token: str, leader_id: str) -> dict[str, Any]:
        return await self._request(
            "DELETE", f"/broker/user/copy/subscriptions/{quote(leader_id, safe='')}", token=token)

    async def demo_balance(self, token: str) -> float:
        """Live demo balance (available), in USD, from the account snapshot."""
        return usd_side(await self.user(token), "demo")["available"]

    async def demo_funds(self, token: str) -> tuple[float, float]:
        """Demo (available, total) in USD. Refill is allowed only while `total` ≤ 10 USD."""
        side = usd_side(await self.user(token), "demo")
        return side["available"], side["total"]

    async def balances(self, token: str) -> tuple[float, float]:
        """Live (real_available, demo_available) in USD from one account snapshot."""
        data = await self.user(token)
        return usd_side(data, "real")["available"], usd_side(data, "demo")["available"]

    async def demo_topup(self, token: str) -> float:
        """Refill demo to $10k (allowed only when demo total ≤ $10). Returns new available, USD."""
        data = await self._request("POST", "/broker/user/demo/topup", token=token)
        return usd_side(data, "demo")["available"]

    async def widget_session(self, token: str, origin: str, mode: str = "deposit",
                             user_ip: str | None = None) -> dict[str, Any]:
        """Create a one-time deposit/withdraw widget session.

        ``user_ip`` must be the END USER's browser IP (first X-Forwarded-For hop),
        never the server's — Binodex uses it to pick the regional pay host.
        """
        payload: dict[str, Any] = {"origin": origin, "mode": mode}
        if user_ip:
            payload["user_ip"] = user_ip
        return await self._request("POST", "/broker/widget-sessions", token=token, json=payload)
