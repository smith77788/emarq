"""Rich Messages (Bot API 10.x): таблицы, <details>, фото внутри одного пузыря.

aiogram 3.28 этих методов не знает → прямые вызовы Bot API через httpx.
  • send_rich(chat, html, markup=, effect=, photo=) → message_id | None
  • edit_rich(chat, mid, html, markup=)
Формат — «Rich HTML style» (core.telegram.org/bots/api#rich-message-formatting-options):
<p>, <table bordered striped>, <td colspan align>, <details><summary>, <blockquote>,
<tg-emoji emoji-id>, <img src="tg://photo?id=...">.
Если Telegram отверг rich — шлём тот же смысл обычным HTML-текстом (лид не теряет шаг).
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx
from aiogram.types import InlineKeyboardMarkup

from bot.config import settings

logger = logging.getLogger("binodex.rich")
# httpx на INFO пишет полный URL запроса — а в нём токен бота. Никогда не светим его в журнал.
logging.getLogger("httpx").setLevel(logging.WARNING)

_TIMEOUT = httpx.Timeout(30.0)
_client: httpx.AsyncClient | None = None


def _api(method: str) -> str:
    from bot.config import TG_API_BASE
    base = TG_API_BASE or "https://api.telegram.org"
    return f"{base}/bot{settings.telegram_bot_token}/{method}"


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=_TIMEOUT)
    return _client


def _markup(markup: InlineKeyboardMarkup | None) -> dict[str, Any] | None:
    return markup.model_dump(mode="json", exclude_none=True) if markup else None


_BLOCK_BREAK = re.compile(r"</(p|tr|table|details|summary|blockquote|aside|h\d)>|<br\s*/?>", re.I)
_CELL = re.compile(r"</t[dh]>\s*<t[dh][^>]*>", re.I)


def to_plain_html(rich_html: str) -> str:
    """Rich → обычный Telegram-HTML (фолбэк): ячейки через « · », строки — переносом."""
    s = _CELL.sub("  ·  ", rich_html)
    s = _BLOCK_BREAK.sub("\n", s)
    s = re.sub(r"<(img|video)[^>]*>", "", s)
    s = re.sub(r"<(?!/?(b|i|u|s|code|pre|blockquote|tg-emoji)\b)[^>]+>", "", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


async def _call(method: str, payload: dict[str, Any],
                files: dict[str, tuple[str, bytes, str]] | None = None) -> dict[str, Any] | None:
    try:
        if files:
            data = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))
                    for k, v in payload.items() if v is not None}
            r = await _http().post(_api(method), data=data, files=files)
        else:
            r = await _http().post(_api(method), json={k: v for k, v in payload.items() if v is not None})
        body = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("%s transport failed: %s", method, exc)
        return None
    if not body.get("ok"):
        desc = str(body.get("description", ""))
        if "message is not modified" not in desc:
            logger.warning("%s rejected: %s", method, desc[:300])
        return None
    return body.get("result")


async def send_rich(chat_id: int, html: str, *, markup: InlineKeyboardMarkup | None = None,
                    effect: str | None = None, photo: str | Path | None = None,
                    video: str | Path | None = None) -> int | None:
    """Отправить rich-сообщение. photo/video — локальный файл, встаёт блоком в начало пузыря."""
    rich: dict[str, Any] = {"html": html}
    files = None
    if video:
        rich["html"] = '<video src="tg://video?id=vid"/>' + html
        rich["media"] = [{"id": "vid", "media": {"type": "video", "media": "attach://vid"}}]
        files = {"vid": (Path(video).name, Path(video).read_bytes(), "video/mp4")}
    elif photo:
        rich["html"] = '<img src="tg://photo?id=pic"/>' + html
        rich["media"] = [{"id": "pic", "media": {"type": "photo", "media": "attach://pic"}}]
        files = {"pic": (Path(photo).name, Path(photo).read_bytes(), "image/jpeg")}
    payload = {"chat_id": chat_id, "rich_message": rich, "reply_markup": _markup(markup),
               "message_effect_id": effect}
    res = await _call("sendRichMessage", payload, files)
    if res is None and effect:  # эффект мог не пройти — пробуем без него
        payload["message_effect_id"] = None
        res = await _call("sendRichMessage", payload, files)
    if res is not None:
        return int(res["message_id"])
    # фолбэк: обычный HTML, чтобы лид не застрял
    plain = to_plain_html(html)
    if video:
        files2 = {"video": (Path(video).name, Path(video).read_bytes(), "video/mp4")}
        res = await _call("sendVideo", {"chat_id": chat_id, "caption": plain[:1024], "parse_mode": "HTML",
                                        "reply_markup": _markup(markup)}, files2)
    elif photo:
        files2 = {"photo": (Path(photo).name, Path(photo).read_bytes(), "image/jpeg")}
        res = await _call("sendPhoto", {"chat_id": chat_id, "caption": plain[:1024], "parse_mode": "HTML",
                                        "reply_markup": _markup(markup)}, files2)
    else:
        res = await _call("sendMessage", {"chat_id": chat_id, "text": plain, "parse_mode": "HTML",
                                          "reply_markup": _markup(markup)})
    return int(res["message_id"]) if res else None


async def edit_rich(chat_id: int, message_id: int, html: str, *,
                    markup: InlineKeyboardMarkup | None = None) -> bool:
    res = await _call("editMessageText", {"chat_id": chat_id, "message_id": message_id,
                                          "rich_message": {"html": html}, "reply_markup": _markup(markup)})
    return res is not None
