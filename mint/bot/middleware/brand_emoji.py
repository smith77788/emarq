"""Optional brand decoration of ordinary direct bot messages; never changes visible text."""
from collections import Counter, OrderedDict
from functools import lru_cache
import logging
import re
from time import monotonic
from weakref import ref

from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import ChatFullInfo, Message

from bot import premium_emoji
from bot.services.channel_copy import premium

_CHAT_TYPE_TTL = 60
_CHAT_TYPE_LIMIT = 128
_REQUESTED_EMOJI = re.compile(r'<tg-emoji emoji-id="([0-9]+)">')
log = logging.getLogger(__name__)


@lru_cache(maxsize=128)
def _log_group_receipt(kind, requested, retained, fallback):
    # No destination, message id, emoji ids or text; identical diagnostics
    # are coalesced within this process.
    log.info("Ordinary group brand receipt: type=%s requested=%d retained=%d fallback=%s",
             kind, requested, retained, fallback)


def _note_group_receipt(sent, chat_id, requested, fallback):
    if (not isinstance(sent, Message) or sent.message_id <= 0
            or sent.chat.id != chat_id or sent.chat.type not in ("group", "supergroup")):
        return
    accepted = Counter(entity.custom_emoji_id for entity in sent.entities or ()
                       if entity.type == "custom_emoji")
    _log_group_receipt(sent.chat.type, requested.total(),
                       (requested & accepted).total(), fallback)


class BrandEmojiMiddleware(BaseRequestMiddleware):
    def __init__(self):
        # A short-lived type receipt is scoped to this exact Bot instance.
        # No credential, chat object, or message content is retained.
        self._chat_bot = None
        self._chat_types = OrderedDict()

    async def _is_direct_group(self, bot, chat_id: int) -> bool:
        if self._chat_bot is None or self._chat_bot() is not bot:
            self._chat_types.clear()
            try:
                self._chat_bot = ref(bot)
            except TypeError:
                self._chat_bot = None

        cached = self._chat_types.get(chat_id)
        if cached is not None:
            if monotonic() < cached[0]:
                self._chat_types.move_to_end(chat_id)
                return cached[1]
            del self._chat_types[chat_id]

        # A negative id alone cannot distinguish supergroups and channels.
        # Optional decoration must not delay ordinary delivery indefinitely.
        try:
            chat = await bot.get_chat(chat_id, request_timeout=2)
        except Exception:
            return False
        if not isinstance(chat, ChatFullInfo) or chat.id != chat_id:
            return False
        if chat.type not in ("group", "supergroup", "channel"):
            return False
        group = chat.type in ("group", "supergroup") and chat.is_direct_messages is not True
        if self._chat_bot is not None and self._chat_bot() is bot:
            self._chat_types[chat_id] = (monotonic() + _CHAT_TYPE_TTL, group)
            self._chat_types.move_to_end(chat_id)
            while len(self._chat_types) > _CHAT_TYPE_LIMIT:
                self._chat_types.popitem(last=False)
        return group

    async def __call__(self, make_request, bot, method):
        # Explicit entities, non-HTML and raw links are not our normal bot text
        # path. Preserve them byte-for-byte. A group must be directly addressed
        # by the bot, never a business connection or channel direct-message topic.
        if (not isinstance(method, SendMessage) or type(method.chat_id) is not int
                or method.chat_id == 0 or method.entities is not None
                or any(x in method.text.lower() for x in ("https://", "http://", "tg://"))):
            return await make_request(bot, method)
        if method.chat_id < 0 and (method.business_connection_id is not None
                                   or method.direct_messages_topic_id is not None):
            return await make_request(bot, method)
        mode = method.parse_mode
        if isinstance(mode, Default):
            mode = bot.default.parse_mode
        if mode != "HTML":
            return await make_request(bot, method)
        if not await premium_emoji.refresh_brand_pack(bot):
            return await make_request(bot, method)
        decorated = premium(method.text, brand_only=True)
        if decorated == method.text:
            return await make_request(bot, method)
        # The lookup is needed only for a direct, actually changed negative-id
        # payload. Channels, errors or unknown types keep the original.
        requested = None
        if method.chat_id < 0:
            # Freeze the verified requested IDs before any await/pack refresh.
            ids = premium_emoji.verified_brand_ids()
            requested = Counter(icon for icon in _REQUESTED_EMOJI.findall(decorated) if icon in ids)
            if not await self._is_direct_group(bot, method.chat_id):
                return await make_request(bot, method)
        fallback = False
        try:
            sent = await make_request(bot, method.model_copy(update={"text": decorated}))
        except TelegramBadRequest:
            # Rejected request, not an uncertain network result. Restore the
            # exact original payload once; any other exception is propagated.
            fallback = True
            sent = await make_request(bot, method)
        if requested:
            try:
                _note_group_receipt(sent, method.chat_id, requested, fallback)
            except Exception:
                # An optional diagnostic must not turn an accepted send into
                # a failure that an upstream caller could replay.
                pass
        return sent
