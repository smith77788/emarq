"""Антиспам MINT (ШЕФ 27.11: «БОТ ДОЛЖЕН БЫТЬ В БЕЗОПАСНОСТИ»).

Три слоя, один чёрный список (таблица `banned`, переживает purge лида):
1. SpamGate (OUTER, первым): забаненный → любой апдейт (сообщение/кнопка) молча дропается,
   до логов, инбокса и хендлеров. Незареганный лид прислал чужую ссылку/инвайт/@упоминание
   → автобан. Флуд (>FLOOD_MSG сообщений или >FLOOD_CB кнопок за FLOOD_WINDOW) → мут на час.
2. Кнопка «🚫 Спам» в теме инбокса → ручной бан (bot/services/inbox.py).
3. BannedSendGuard (сессия бота): любой исходящий вызов в личку забаненного → TelegramForbiddenError.
   Все пуш-циклы уже обрабатывают Forbidden как «заблочил бота» → пропуск, без правок каждого.
Мини-апки (web/oauth_app.py) проверяют бан через is_banned_sync в _init_data_user_id.
"""
from __future__ import annotations

import html
import logging
import re
import sqlite3
import time
from collections import deque
from typing import Any, Awaitable, Callable

import aiosqlite
from aiogram import BaseMiddleware, Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import TelegramMethod
from aiogram.methods.base import Response, TelegramType
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject

from bot.config import settings

logger = logging.getLogger(__name__)

FLOOD_WINDOW = 60          # сек
# Пороги по живым данным 14 дней: реальные лиды долбят reply-меню до 30 сообщений/мин и
# до 24 нажатий/мин — ниже не опускать, иначе мутим живых. Зареганных НЕ мутим вообще.
FLOOD_MSG = 40             # сообщений за окно → мут
FLOOD_CB = 60              # нажатий за окно → мут
MUTE_S = 3600              # мут на час

# Наши ссылки/упоминания — не спам (реф-текст MINT, канал, брокер, мини-апки).
# Чужие ссылки из архива (их бот, канал, домен) сюда не входят: «своими» считаются брокер,
# t.me/share и НАШИ адреса из настроек/админки (бот, канал, менеджер, веб-апп) — см. _own().
_OWN = ("binodex", "binopartner", "bdclick.app", "t.me/share")


def _own() -> tuple[str, ...]:
    from urllib.parse import urlparse

    from bot.config import settings
    extra: list[str] = []
    try:
        from bot.services.bot_links import manager_url
        mgr = manager_url()
    except Exception:  # noqa: BLE001 — до init ссылок
        mgr = ""
    for url in (settings.bot_public_url, settings.community_url, settings.support_url, mgr,
                settings.partner_ref_url, settings.platform_deposit_url):
        u = (url or "").strip().lower()
        if u.startswith(("https://t.me/", "http://t.me/")):
            extra.append(u.split("://", 1)[1].rstrip("/"))
            tail = u.rstrip("/").rsplit("/", 1)[-1]
            if tail and not tail.startswith("+"):
                extra.append(tail)
        elif u:
            host = urlparse(u).netloc
            if host:
                extra.append(host)
    host = urlparse(settings.webapp_base or "").netloc.lower()
    if host:
        extra.append(host)
    return _OWN + tuple(x for x in extra if x)
_LINK_RE = re.compile(r"(https?://\S+|www\.\S+|(?:t|telegram)\.me/\S+|tg://\S+)", re.I)

_banned: set[int] = set()
_muted: dict[int, float] = {}
_hits: dict[tuple[int, str], deque] = {}
_bot_username: str = ""


def _db_path() -> str:
    from bot.db.database import _db_file
    return str(_db_file())


_SCHEMA = ("CREATE TABLE IF NOT EXISTS banned (tg_id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, "
           "reason TEXT, by_id INTEGER, prev_status TEXT, sample TEXT)")


async def load() -> None:
    """На старте: таблица + чёрный список в память."""
    async with aiosqlite.connect(_db_path()) as db:
        await db.execute(_SCHEMA)
        await db.commit()
        async with db.execute("SELECT tg_id FROM banned") as cur:
            _banned.update(int(r[0]) for r in await cur.fetchall())
    logger.info("antispam: %d banned loaded", len(_banned))


def is_banned(uid: int) -> bool:
    return uid in _banned


def is_banned_sync(uid: int | None) -> bool:
    """Для отдельного процесса мини-апок (oauth_app): читает таблицу напрямую."""
    if not uid:
        return False
    try:
        c = sqlite3.connect(f"file:{_db_path()}?mode=ro", uri=True, timeout=2)
        try:
            return c.execute("SELECT 1 FROM banned WHERE tg_id=?", (int(uid),)).fetchone() is not None
        finally:
            c.close()
    except sqlite3.Error:   # таблицы ещё нет / БД занята — не ломаем мини-апку
        return False


def _is_staff(uid: int, username: str | None) -> bool:
    return uid in settings.admin_ids or (username or "").lower() in settings.support_names


async def ban(uid: int, reason: str, by_id: int = 0, sample: str = "") -> bool:
    """Бан: в таблицу + память; лид → status='bot' (все пуш-выборки его исключают).
    False — если уже был забанен или это админ/саппорт."""
    from bot.admin_access import allowed
    if uid in _banned or uid in settings.admin_ids or await allowed(uid):
        return False
    async with aiosqlite.connect(_db_path()) as db:
        async with db.execute("SELECT status FROM leads WHERE tg_id=?", (uid,)) as cur:
            row = await cur.fetchone()
        prev = row[0] if row else None
        await db.execute("INSERT OR REPLACE INTO banned (tg_id, ts, reason, by_id, prev_status, sample) "
                         "VALUES (?,?,?,?,?,?)", (uid, int(time.time()), reason, by_id, prev, sample[:300]))
        await db.execute("UPDATE leads SET status='bot' WHERE tg_id=?", (uid,))
        await db.commit()
    _banned.add(uid)
    logger.warning("antispam: BAN %s reason=%s by=%s", uid, reason, by_id)
    return True


async def unban(uid: int) -> bool:
    async with aiosqlite.connect(_db_path()) as db:
        async with db.execute("SELECT prev_status FROM banned WHERE tg_id=?", (uid,)) as cur:
            row = await cur.fetchone()
        if not row:
            _banned.discard(uid)
            return False
        await db.execute("DELETE FROM banned WHERE tg_id=?", (uid,))
        await db.execute("UPDATE leads SET status=? WHERE tg_id=? AND status='bot'", (row[0], uid))
        await db.commit()
    _banned.discard(uid)
    _muted.pop(uid, None)
    logger.warning("antispam: UNBAN %s", uid)
    return True


def unban_kb(uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ Разбанить", callback_data=f"ibx:unban:{uid}")]])


async def notify(bot: Bot, text: str, uid: int | None = None) -> None:
    """Запись в General инбокса (или ШЕФУ в личку, если инбокс не привязан)."""
    from bot.services import inbox
    target = inbox.chat_id() if inbox.is_bound() else (settings.admin_ids[0] if settings.admin_ids else 0)
    if not target:
        return
    try:
        await bot.send_message(target, text, reply_markup=unban_kb(uid) if uid else None,
                               disable_web_page_preview=True)
    except Exception as exc:  # noqa: BLE001 — алерт не должен ломать гейт
        logger.warning("antispam notify failed: %s", exc)


def _foreign_links(msg: Message) -> list[str]:
    """Чужие ссылки/инвайты/@упоминания в тексте или подписи (наши — в белом списке)."""
    text = msg.text or msg.caption or ""
    ents = (msg.entities or []) + (msg.caption_entities or [])
    found: list[str] = []
    for e in ents:
        if e.type == "text_link" and e.url:
            found.append(e.url)
        elif e.type in ("url", "mention"):
            found.append(e.extract_from(text))
    found += _LINK_RE.findall(text)
    if msg.reply_markup and getattr(msg.reply_markup, "inline_keyboard", None):  # пересланная реклама с кнопками
        found += [b.url for row in msg.reply_markup.inline_keyboard for b in row if b.url]
    own = _own() + ((_bot_username,) if _bot_username else ()) + tuple(settings.support_names)
    out = []
    for f in found:
        low = f.lower()
        if any(o and o in low for o in own):
            continue
        out.append(f)
    return out


def _flooding(uid: int, kind: str, limit: int) -> bool:
    now = time.monotonic()
    q = _hits.setdefault((uid, kind), deque())
    q.append(now)
    while q and now - q[0] > FLOOD_WINDOW:
        q.popleft()
    return len(q) > limit


async def _registered(uid: int) -> bool:
    from bot.db.database import get_lead
    lead = await get_lead(uid)
    return bool(lead and (lead.get("access_token_enc") or lead.get("email")))


async def _lead_line(uid: int) -> str:
    from bot.db.database import get_lead
    lead = await get_lead(uid) or {}
    return (f"<code>{uid}</code> · {html.escape(str(lead.get('first_name') or '—'))} · "
            f"{lead.get('country') or '—'} · src <code>{html.escape(str(lead.get('src') or '—'))}</code>")


class SpamGate(BaseMiddleware):
    """OUTER-мидлварь для message и callback_query. Регистрировать ПЕРВОЙ."""

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: dict[str, Any]) -> Any:
        global _bot_username
        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)
        if isinstance(event, Message) and event.chat.type != "private":
            return await handler(event, data)   # группа-инбокс / каналы — не наша зона
        uid = user.id
        from bot.admin_access import allowed
        if _is_staff(uid, user.username) or await allowed(uid):
            return await handler(event, data)
        if uid in _banned:
            if isinstance(event, CallbackQuery):
                try:
                    await event.answer()
                except Exception:  # noqa: BLE001
                    pass
            return None
        now = time.time()
        if _muted.get(uid, 0) > now:
            return None
        _muted.pop(uid, None)

        is_msg = isinstance(event, Message)
        if (_flooding(uid, "m" if is_msg else "c", FLOOD_MSG if is_msg else FLOOD_CB)
                and not await _registered(uid)):
            _muted[uid] = now + MUTE_S
            _hits.pop((uid, "m" if is_msg else "c"), None)
            logger.warning("antispam: FLOOD mute %s (%s)", uid, "msg" if is_msg else "cb")
            bot = data.get("bot") or event.bot
            await notify(bot, f"🔇 <b>Антифлуд: мут на 1 час</b>\n{await _lead_line(uid)}\n"
                              f"Больше {FLOOD_MSG if is_msg else FLOOD_CB} "
                              f"{'сообщений' if is_msg else 'нажатий'} за минуту")
            return None

        if is_msg:
            bot = data.get("bot") or event.bot
            if not _bot_username:
                try:
                    _bot_username = ((await bot.me()).username or "").lower()
                except Exception:  # noqa: BLE001
                    pass
            links = _foreign_links(event)
            if links and not await _registered(uid):
                sample = (event.text or event.caption or "")[:300]
                if await ban(uid, "auto:link", 0, sample):
                    await notify(bot, f"🚫 <b>Автобан: спам-ссылка от незареганного</b>\n{await _lead_line(uid)}\n"
                                      f"<blockquote>{html.escape(sample[:500] or ', '.join(links)[:500])}</blockquote>",
                                 uid)
                return None
        return await handler(event, data)


class BannedSendGuard(BaseRequestMiddleware):
    """Сессия бота: исходящее в личку забаненного не уходит (Forbidden → пуш-циклы его пропускают)."""

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        cid = getattr(method, "chat_id", None)
        if isinstance(cid, int) and cid > 0 and cid in _banned:
            raise TelegramForbiddenError(method=method, message="Forbidden: lead is banned (antispam)")
        return await make_request(bot, method)
