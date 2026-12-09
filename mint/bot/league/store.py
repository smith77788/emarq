"""Weekly prediction league storage.

A prediction is one UP/DOWN call on a real Binodex quote with a fixed horizon.
Score = number of correct calls. No stake, no martingale, no chase: every call
counts once, wins and losses alike. Prizes are paid in Mints exactly once.
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import aiosqlite

from bot.db.database import _db_file

TZ = ZoneInfo("Europe/Kyiv")
DAILY_LIMIT = 10          # calls per player per Kyiv day
HORIZON_S = 60            # seconds from entry to resolution
VOID_AFTER_S = 600        # unresolvable this long after expiry → void (not counted)
MIN_CALLS_FOR_PRIZE = 5   # resolved calls needed to qualify for a weekly prize
PRIZES = (100, 50, 25)    # Mints for places 1..3
GROUP_TOP_N = 5           # group score = sum of its best N members

SCHEMA = """
CREATE TABLE IF NOT EXISTS league_pred (
 id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL, week TEXT NOT NULL,
 day TEXT NOT NULL, pair_id TEXT NOT NULL, symbol TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN ('up','down')),
 entry TEXT NOT NULL, exit TEXT, created_at INTEGER NOT NULL, resolve_at INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','win','loss','draw','void'))
);
CREATE INDEX IF NOT EXISTS league_pred_open ON league_pred(status, resolve_at);
CREATE INDEX IF NOT EXISTS league_pred_week ON league_pred(week, tg_id);
CREATE UNIQUE INDEX IF NOT EXISTS league_pred_one_open ON league_pred(tg_id) WHERE status='open';
CREATE TABLE IF NOT EXISTS league_player (
 tg_id INTEGER PRIMARY KEY, name TEXT NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS league_group (
 chat_id INTEGER PRIMARY KEY, title TEXT NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS league_member (
 chat_id INTEGER NOT NULL, tg_id INTEGER NOT NULL, joined_at INTEGER NOT NULL,
 PRIMARY KEY(chat_id, tg_id)
);
CREATE TABLE IF NOT EXISTS league_prize (
 week TEXT NOT NULL, place INTEGER NOT NULL, tg_id INTEGER NOT NULL, mints INTEGER NOT NULL,
 paid_at INTEGER, notified INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(week, place)
);
CREATE TABLE IF NOT EXISTS league_week_closed (week TEXT PRIMARY KEY, closed_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS league_ai (
 slot INTEGER PRIMARY KEY, day TEXT NOT NULL, pair_id TEXT NOT NULL, symbol TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN ('up','down')), entry TEXT NOT NULL, exit TEXT,
 created_at INTEGER NOT NULL, resolve_at INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','win','loss','draw','void'))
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


def week_key(ts: float | None = None) -> str:
    d = datetime.fromtimestamp(time.time() if ts is None else ts, TZ)
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def day_key(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts, TZ).strftime("%Y-%m-%d")


def previous_week(ts: float | None = None) -> str:
    return week_key((time.time() if ts is None else ts) - 7 * 86400)


def week_ends_at(ts: float | None = None) -> int:
    """Unix time of the next Monday 00:00 Kyiv."""
    d = datetime.fromtimestamp(time.time() if ts is None else ts, TZ)
    monday = (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((monday + timedelta(days=7)).timestamp())


async def remember_player(tg_id: int, name: str) -> None:
    async with connection() as db:
        await db.execute(
            "INSERT INTO league_player(tg_id,name,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(tg_id) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at",
            (tg_id, (name or "Trader")[:32], int(time.time())))
        await db.commit()


async def remember_group(chat_id: int, title: str) -> None:
    async with connection() as db:
        await db.execute(
            "INSERT INTO league_group(chat_id,title,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, updated_at=excluded.updated_at",
            (chat_id, (title or "Group")[:48], int(time.time())))
        await db.commit()


async def join_group(chat_id: int, tg_id: int) -> bool:
    """True if newly joined."""
    async with connection() as db:
        cur = await db.execute("INSERT OR IGNORE INTO league_member(chat_id,tg_id,joined_at) VALUES(?,?,?)",
                               (chat_id, tg_id, int(time.time())))
        await db.commit()
        return cur.rowcount == 1


async def calls_today(tg_id: int, now: float | None = None) -> int:
    async with connection() as db:
        row = await (await db.execute(
            "SELECT COUNT(*) FROM league_pred WHERE tg_id=? AND day=? AND status!='void'",
            (tg_id, day_key(now)))).fetchone()
        return int(row[0])


async def open_call(tg_id: int) -> dict | None:
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM league_pred WHERE tg_id=? AND status='open'",
                                      (tg_id,))).fetchone()
        return dict(row) if row else None


class LimitReached(Exception):
    pass


class AlreadyOpen(Exception):
    pass


async def place(tg_id: int, pair_id: str, symbol: str, direction: str, entry: str,
                now: float | None = None) -> int:
    """Record a call atomically. Raises AlreadyOpen / LimitReached."""
    if direction not in ("up", "down"):
        raise ValueError(direction)
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute(
            "SELECT COUNT(*) FROM league_pred WHERE tg_id=? AND day=? AND status!='void'",
            (tg_id, day_key(now)))).fetchone()
        if int(row[0]) >= DAILY_LIMIT:
            await db.rollback()
            raise LimitReached
        try:
            cur = await db.execute(
                "INSERT INTO league_pred(tg_id,week,day,pair_id,symbol,direction,entry,created_at,resolve_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (tg_id, week_key(now), day_key(now), str(pair_id), symbol, direction, str(entry),
                 int(now), int(now) + HORIZON_S))
        except aiosqlite.IntegrityError:
            await db.rollback()
            raise AlreadyOpen from None
        await db.commit()
        return int(cur.lastrowid)


async def due(now: float | None = None, limit: int = 200) -> list[dict]:
    now = time.time() if now is None else now
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT * FROM league_pred WHERE status='open' AND resolve_at<=? ORDER BY resolve_at LIMIT ?",
            (int(now), limit))).fetchall()
        return [dict(r) for r in rows]


async def settle(pred_id: int, status: str, exit_price: str | None) -> bool:
    """Close an open call once. False if it was already settled."""
    assert status in ("win", "loss", "draw", "void")
    async with connection() as db:
        cur = await db.execute("UPDATE league_pred SET status=?, exit=? WHERE id=? AND status='open'",
                               (status, exit_price, pred_id))
        await db.commit()
        return cur.rowcount == 1


_BOARD = """
SELECT p.tg_id, COALESCE(pl.name,'Trader') AS name,
       SUM(p.status='win') AS points, SUM(p.status IN ('win','loss')) AS resolved,
       MAX(CASE WHEN p.status='win' THEN p.resolve_at END) AS last_win
FROM league_pred p LEFT JOIN league_player pl ON pl.tg_id=p.tg_id
WHERE p.week=? {extra}
GROUP BY p.tg_id HAVING resolved>0
ORDER BY points DESC, (1.0*points/resolved) DESC, last_win ASC, p.tg_id ASC
"""


async def board(week: str, chat_id: int | None = None, limit: int = 10) -> list[dict]:
    extra, args = "", [week]
    if chat_id is not None:
        extra = "AND p.tg_id IN (SELECT tg_id FROM league_member WHERE chat_id=?)"
        args.append(chat_id)
    async with connection() as db:
        rows = await (await db.execute(_BOARD.format(extra=extra) + " LIMIT ?", (*args, limit))).fetchall()
        return [dict(r) for r in rows]


async def standing(week: str, tg_id: int) -> tuple[int | None, dict | None]:
    """(rank, row) of a player in the weekly board, (None, None) if no resolved calls."""
    rows = await board(week, limit=100000)
    for i, r in enumerate(rows, 1):
        if r["tg_id"] == tg_id:
            return i, r
    return None, None


async def group_board(week: str, limit: int = 10) -> list[dict]:
    """Groups ranked by the sum of their best GROUP_TOP_N members' weekly points."""
    async with connection() as db:
        rows = await (await db.execute(
            """
            WITH pts AS (
              SELECT m.chat_id, p.tg_id, SUM(p.status='win') AS points
              FROM league_member m JOIN league_pred p ON p.tg_id=m.tg_id AND p.week=?
              GROUP BY m.chat_id, p.tg_id
            ), ranked AS (
              SELECT chat_id, points, ROW_NUMBER() OVER (PARTITION BY chat_id ORDER BY points DESC) AS rn FROM pts
            )
            SELECT r.chat_id, COALESCE(g.title,'Group') AS title, SUM(r.points) AS points,
                   (SELECT COUNT(*) FROM league_member mm WHERE mm.chat_id=r.chat_id) AS members
            FROM ranked r LEFT JOIN league_group g ON g.chat_id=r.chat_id
            WHERE r.rn<=? GROUP BY r.chat_id HAVING points>0
            ORDER BY points DESC, members DESC, r.chat_id ASC LIMIT ?
            """, (week, GROUP_TOP_N, limit))).fetchall()
        return [dict(r) for r in rows]


async def close_week(week: str) -> list[dict]:
    """Fix the winners of a finished week once, then pay every unpaid prize atomically
    (prize mark and Mint credit in one transaction). Returns prizes paid by THIS call."""
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        done = await (await db.execute("SELECT 1 FROM league_week_closed WHERE week=?", (week,))).fetchone()
        if not done:
            rows = await (await db.execute(_BOARD.format(extra=""), (week,))).fetchall()
            place = 0
            for r in rows:
                if place >= len(PRIZES):
                    break
                if int(r["resolved"]) < MIN_CALLS_FOR_PRIZE or int(r["points"]) <= 0:
                    continue
                await db.execute("INSERT OR IGNORE INTO league_prize(week,place,tg_id,mints) VALUES(?,?,?,?)",
                                 (week, place + 1, int(r["tg_id"]), PRIZES[place]))
                place += 1
            await db.execute("INSERT INTO league_week_closed(week,closed_at) VALUES(?,?)", (week, int(time.time())))
        paid = []
        unpaid = await (await db.execute(
            "SELECT * FROM league_prize WHERE week=? AND paid_at IS NULL ORDER BY place", (week,))).fetchall()
        now = int(time.time())
        for p in unpaid:
            cur = await db.execute("UPDATE league_prize SET paid_at=? WHERE week=? AND place=? AND paid_at IS NULL",
                                   (now, week, p["place"]))
            if cur.rowcount != 1:
                continue
            await db.execute("UPDATE leads SET tokens=tokens+?, updated_at=? WHERE tg_id=?",
                             (int(p["mints"]), now, int(p["tg_id"])))
            paid.append(dict(p))
        await db.commit()
        return paid


async def unnotified(week: str) -> list[dict]:
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT * FROM league_prize WHERE week=? AND paid_at IS NOT NULL AND notified=0", (week,))).fetchall()
        return [dict(r) for r in rows]


async def mark_notified(week: str, place: int) -> None:
    async with connection() as db:
        await db.execute("UPDATE league_prize SET notified=1 WHERE week=? AND place=?", (week, place))
        await db.commit()


async def crowd(pair_id: str, since: int, until: int) -> tuple[int, int]:
    """(up, down) calls placed on this pair inside one round window."""
    async with connection() as db:
        row = await (await db.execute(
            "SELECT SUM(direction='up'), SUM(direction='down') FROM league_pred "
            "WHERE pair_id=? AND created_at>=? AND created_at<? AND status!='void'",
            (str(pair_id), since, until))).fetchone()
        return int(row[0] or 0), int(row[1] or 0)


# ───────────── Humanity vs MINT AI ─────────────

async def ai_call(slot: int) -> dict | None:
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM league_ai WHERE slot=?", (slot,))).fetchone()
        return dict(row) if row else None


async def place_ai(slot: int, pair_id: str, symbol: str, direction: str, entry: str,
                   now: float | None = None) -> dict:
    """One AI call per round; the first writer wins, later writers get the stored call."""
    now = time.time() if now is None else now
    async with connection() as db:
        await db.execute(
            "INSERT OR IGNORE INTO league_ai(slot,day,pair_id,symbol,direction,entry,created_at,resolve_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (slot, day_key(now), str(pair_id), symbol, direction, str(entry), int(now), int(now) + HORIZON_S))
        await db.commit()
    return await ai_call(slot)


async def ai_due(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM league_ai WHERE status='open' AND resolve_at<=?",
                                       (int(now),))).fetchall()
        return [dict(r) for r in rows]


async def settle_ai(slot: int, status: str, exit_price: str | None) -> bool:
    async with connection() as db:
        cur = await db.execute("UPDATE league_ai SET status=?, exit=? WHERE slot=? AND status='open'",
                               (status, exit_price, slot))
        await db.commit()
        return cur.rowcount == 1


async def humans_vs_ai(day: str) -> dict:
    """Accuracy of all human calls vs MINT AI calls for one Kyiv day (draws/voids excluded)."""
    async with connection() as db:
        h = await (await db.execute(
            "SELECT SUM(status='win'), SUM(status IN ('win','loss')) FROM league_pred WHERE day=?", (day,))).fetchone()
        a = await (await db.execute(
            "SELECT SUM(status='win'), SUM(status IN ('win','loss')) FROM league_ai WHERE day=?", (day,))).fetchone()
    hw, hn, aw, an = (int(x or 0) for x in (h[0], h[1], a[0], a[1]))
    return {"human_wins": hw, "human_n": hn, "ai_wins": aw, "ai_n": an,
            "human_pct": round(100 * hw / hn) if hn else None, "ai_pct": round(100 * aw / an) if an else None}
