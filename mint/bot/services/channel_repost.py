"""Репост из канала-источника в НАШ канал (ШЕФ 09.12): «пересылаю туда посты — бот шлёт их к нам».

Как устроено:
* Откуда (ШЕФ 09.12: админство в канале не обязательно):
  - проще всего — владелец/админ бота пересылает пост боту в ЛИЧКУ (бот отвечает «✅ в канале»);
  - или группа-источник (CHANNEL_REPOST_SOURCE), где бот — обычный участник (privacy mode
    в @BotFather выключен, иначе бот не видит сообщения группы);
  - или канал-источник (CHANNEL_REPOST_SOURCE), где бот — админ: только так приходит ``channel_post``.
  - или ПУБЛИЧНЫЙ канал-референс (CHANNEL_REPOST_SOURCE=@ник или https://t.me/ник), где бот НЕ админ:
    его веб-ленту t.me/s/<ник> раз в минуту читает ``channel_watch`` (ШЕФ 10.12).
* Каждый новый пост копируется в наш канал (тот же адрес, что у автопостов): текст, фото,
  видео, gif, документ, альбом, url-кнопки. Форматирование сохраняется.
* Ссылки и @-упоминания меняются на наши: сначала явные замены CHANNEL_REPOST_REPLACE
  («чужое=>наше;…»), затем правила по умолчанию — партнёрские ссылки брокера → PARTNER_REF_URL,
  ссылки на чужих ботов → наш бот, остальные t.me (личка трейдера, их канал) → наш менеджер,
  а если его нет — наш канал. Кнопку без нашей замены не публикуем.
* Под каждым репостом — «Trader: <имя/канал>» и строка о риске (ШЕФ выбрал репост с подписью:
  чужие результаты не выдаются за наши). Имя — из пересылки или CHANNEL_REPOST_SOURCE_NAME.
* Ссылки, нарисованные НА картинке/видео, заменить нельзя — там остаётся оригинал.

Выключено по умолчанию: CHANNEL_REPOST_ENABLED или тумблер «Репост из канала-источника»;
стоп-кран глушит и его.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from typing import Any

from aiogram import Bot, F, Router
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, InputMediaAnimation, InputMediaDocument,
                           InputMediaPhoto, InputMediaVideo, Message)

from bot.config import settings
from bot.services.track_url import with_ref
from bot.services.background import spawn

logger = logging.getLogger(__name__)
router = Router(name="channel_repost")

CAPTION_MAX = 1024
ALBUM_WAIT_S = 2.0
RISK = {"ru": "<i>Торговля связана с риском.</i>", "en": "<i>Trading involves risk.</i>"}
SOURCE = {"ru": "Trader", "en": "Trader"}   # ШЕФ 09.12: подпись «Trader: <имя>» — чьи это сделки

_URL = re.compile(r"(?:https?://|tg://)[^\s<>\"']+|(?<![\w/@.])(?:t|telegram)\.me/[^\s<>\"']+", re.I)
_MENTION = re.compile(r"(?<![\w/])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
_BROKER_REF = ("bdclick", "binopartner", "binodex.app/?r=", "binodex.app?r=", "/smart/")
_TME_CHAN = re.compile(r"^(?:https?://)?(?:t|telegram)\.me/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})/?$", re.I)
_albums: dict[str, list[Message]] = {}


def enabled() -> bool:
    return bool(settings.channel_repost_enabled)


def lang() -> str:
    return "ru" if (settings.channel_posts_lang or "").lower().startswith("ru") else "en"


def _parse_chat(raw: str) -> int | str | None:
    raw = (raw or "").strip()
    if raw.lstrip("-").isdigit():
        return int(raw)
    if raw.startswith("@") and len(raw) > 4:
        return raw.lower()
    m = _TME_CHAN.match(raw)                          # https://t.me/<ник> — так ссылку копируют чаще всего
    return f"@{m.group(1).lower()}" if m else None


def is_source(chat) -> bool:
    src = _parse_chat(settings.channel_repost_source)
    if src is None or chat is None:
        return False
    if isinstance(src, int):
        return chat.id == src
    return f"@{(getattr(chat, 'username', None) or '').lower()}" == src


def target():
    from bot.autopilot import channel
    return channel.channel_id()


# ─────────────────────────── link replacement ───────────────────────────

def explicit_map() -> list[tuple[str, str]]:
    out = []
    for part in (settings.channel_repost_replace or "").split(";"):
        old, sep, new = part.partition("=>")
        if sep and old.strip() and new.strip():
            out.append((old.strip(), new.strip()))
    return sorted(out, key=lambda p: -len(p[0]))     # длинные первыми: «t.me/x?start=1» раньше «t.me/x»


def _tg_nick(url: str) -> str:
    m = re.match(r"^(?:https?://)?(?:t|telegram)\.me/([A-Za-z][A-Za-z0-9_]{3,31})", url, re.I)
    return m.group(1).lower() if m else ""


def _ours() -> dict[str, str]:
    from bot.services.bot_links import manager_url
    bot_url = (settings.bot_public_url or "").rstrip("/")
    try:
        mgr = manager_url()
    except Exception:  # noqa: BLE001 — ссылки ещё не загружены
        mgr = ""
    return {"bot": bot_url, "ref": with_ref(settings.partner_ref_url or ""), "manager": mgr,
            "channel": settings.community_url or ""}


def _is_ours(url: str, ours: dict[str, str]) -> bool:
    low = url.lower().rstrip("/")
    return any(v and (low == v.lower().rstrip("/") or low.startswith(v.lower().rstrip("/") + "?"))
               for v in ours.values())


def replace_url(url: str) -> str | None:
    """Чужая ссылка → наша. None — нашей замены нет (кнопку такую не публикуем)."""
    ours = _ours()
    if _is_ours(url, ours):
        return url
    for old, new in explicit_map():
        if old.lower() in url.lower():
            return new
    low = url.lower()
    nick = _tg_nick(url)
    if nick.endswith("bot"):                          # чужой бот (в т.ч. binodex_bot с их рефкой) → наш бот
        return f"{ours['bot']}?start=channel" if ours["bot"] else None
    if any(k in low for k in _BROKER_REF) or "binodex" in low:
        return ours["ref"] or None
    if nick or low.startswith(("https://t.me/", "http://t.me/", "t.me/", "tg://")):
        return ours["manager"] or ours["channel"] or None
    return None                                       # прочие сайты чужие — не пропускаем


def replace_mention(nick: str) -> str | None:
    for old, new in explicit_map():
        if old.lstrip("@").lower() == nick.lower():
            return new if new.startswith("@") else f"@{_tg_nick(new)}" if _tg_nick(new) else None
    ours = _ours()
    if nick.lower().endswith("bot"):
        mine = _tg_nick(ours["bot"])
        return f"@{mine}" if mine else None
    mine = _tg_nick(ours["manager"]) or _tg_nick(ours["channel"])
    return f"@{mine}" if mine else None


def rewrite_html(text: str) -> str:
    """HTML-текст поста: href-ы, голые ссылки и @-упоминания → наши. Без замены — ссылка убирается."""
    def href(m: re.Match) -> str:
        new = replace_url(html.unescape(m.group(2)))
        return f'{m.group(1)}{html.escape(new, quote=True)}{m.group(3)}' if new else m.group(1) + "#" + m.group(3)

    text = re.sub(r'(<a href=")([^"]*)(")', href, text)
    # голые ссылки вне тегов
    parts = re.split(r"(<[^>]+>)", text)
    for i, part in enumerate(parts):
        if part.startswith("<"):
            continue
        part = _URL.sub(lambda m: html.escape(replace_url(html.unescape(m.group(0))) or "", quote=False), part)
        part = _MENTION.sub(lambda m: replace_mention(m.group(1)) or "", part)
        parts[i] = part
    text = "".join(parts)
    return re.sub(r'<a href="#">(.*?)</a>', r"\1", text, flags=re.S)


def rewrite_kb(kb: InlineKeyboardMarkup | None) -> InlineKeyboardMarkup | None:
    if kb is None:
        return None
    rows = []
    for row in kb.inline_keyboard:
        out = []
        for b in row:
            if not b.url:
                continue                                  # callback-кнопки чужого бота у нас не работают
            new = replace_url(b.url)
            if new:
                out.append(InlineKeyboardButton(text=b.text, url=new, style=getattr(b, "style", None)))
        if out:
            rows.append(out)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def footer(msg: Message) -> str:
    origin = getattr(msg, "forward_origin", None)
    name = ""
    if origin is not None:
        chat = getattr(origin, "chat", None) or getattr(origin, "sender_chat", None)
        name = getattr(chat, "title", "") or getattr(origin, "sender_user_name", "") or ""
        user = getattr(origin, "sender_user", None)
        if not name and user is not None:
            name = user.full_name
    return footer_for(name)


def footer_for(name: str) -> str:
    name = settings.channel_repost_source_name or name or ("канал-партнёр" if lang() == "ru" else "partner channel")
    lg = lang()
    return f"\n\n<i>{SOURCE[lg]}: {html.escape(name)}</i>\n{RISK[lg]}"


def _body(msg: Message) -> str:
    raw = msg.html_text if (msg.text or msg.caption) else ""
    return rewrite_html(raw)


# ─────────────────────────── sending ───────────────────────────

async def _send_one(bot: Bot, chat, msg: Message) -> None:
    body = _body(msg) + footer(msg)
    kb = rewrite_kb(msg.reply_markup)
    media = (("photo", msg.photo[-1].file_id) if msg.photo else ("video", msg.video.file_id) if msg.video
             else ("animation", msg.animation.file_id) if msg.animation
             else ("document", msg.document.file_id) if msg.document else (None, None))
    kind, fid = media
    if kind is None:
        if not msg.text:
            return                                        # стикеры, опросы и т.п. не переносим
        await bot.send_message(chat, body, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
        return
    send = {"photo": bot.send_photo, "video": bot.send_video, "animation": bot.send_animation,
            "document": bot.send_document}[kind]
    if len(body) <= CAPTION_MAX:
        await send(chat, fid, caption=body, parse_mode="HTML", reply_markup=kb)
    else:                                                 # длинная подпись: медиа, затем текст с кнопками
        await send(chat, fid)
        await bot.send_message(chat, body, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)


def _input_media(msg: Message, caption: str | None) -> Any:
    kw: dict[str, Any] = {"caption": caption, "parse_mode": "HTML"} if caption else {}
    if msg.photo:
        return InputMediaPhoto(media=msg.photo[-1].file_id, **kw)
    if msg.video:
        return InputMediaVideo(media=msg.video.file_id, **kw)
    if msg.animation:
        return InputMediaAnimation(media=msg.animation.file_id, **kw)
    if msg.document:
        return InputMediaDocument(media=msg.document.file_id, **kw)
    return None


async def _send_album(bot: Bot, chat, msgs: list[Message]) -> None:
    msgs = sorted(msgs, key=lambda m: m.message_id)
    with_text = next((m for m in msgs if m.caption), None)
    body = (_body(with_text) if with_text else "") + footer(msgs[0])
    caption = body if len(body) <= CAPTION_MAX else None
    items = [x for x in (_input_media(m, caption if i == 0 else None) for i, m in enumerate(msgs)) if x is not None]
    if not items:
        return
    await bot.send_media_group(chat, items)
    if caption is None:
        await bot.send_message(chat, body, parse_mode="HTML", disable_web_page_preview=True)


async def _flush_album(bot: Bot, chat, group: str) -> None:
    await asyncio.sleep(ALBUM_WAIT_S)
    msgs = _albums.pop(group, [])
    try:
        await _send_album(bot, chat, msgs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("channel repost album %s failed: %s", group, exc)


async def handle(msg: Message, bot: Bot) -> str:
    """Один пост источника → наш канал. Возвращает posted / album / off / skipped / failed."""
    from bot.services import runtime_flags
    if not enabled() or runtime_flags.pushes_halted():
        return "off"
    chat = target()
    if chat is None:
        logger.warning("channel repost: our channel is not set (CHANNEL_ID / COMMUNITY_URL)")
        return "off"
    if msg.media_group_id:
        key = str(msg.media_group_id)
        first = key not in _albums
        _albums.setdefault(key, []).append(msg)
        if first:
            spawn(_flush_album(bot, chat, key))
        return "album"
    try:
        await _send_one(bot, chat, msg)
    except Exception as exc:  # noqa: BLE001 — один пост не роняет обработчик
        logger.warning("channel repost %s failed: %s", msg.message_id, exc)
        return "failed"
    logger.info("channel repost %s → %s", msg.message_id, chat)
    return "posted"


@router.channel_post()
async def on_source_post(msg: Message, bot: Bot) -> None:
    if is_source(msg.chat):
        res = await handle(msg, bot)
        nick = (getattr(msg.chat, "username", None) or "").lower()
        if nick and res in ("posted", "album"):           # автозабор из веб-ленты этот пост уже не повторит
            from bot.services import channel_watch
            await channel_watch.mark_seen(nick, msg.message_id)


def _from_source_group(msg: Message) -> bool:
    return is_source(msg.chat)


async def _admin_forward(msg: Message) -> bool:
    """Пересылка админа. Пост КАНАЛА берём и при выключенном репосте — чтобы ответить, что выключено,
    а не молчать (раньше пересылка тихо уходила в обычный сценарий бота)."""
    if msg.from_user is None or msg.forward_origin is None:
        return False
    if not enabled() and getattr(msg.forward_origin, "type", None) != "channel":
        return False
    from bot.admin_access import allowed
    return await allowed(msg.from_user.id)


@router.message(F.chat.type.in_({"group", "supergroup"}), _from_source_group)
async def on_source_group(msg: Message, bot: Bot) -> None:
    """Группа-источник: бот — обычный участник, берём каждое сообщение группы."""
    await handle(msg, bot)


NOTE = {"posted": "✅ Опубликовано в канале",
        "off": "⏸ Репост выключен: включи «Репост из канала-источника» в Администрировании → Тумблеры "
               "(и проверь стоп-кран), а также задай наш канал (CHANNEL_ID)",
        "failed": "⚠️ Не удалось опубликовать — проверь, что бот админ нашего канала"}


@router.message(F.chat.type == "private", _admin_forward)
async def on_forward_to_bot(msg: Message, bot: Bot) -> None:
    """Админ бота пересылает пост в личку → в наш канал. Чужие пересылки сюда не попадают."""
    res = await handle(msg, bot)
    if res == "album":
        if msg.caption:                                    # одно подтверждение на альбом
            await msg.answer("✅ Альбом уйдёт в канал через пару секунд")
    elif res in NOTE:
        await msg.answer(NOTE[res])
