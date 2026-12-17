"""Session token freshness for Binodex leads (email-OTP and "Sign in with Binodex" alike).

Broker API (docs/references/broker-api, "Token lifecycle"): access tokens live 7 days,
refresh tokens 90 days, single-use and rotating via POST /broker/user-auth/refresh.
Reusing an already-rotated refresh token revokes the whole token family, so the docs ask
for ONE refresher that persists the new pair before using it. This module is that one
place: a per-lead lock serialises refreshes inside the (single-replica) process.

Callers get a live access token, refreshed proactively near expiry and lazily on the
first 401; ``None`` means the session is over and the lead must sign in again.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, TypeVar

from bot.db.database import get_lead, update_access
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.crypto import crypto

logger = logging.getLogger("binodex.auth")

REFRESH_BUFFER_S = 24 * 3600  # rotate when under a day of life is left

_locks: dict[int, asyncio.Lock] = {}
T = TypeVar("T")


def _lock(tg_id: int) -> asyncio.Lock:
    lock = _locks.get(tg_id)
    if lock is None:
        if len(_locks) > 50_000:   # bounded: drop idle locks, never one that is held
            for k in [k for k, v in _locks.items() if not v.locked()]:
                _locks.pop(k, None)
        lock = _locks[tg_id] = asyncio.Lock()
    return lock


async def _rotate(tg_id: int, lead: dict, renc: str) -> str | None:
    """Spend the stored refresh token once and persist the new pair. None → session over."""
    now = time.time()
    try:
        rtok = crypto.decrypt(renc)
        async with BrokerApi() as api:
            nb = await api.refresh(rtok)
    except BrokerError as exc:
        logger.warning("token refresh failed tg=%s status=%s: %s", tg_id, exc.status, exc)
        return None
    except Exception as exc:  # noqa: BLE001 — corrupt ciphertext etc.
        logger.warning("token refresh failed tg=%s: %s", tg_id, exc)
        return None
    new_exp = int(now) + nb.expires_in if nb.expires_in else None
    await update_access(
        tg_id,
        crypto.encrypt(nb.access_token),
        crypto.encrypt(nb.refresh_token) if nb.refresh_token else renc,
        new_exp,
    )
    logger.info("token refreshed tg=%s (+%ss)", tg_id, nb.expires_in)
    return nb.access_token


async def ensure_fresh_token(tg_id: int) -> str | None:
    """A live access token for the lead, refreshed if near expiry; None if the
    session is unrecoverable (no token, or refresh rejected) → caller re-logins.
    """
    lead = await get_lead(tg_id)
    enc = (lead or {}).get("access_token_enc")
    if not enc:
        return None
    try:
        access = crypto.decrypt(enc)
    except Exception as exc:  # noqa: BLE001 — corrupt token → force re-login
        logger.warning("token decrypt failed tg=%s: %s", tg_id, exc)
        return None

    exp = int((lead or {}).get("token_expires_at") or 0)
    now = time.time()
    if not exp or now < exp - REFRESH_BUFFER_S:
        return access  # comfortably fresh (or unknown expiry → trust it; a 401 refreshes lazily)

    async with _lock(tg_id):
        lead = await get_lead(tg_id) or {}
        if lead.get("access_token_enc") != enc:   # another caller rotated while we waited
            try:
                return crypto.decrypt(lead["access_token_enc"]) if lead.get("access_token_enc") else None
            except Exception:  # noqa: BLE001
                return None
        renc = lead.get("refresh_token_enc")
        if not renc:
            return access if now < exp else None
        new = await _rotate(tg_id, lead, renc)
        if new:
            return new
        return access if now < exp else None  # old one may still have minutes left


async def force_refresh(tg_id: int, rejected_access: str) -> str | None:
    """The API answered 401 to ``rejected_access``: rotate once and return the new token.

    If another caller already rotated (the stored token differs), that token is returned
    instead of spending the refresh token a second time.
    """
    async with _lock(tg_id):
        lead = await get_lead(tg_id) or {}
        enc = lead.get("access_token_enc")
        if not enc:
            return None
        try:
            stored = crypto.decrypt(enc)
        except Exception:  # noqa: BLE001
            stored = None
        if stored and stored != rejected_access:
            return stored
        renc = lead.get("refresh_token_enc")
        if not renc:
            return None
        return await _rotate(tg_id, lead, renc)


async def with_token(tg_id: int, call: Callable[[str], Awaitable[T]]) -> T | None:
    """Run ``call(access_token)``; on a 401 refresh once and retry.

    Returns None when there is no usable session (no token, or the refresh was refused —
    the docs' "session over, start the sign-in flow again"). Other BrokerErrors propagate.
    """
    token = await ensure_fresh_token(tg_id)
    if not token:
        return None
    try:
        return await call(token)
    except BrokerError as exc:
        if exc.status != 401:
            raise
    token = await force_refresh(tg_id, token)
    if not token:
        return None
    try:
        return await call(token)
    except BrokerError as exc:
        if exc.status == 401:
            return None
        raise


