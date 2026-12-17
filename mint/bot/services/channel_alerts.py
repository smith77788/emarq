"""Tell the owners when the channel's result posts have no trades to show (ШЕФ 17.12).

The result posts (series, day/week stats, trade table) are built only from trades that
``trade_sync`` pulls for the account(s) in CHANNEL_RESULTS_BUIDS, and it pulls them only while
that account's sign-in in the bot is valid. When the sign-in lapses, or the account simply
stops trading, the posts stop without a word. This module says so to the owners:

* ``signin``  — the account never signed in to the bot;
* ``expired`` — its sign-in has expired, so new trades are not pulled;
* ``quiet``   — no closed trade of the kind the posts use (demo or real) for QUIET_S.

Each problem is sent once and repeated at most every REPEAT_S while it lasts; the dedupe is
kept in the database so a deploy doesn't resend it. When the problem is gone the record is
cleared, so a new lapse is reported again. Runs only while the autoposts are on.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime

logger = logging.getLogger(__name__)

CHECK_S = 10 * 60
QUIET_S = 24 * 3600
REPEAT_S = 24 * 3600
SCHEMA = """CREATE TABLE IF NOT EXISTS channel_source_alert (
 buid INTEGER NOT NULL, reason TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(buid, reason))"""

_last_check = 0.0


def _when(ts: int) -> str:
    from bot.services.result_model import KYIV
    return datetime.fromtimestamp(ts, KYIV).strftime("%d.%m %H:%M")


def problem(buid: int, exp: int | None, last: int | None, now: float, demo: bool) -> tuple[str, str] | None:
    """(reason, text) for one source account, or None when its posts can get trades."""
    kind = "демо-сделок" if demo else "сделок на реальном счёте"
    if exp is None:
        return "signin", (f"Счёт {buid}, с которого бот берёт сделки для канала, не вошёл в бота. "
                          "Посты с результатами не выходят. Войди в бота с этого счёта.")
    if exp <= now + 120:
        return "expired", (f"Вход счёта {buid} в бота истёк {_when(exp)}. Бот больше не подтягивает его сделки, "
                           "и посты с результатами в канал остановились. Войди в бота с этого счёта заново.")
    if last is None or now - last >= QUIET_S:
        since = f"последняя была {_when(last)}" if last else "в базе ни одной"
        return "quiet", (f"На счёте {buid} больше суток нет {kind} ({since}). "
                         "Пока он не торгует, постов с результатами в канале не будет.")
    return None


async def check(bot, now: float | None = None, *, force: bool = False) -> list[str]:
    """Send the owners what's new or due again; returns the texts sent (for tests and logs)."""
    global _last_check
    from bot.autopilot import core
    from bot.editor.store import connection
    from bot.services import channel_posts, channel_results as results
    now = time.time() if now is None else now
    if not force and now - _last_check < CHECK_S:
        return []
    _last_check = now
    buids = results.source_buids()
    if not channel_posts.enabled() or not buids:
        return []
    demo = results.source_demo()
    found = {buid: problem(buid, exp, last, now, demo)
             for buid, exp, last in await results.source_status(demo=demo)}
    due: list[tuple[int, str, str]] = []
    async with connection() as db:
        await db.execute(SCHEMA)
        for buid, got in found.items():
            rows = await (await db.execute("SELECT reason, at FROM channel_source_alert WHERE buid=?",
                                           (buid,))).fetchall()
            sent = {r[0]: int(r[1]) for r in rows}
            reason = got[0] if got else None
            for old in set(sent) - {reason}:                  # that problem is over: a new lapse is news again
                await db.execute("DELETE FROM channel_source_alert WHERE buid=? AND reason=?", (buid, old))
            if got and (reason not in sent or now - sent[reason] >= REPEAT_S):
                due.append((buid, reason, got[1]))
        await db.commit()
    if not due:
        return []
    owners = await core.owners()
    texts = []
    for buid, reason, text in due:
        body = "📣 <b>Канал MINT</b>\n" + text
        delivered = False
        for uid in owners:
            try:
                await bot.send_message(uid, body, parse_mode="HTML")
                delivered = True
            except Exception as exc:  # noqa: BLE001 — one owner must not stop the others
                logger.warning("channel source alert to %s failed: %s", uid, exc)
        if delivered:
            async with connection() as db:
                await db.execute(SCHEMA)
                await db.execute("INSERT INTO channel_source_alert(buid,reason,at) VALUES(?,?,?) "
                                 "ON CONFLICT(buid,reason) DO UPDATE SET at=excluded.at", (buid, reason, int(now)))
                await db.commit()
            texts.append(text)
    return texts
