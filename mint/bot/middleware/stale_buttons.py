"""Double-tap guard for inline buttons (ported from phantom, trimmed).

A lead double-taps a button (or taps again while the first tap is still being
handled) → the second tap is dropped. Without this, one fast double-tap on
«$сумма» / «Запустить Автотрейд» spawns two demo sessions and double-spends
tokens (audit #5).

Only the in-flight gate is kept here — the "live keyboard on one post" effect
is already produced by root_message.show_screen (it strips the source post's
keyboard whenever navigation lands elsewhere).
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import settings

logger = logging.getLogger("binodex.gate")

_in_flight: set[tuple[int, int]] = set()

_EMOJI_DUMP = Path(__file__).resolve().parents[2] / "var" / "custom_emoji_dump.jsonl"


class CustomEmojiSniffer(BaseMiddleware):
    """Dump premium emoji ids AND sticker file_ids the admin sends, to wire in.

    MINT never had this (it was a phantom feature). The admin forwards a message
    with the premium emoji / sticker they want → its id lands in
    var/custom_emoji_dump.jsonl and the log. Passes the event through untouched.
    """

    @staticmethod
    def _dump(payload: dict[str, Any]) -> None:
        try:
            _EMOJI_DUMP.parent.mkdir(parents=True, exist_ok=True)
            with _EMOJI_DUMP.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("emoji dump write failed: %s", exc)

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        # Owner enrollment arguments are secrets, never emoji/reference material.
        if isinstance(event, Message) and (event.text or '').split(' ', 1)[0].split('@', 1)[0] == '/admin_setup':
            return await handler(event, data)
        if isinstance(event, Message) and event.from_user and event.from_user.id in settings.admin_ids:
            # sticker file_id (for send_sticker)
            if event.sticker:
                s = event.sticker
                logger.info("STICKER from admin %s: file_id=%s set=%s emoji=%s animated=%s video=%s",
                            event.from_user.id, s.file_id, s.set_name, s.emoji, s.is_animated, s.is_video)
                self._dump({"ts": int(time.time()), "uid": event.from_user.id, "kind": "sticker",
                            "file_id": s.file_id, "file_unique_id": s.file_unique_id,
                            "set_name": s.set_name, "emoji": s.emoji,
                            "animated": s.is_animated, "video": s.is_video})
            # фото/видео/анимация от ШЕФа — сохраняем file_id (пуши он шлёт С КАРТИНКОЙ)
            media = ((event.photo[-1] if event.photo else None) or event.video or event.animation
                     or event.video_note)   # кружок — для пушей «кружок + текст» (ШЕФ 26.11)
            if media:
                self._dump({"ts": int(time.time()), "uid": event.from_user.id, "kind": "media",
                            "type": "photo" if event.photo else ("video" if event.video else
                                    ("video_note" if event.video_note else "animation")),
                            "file_id": media.file_id, "mid": event.message_id,
                            "caption": event.caption or ""})
            # premium (custom) emoji ids inside text/caption
            text = event.text or event.caption or ""
            ents = event.entities or event.caption_entities or []
            found = [
                {"emoji_id": e.custom_emoji_id, "glyph": text[e.offset:e.offset + e.length]}
                for e in ents if e.type == "custom_emoji" and e.custom_emoji_id
            ]
            if found:
                logger.info("CUSTOM-EMOJI from admin %s: %s", event.from_user.id, found)
                self._dump({"ts": int(time.time()), "uid": event.from_user.id, "kind": "emoji",
                            "text": text, "emoji": found})
            # full markup 1:1 (bold/italic/links/tg-emoji) — эталон рассылок ШЕФа
            if text:
                try:
                    html = event.html_text
                except Exception:  # noqa: BLE001
                    html = ""
                self._dump({"ts": int(time.time()), "uid": event.from_user.id, "kind": "html",
                            "mid": event.message_id, "html": html,
                            "entities": [e.model_dump(exclude_none=True) for e in ents]})
        return await handler(event, data)


class DoubleTapGate(BaseMiddleware):
    """Drop a callback that targets a (chat, message) already being handled."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, CallbackQuery) or event.message is None:
            return await handler(event, data)
        key = (event.message.chat.id, event.message.message_id)
        if key in _in_flight:
            try:
                await event.answer()  # close the spinner, do nothing else
            except Exception:  # noqa: BLE001
                pass
            return None
        _in_flight.add(key)
        try:
            return await handler(event, data)
        finally:
            _in_flight.discard(key)
