"""Binodex Partner (affiliate) API client — stats & attribution.

Base: https://api.binopartner.com/v1
Auth: Bearer <binp_...> key.
Rate limit: 300 req/min/IP → HTTP 429 (retried with backoff).

Endpoints used (read-only):
  GET /partner-api/stats/overall      — lifetime counters
  GET /partner-api/stats/today        — today counters
  GET /partner-api/stats/trader/{id}  — per-trader deposits / balance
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
    """Raised on a non-retryable Partner API failure."""


class PartnerApiAuthError(PartnerApiError):
    """Key missing or rejected (HTTP 401/403): retrying will not help."""


def normalize_key(raw: str | None) -> str:
    """Clean a key pasted into Railway: whitespace, quotes, an extra «Bearer » prefix."""
    key = (raw or "").strip().strip('"').strip("'").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


@dataclass(slots=True)
class OverallStats:
    clicks: int
    registrations: int
    ftd: int
    deposits_count: int
    deposits_crypto: int
    deposits_card: int

    @classmethod
    def from_payload(cls, d: dict[str, Any]) -> "OverallStats":
        return cls(
            clicks=int(d.get("clicks", 0)),
            registrations=int(d.get("registrations", 0)),
            ftd=int(d.get("FTD", 0)),
            deposits_count=int(d.get("depositsCount", 0)),
            deposits_crypto=int(d.get("depositsCryptoCount", 0)),
            deposits_card=int(d.get("depositsCardCount", 0)),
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
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                resp = await self._client.get(url)
                if resp.status_code == 429:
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
                if resp.status_code in (401, 403):
                    raise PartnerApiAuthError(
                        f"{path}: key rejected (HTTP {resp.status_code}: {msg})")
                if resp.status_code != 200 or payload.get("code", 200) != 200:
                    raise PartnerApiError(f"{path}: {msg}")
                data = payload.get("data")
                return data if isinstance(data, dict) else {}
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                wait = _BACKOFF_BASE_S * attempt
                logger.warning("Partner API net error on %s: %s, retry in %.1fs", path, exc, wait)
                await asyncio.sleep(wait)
        raise PartnerApiError(f"{path}: failed after {_MAX_RETRIES} retries ({last_exc})")

    async def stats_overall(self) -> OverallStats:
        return OverallStats.from_payload(await self._get("/partner-api/stats/overall"))

    async def stats_today(self) -> dict[str, Any]:
        return await self._get("/partner-api/stats/today")

    async def stats_trader(self, trader_id: int | str) -> dict[str, Any]:
        return await self._get(f"/partner-api/stats/trader/{trader_id}")
