"""Inline-menu storage: favourites, recent pairs, share counters and live MINT AI cards."""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

import aiosqlite

from bot.db.database import _db_file
from bot.league.store import day_key

FAV_MAX = 12            # favourites per user
RECENT_MAX = 6          # recent pairs per user
AI_HORIZON_S = 60       # an AI card resolves 60 s after its entry
AI_VOID_AFTER_S = 600   # no exit quote this long after expiry → void

SCHEMA = """
CREATE TABLE IF NOT EXISTS inline_fav (
 tg_id INTEGER NOT NULL, pair_id TEXT NOT NULL, added_at INTEGER NOT NULL, PRIMARY KEY(tg_id, pair_id)
);
CREATE TABLE IF NOT EXISTS inline_recent (
 tg_id INTEGER NOT NULL, pair_id TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(tg_id, pair_id)
);
CREATE TABLE IF NOT EXISTS inline_share (
 kind TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(kind, day)
);
CREATE TABLE IF NOT EXISTS inline_ai (
 id TEXT PRIMARY KEY, day TEXT NOT NULL, pair_id TEXT NOT NULL, symbol TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN ('up','down')), entry TEXT NOT NULL, rsi INTEGER,
 exit TEXT, created_at INTEGER NOT NULL, resolve_at INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','win','loss','draw','void'))
);
CREATE INDEX IF NOT EXISTS inline_ai_open ON inline_ai(status, resolve_at);
CREATE TABLE IF NOT EXISTS inline_ai_vote (
 call_id TEXT NOT NULL, tg_id INTEGER NOT NULL, side TEXT NOT NULL CHECK(side IN ('agree','against')),
 PRIMARY KEY(call_id, tg_id)
);
CREATE TABLE IF NOT EXISTS inline_ai_msg (
 call_id TEXT NOT NULL, inline_message_id TEXT NOT NULL, sender INTEGER NOT NULL DEFAULT 0,
 lang TEXT NOT NULL DEFAULT 'ru', PRIMARY KEY(call_id, inline_message_id)
);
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


# ─────────────────────────── favourites / recent ───────────────────────────

async def toggle_fav(tg_id: int, pair_id: str, now: float | None = None) -> bool:
    """Add or remove a favourite. Returns True when the pair is now a favourite."""
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        cur = await db.execute("DELETE FROM inline_fav WHERE tg_id=? AND pair_id=?", (tg_id, str(pair_id)))
        if cur.rowcount:
            await db.commit()
            return False
        await db.execute("INSERT INTO inline_fav(tg_id,pair_id,added_at) VALUES(?,?,?)", (tg_id, str(pair_id), int(now)))
        await db.execute(
            "DELETE FROM inline_fav WHERE tg_id=? AND pair_id NOT IN "
            "(SELECT pair_id FROM inline_fav WHERE tg_id=? ORDER BY added_at DESC, pair_id LIMIT ?)",
            (tg_id, tg_id, FAV_MAX))
        await db.commit()
        return True


async def favs(tg_id: int) -> list[str]:
    async with connection() as db:
        rows = await (await db.execute("SELECT pair_id FROM inline_fav WHERE tg_id=? ORDER BY added_at DESC, pair_id",
                                       (tg_id,))).fetchall()
        return [r[0] for r in rows]


async def touch_recent(tg_id: int, pair_id: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute("INSERT INTO inline_recent(tg_id,pair_id,at) VALUES(?,?,?) "
                         "ON CONFLICT(tg_id,pair_id) DO UPDATE SET at=excluded.at", (tg_id, str(pair_id), int(now)))
        await db.execute(
            "DELETE FROM inline_recent WHERE tg_id=? AND pair_id NOT IN "
            "(SELECT pair_id FROM inline_recent WHERE tg_id=? ORDER BY at DESC, pair_id LIMIT ?)",
            (tg_id, tg_id, RECENT_MAX))
        await db.commit()


async def recent(tg_id: int) -> list[str]:
    async with connection() as db:
        rows = await (await db.execute("SELECT pair_id FROM inline_recent WHERE tg_id=? ORDER BY at DESC, pair_id",
                                       (tg_id,))).fetchall()
        return [r[0] for r in rows]


# ─────────────────────────── share counters ───────────────────────────

def kind_of(result_id: str) -> str:
    """Counter bucket of a result id: «p:7» → «pair», «post:how» → «post:how», «ai:7-…» → «ai»."""
    if result_id.startswith("round-"):
        return "round"
    head = result_id.split(":", 1)[0]
    if head in ("p", "ai"):
        return {"p": "pair", "ai": "ai"}[head]
    return result_id[:32]


async def count_share(result_id: str, now: float | None = None) -> None:
    async with connection() as db:
        await db.execute("INSERT INTO inline_share(kind,day,n) VALUES(?,?,1) "
                         "ON CONFLICT(kind,day) DO UPDATE SET n=n+1", (kind_of(result_id), day_key(now)))
        await db.commit()


async def share_stats(days: int = 7, now: float | None = None) -> list[tuple[str, int]]:
    now = time.time() if now is None else now
    keep = sorted({day_key(now - 86400 * i) for i in range(days)})
    marks = ",".join("?" * len(keep))
    async with connection() as db:
        rows = await (await db.execute(
            f"SELECT kind, SUM(n) FROM inline_share WHERE day IN ({marks}) GROUP BY kind ORDER BY 2 DESC, kind",  # nosec B608 — only '?' marks
            keep)).fetchall()
        return [(r[0], int(r[1])) for r in rows]


# ─────────────────────────── live MINT AI cards ───────────────────────────

def ai_id(pair_id: str, now: float) -> str:
    """One AI call per pair per minute, shared by everyone who asks in that minute."""
    return f"{pair_id}-{int(now // 60)}"


async def ai_get(call_id: str) -> dict | None:
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM inline_ai WHERE id=?", (call_id,))).fetchone()
        return dict(row) if row else None


async def ai_place(call_id: str, pair_id: str, symbol: str, direction: str, entry: str, rsi: int | None,
                   now: float | None = None) -> dict:
    """First writer fixes the call; later writers in the same minute get the stored one."""
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute(
            "INSERT OR IGNORE INTO inline_ai(id,day,pair_id,symbol,direction,entry,rsi,created_at,resolve_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (call_id, day_key(now), str(pair_id), symbol, direction, str(entry), rsi, int(now), int(now) + AI_HORIZON_S))
        await db.commit()
    return await ai_get(call_id)


async def ai_due(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM inline_ai WHERE status='open' AND resolve_at<=? ORDER BY resolve_at",
                                       (int(now),))).fetchall()
        return [dict(r) for r in rows]


async def ai_settle(call_id: str, status: str, exit_price: str | None) -> bool:
    async with connection() as db:
        cur = await db.execute("UPDATE inline_ai SET status=?, exit=? WHERE id=? AND status='open'",
                               (status, exit_price, call_id))
        await db.commit()
        return cur.rowcount == 1


async def ai_accuracy(day: str) -> tuple[int, int]:
    """(correct, decided) MINT AI inline calls for one Kyiv day; draws and voids excluded."""
    async with connection() as db:
        row = await (await db.execute(
            "SELECT SUM(status='win'), SUM(status IN ('win','loss')) FROM inline_ai WHERE day=?", (day,))).fetchone()
        return int(row[0] or 0), int(row[1] or 0)


async def vote(call_id: str, tg_id: int, side: str) -> bool:
    """One vote per person per call; a second tap changes nothing. True if counted now."""
    async with connection() as db:
        cur = await db.execute("INSERT OR IGNORE INTO inline_ai_vote(call_id,tg_id,side) VALUES(?,?,?)",
                               (call_id, tg_id, side))
        await db.commit()
        return cur.rowcount == 1


async def votes(call_id: str) -> tuple[int, int]:
    async with connection() as db:
        row = await (await db.execute(
            "SELECT SUM(side='agree'), SUM(side='against') FROM inline_ai_vote WHERE call_id=?", (call_id,))).fetchone()
        return int(row[0] or 0), int(row[1] or 0)


async def remember_msg(call_id: str, inline_message_id: str, sender: int = 0, lang: str = "ru") -> None:
    async with connection() as db:
        await db.execute("INSERT OR IGNORE INTO inline_ai_msg(call_id,inline_message_id,sender,lang) VALUES(?,?,?,?)",
                         (call_id, inline_message_id, sender, lang))
        await db.commit()


async def msgs(call_id: str) -> list[tuple[str, int, str]]:
    async with connection() as db:
        rows = await (await db.execute("SELECT inline_message_id, sender, lang FROM inline_ai_msg WHERE call_id=?",
                                       (call_id,))).fetchall()
        return [(r[0], int(r[1]), r[2]) for r in rows]
