"""One rhythm for the channel: scheduled posts keep at least MIN_GAP_S between them.

Two schedulers post into the same channel and know nothing of each other: the autoposts
(``channel_posts``: morning, results, promo) and the autopilot (``autopilot.channel``: digest,
Live Hall evening, weekly tables). Each claims its own slots in its own table. Without a shared
check they could land minutes apart, up to five posts within an hour on a Monday morning.

``too_soon`` reads both tables (same database file): if anything went out to that chat less than
MIN_GAP_S ago, the caller waits. The post is not dropped: every slot's window is longer than the
gap, so it simply goes out a little later, on the next tick after the gap.

Matching a chat: a channel_posts slot key ends with its target tag (``"@<chat>"``) or has no tag
when the posts go to the single autopilot channel; autopilot posts always go to that channel.
"""
from __future__ import annotations

import logging

import aiosqlite

logger = logging.getLogger(__name__)

MIN_GAP_S = 45 * 60


def _tag_of(key: str) -> str:
    return key[key.index("@"):] if "@" in key else ""


async def too_soon(now: float, chat, tag: str = "") -> bool:
    """True when a post went to ``chat`` (slot tag ``tag``) less than MIN_GAP_S before ``now``."""
    from bot.db.database import _db_file
    since = int(now) - MIN_GAP_S
    tags = {tag, f"@{chat}"}
    try:
        from bot.autopilot import channel as autopilot_channel
        autopilot_chat = autopilot_channel.channel_id()
    except Exception:  # noqa: BLE001 — no autopilot: only the autoposts count
        autopilot_chat = None
    async with aiosqlite.connect(_db_file(), timeout=10) as db:
        try:
            async with db.execute("SELECT key FROM channel_autopost WHERE message_id>0 AND at>=? AND at<=?",
                                  (since, int(now))) as cur:
                if any(_tag_of(r[0]) in tags for r in await cur.fetchall()):
                    return True
        except aiosqlite.OperationalError:
            pass                                    # table not created yet
        if autopilot_chat is not None and autopilot_chat == chat:
            try:
                async with db.execute("SELECT 1 FROM channel_post WHERE message_id>0 AND at>=? AND at<=? LIMIT 1",
                                      (since, int(now))) as cur:
                    if await cur.fetchone():
                        return True
            except aiosqlite.OperationalError:
                pass
    return False
