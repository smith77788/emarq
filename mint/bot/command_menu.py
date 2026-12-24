"""Restore slash suggestions without touching the Mini App menu button."""

import asyncio
import logging
import re

from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, BotCommandScopeDefault

logger = logging.getLogger(__name__)

_PUBLIC_COMMANDS = (("start", "Открыть приложение"), ("help", "Помощь"))
_ADMIN_COMMANDS = (("admin", "Администрирование BinoDex App"), ("channel", "Канал и редактор"),
                   ("profit", "AI Profit Studio"), ("pushdiag", "Диагностика рассылок"),
                   ("start", "Приложение"), ("help", "Помощь"))


def _command_scope(scope, lang=None):
    return {"scope": scope, **({"language_code": lang} if lang else {})}


async def _ensure_commands(bot, scopes, required):
    """Append missing entries to the effective list without changing wider scopes."""
    try:
        async with asyncio.timeout(5):
            for scope in scopes:
                current = await bot.get_my_commands(**scope)
                if current:
                    break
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
            if await bot.set_my_commands(commands=[*current, *missing], **scopes[0]):
                logger.info("Slash commands synchronized (scope=%s, added=%d)", scopes[0]["scope"].type, len(missing))
            else:
                logger.warning("Telegram did not confirm slash commands")
    except Exception as exc:
        logger.warning("Slash command synchronization failed: %s", type(exc).__name__)


async def ensure_public_commands(bot):
    # Do not create a private-chat scope that would shadow existing localized
    # BotFather lists. Both public handlers explicitly stay safe in groups.
    await _ensure_commands(bot, [_command_scope(BotCommandScopeDefault())], _PUBLIC_COMMANDS)


async def ensure_admin_commands(bot, uid, *, extras, language_code=None):
    from bot.admin_access import role

    try:
        current_role = await role(uid)
    except Exception as exc:
        logger.warning("Could not read role for slash commands: %s", type(exc).__name__)
        return
    if current_role not in {"owner", "editor"}:
        return
    omitted = (set() if extras else {"channel"}) | (set() if current_role == "owner" else {"profit", "pushdiag"})
    required = tuple(item for item in _ADMIN_COMMANDS if item[0] not in omitted)
    lang = (language_code or "").lower().split("-", 1)[0]
    languages = [lang, None] if re.fullmatch("[a-z]{2}", lang) else [None]
    scopes = [
        _command_scope(scope, variant)
        for scope in (BotCommandScopeChat(chat_id=uid), BotCommandScopeAllPrivateChats(), BotCommandScopeDefault())
        for variant in languages
    ]
    await _ensure_commands(bot, scopes, required)
