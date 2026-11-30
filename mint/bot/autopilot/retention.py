"""Autopilot stage 2: personal reasons to come back to the game.

Each player gets a reason built from what they themselves do in MINT's games
(Live Hall team, World Round standing, favourite pairs, a call against MINT AI).
Engagement only: no deposit prompts here (the existing deposit funnel is separate
and untouched), no fake wins, every message has a «🔕» opt-out.

Limits: only players active in the games in the last ACTIVE_DAYS; quiet hours
22:00–09:00 Kyiv; at most one message per player per day and WEEK_MAX per week;
each reason has its own cooldown.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from decimal import Decimal

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.autopilot import core

logger = logging.getLogger(__name__)
router = Router(name="mint_retention")

ACTIVE_DAYS = 14
QUIET_FROM, QUIET_TO = 22, 9          # Kyiv hours without messages
DAY_S = 86400
WEEK_MAX = 3
PER_PASS = 200                        # messages per pass at most (gentle on Telegram)
COOLDOWN = {"near_top": 2 * DAY_S, "streak": DAY_S, "hall_live": 2 * DAY_S, "week_end": 6 * DAY_S,
            "fav_move": 2 * DAY_S, "rematch": 3 * DAY_S, "goal_new": 6 * DAY_S, "goal_close": 2 * DAY_S}
FAV_MOVE = Decimal("0.5")             # % over the last hour
PUSH_GAP_S = 4 * 3600                 # no reason while any other push reached the player in the last 4 h

SCHEMA = """
CREATE TABLE IF NOT EXISTS retention_sent (tg_id INTEGER NOT NULL, kind TEXT NOT NULL, at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS retention_sent_user ON retention_sent(tg_id, at);
CREATE TABLE IF NOT EXISTS retention_optout (tg_id INTEGER PRIMARY KEY, at INTEGER NOT NULL);
"""

TEXT = {
    "near_top": "🏆 До топ-10 Мирового раунда тебе <b>{gap}</b> {word}. Ты сейчас #{rank}, неделя ещё идёт.",
    "streak": "🔥 Твой зал «{name}» на серии <b>{n}</b> побед подряд. Зайди, пока она жива.",
    "hall_live": "🏟 Твой зал «{name}» сейчас играет без тебя: {voters} в игре. Голос решает раунд.",
    "week_end": "⏳ Неделя закрывается через {hours} ч. Ты #{rank} в Мировом раунде, призы топ-3: {prizes} Минтов.",
    "fav_move": "📈 {symbol} из избранного: <b>{change}%</b> за час. Посмотри график и спроси MINT AI.",
    "rematch": "🤖 Вчера ты оказался точнее MINT AI. Реванш? Новый прогноз ИИ уже готов.",
    "goal_new": "🎯 Твоя цель на эту неделю: {goal} {what}. Собрана из твоей прошлой недели. Награда {reward} Минтов.",
    "goal_close": "🎯 До цели недели осталось {left}: {done}/{goal} {what}. Награда {reward} Минтов, неделя ещё идёт.",
    "btn_play": "🌍 Сыграть раунд", "btn_hall": "🏟 Открыть зал", "btn_chart": "📈 График", "btn_ai": "🤖 Прогноз ИИ",
    "btn_off": "🔕 Не присылать такое", "off": "Больше не пришлю. Вернуть можно командой /notify",
    "on": "Снова буду звать, когда в игре будет повод 🔔",
}


async def init() -> None:
    async with core.connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()


def quiet(now: float) -> bool:
    h = datetime.fromtimestamp(now, core.KYIV).hour
    return h >= QUIET_FROM or h < QUIET_TO


async def _allowed(tg_id: int, kind: str, now: float) -> bool:
    async with core.connection() as db:
        if await (await db.execute("SELECT 1 FROM retention_optout WHERE tg_id=?", (tg_id,))).fetchone():
            return False
        day = await (await db.execute("SELECT COUNT(*) FROM retention_sent WHERE tg_id=? AND at>?",
                                      (tg_id, int(now - DAY_S)))).fetchone()
        week = await (await db.execute("SELECT COUNT(*) FROM retention_sent WHERE tg_id=? AND at>?",
                                       (tg_id, int(now - 7 * DAY_S)))).fetchone()
        same = await (await db.execute("SELECT 1 FROM retention_sent WHERE tg_id=? AND kind=? AND at>?",
                                       (tg_id, kind, int(now - COOLDOWN[kind])))).fetchone()
        try:                                       # the funnel's pushes share one 4-hour gap with ours
            other = await (await db.execute("SELECT 1 FROM leads WHERE tg_id=? AND COALESCE(last_push_at,0)>?",
                                            (tg_id, int(now - PUSH_GAP_S)))).fetchone()
        except Exception:  # noqa: BLE001 — no leads table (tests, fresh db)
            other = None
    return not day[0] and week[0] < WEEK_MAX and same is None and other is None


async def _mark(tg_id: int, kind: str, now: float) -> None:
    async with core.connection() as db:
        await db.execute("INSERT INTO retention_sent(tg_id,kind,at) VALUES(?,?,?)", (tg_id, kind, int(now)))
        await db.execute("DELETE FROM retention_sent WHERE at<?", (int(now - 30 * DAY_S),))
        await db.commit()


async def set_optout(tg_id: int, off: bool, now: float | None = None) -> None:
    async with core.connection() as db:
        if off:
            await db.execute("INSERT OR IGNORE INTO retention_optout(tg_id,at) VALUES(?,?)",
                             (tg_id, int(time.time() if now is None else now)))
        else:
            await db.execute("DELETE FROM retention_optout WHERE tg_id=?", (tg_id,))
        await db.commit()


# ─────────────────────────── who is active, and why to come back ───────────────────────────

async def active_players(now: float) -> list[int]:
    """Players of the games (World Round calls, hall votes, AI-card votes) in the last ACTIVE_DAYS."""
    since = int(now - ACTIVE_DAYS * DAY_S)
    out: set[int] = set()
    async with core.connection() as db:
        for sql, arg in (("SELECT DISTINCT tg_id FROM league_pred WHERE created_at>?", since),
                         ("SELECT DISTINCT tg_id FROM hall_vote WHERE at>?", since),
                         ("SELECT DISTINCT v.tg_id FROM inline_ai_vote v JOIN inline_ai a ON a.id=v.call_id "
                          "WHERE a.created_at>?", since)):
            try:
                out.update(int(r[0]) for r in await (await db.execute(sql, (arg,))).fetchall())
            except Exception:  # noqa: BLE001 — a game's table may not exist yet
                continue
    return sorted(out)


def _kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows] +
                                [[InlineKeyboardButton(text=TEXT["btn_off"], callback_data="rt:off")]])


async def reasons(tg_id: int, now: float, board: list[dict] | None = None) -> list[tuple[str, str, InlineKeyboardMarkup]]:
    """Every reason this player has right now, strongest first: (kind, text, keyboard).
    ``board`` is this week's World Round table (read once per pass by run_pass)."""
    from bot.floor import engine, store as hall
    from bot.league import store as lg
    out: list[tuple[str, str, InlineKeyboardMarkup]] = []
    play = [InlineKeyboardButton(text=TEXT["btn_play"], callback_data="lg:home")]
    week = lg.week_key(now)
    if board is None:
        board = await lg.board(week, limit=100000)
    rank = next((i for i, r in enumerate(board, 1) if r["tg_id"] == tg_id), None)
    wd = datetime.fromtimestamp(now, core.KYIV)

    # the personal goal of the week (stage 4)
    if core.enabled("challenge"):
        from bot.autopilot import challenge
        ch = await challenge.ensure(tg_id, now)
        if not ch["paid_at"]:
            done, wd_now = await challenge.progress(ch, now), challenge.weekday(now)
            fmt = dict(goal=ch["goal"], what=challenge.WHAT[ch["kind"]], reward=ch["reward"], done=done,
                       left=ch["goal"] - done)
            if wd_now >= 3 and 0 < ch["goal"] - done and done * 10 >= ch["goal"] * 6:      # Thu+, 60 %+ done
                out.append(("goal_close", TEXT["goal_close"].format(**fmt), _kb(challenge.keyboard(ch["kind"]).inline_keyboard[0])))
            elif wd_now <= 1 and done == 0:
                out.append(("goal_new", TEXT["goal_new"].format(**fmt), _kb(challenge.keyboard(ch["kind"]).inline_keyboard[0])))

    # the week is closing and the player is in the prize zone or close to it
    if rank and rank <= 10 and wd.weekday() == 6 and wd.hour >= 12:
        hours = 24 - wd.hour
        out.append(("week_end", TEXT["week_end"].format(hours=hours, rank=rank,
                                                         prizes=" / ".join(map(str, lg.PRIZES))), _kb(play)))
    # close to the top 10
    if rank and 10 < rank <= 30 and len(board) >= 10:
        gap = int(board[9]["points"]) - int(board[rank - 1]["points"]) + 1
        if 0 < gap <= 3:
            word = "очко" if gap == 1 else "очка"
            out.append(("near_top", TEXT["near_top"].format(gap=gap, word=word, rank=rank), _kb(play)))

    # the player's Live Hall team
    slot = engine.slot_of(now)
    async with core.connection() as db:
        try:
            team_row = await (await db.execute(
                "SELECT team, MAX(slot) s FROM hall_vote WHERE tg_id=? GROUP BY team ORDER BY s DESC LIMIT 1",
                (tg_id,))).fetchone()
        except Exception:  # noqa: BLE001
            team_row = None
    if team_row:
        team, last_slot = team_row[0], int(team_row[1])
        name = await hall.team_name(team) or "MINT"
        hall_btn = [InlineKeyboardButton(text=TEXT["btn_hall"], switch_inline_query="зал")]
        sc = await hall.score(team, week)
        if sc["streak"] >= 3 and slot - last_slot > 80:                    # away for 2 h while the team wins
            out.append(("streak", TEXT["streak"].format(name=name, n=sc["streak"]), _kb(hall_btn)))
        async with core.connection() as db:
            others = await (await db.execute(
                "SELECT COUNT(DISTINCT tg_id) FROM hall_vote WHERE team=? AND slot>=? AND tg_id!=?",
                (team, slot - 20, tg_id))).fetchone()
        if others[0] >= 2 and slot - last_slot > 960:                      # team plays now, player away a day+
            out.append(("hall_live", TEXT["hall_live"].format(name=name, voters=others[0]), _kb(hall_btn)))

    # a favourite pair moved
    from bot.inline_menu import menu, quotes, store as istore
    favs = await istore.favs(tg_id)
    if favs:
        pairs = menu.by_ids(await menu.load_pairs(), favs[:1])
        if pairs:
            snap = quotes.snapshot(await quotes.candles(str(pairs[0]["id"]), "1m"))
            if snap and snap["change"] is not None and abs(snap["change"]) >= FAV_MOVE:
                sym = menu.pretty(pairs[0])
                frag = "".join(ch for ch in sym.lower() if ch.isalnum())
                out.append(("fav_move", TEXT["fav_move"].format(
                    symbol=sym, change=f"{'+' if snap['change'] > 0 else ''}{snap['change']}"),
                    _kb([InlineKeyboardButton(text=TEXT["btn_chart"], switch_inline_query_current_chat=frag),
                         InlineKeyboardButton(text=TEXT["btn_ai"], switch_inline_query_current_chat=f"ии {frag}")])))

    # yesterday the player was right against MINT AI
    from bot.league.store import day_key
    yesterday = day_key(now - DAY_S)
    async with core.connection() as db:
        try:
            beat = await (await db.execute(
                "SELECT 1 FROM inline_ai_vote v JOIN inline_ai a ON a.id=v.call_id "
                "WHERE v.tg_id=? AND v.side='against' AND a.status='loss' AND a.day=? LIMIT 1",
                (tg_id, yesterday))).fetchone()
        except Exception:  # noqa: BLE001
            beat = None
    if beat:
        out.append(("rematch", TEXT["rematch"],
                    _kb([InlineKeyboardButton(text=TEXT["btn_ai"], switch_inline_query_current_chat="ии")])))
    return out


async def run_pass(bot, now: float | None = None) -> int:
    """One pass: every active player gets at most one reason, within all limits."""
    now = time.time() if now is None else now
    if not core.enabled("retention") or quiet(now):
        return 0
    from bot.league import store as lg
    sent = 0
    board = await lg.board(lg.week_key(now), limit=100000)
    for tg_id in await active_players(now):
        if sent >= PER_PASS:
            break
        try:
            found = await reasons(tg_id, now, board)
        except Exception:  # noqa: BLE001 — one player's data must not stop the pass
            logger.exception("retention reasons failed tg=%s", tg_id)
            continue
        for kind, text, kb in found:
            if not await _allowed(tg_id, kind, now):
                continue
            try:
                await bot.send_message(tg_id, text, reply_markup=kb)
            except TelegramForbiddenError:
                await set_optout(tg_id, True, now)          # blocked the bot: never write again
            except TelegramRetryAfter as exc:
                core.note_flood(exc.retry_after, now)
                return sent
            except Exception as exc:  # noqa: BLE001
                logger.info("retention send failed tg=%s: %s", tg_id, exc)
            else:
                await _mark(tg_id, kind, now)
                try:
                    from bot.db import database as maindb
                    await maindb.note_push(tg_id, f"retention:{kind}")   # one push ledger for every engine
                except Exception:  # noqa: BLE001
                    pass
                sent += 1
                await asyncio.sleep(0.05)
            break
    if sent:
        await core.event("info", "retention", f"отправлено поводов вернуться: {sent}", now)
    return sent


async def loop(bot) -> None:
    while True:
        core.beat("retention")
        try:
            await run_pass(bot)
        except Exception:  # noqa: BLE001
            logger.exception("retention pass failed")
        await asyncio.sleep(600)


@router.callback_query(F.data == "rt:off")
async def cb_off(cb: CallbackQuery) -> None:
    await set_optout(cb.from_user.id, True)
    await cb.answer(TEXT["off"], show_alert=True)


@router.message(Command("notify"))
async def cmd_notify(message: Message) -> None:
    await set_optout(message.from_user.id, False)
    await message.answer(TEXT["on"])
