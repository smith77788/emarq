"""Автозабор постов из ПУБЛИЧНОГО канала-референса без админства бота (ШЕФ 10.12: «так и не начали работать»).

Почему так: Bot API присылает ``channel_post`` только из каналов, где бот — админ. В чужом канале
(референс) бот админом не будет, поэтому репост «сам» не срабатывал никогда. У публичного канала
есть открытая веб-лента ``https://t.me/s/<ник>`` — её читаем раз в минуту, новые посты отдаём в тот же
репост (наши ссылки, подпись «Trader», строка о риске).

* Источник — CHANNEL_REPOST_SOURCE = ``@ник`` или ``https://t.me/ник`` (канал должен быть публичным).
* Первый запуск только запоминает последний пост: старую ленту в наш канал не вываливаем.
* Номер последнего поста хранится в БД — рестарт/деплой не дублирует посты.
* Если бот всё-таки админ источника, пост придёт и как ``channel_post``; номер общий, дубля не будет.
* Ограничения веб-ленты: кастомные (premium) эмодзи приходят обычными, видео больше ~20 МБ лента
  не отдаёт — тогда уходит его превью-кадр.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser

from aiogram import Bot
from aiogram.types import (BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
                           InputMediaVideo)

from bot.config import settings
from bot.services import channel_repost as cr

logger = logging.getLogger(__name__)

POLL_S = 60
MAX_PER_TICK = 5
MAX_MEDIA_BYTES = 20 * 1024 * 1024
MAX_ATTEMPTS = 3
FEED = "https://t.me/s/{name}"
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
_BG_URL = re.compile(r"background-image:\s*url\(['\"]?([^'\")]+)")
_attempts: dict[tuple[str, int], int] = {}

SCHEMA = """CREATE TABLE IF NOT EXISTS channel_repost_seen(
 source TEXT PRIMARY KEY, last_id INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""


# ─────────────────────────── источник ───────────────────────────

def source_name() -> str | None:
    """Ник публичного канала-источника (без @, в нижнем регистре) или None."""
    src = cr._parse_chat(settings.channel_repost_source)
    return src[1:] if isinstance(src, str) else None


# ─────────────────────────── хранилище ───────────────────────────

async def last_seen(name: str) -> int | None:
    from bot.editor.store import connection
    async with connection() as db:
        await db.execute(SCHEMA)
        row = await (await db.execute("SELECT last_id FROM channel_repost_seen WHERE source=?", (name,))).fetchone()
    return int(row["last_id"]) if row else None


async def mark_seen(name: str, post_id: int) -> None:
    """Запомнить пост (только вперёд: меньший номер не откатывает уже виденный)."""
    from bot.editor.store import connection
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.execute("INSERT INTO channel_repost_seen(source,last_id,updated_at) VALUES(?,?,?) "
                         "ON CONFLICT(source) DO UPDATE SET last_id=MAX(last_id,excluded.last_id),"
                         "updated_at=excluded.updated_at", (name, int(post_id), int(time.time())))
        await db.commit()


# ─────────────────────────── разбор веб-ленты ───────────────────────────

@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list = field(default_factory=list)   # _Node | str

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def walk(self):
        yield self
        for c in self.children:
            if isinstance(c, _Node):
                yield from c.walk()

    def find_all(self, cls: str, tag: str | None = None) -> list["_Node"]:
        return [n for n in self.walk() if cls in n.classes and (tag is None or n.tag == tag)]

    def find(self, cls: str, tag: str | None = None) -> "_Node | None":
        return next(iter(self.find_all(cls, tag)), None)

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)


_VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "base", "col", "embed", "track"}


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, {k: (v or "") for k, v in attrs})
        self._stack[-1].children.append(node)
        if tag not in _VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._stack[-1].children.append(_Node(tag, {k: (v or "") for k, v in attrs}))

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, 0, -1):      # терпим незакрытые теги
            if self._stack[i].tag == tag:
                del self._stack[i:]
                return

    def handle_data(self, data):
        self._stack[-1].children.append(data)


_TAGS = {"b": "b", "strong": "b", "i": "i", "em": "i", "u": "u", "ins": "u", "s": "s", "strike": "s",
         "del": "s", "code": "code", "pre": "pre", "blockquote": "blockquote"}


def to_tg_html(node: _Node) -> str:
    """Текст поста из веб-ленты → HTML, который принимает Telegram."""
    out: list[str] = []
    for c in node.children:
        if isinstance(c, str):
            out.append(html.escape(c, quote=False))
            continue
        cls = c.classes
        if c.tag == "br":
            out.append("\n")
        elif "emoji" in cls or c.tag == "tg-emoji":      # картинка-эмодзи: внутри сам символ
            out.append(html.escape(c.text(), quote=False))
        elif c.tag == "a" and c.attrs.get("href"):
            out.append(f'<a href="{html.escape(c.attrs["href"], quote=True)}">{to_tg_html(c)}</a>')
        elif "tg-spoiler" in cls:
            out.append(f"<tg-spoiler>{to_tg_html(c)}</tg-spoiler>")
        elif c.tag in _TAGS:
            t = _TAGS[c.tag]
            out.append(f"<{t}>{to_tg_html(c)}</{t}>")
        else:
            out.append(to_tg_html(c))
    return "".join(out).strip()


@dataclass
class Post:
    id: int
    html: str                                   # HTML поста (ещё с чужими ссылками)
    media: list[tuple[str, str]]                # [("photo"|"video", url)]
    buttons: list[list[tuple[str, str]]]        # [[(текст, url)]]
    owner: str


def _bg(node: _Node) -> str | None:
    m = _BG_URL.search(node.attrs.get("style", ""))
    return m.group(1) if m else None


def parse_feed(page: str, name: str) -> list[Post]:
    tree = _Tree()
    tree.feed(page)
    posts: list[Post] = []
    for w in tree.root.find_all("tgme_widget_message"):
        ref = w.attrs.get("data-post", "")
        chan, _, num = ref.rpartition("/")
        if chan.lower() != name or not num.isdigit() or "service_message" in w.classes:
            continue
        text_node = next((n for n in w.find_all("js-message_text")
                          if "tgme_widget_message_text" in n.classes), None)
        media: list[tuple[str, str]] = []
        for n in w.walk():
            if "tgme_widget_message_photo_wrap" in n.classes and _bg(n):
                media.append(("photo", _bg(n)))
            elif "tgme_widget_message_video_player" in n.classes:
                video = n.find("tgme_widget_message_video", "video")
                thumb = n.find("tgme_widget_message_video_thumb")
                if video is not None and video.attrs.get("src"):
                    media.append(("video", video.attrs["src"]))
                elif thumb is not None and _bg(thumb):
                    media.append(("photo", _bg(thumb)))          # видео слишком большое для ленты
        buttons = []
        for row in w.find_all("tgme_widget_message_inline_row"):
            got = [(b.text().strip(), b.attrs["href"]) for b in row.find_all("tgme_widget_message_inline_button")
                   if b.attrs.get("href", "").startswith(("http://", "https://", "tg://"))]
            if got:
                buttons.append(got)
        owner = w.find("tgme_widget_message_owner_name")
        posts.append(Post(id=int(num), html=to_tg_html(text_node) if text_node else "", media=media,
                          buttons=buttons, owner=owner.text().strip() if owner else ""))
    return sorted(posts, key=lambda p: p.id)


# ─────────────────────────── публикация ───────────────────────────

async def _download(session, url: str) -> bytes:
    async with session.get(url) as resp:
        resp.raise_for_status()
        if int(resp.headers.get("Content-Length") or 0) > MAX_MEDIA_BYTES:
            raise ValueError("media too big")
        data = await resp.content.read(MAX_MEDIA_BYTES + 1)
    if len(data) > MAX_MEDIA_BYTES:
        raise ValueError("media too big")
    return data


def _keyboard(post: Post) -> InlineKeyboardMarkup | None:
    if not post.buttons:
        return None
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t or "Open", url=u) for t, u in row]
                                               for row in post.buttons])
    return cr.rewrite_kb(kb)


async def publish(bot: Bot, chat, post: Post, session) -> bool:
    """Пост ленты → наш канал. False — переносить нечего (пустой пост, стикер, опрос…)."""
    body = cr.rewrite_html(post.html) if post.html else ""
    body += cr.footer_for(post.owner)
    kb = _keyboard(post)
    files = []
    for i, (kind, url) in enumerate(post.media[:10]):
        ext = "mp4" if kind == "video" else "jpg"
        files.append((kind, BufferedInputFile(await _download(session, url), filename=f"{post.id}_{i}.{ext}")))
    if not files:
        if not post.html:
            return False
        await bot.send_message(chat, body, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
        return True
    fits = len(body) <= cr.CAPTION_MAX
    if len(files) == 1:
        kind, f = files[0]
        send = bot.send_video if kind == "video" else bot.send_photo
        if fits:
            await send(chat, f, caption=body, parse_mode="HTML", reply_markup=kb)
            return True
        await send(chat, f)
    else:
        cap = {"caption": body, "parse_mode": "HTML"} if fits and kb is None else {}
        items = [(InputMediaVideo if k == "video" else InputMediaPhoto)(media=f, **(cap if i == 0 else {}))
                 for i, (k, f) in enumerate(files)]
        await bot.send_media_group(chat, items)
        if cap:
            return True
    # длинная подпись или альбом с кнопками (альбому кнопки не прикрепить) — текст отдельным сообщением
    await bot.send_message(chat, body, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    return True


async def tick(bot: Bot) -> int:
    """Один проход: забрать ленту, опубликовать новые посты. Возвращает число опубликованных."""
    import aiohttp
    name = source_name()
    if not cr.enabled() or not name:
        return 0
    chat = cr.target()
    if chat is None:
        logger.warning("channel watch: our channel is not set (CHANNEL_ID / COMMUNITY_URL)")
        return 0
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": _UA}) as session:
        async with session.get(FEED.format(name=name)) as resp:
            resp.raise_for_status()
            page = await resp.text()
        posts = parse_feed(page, name)
        if not posts:
            logger.warning("channel watch: no posts in t.me/s/%s (channel private or preview disabled?)", name)
            return 0
        last = await last_seen(name)
        if last is None:                                  # первый запуск: только точка отсчёта
            await mark_seen(name, posts[-1].id)
            logger.info("channel watch: started on @%s from post %s", name, posts[-1].id)
            return 0
        done = 0
        for post in [p for p in posts if p.id > last][:MAX_PER_TICK]:
            key = (name, post.id)
            try:
                if await publish(bot, chat, post, session):
                    done += 1
                    logger.info("channel watch: @%s/%s → %s", name, post.id, chat)
            except Exception as exc:  # noqa: BLE001 — один пост не роняет цикл
                _attempts[key] = _attempts.get(key, 0) + 1
                logger.warning("channel watch: @%s/%s failed (%s/%s): %s", name, post.id, _attempts[key],
                               MAX_ATTEMPTS, exc)
                if _attempts[key] < MAX_ATTEMPTS:
                    break                                 # повторим со следующим тиком, порядок постов сохраняем
            _attempts.pop(key, None)
            await mark_seen(name, post.id)
        return done


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(tick, bot)        # стоп-кран из админки глушит и автозабор
        except Exception as exc:  # noqa: BLE001 — сеть/разметка не роняют цикл
            logger.warning("channel watch tick failed: %s", exc)
        await asyncio.sleep(POLL_S)
