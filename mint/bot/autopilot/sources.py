"""Where players come from: new people by traffic source, and how far each got.

A lead's source is its first touch: a referral (``ref_by``: friends' invites and
shared inline cards), a start tag (``src``: ad campaigns, the channel's
``?start=channel`` buttons), or a direct start. For each source the report shows
how many new people came, how many registered at Binodex and how many made a
deposit (people, never amounts). It goes into the morning report and ``/sources``.
"""
from __future__ import annotations

import html
import time

import aiosqlite
from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from bot.autopilot import core

router = Router(name="mint_sources")
DEP_EVENTS = "('deposit','dep','ftd','redeposit','rd')"
LABELS = {"__ref": "🤝 приглашения и карточки", "__direct": "🚪 прямой вход", "channel": "📣 канал MINT"}


async def by_source(since: float, until: float) -> list[dict]:
    """[{source, new, reg, dep}] for leads created in [since, until), biggest first."""
    sql = (
        "SELECT CASE WHEN l.ref_by IS NOT NULL THEN '__ref' "
        "            WHEN COALESCE(l.src,'')<>'' THEN l.src ELSE '__direct' END AS source, "
        "       COUNT(*) AS new, "
        "       SUM(l.binodex_user_id IS NOT NULL) AS reg, "
        f"      SUM(EXISTS(SELECT 1 FROM postbacks p WHERE p.tg_id=l.tg_id AND p.usd>0 AND p.event IN {DEP_EVENTS})) AS dep "
        "FROM leads l WHERE l.created_at>=? AND l.created_at<? AND COALESCE(l.status,'')<>'bot' "
        "GROUP BY source ORDER BY new DESC, source ASC")
    try:
        async with core.connection() as db:
            rows = await (await db.execute(sql, (int(since), int(until)))).fetchall()
    except aiosqlite.OperationalError:
        return []
    return [{"source": r["source"], "new": int(r["new"]), "reg": int(r["reg"] or 0), "dep": int(r["dep"] or 0)}
            for r in rows]


def label(source: str) -> str:
    return LABELS.get(source) or f"🏷 {html.escape(source)}"


async def section(since: float, until: float, period: str, top: int = 8) -> str:
    rows = await by_source(since, until)
    head = f"📈 <b>Откуда пришли игроки {period}</b>"
    if not rows:
        return head + "\nНовых игроков не было."
    lines = [head]
    for r in rows[:top]:
        lines.append(f"{label(r['source'])}: {r['new']} · рег {r['reg']} · деп {r['dep']}")
    rest = rows[top:]
    if rest:
        lines.append(f"…ещё {len(rest)} меток: {sum(r['new'] for r in rest)} человек")
    total = sum(r["new"] for r in rows)
    reg = sum(r["reg"] for r in rows)
    lines.append(f"Всего: {total} · рег {reg} ({round(100 * reg / total)}%) · деп {sum(r['dep'] for r in rows)}")
    return "\n".join(lines)


@router.message(Command("sources"))
async def cmd_sources(message: Message, command: CommandObject) -> None:
    """/sources [дней=7] — new people by traffic source (owners only)."""
    if not await core.is_owner(message.from_user.id):
        return
    arg = (command.args or "").strip()
    days = max(1, min(90, int(arg))) if arg.isdigit() else 7
    now = time.time()
    await message.answer(await section(now - days * 86400, now, f"за {days} дн."))
