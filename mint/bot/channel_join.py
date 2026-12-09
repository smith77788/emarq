"""Канал MINT: автоприём заявок, сообщение лиду при приёме, учёт для статистики.

Бот — админ закрытого канала с вступлением по заявке. На каждую заявку:
  1. принимаем её (approve_chat_join_request);
  2. пишем человеку в личку: короткий привет + кнопка «Запустить MINT AUTOBOT»
     (диплинк ?start=chan_<ссылка>). Для тех, кто ещё не запускал бота, Telegram
     даёт 5 минут на сообщение через user_chat_id из заявки — шлём сразу;
  3. пишем строку в channel_joins: канал, ссылка-приглашение, язык, был ли уже в боте,
     дошло ли сообщение. Выход из канала — по chat_member (left_at).

Решение владельца 22.11.2026: короткий привет + кнопка, сообщение получают ВСЕ принятые
(и те, кто уже есть в боте). Таблица своя, создаётся здесь же — схему бота не трогаем.
"""
from __future__ import annotations

import logging
import re
import time
from contextlib import asynccontextmanager

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatJoinRequest, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import settings
from bot.db.database import _db_file, get_lead
from bot.i18n import detect_lang, t
from bot.premium_emoji import ROCKET

logger = logging.getLogger("binodex.channel")
router = Router(name="channel_join")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_joins (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id           INTEGER NOT NULL,
    chat_id         INTEGER NOT NULL,
    chat_title      TEXT,
    invite_name     TEXT,
    invite_url      TEXT,
    lang            TEXT,
    tg_lang_code    TEXT,
    is_premium      INTEGER NOT NULL DEFAULT 0,
    was_lead        INTEGER NOT NULL DEFAULT 0,   -- уже был в боте на момент заявки
    requested_at    INTEGER NOT NULL,
    approved_at     INTEGER,
    approve_error   TEXT,
    dm_sent_at      INTEGER,
    dm_error        TEXT,
    left_at         INTEGER
);
CREATE INDEX IF NOT EXISTS ix_channel_joins_tg ON channel_joins(tg_id);
CREATE INDEX IF NOT EXISTS ix_channel_joins_chat ON channel_joins(chat_id, requested_at);
"""
_ready = False


@asynccontextmanager
async def _db():
    global _ready
    async with aiosqlite.connect(_db_file()) as conn:
        if not _ready:
            await conn.executescript(_SCHEMA)
            await conn.commit()
            _ready = True
        yield conn


def start_tag(invite_name: str | None) -> str:
    """Метка старта бота из кнопки: chan_<имя ссылки> (только [A-Za-z0-9_], до 40 знаков)."""
    slug = re.sub(r"[^A-Za-z0-9_]", "", (invite_name or "").replace(" ", "_").replace("-", "_"))[:30]
    return f"chan_{slug}" if slug else "chan"


def welcome_kb(lang: str, invite_name: str | None) -> InlineKeyboardMarkup:
    base = (settings.bot_public_url).rstrip("/")
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t("btn_chan_open", lang=lang), url=f"{base}?start={start_tag(invite_name)}",
        style="success", icon_custom_emoji_id=ROCKET)]])


@router.chat_join_request()
async def on_join_request(req: ChatJoinRequest, bot: Bot) -> None:
    user, chat = req.from_user, req.chat
    from bot.services import antispam
    if antispam.is_banned(user.id):   # забаненный антиспамом — в канал не пускаем (ШЕФ 27.11)
        try:
            await req.decline()
        except Exception as exc:  # noqa: BLE001
            logger.warning("decline banned join %s failed: %s", user.id, exc)
        return
    now = int(time.time())
    lead = await get_lead(user.id)
    lang = (lead or {}).get("lang") or detect_lang(user.language_code)
    link = req.invite_link
    invite_name = (link.name if link else None) or None
    invite_url = link.invite_link if link else None
    async with _db() as db:
        cur = await db.execute(
            "INSERT INTO channel_joins (tg_id, chat_id, chat_title, invite_name, invite_url, lang, tg_lang_code, "
            "is_premium, was_lead, requested_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (user.id, chat.id, chat.title, invite_name, invite_url, lang, user.language_code,
             int(bool(user.is_premium)), int(lead is not None), now))
        row_id = cur.lastrowid
        await db.commit()

    approved = False
    try:
        await req.approve()
        approved = True
        upd = ("UPDATE channel_joins SET approved_at=? WHERE id=?", (int(time.time()),))
    except Exception as exc:  # noqa: BLE001 — уже принят / отозвал заявку / нет прав
        logger.warning("join approve failed tg=%s chat=%s: %s", user.id, chat.id, exc)
        upd = ("UPDATE channel_joins SET approve_error=? WHERE id=?", (str(exc)[:200],))
    async with _db() as db:
        await db.execute(upd[0], (*upd[1], row_id))
        await db.commit()
    if not approved:
        return
    # +25 Минтов за подписку — обещано в пушах «подпишись на канал» (ШЕФ 22.11); разово на лида
    if lead is not None:
        try:
            from bot.db.database import grant_channel_bonus
            from bot.services.channel_push_texts import SUBSCRIBE_BONUS_MINTS
            if await grant_channel_bonus(user.id, SUBSCRIBE_BONUS_MINTS):
                logger.info("channel bonus +%d tg=%s", SUBSCRIBE_BONUS_MINTS, user.id)
        except Exception as exc:  # noqa: BLE001 — бонус не должен ломать приём заявки
            logger.warning("channel bonus failed tg=%s: %s", user.id, exc)

    try:
        await bot.send_message(req.user_chat_id, t("chan_welcome", lang=lang),
                               reply_markup=welcome_kb(lang, invite_name))
        dm = ("UPDATE channel_joins SET dm_sent_at=? WHERE id=?", (int(time.time()),))
    except Exception as exc:  # noqa: BLE001 — закрыта личка / заблокировал бота
        logger.warning("join welcome DM failed tg=%s: %s", user.id, exc)
        dm = ("UPDATE channel_joins SET dm_error=? WHERE id=?", (str(exc)[:200],))
    async with _db() as db:
        await db.execute(dm[0], (*dm[1], row_id))
        await db.commit()
    logger.info("channel join tg=%s chat=%s (%s) link=%s was_lead=%s dm=%s",
                user.id, chat.id, chat.title, invite_name, lead is not None, "dm_sent_at" in dm[0])


_GONE = {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}


@router.chat_member(F.chat.type == "channel")
async def on_member_change(ev: ChatMemberUpdated) -> None:
    """Вышел из канала (или удалён) → left_at у последней строки этого человека в этом канале."""
    if ev.new_chat_member.status not in _GONE or ev.old_chat_member.status in _GONE:
        return
    async with _db() as db:
        await db.execute(
            "UPDATE channel_joins SET left_at=? WHERE id=(SELECT MAX(id) FROM channel_joins "
            "WHERE tg_id=? AND chat_id=?) AND left_at IS NULL",
            (int(time.time()), ev.new_chat_member.user.id, ev.chat.id))
        await db.commit()
    logger.info("channel leave tg=%s chat=%s", ev.new_chat_member.user.id, ev.chat.id)
