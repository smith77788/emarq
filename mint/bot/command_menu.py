"""Restore public slash suggestions without touching the Mini App menu button."""

import asyncio
import logging

from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

logger = logging.getLogger(__name__)


_PUBLIC_COMMANDS = (("start", "Открыть приложение"), ("help", "Помощь"))
_ADMIN_COMMANDS = (("admin", "Администрирование BLACKBOX"), ("channel", "Канал и редактор"),
                   ("profit", "AI Profit Studio"), ("start", "Приложение"), ("help", "Помощь"))


async def _ensure_commands(bot, scope, required):
    """Append missing commands without overwriting existing order or labels."""
    try:
        async with asyncio.timeout(5):
            current = await bot.get_my_commands(scope=scope)
            present = {entry.command for entry in current}
            missing = [
                BotCommand(command=command, description=description)
                for command, description in required
                if command not in present
            ]
            if not missing:
                return
            if len(current) + len(missing) > 100:
                logger.warning("Telegram command limit reached; existing commands kept")
                return
            if await bot.set_my_commands(commands=[*current, *missing], scope=scope):
                logger.info("Slash commands synchronized (scope=%s, added=%d)", scope.type, len(missing))
            else:
                logger.warning("Telegram did not confirm public slash commands")
    except Exception as exc:
        logger.warning("Slash command synchronization failed (scope=%s): %s", scope.type, type(exc).__name__)


async def ensure_public_commands(bot):
    await _ensure_commands(bot, BotCommandScopeDefault(), _PUBLIC_COMMANDS)


async def ensure_admin_commands(bot, uid):
    await _ensure_commands(bot, BotCommandScopeChat(chat_id=uid), _ADMIN_COMMANDS)
