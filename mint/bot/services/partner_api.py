"""Binodex Partner (affiliate) API client — stats & attribution.

Base: https://api.binopartner.com/v1
Auth: Bearer <binp_...> key.
Rate limit: 300 req/min/IP → HTTP 429 (retried with backoff).

Endpoints used (read-only):
  GET /partner-api/stats/overall      — lifetime counters
  GET /partner-api/stats/today        — today counters
  GET /partner-api/stats/trader/{id}  — per-trader deposits / balance

Envelopes (spec): success ``{code, message, data}`` — fields live under ``data``;
error ``{code, message, reason}`` — ``reason`` is the stable machine code
(``UNAUTHORIZED_INVALID_JWT``, ``USER_NOT_FOUND`` …), ``message`` is free text.
Deposit counts: ``depositsCryptoCount + depositsCardCount + depositsCardRuCount
== depositsCount``; ``depositsCardRuCount`` is present only when > 0.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_MAX_RETRIES = 3
_BACKOFF_BASE_S = 1.5
_TIMEOUT_S = 20.0


class PartnerApiError(RuntimeError):
    """Raised on a non-retryable Partner API failure.

    ``status`` is the HTTP status (None for network/usage errors), ``reason`` the
    error-envelope ``reason`` (e.g. ``USER_NOT_FOUND``) when the API sent one.
    """

    def __init__(self, message: str, *, status: int | None = None, reason: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason


USER_NOT_FOUND = "USER_NOT_FOUND"


class PartnerApiAuthError(PartnerApiError):
    """Key missing or rejected (HTTP 401/403): retrying will not help."""


def normalize_key(raw: str | None) -> str:
    """Clean a key pasted into Railway: whitespace, quotes, an extra «Bearer » prefix."""
    key = (raw or "").strip().strip('"').strip("'").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def count(d: dict[str, Any] | None, key: str) -> int:
    """Integer counter from a response; absent/null → 0 (``depositsCardRuCount`` is
    omitted by the API when it is 0)."""
    try:
        return int((d or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0


@dataclass(slots=True)
class OverallStats:
    clicks: int
    registrations: int
    ftd: int
    deposits_count: int
    deposits_crypto: int
    deposits_card: int          # non-RU card deposits (depositsCardCount)
    deposits_card_ru: int = 0   # RU-card deposits (depositsCardRuCount, omitted when 0)

    @classmethod
    def from_payload(cls, d: dict[str, Any]) -> "OverallStats":
        return cls(
            clicks=count(d, "clicks"),
            registrations=count(d, "registrations"),
            ftd=count(d, "FTD"),
            deposits_count=count(d, "depositsCount"),
            deposits_crypto=count(d, "depositsCryptoCount"),
            deposits_card=count(d, "depositsCardCount"),
            deposits_card_ru=count(d, "depositsCardRuCount"),
        )


class PartnerApi:
    """Thin async client around the Binodex partner stats API."""

    def __init__(self, base_url: str, api_key: str) -> None:
        self._base = base_url.rstrip("/")
        self._key = normalize_key(api_key)
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "PartnerApi":
        self._client = httpx.AsyncClient(
            timeout=_TIMEOUT_S,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Accept": "application/json",
            },
        )
        return self

    async def __aexit__(self, *_exc: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get(self, path: str) -> dict[str, Any]:
        if self._client is None:
            raise PartnerApiError("PartnerApi used outside async context")
        if not self._key:
            raise PartnerApiAuthError(f"{path}: PARTNER_API_KEY is not set")
        url = f"{self._base}{path}"
        last_exc: Exception | None = None
        last_status: int | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                resp = await self._client.get(url)
                if resp.status_code == 429:
                    last_status = 429
                    wait = _BACKOFF_BASE_S * attempt
                    logger.warning("Partner API 429 on %s, retry in %.1fs", path, wait)
                    await asyncio.sleep(wait)
                    continue
                try:
                    payload = resp.json()
                except ValueError:
                    payload = None
                if not isinstance(payload, dict):
                    payload = {}
                msg = payload.get("message") or f"HTTP {resp.status_code}"
                reason = payload.get("reason") if isinstance(payload.get("reason"), str) else None
                if resp.status_code in (401, 403):
                    raise PartnerApiAuthError(
                        f"{path}: key rejected (HTTP {resp.status_code}: {reason or msg})",
                        status=resp.status_code, reason=reason)
                if resp.status_code != 200 or payload.get("code", 200) != 200:
                    detail = f"{msg} ({reason})" if reason and reason not in msg else msg
                    raise PartnerApiError(f"{path}: {detail}",
                                          status=resp.status_code, reason=reason)
                data = payload.get("data")
                return data if isinstance(data, dict) else {}
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                wait = _BACKOFF_BASE_S * attempt
                logger.warning("Partner API net error on %s: %s, retry in %.1fs", path, exc, wait)
                await asyncio.sleep(wait)
        if last_exc is None and last_status == 429:
            raise PartnerApiError(f"{path}: rate limited (HTTP 429) after {_MAX_RETRIES} retries",
                                  status=429)
        raise PartnerApiError(f"{path}: failed after {_MAX_RETRIES} retries ({last_exc})")

    async def stats_overall(self) -> OverallStats:
        return OverallStats.from_payload(await self._get("/partner-api/stats/overall"))

    async def stats_today(self) -> dict[str, Any]:
        return await self._get("/partner-api/stats/today")

    async def stats_trader(self, trader_id: int | str) -> dict[str, Any]:
        return await self._get(f"/partner-api/stats/trader/{trader_id}")
