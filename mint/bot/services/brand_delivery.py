"""Shared channel delivery for brand emoji; never replay an accepted publication."""
import logging
import re
from collections import Counter

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message

from bot.premium_emoji import refresh_brand_pack, verified_brand_ids
from bot.services.channel_copy import premium, split_icon

log = logging.getLogger(__name__)
_EMOJI_TAG = re.compile(r'<tg-emoji emoji-id="([0-9]+)">')


def _verified_keyboard(markup):
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = []
    for row in markup.inline_keyboard:
        items = []
        for button in row:
            if button.icon_custom_emoji_id:
                items.append(button)
                continue
            label, icon = split_icon(button.text, brand_only=True)
            items.append(button.model_copy(update={"text": label, "icon_custom_emoji_id": icon})
                         if icon and label else button)
        rows.append(items)
    return markup.model_copy(update={"inline_keyboard": rows})


def _receipt(sent, scope, caption, markup, photo, ids):
    if not isinstance(sent, Message):
        return
    requested = Counter(icon for icon in _EMOJI_TAG.findall(caption) if icon in ids)
    entities = sent.caption_entities if photo else sent.entities
    actual = Counter(entity.custom_emoji_id for entity in entities or () if entity.type == "custom_emoji")
    kind = "caption" if photo else "text"
    if requested:
        log.info("Channel brand receipt: %s %s %s requested=%d retained=%d message_id=%d",
                 scope, sent.chat.type, kind, requested.total(), (requested & actual).total(), sent.message_id)
    if isinstance(markup, InlineKeyboardMarkup):
        count = sum(button.icon_custom_emoji_id in ids for row in markup.inline_keyboard for button in row)
        if count:
            rows = sent.reply_markup.inline_keyboard if sent.reply_markup else ()
            retained = sum(
                want.icon_custom_emoji_id in ids and want.icon_custom_emoji_id == got.icon_custom_emoji_id
                for expected, accepted in zip(markup.inline_keyboard, rows, strict=False)
                for want, got in zip(expected, accepted, strict=False)
            )
            log.info("Channel brand receipt: %s %s buttons requested=%d retained=%d message_id=%d",
                     scope, sent.chat.type, count, retained, sent.message_id)


async def deliver(send, *, bot, text, plain_keyboard, legacy_keyboard, enabled, photo, scope):
    """Only an explicit API rejection permits a different representation.

    Keep the original verified request for receipt accounting even when a fallback
    is accepted. A response with no retained emoji is still a successful send,
    not permission to publish twice.
    """
    if not enabled:
        return await send(text, plain_keyboard)
    verified = await refresh_brand_pack(bot) if bot is not None else False
    styled = premium(text, brand_only=verified)
    markup = _verified_keyboard(plain_keyboard) if verified else legacy_keyboard
    # Freeze the exact verified set before any send can yield to a refresh.
    ids = verified_brand_ids()
    variants = [(styled, markup)]
    if (styled, markup) != (text, plain_keyboard):
        variants.append((text, plain_keyboard))
    index = 0
    while index < len(variants):
        body, keyboard = variants[index]
        try:
            sent = await send(body, keyboard)
        except TelegramBadRequest as exc:
            if index == len(variants) - 1:
                raise
            # Only a specific button failure warrants the intermediate attempt.
            description = exc.message.lower()
            button_rejected = any(term in description for term in ("button", "reply markup", "icon_custom_emoji_id"))
            if index == 0 and button_rejected and markup != plain_keyboard and styled != text:
                variants.insert(1, (styled, plain_keyboard))
            log.info("Channel brand fallback: %s button_rejected=%s", scope, button_rejected)
            index += 1
            continue
        _receipt(sent, scope, styled, markup, photo, ids)
        return sent
    raise RuntimeError("unreachable")
