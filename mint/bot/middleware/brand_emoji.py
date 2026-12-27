"""Optional brand decoration of ordinary private bot messages, never changes their visible text."""
from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage

from bot import premium_emoji
from bot.services.channel_copy import premium


class BrandEmojiMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        # Explicit entities, non-HTML, channels/groups and raw links are not
        # our normal bot text path. Preserve them byte-for-byte.
        if (not isinstance(method, SendMessage) or not isinstance(method.chat_id, int)
                or method.chat_id <= 0 or method.entities is not None
                or any(x in method.text.lower() for x in ("https://", "http://", "tg://"))):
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
        try:
            return await make_request(bot, method.model_copy(update={"text": decorated}))
        except TelegramBadRequest:
            # Rejected request, not an uncertain network result. Restore the
            # exact original payload once; any other exception is propagated.
            return await make_request(bot, method)
