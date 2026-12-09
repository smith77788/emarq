"""Session token freshness for Binodex email-OTP leads.

Binodex access tokens live 7 days and rotate via POST /broker/user-auth/refresh
(verified live 2026-11-12). This module hands callers a live access token,
rotating it in the background when it's close to expiry, and falling back to
None (→ re-login) only when the refresh token itself is dead.
"""
from __future__ import annotations

import logging
import time

from bot.db.database import get_lead, update_access
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.crypto import crypto

logger = logging.getLogger("binodex.auth")

REFRESH_BUFFER_S = 24 * 3600  # rotate when under a day of life is left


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
        return access  # comfortably fresh (or unknown expiry → trust it)

    renc = (lead or {}).get("refresh_token_enc")
    if not renc:
        return access if now < exp else None
    try:
        rtok = crypto.decrypt(renc)
        async with BrokerApi() as api:
            nb = await api.refresh(rtok)
    except (BrokerError, Exception) as exc:  # noqa: BLE001
        logger.warning("token refresh failed tg=%s: %s", tg_id, exc)
        return access if now < exp else None  # old one may still have minutes left

    new_exp = int(now) + nb.expires_in if nb.expires_in else None
    await update_access(
        tg_id,
        crypto.encrypt(nb.access_token),
        crypto.encrypt(nb.refresh_token) if nb.refresh_token else renc,
        new_exp,
    )
    logger.info("token refreshed tg=%s (+%ss)", tg_id, nb.expires_in)
    return nb.access_token
