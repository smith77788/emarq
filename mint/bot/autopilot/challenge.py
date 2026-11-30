"""Autopilot stage 4: a personal goal of the week for every player.

The goal is built from the player's own last week, so each one gets a different
target that is a step above what they already did:

* mostly played the Live Hall  → ``hall``:  hall votes this week;
* 10+ World Round calls        → ``wins``:  correct calls this week;
* some calls                   → ``calls``: resolved calls this week;
* nothing last week            → ``calls`` with a starter target.

Progress is read live from the games' own tables (nothing to drift). A reached
goal is paid once in Mints (the app's game points), the payout mark and the
credit in one transaction, the same way as World Round prizes. Engagement only:
no deposit condition anywhere.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.autopilot import core

logger = logging.getLogger(__name__)
router = Router(name="mint_challenge")

REWARD = {"calls": 20, "wins": 30, "hall": 20}
STARTER_GOAL = 5
SCHEMA = """
CREATE TABLE IF NOT EXISTS challenge (
 tg_id INTEGER NOT NULL, week TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('calls','wins','hall')),
 goal INTEGER NOT NULL, reward INTEGER NOT NULL, created_at INTEGER NOT NULL,
 paid_at INTEGER, notified INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tg_id, week)
);
"""
WHAT = {"calls": "прогнозов с итогом в Мировом раунде", "wins": "верных прогнозов в Мировом раунде",
        "hall": "голосов в Живом зале"}


async def init() -> None:
    async with core.connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()


def _bounds(now: float) -> tuple[str, int, int]:
    from bot.league import store as lg
    end = lg.week_ends_at(now)
    return lg.week_key(now), end - 7 * 86400, end


async def stats(tg_id: int, now: float) -> dict[str, int]:
    """The player's numbers for the week containing ``now``: resolved calls, wins, hall votes."""
    week, start, end = _bounds(now)
    out = {"calls": 0, "wins": 0, "hall": 0}
    async with core.connection() as db:
        try:
            r = await (await db.execute(
                "SELECT SUM(status IN ('win','loss')), SUM(status='win') FROM league_pred WHERE tg_id=? AND week=?",
                (tg_id, week))).fetchone()
            out["calls"], out["wins"] = int(r[0] or 0), int(r[1] or 0)
        except Exception:  # noqa: BLE001 — the game's table may not exist yet
            pass
        try:
            r = await (await db.execute("SELECT COUNT(*) FROM hall_vote WHERE tg_id=? AND at>=? AND at<?",
                                        (tg_id, start, end))).fetchone()
            out["hall"] = int(r[0] or 0)
        except Exception:  # noqa: BLE001
            pass
    return out


def design(last: dict[str, int]) -> tuple[str, int]:
    """(kind, goal) one step above what the player did last week."""
    if last["hall"] > last["calls"]:
        return "hall", max(10, min(300, last["hall"] + max(5, last["hall"] // 5)))
    if last["calls"] >= 10:
        return "wins", max(3, min(60, last["wins"] + 2))
    if last["calls"] > 0:
        return "calls", max(STARTER_GOAL, min(70, last["calls"] + 3))
    return "calls", STARTER_GOAL


async def get(tg_id: int, now: float) -> dict | None:
    week, *_ = _bounds(now)
    async with core.connection() as db:
        row = await (await db.execute("SELECT * FROM challenge WHERE tg_id=? AND week=?", (tg_id, week))).fetchone()
    return dict(row) if row else None


async def ensure(tg_id: int, now: float) -> dict:
    """This week's goal, designed on first request and then fixed for the week."""
    have = await get(tg_id, now)
    if have:
        return have
    kind, goal = design(await stats(tg_id, now - 7 * 86400))
    week, *_ = _bounds(now)
    async with core.connection() as db:
        await db.execute("INSERT OR IGNORE INTO challenge(tg_id,week,kind,goal,reward,created_at) VALUES(?,?,?,?,?,?)",
                         (tg_id, week, kind, goal, REWARD[kind], int(now)))
        await db.commit()
    return await get(tg_id, now)


async def progress(ch: dict, now: float) -> int:
    return (await stats(ch["tg_id"], now))[ch["kind"]]


async def pay(ch: dict, now: float) -> bool:
    """Credit the reward exactly once. True only for the call that paid."""
    async with core.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        cur = await db.execute("UPDATE challenge SET paid_at=? WHERE tg_id=? AND week=? AND paid_at IS NULL",
                               (int(now), ch["tg_id"], ch["week"]))
        if cur.rowcount != 1:
            await db.rollback()
            return False
        await db.execute("UPDATE leads SET tokens=tokens+?, updated_at=? WHERE tg_id=?",
                         (int(ch["reward"]), int(now), ch["tg_id"]))
        await db.commit()
    return True


def _bar(done: int, goal: int, width: int = 10) -> str:
    full = min(width, done * width // goal) if goal else width
    return "▓" * full + "░" * (width - full)


def _left(now: float) -> str:
    _, _, end = _bounds(now)
    s = max(0, end - int(now))
    return f"{s // 86400} д {s % 86400 // 3600} ч" if s >= 86400 else f"{s // 3600} ч {s % 3600 // 60} мин"


def keyboard(kind: str) -> InlineKeyboardMarkup:
    btn = (InlineKeyboardButton(text="🏟 Открыть зал", switch_inline_query="зал") if kind == "hall"
           else InlineKeyboardButton(text="🌍 Сыграть раунд", callback_data="lg:home"))
    return InlineKeyboardMarkup(inline_keyboard=[[btn]])


async def card(tg_id: int, now: float | None = None) -> tuple[str, InlineKeyboardMarkup]:
    now = time.time() if now is None else now
    ch = await ensure(tg_id, now)
    done = await progress(ch, now)
    head = f"🎯 <b>Цель недели {ch['week']}</b>"
    if ch["paid_at"]:
        body = [f"Выполнена: {done} {WHAT[ch['kind']]} из {ch['goal']}. +{ch['reward']} Минтов уже на балансе.",
                "Новая цель появится в понедельник."]
    else:
        body = [f"{ch['goal']} {WHAT[ch['kind']]}", f"{_bar(done, ch['goal'])} {min(done, ch['goal'])}/{ch['goal']}",
                f"Награда: {ch['reward']} Минтов · до конца недели {_left(now)}",
                "Цель собрана из твоей прошлой недели: шаг выше того, что ты уже сделал."]
    return "\n".join([head, "", *body]), keyboard(ch["kind"])


async def run_pass(bot, now: float | None = None) -> int:
    """Pay every reached goal of this week and tell the player. Returns the number paid."""
    now = time.time() if now is None else now
    if not core.enabled("challenge"):
        return 0
    from bot.autopilot import retention
    week, *_ = _bounds(now)
    for tg_id in await retention.active_players(now):          # every active player has a goal
        await ensure(tg_id, now)
    async with core.connection() as db:
        rows = await (await db.execute("SELECT * FROM challenge WHERE week=? AND paid_at IS NULL", (week,))).fetchall()
    paid = 0
    for ch in map(dict, rows):
        if await progress(ch, now) < ch["goal"] or not await pay(ch, now):
            continue
        paid += 1
        try:
            await bot.send_message(ch["tg_id"], f"🎯 Цель недели выполнена: {ch['goal']} {WHAT[ch['kind']]}.\n"
                                                f"+{ch['reward']} Минтов на балансе. Следующая цель в понедельник.",
                                   reply_markup=keyboard(ch["kind"]))
        except Exception as exc:  # noqa: BLE001 — the reward is paid either way
            logger.info("challenge notify failed tg=%s: %s", ch["tg_id"], exc)
    if paid:
        await core.event("info", "challenge", f"цели недели выполнены: {paid}", now)
    return paid


async def loop(bot) -> None:
    while True:
        core.beat("challenge")
        try:
            await run_pass(bot)
        except Exception:  # noqa: BLE001
            logger.exception("challenge pass failed")
        await asyncio.sleep(300)


@router.message(Command("challenge", "goal"))
async def cmd_challenge(message: Message) -> None:
    if message.chat.type != "private":
        return
    text, kb = await card(message.from_user.id)
    await message.answer(text, reply_markup=kb)


def weekday(now: float) -> int:
    return datetime.fromtimestamp(now, core.KYIV).weekday()
