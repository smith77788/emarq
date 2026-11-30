"""Autopilot stage 5: the chats the bot lives in get their week, by themselves.

Every Monday 11:00–14:00 Kyiv, each chat league (a group where members pressed
«join» under /league) gets one post with its own last week: the chat's top 3,
the chat's place among all chat leagues, and buttons to play again or start a
Live Hall right there. Only chats where somebody actually played; never twice a
week (``chat_autopost.last_week``). A group admin can stop it with /mint_quiet
and bring it back with /mint_loud; a chat that removed the bot is switched off.
"""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.autopilot import core

logger = logging.getLogger(__name__)
router = Router(name="mint_chats")

POST_FROM, POST_TO = 11, 14            # Kyiv hours on Monday
PER_PASS = 100
SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_autopost (
 chat_id INTEGER PRIMARY KEY, off INTEGER NOT NULL DEFAULT 0, reason TEXT, last_week TEXT, at INTEGER NOT NULL DEFAULT 0
);
"""


async def init() -> None:
    async with core.connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()


def window_open(now: float) -> bool:
    d = datetime.fromtimestamp(now, core.KYIV)
    return d.weekday() == 0 and POST_FROM <= d.hour < POST_TO


async def set_off(chat_id: int, off: bool, reason: str = "") -> None:
    async with core.connection() as db:
        await db.execute("INSERT INTO chat_autopost(chat_id,off,reason) VALUES(?,?,?) "
                         "ON CONFLICT(chat_id) DO UPDATE SET off=excluded.off, reason=excluded.reason",
                         (chat_id, int(off), reason))
        await db.commit()


async def _mark(chat_id: int, week: str, now: float) -> None:
    async with core.connection() as db:
        await db.execute("INSERT INTO chat_autopost(chat_id,last_week,at) VALUES(?,?,?) "
                         "ON CONFLICT(chat_id) DO UPDATE SET last_week=excluded.last_week, at=excluded.at",
                         (chat_id, week, int(now)))
        await db.commit()


async def due_chats(week: str) -> list[dict]:
    async with core.connection() as db:
        rows = await (await db.execute(
            "SELECT g.chat_id, g.title FROM league_group g LEFT JOIN chat_autopost a ON a.chat_id=g.chat_id "
            "WHERE COALESCE(a.off,0)=0 AND COALESCE(a.last_week,'')!=? ORDER BY g.chat_id", (week,))).fetchall()
    return [dict(r) for r in rows]


def _medal(i: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"{i}.")


async def build(chat_id: int, title: str, week: str, places: dict[int, int], bot_url: str):
    """The chat's week, or None when nobody in it played (no empty posts)."""
    from bot.league import store as lg
    rows = await lg.board(week, chat_id=chat_id, limit=3)
    if not rows:
        return None
    lines = [f"🏁 <b>Неделя {week} в «{title}»</b>", ""]
    lines += [f"{_medal(i)} {html.escape(r['name'])} · {r['points']} из {r['resolved']}" for i, r in enumerate(rows, 1)]
    if chat_id in places:
        lines += ["", f"🌍 Ваш чат #{places[chat_id]} среди всех чат-лиг MINT."]
    lines += ["", "Новая неделя уже идёт, таблица с нуля. Отключить такие посты: /mint_quiet (админ чата).",
              "<i>Торговля связана с риском.</i>"]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌍 Сыграть раунд", url=bot_url),
         InlineKeyboardButton(text="🏟 Зал в этом чате", switch_inline_query_current_chat="зал")]])
    return "\n".join(lines), kb


async def run_pass(bot, now: float | None = None) -> int:
    from bot.config import settings
    from bot.league import store as lg
    now = time.time() if now is None else now
    if not core.enabled("chats") or not window_open(now):
        return 0
    week = lg.week_key(now - 3 * 86400)                     # Monday → the week that just closed
    places = {int(r["chat_id"]): i for i, r in enumerate(await lg.group_board(week, limit=100000), 1)}
    base = (settings.bot_public_url or "").rstrip("/") or f"https://t.me/{(await bot.me()).username}"
    sent = 0
    for chat in await due_chats(week):
        if sent >= PER_PASS:
            break
        built = await build(int(chat["chat_id"]), html.escape(chat["title"] or "Chat"), week, places, base)
        await _mark(int(chat["chat_id"]), week, now)      # marked first: a crash never posts twice
        if built is None:
            continue
        text, kb = built
        try:
            await bot.send_message(int(chat["chat_id"]), text, reply_markup=kb)
        except TelegramRetryAfter as exc:
            core.note_flood(exc.retry_after, now)
            async with core.connection() as db:            # not sent: let the next pass try it
                await db.execute("UPDATE chat_autopost SET last_week=NULL WHERE chat_id=?", (int(chat["chat_id"]),))
                await db.commit()
            break
        except TelegramForbiddenError:
            await set_off(int(chat["chat_id"]), True, "bot removed")
            continue
        except Exception as exc:  # noqa: BLE001
            if "chat not found" in str(exc).lower():
                await set_off(int(chat["chat_id"]), True, "chat gone")
            logger.info("chat autopost failed chat=%s: %s", chat["chat_id"], exc)
            continue
        sent += 1
        await asyncio.sleep(0.1)
    if sent:
        await core.event("info", "chats", f"итоги недели {week} в чатах: {sent}", now)
    return sent


async def loop(bot) -> None:
    while True:
        core.beat("chats")
        try:
            await run_pass(bot)
        except Exception:  # noqa: BLE001
            logger.exception("chats pass failed")
        await asyncio.sleep(120)


_GROUP = F.chat.type.in_({"group", "supergroup"})


async def _is_chat_admin(message: Message) -> bool:
    try:
        m = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
    except Exception:  # noqa: BLE001
        return False
    return m.status in ("creator", "administrator")


@router.message(Command("mint_quiet", "mint_loud"), _GROUP)
async def cmd_quiet(message: Message) -> None:
    if not await _is_chat_admin(message):
        await message.answer("Это может сделать только админ чата.")
        return
    off = (message.text or "").split()[0].split("@")[0].lower() == "/mint_quiet"
    await set_off(message.chat.id, off, "chat admin" if off else "")
    await message.answer("Итоги недели в этот чат больше не пишу. Вернуть: /mint_loud" if off
                         else "Снова буду присылать итоги недели по понедельникам 🔔")
