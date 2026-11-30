"""In-process token-bucket rate limiting for the Mini App API (audit P0-11).

All exchange traffic leaves through one Railway IP, and Bybit bans by IP. Without limits a
single user (or a bot hammering the public endpoints) can get that IP banned and take the
position monitor down for everyone. Limits are per process — enough while there is one
replica (railway.json: numReplicas=1); move to Redis when scaling out.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from fastapi import HTTPException


@dataclass
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    def __init__(self, max_keys: int = 50_000) -> None:
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._max_keys = max_keys

    def hit(self, scope: str, key: str, rate_per_min: float, burst: int) -> float:
        """Take one token. Returns 0 when allowed, else seconds until the next token."""
        now = time.monotonic()
        k = (scope, key)
        b = self._buckets.get(k)
        if b is None:
            if len(self._buckets) >= self._max_keys:
                self._evict(now)
            b = self._buckets[k] = _Bucket(float(burst), now)
        per_s = rate_per_min / 60.0
        b.tokens = min(float(burst), b.tokens + (now - b.updated) * per_s)
        b.updated = now
        if b.tokens >= 1.0:
            b.tokens -= 1.0
            return 0.0
        return (1.0 - b.tokens) / per_s if per_s > 0 else 60.0

    def _evict(self, now: float) -> None:
        stale = [k for k, b in self._buckets.items() if now - b.updated > 600]
        for k in stale or list(self._buckets)[: len(self._buckets) // 2]:
            self._buckets.pop(k, None)

    def check(self, scope: str, key: str, rate_per_min: float, burst: int) -> None:
        wait = self.hit(scope, key, rate_per_min, burst)
        if wait > 0:
            raise HTTPException(429, f"Слишком часто. Повторите через {max(1, round(wait))} с",
                                headers={"Retry-After": str(max(1, round(wait)))})

    def reset(self) -> None:
        self._buckets.clear()


limiter = RateLimiter()

# scope -> (requests per minute, burst)
LIMITS = {
    "ip": (600, 120),         # every /api request, per client IP (the SPA polls ~90/min; mobile NAT shares IPs)
    "public": (30, 10),       # unauthenticated, compute-heavy: /api/signal, /api/candles, /api/funding
    "exchange": (10, 5),      # per user: endpoints that call the private Bybit API
    "trade": (20, 5),         # per user: open / close / autotrade start
    "write": (60, 20),
    "preview": (120, 20),     # per user: order-form quote, debounced by the Mini App        # per user: other state-changing calls
}


def check(scope: str, key: str | int) -> None:
    rate, burst = LIMITS[scope]
    limiter.check(scope, str(key), rate, burst)
