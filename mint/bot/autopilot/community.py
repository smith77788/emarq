"""Autopilot stage 6: groups and channel comments look after themselves.

* **Group welcome** (switch ``welcome``): when the bot is added to a group, it
  introduces itself once (again only after WELCOME_AGAIN_S) with what the chat can
  do right away: a chat league, a Live Hall, MINT AI calls. The chat is remembered
  for the chat leagues.
* **Channel comments** (switch ``comments``): in the channel's discussion group, a
  comment under a channel post that asks a common question (how to start, demo,
  deposit / withdrawal, is it safe, what are Mints) gets a short factual answer
  with a link to the bot. At most one answer per person per hour and
  THREAD_MAX per post per hour; everything else is left to people. The bot must be
  an admin of the discussion group to see comments.
"""
from __future__ import annotations

import html
import logging
import time

from aiogram import F, Router
from aiogram.types import ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.autopilot import core

logger = logging.getLogger(__name__)
router = Router(name="mint_community")

WELCOME_AGAIN_S = 30 * 86400
PERSON_GAP_S = 3600
THREAD_MAX = 5
SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_welcome (chat_id INTEGER PRIMARY KEY, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS comment_reply (
 chat_id INTEGER NOT NULL, thread INTEGER NOT NULL, tg_id INTEGER NOT NULL, topic TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS comment_reply_at ON comment_reply(at);
"""
RISK = "<i>Торговля связана с риском.</i>"

# topic → (trigger words, answer). Facts only; the bot's FAQ has the details.
FAQ: list[tuple[str, tuple[str, ...], str]] = [
    ("safe", ("развод", "скам", "scam", "обман", "мошен", "правда работает", "не верю", "лохотрон"),
     "Официальный бот MINT один: @{bot}. Пополнение и вывод только внутри бота, через окно брокера Binodex. "
     "Мы не просим переводить деньги в личку и не спрашиваем пароли. Начать можно на демо, без депозита."),
    ("withdraw", ("вывод", "вывести", "withdraw", "снять деньги", "выплат"),
     "Вывод делается в боте @{bot}, через окно брокера Binodex, на то, чем пополняли. "
     "Подробно по шагам: главное меню бота → FAQ."),
    ("deposit", ("депозит", "пополн", "deposit", "минималк", "минимальн", "сколько нужно", "сколько вложить"),
     "Пополнение тоже в боте @{bot}, через окно Binodex. Депозит не обязателен: "
     "сначала можно посмотреть всё на демо с Минтами."),
    ("mints", ("минт", "mints", "токен", "бонус"),
     "Минты — игровые очки MINT: их дают на старте и за игры (Мировой раунд, Живой зал, цели недели). "
     "На них можно смотреть, как работает автобот, ничего не вкладывая."),
    ("demo", ("демо", "demo", "бесплатно", "без вложений", "попробовать"),
     "Да, демо есть: после регистрации в @{bot} на старте дают Минты, и автобот торгует на них. "
     "Деньги для этого не нужны."),
    ("start", ("как начать", "как зарегистр", "где бот", "ссылк", "как подключ", "как попасть", "с чего начать"),
     "Начать просто: открой @{bot}, нажми Start и пройди регистрацию у брокера Binodex прямо в боте. "
     "Дальше можно сразу на демо."),
]


async def init() -> None:
    async with core.connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()


def topic_of(text: str) -> str | None:
    t = (text or "").lower()
    if len(t) > 600:
        return None
    for topic, words, _ in FAQ:
        if any(w in t for w in words):
            return topic
    return None


def _answer(topic: str, bot_username: str) -> str:
    return next(a for k, _, a in FAQ if k == topic).format(bot=html.escape(bot_username)) + "\n" + RISK


async def _bot_url(bot) -> tuple[str, str]:
    from bot.config import settings
    me = await bot.me()
    base = (settings.bot_public_url or "").rstrip("/") or f"https://t.me/{me.username}"
    return me.username or "", base


# ─────────────────────────── group welcome ───────────────────────────

@router.my_chat_member(F.chat.type.in_({"group", "supergroup"}))
async def on_added(event: ChatMemberUpdated) -> None:
    if event.new_chat_member.status not in ("member", "administrator") or \
            event.old_chat_member.status in ("member", "administrator"):
        return
    await welcome(event.bot, event.chat.id, event.chat.title or "Chat")


async def welcome(bot, chat_id: int, title: str, now: float | None = None) -> bool:
    from bot.league import store as lg
    now = time.time() if now is None else now
    await lg.remember_group(chat_id, html.escape(title))
    if not core.enabled("welcome"):
        return False
    async with core.connection() as db:
        row = await (await db.execute("SELECT at FROM chat_welcome WHERE chat_id=?", (chat_id,))).fetchone()
        if row and now - int(row[0]) < WELCOME_AGAIN_S:
            return False
        await db.execute("INSERT INTO chat_welcome(chat_id,at) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET at=excluded.at",
                         (chat_id, int(now)))
        await db.commit()
    username, base = await _bot_url(bot)
    text = (f"👋 Привет, «{html.escape(title)}»! Я MINT. Что можно делать прямо в этом чате:\n\n"
            "🏆 <b>Лига чата</b>: жмите «Вступить», прогнозы участников идут в общую таблицу, "
            "по понедельникам здесь будут итоги недели.\n"
            f"🏟 <b>Живой зал</b>: напишите <code>@{html.escape(username)} зал</code>, и весь чат играет одной "
            "командой против MINT AI.\n"
            f"🤖 <b>Прогноз MINT AI</b>: <code>@{html.escape(username)} ии eur</code>, с честным итогом через минуту.\n\n"
            "Итоги недели можно отключить: /mint_quiet (админ чата).\n" + RISK)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏆 Вступить в лигу чата", callback_data="lg:join")],
        [InlineKeyboardButton(text="🏟 Запустить зал", switch_inline_query_current_chat="зал"),
         InlineKeyboardButton(text="🚀 Открыть MINT", url=base)]])
    try:
        await bot.send_message(chat_id, text, reply_markup=kb)
    except Exception as exc:  # noqa: BLE001 — e.g. no right to write; nothing else to do
        logger.info("group welcome failed chat=%s: %s", chat_id, exc)
        return False
    await core.event("info", "welcome", f"бот добавлен в чат: {title[:60]}", now)
    return True


# ─────────────────────────── channel comments ───────────────────────────

def _is_channel_comment(message: Message) -> bool:
    from bot.autopilot import channel
    parent = message.reply_to_message
    ch = channel.channel_id()
    return bool(ch and parent is not None and parent.sender_chat is not None and parent.sender_chat.id == ch
                and message.from_user is not None and not message.from_user.is_bot and message.sender_chat is None)


async def _may_answer(chat_id: int, thread: int, tg_id: int, now: float) -> bool:
    async with core.connection() as db:
        mine = await (await db.execute("SELECT 1 FROM comment_reply WHERE tg_id=? AND at>?",
                                       (tg_id, int(now - PERSON_GAP_S)))).fetchone()
        many = await (await db.execute("SELECT COUNT(*) FROM comment_reply WHERE chat_id=? AND thread=? AND at>?",
                                       (chat_id, thread, int(now - 3600)))).fetchone()
    return mine is None and many[0] < THREAD_MAX


async def answer_comment(message: Message, now: float | None = None) -> str | None:
    """The FAQ topic answered, or None."""
    now = time.time() if now is None else now
    if not core.enabled("comments") or not _is_channel_comment(message):
        return None
    topic = topic_of(message.text or message.caption or "")
    if topic is None:
        return None
    thread = message.reply_to_message.message_id
    if not await _may_answer(message.chat.id, thread, message.from_user.id, now):
        return None
    username, base = await _bot_url(message.bot)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚀 Открыть MINT", url=f"{base}?start=channel")]])
    try:
        await message.reply(_answer(topic, username), reply_markup=kb)
    except Exception as exc:  # noqa: BLE001
        logger.info("comment reply failed: %s", exc)
        return None
    async with core.connection() as db:
        await db.execute("INSERT INTO comment_reply(chat_id,thread,tg_id,topic,at) VALUES(?,?,?,?,?)",
                         (message.chat.id, thread, message.from_user.id, topic, int(now)))
        await db.execute("DELETE FROM comment_reply WHERE at<?", (int(now - 30 * 86400),))
        await db.commit()
    return topic


@router.message(F.chat.type == "supergroup", F.reply_to_message.sender_chat, ~F.text.startswith("/"))
async def on_comment(message: Message) -> None:
    await answer_comment(message)
