"""Restore public slash suggestions without touching the Mini App menu button."""

import asyncio
import logging

from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, BotCommandScopeDefault

logger = logging.getLogger(__name__)


_PUBLIC_COMMANDS = (("start", "Открыть приложение"), ("help", "Помощь"))
_ADMIN_COMMANDS = (("admin", "Администрирование BLACKBOX"), ("channel", "Канал и редактор"),
                   ("profit", "AI Profit Studio"), ("start", "Приложение"), ("help", "Помощь"))


async def _ensure_commands(bot, scope, required, *, fallback_scope=None):
    """Append missing commands without overwriting existing order or labels."""
    try:
        async with asyncio.timeout(5):
            current = await bot.get_my_commands(scope=scope)
            if not current and fallback_scope is not None:
                current = await bot.get_my_commands(scope=fallback_scope)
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
    await _ensure_commands(
        bot, BotCommandScopeAllPrivateChats(), _PUBLIC_COMMANDS,
        fallback_scope=BotCommandScopeDefault(),
    )


async def ensure_admin_commands(bot, uid, *, extras):
    from bot.admin_access import role

    try:
        current_role = await role(uid)
    except Exception as exc:
        logger.warning("Could not read role for slash commands: %s", type(exc).__name__)
        return
    if current_role not in {"owner", "editor"}:
        return
    # /channel requires MINT extras; the profit studio is owner-only.
    omitted = (set() if extras else {"channel"}) | (set() if current_role == "owner" else {"profit"})
    required = tuple(item for item in _ADMIN_COMMANDS if item[0] not in omitted)
    await _ensure_commands(bot, BotCommandScopeChat(chat_id=uid), required)
