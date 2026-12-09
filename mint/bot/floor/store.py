"""Live Hall storage.

A *team* is one Telegram chat, identified by the callback ``chat_instance`` of the
hall message (Telegram gives it for inline messages, no chat id needed). Every hall
in the world plays the same global round on the same pair; each team votes, the
majority becomes the team's call, and the call is settled on the real quote.
Points only: no money, no stake.
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

import aiosqlite

from bot.db.database import _db_file
from bot.league.store import week_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS hall (
 id TEXT PRIMARY KEY, team TEXT, name TEXT NOT NULL, creator INTEGER NOT NULL,
 inline_message_id TEXT, lang TEXT NOT NULL DEFAULT 'ru',
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','live','idle','gone')),
 created_at INTEGER NOT NULL, started_at INTEGER, last_text TEXT, last_edit INTEGER
);
CREATE INDEX IF NOT EXISTS hall_status ON hall(status);
CREATE TABLE IF NOT EXISTS hall_team (
 team TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS hall_vote (
 team TEXT NOT NULL, slot INTEGER NOT NULL, tg_id INTEGER NOT NULL,
 side TEXT NOT NULL CHECK(side IN ('up','down')), at INTEGER NOT NULL,
 PRIMARY KEY(team, slot, tg_id)
);
CREATE TABLE IF NOT EXISTS hall_slot (
 slot INTEGER PRIMARY KEY, pair_id TEXT NOT NULL, symbol TEXT NOT NULL, entry TEXT,
 ai TEXT CHECK(ai IN ('up','down')), exit TEXT,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','settled','void'))
);
CREATE TABLE IF NOT EXISTS hall_round (
 team TEXT NOT NULL, slot INTEGER NOT NULL, week TEXT NOT NULL,
 direction TEXT CHECK(direction IN ('up','down')), up INTEGER NOT NULL, down INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','win','loss','draw','void','tie')),
 PRIMARY KEY(team, slot)
);
CREATE INDEX IF NOT EXISTS hall_round_week ON hall_round(week, team);
"""


@asynccontextmanager
async def connection():
    async with aiosqlite.connect(_db_file(), timeout=10) as db:
        db.row_factory = aiosqlite.Row
        yield db


async def init() -> None:
    async with connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()


# ─────────────────────────── halls ───────────────────────────

async def draft(hall_id: str, name: str, creator: int, lang: str, now: float | None = None) -> None:
    """A hall offered in the inline list. It becomes real on the first tap in a chat."""
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute("INSERT OR IGNORE INTO hall(id,name,creator,lang,created_at) VALUES(?,?,?,?,?)",
                         (hall_id, name, creator, lang, int(now)))
        await db.execute("DELETE FROM hall WHERE status='draft' AND created_at<?", (int(now) - 86400,))
        await db.commit()


async def get(hall_id: str) -> dict | None:
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM hall WHERE id=?", (hall_id,))).fetchone()
        return dict(row) if row else None


async def bind(hall_id: str, team: str, inline_message_id: str, now: float | None = None) -> dict | None:
    """Attach a drafted hall to its chat and message (first tap). Idempotent."""
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute("SELECT * FROM hall WHERE id=?", (hall_id,))).fetchone()
        if row is None:
            await db.rollback()
            return None
        if row["team"] is None:
            await db.execute("UPDATE hall SET team=?, inline_message_id=? WHERE id=?", (team, inline_message_id, hall_id))
            await db.execute("INSERT INTO hall_team(team,name,updated_at) VALUES(?,?,?) "
                             "ON CONFLICT(team) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at",
                             (team, row["name"], int(now)))
        await db.commit()
    return await get(hall_id)


async def set_status(hall_id: str, status: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    async with connection() as db:
        if status == "live":
            await db.execute("UPDATE hall SET status='live', started_at=? WHERE id=?", (int(now), hall_id))
        else:
            await db.execute("UPDATE hall SET status=? WHERE id=?", (status, hall_id))
        await db.commit()


async def live(limit: int) -> list[dict]:
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM hall WHERE status='live' ORDER BY started_at LIMIT ?",
                                       (limit,))).fetchall()
        return [dict(r) for r in rows]


async def count_live() -> int:
    async with connection() as db:
        return int((await (await db.execute("SELECT COUNT(*) FROM hall WHERE status='live'")).fetchone())[0])


async def mark_edit(hall_id: str, text: str, now: float | None = None) -> None:
    async with connection() as db:
        await db.execute("UPDATE hall SET last_text=?, last_edit=? WHERE id=?",
                         (text, int(time.time() if now is None else now), hall_id))
        await db.commit()


async def team_name(team: str) -> str | None:
    async with connection() as db:
        row = await (await db.execute("SELECT name FROM hall_team WHERE team=?", (team,))).fetchone()
        return row[0] if row else None


# ─────────────────────────── votes and rounds ───────────────────────────

async def vote(team: str, slot: int, tg_id: int, side: str, now: float | None = None) -> None:
    """One vote per person per round; it can be changed until the round locks."""
    async with connection() as db:
        await db.execute("INSERT INTO hall_vote(team,slot,tg_id,side,at) VALUES(?,?,?,?,?) "
                         "ON CONFLICT(team,slot,tg_id) DO UPDATE SET side=excluded.side, at=excluded.at",
                         (team, slot, tg_id, side, int(time.time() if now is None else now)))
        await db.commit()


async def tally(team: str, slot: int) -> tuple[int, int]:
    async with connection() as db:
        row = await (await db.execute("SELECT SUM(side='up'), SUM(side='down') FROM hall_vote WHERE team=? AND slot=?",
                                      (team, slot))).fetchone()
        return int(row[0] or 0), int(row[1] or 0)


async def slot_get(slot: int) -> dict | None:
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM hall_slot WHERE slot=?", (slot,))).fetchone()
        return dict(row) if row else None


async def lock(slot: int, pair_id: str, symbol: str, entry: str | None, ai: str | None,
               now: float | None = None) -> bool:
    """Close voting for a slot: fix entry, MINT AI's call and every team's majority. Once only."""
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        cur = await db.execute(
            "INSERT OR IGNORE INTO hall_slot(slot,pair_id,symbol,entry,ai,status) VALUES(?,?,?,?,?,?)",
            (slot, str(pair_id), symbol, entry, ai, "open" if entry else "void"))
        if cur.rowcount != 1:
            await db.rollback()
            return False
        teams = await (await db.execute(
            "SELECT team, SUM(side='up') u, SUM(side='down') d FROM hall_vote WHERE slot=? GROUP BY team",
            (slot,))).fetchall()
        week = week_key(now)
        for t in teams:
            u, dn = int(t["u"] or 0), int(t["d"] or 0)
            direction = "up" if u > dn else "down" if dn > u else None
            status = "void" if not entry else ("open" if direction else "tie")
            await db.execute("INSERT OR IGNORE INTO hall_round(team,slot,week,direction,up,down,status) "
                             "VALUES(?,?,?,?,?,?,?)", (t["team"], slot, week, direction, u, dn, status))
        await db.commit()
        return True


async def open_slots(before: int) -> list[dict]:
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM hall_slot WHERE status='open' AND slot<=? ORDER BY slot",
                                       (before,))).fetchall()
        return [dict(r) for r in rows]


async def settle(slot: int, exit_price: str | None, outcome) -> bool:
    """Settle a slot and every team round in it, atomically. ``outcome(direction, entry, exit)``."""
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute("SELECT * FROM hall_slot WHERE slot=? AND status='open'", (slot,))).fetchone()
        if row is None:
            await db.rollback()
            return False
        if exit_price is None:
            await db.execute("UPDATE hall_slot SET status='void' WHERE slot=?", (slot,))
            await db.execute("UPDATE hall_round SET status='void' WHERE slot=? AND status='open'", (slot,))
        else:
            await db.execute("UPDATE hall_slot SET status='settled', exit=? WHERE slot=?", (exit_price, slot))
            rounds = await (await db.execute("SELECT team, direction FROM hall_round WHERE slot=? AND status='open'",
                                             (slot,))).fetchall()
            for r in rounds:
                await db.execute("UPDATE hall_round SET status=? WHERE team=? AND slot=?",
                                 (outcome(r["direction"], row["entry"], exit_price), r["team"], slot))
        await db.commit()
        return True


async def team_round(team: str, slot: int) -> dict | None:
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM hall_round WHERE team=? AND slot=?", (team, slot))).fetchone()
        return dict(row) if row else None


async def score(team: str, week: str) -> dict:
    """Team's week: wins, losses, current win streak, rounds where it beat MINT AI."""
    async with connection() as db:
        row = await (await db.execute(
            "SELECT SUM(r.status='win'), SUM(r.status='loss'), "
            "SUM(r.status='win' AND s.ai IS NOT NULL AND s.ai!=r.direction) "
            "FROM hall_round r JOIN hall_slot s ON s.slot=r.slot WHERE r.team=? AND r.week=?",
            (team, week))).fetchone()
        last = await (await db.execute(
            "SELECT status FROM hall_round WHERE team=? AND status IN ('win','loss') ORDER BY slot DESC LIMIT 50",
            (team,))).fetchall()
    streak = 0
    for r in last:
        if r[0] != "win":
            break
        streak += 1
    return {"wins": int(row[0] or 0), "losses": int(row[1] or 0), "beat_ai": int(row[2] or 0), "streak": streak}


async def ai_score(week_slots: tuple[int, int]) -> tuple[int, int]:
    """MINT AI's wins and losses over settled slots in [from, to)."""
    from bot.league.service import outcome
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT ai, entry, exit FROM hall_slot WHERE status='settled' AND ai IS NOT NULL AND slot>=? AND slot<?",
            week_slots)).fetchall()
    w = l = 0
    for r in rows:
        res = outcome(r["ai"], r["entry"], r["exit"])
        w += res == "win"
        l += res == "loss"
    return w, l


_WORLD = """
SELECT r.team, COALESCE(t.name,'Hall') AS name, SUM(r.status='win') AS wins, SUM(r.status='loss') AS losses
FROM hall_round r LEFT JOIN hall_team t ON t.team=r.team
WHERE r.week=? GROUP BY r.team HAVING wins+losses>0
ORDER BY wins DESC, (1.0*wins/(wins+losses)) DESC, r.team ASC
"""


async def world(week: str, limit: int = 10) -> list[dict]:
    async with connection() as db:
        rows = await (await db.execute(_WORLD + " LIMIT ?", (week, limit))).fetchall()
        return [dict(r) for r in rows]


async def world_rank(week: str, team: str) -> tuple[int | None, int]:
    """(team's place, number of ranked teams) in this week's world table."""
    async with connection() as db:
        rows = await (await db.execute(_WORLD, (week,))).fetchall()
    for i, r in enumerate(rows, 1):
        if r["team"] == team:
            return i, len(rows)
    return None, len(rows)


async def active_recently(team: str, since_slot: int) -> bool:
    async with connection() as db:
        row = await (await db.execute("SELECT 1 FROM hall_vote WHERE team=? AND slot>=? LIMIT 1",
                                      (team, since_slot))).fetchone()
        return row is not None
