import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import BotCommand, Chat, Message

from test_mint_oauth_admit import oauth as oauth


def fake_bot(current):
    return SimpleNamespace(
        get_my_commands=AsyncMock(return_value=current),
        set_my_commands=AsyncMock(return_value=True),
        set_chat_menu_button=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_restore_public_commands_without_replacing_custom_list_or_menu(oauth):
    commands = importlib.import_module("bot.command_menu")
    custom = BotCommand(command="start", description="Мой текст")
    bot = fake_bot([custom, BotCommand(command="feedback", description="Обратная связь")])

    await commands.ensure_public_commands(bot)
    scope = bot.get_my_commands.await_args.kwargs["scope"]
    update = bot.set_my_commands.await_args.kwargs
    assert scope.type == "default"
    assert update["scope"] == scope
    assert [entry.command for entry in update["commands"]] == ["start", "feedback", "help"]
    assert update["commands"][0] == custom
    bot.set_chat_menu_button.assert_not_awaited()

    bot.get_my_commands.return_value = update["commands"]
    await commands.ensure_public_commands(bot)
    assert bot.set_my_commands.await_count == 1


@pytest.mark.asyncio
async def test_missing_commands_get_real_public_handlers_and_failed_read_never_overwrites(oauth):
    commands = importlib.import_module("bot.command_menu")
    registration = importlib.import_module("bot.registration")
    bot = fake_bot([])
    await commands.ensure_public_commands(bot)
    assert [entry.command for entry in bot.set_my_commands.await_args.kwargs["commands"]] == ["start", "help"]
    bot.get_my_commands.side_effect = TimeoutError()
    await commands.ensure_public_commands(bot)
    assert bot.set_my_commands.await_count == 1

    hooks = {h.callback.__name__: h for h in registration.router.message.handlers}
    private = Message.model_validate({
        "message_id": 1, "date": 1, "chat": {"id": 10, "type": "private"}, "text": "/help",
    })
    assert (await hooks["cmd_help"].check(private, bot=bot))[0]
    public_reply = SimpleNamespace(chat=private.chat, answer=AsyncMock())
    await registration.cmd_help(public_reply)
    public_reply.answer.assert_awaited_once()
    group = private.model_copy(update={"chat": Chat(id=-10, type="supergroup", title="Test")})
    assert (await hooks["cmd_help"].check(group, bot=bot))[0]
    group_reply = SimpleNamespace(chat=group.chat, answer=AsyncMock())
    await registration.cmd_help(group_reply)
    assert "личном чате" in group_reply.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_full_existing_command_list_is_not_truncated(oauth):
    commands = importlib.import_module("bot.command_menu")
    bot = fake_bot([BotCommand(command=f"cmd_{i}", description=f"Existing {i}") for i in range(100)])
    await commands.ensure_public_commands(bot)
    bot.set_my_commands.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_can_restore_own_scope_but_ordinary_user_cannot(oauth, monkeypatch):
    admin = importlib.import_module("bot.admin_console")
    bot = fake_bot([])
    user = SimpleNamespace(id=42, language_code="ru-UA")
    msg = SimpleNamespace(from_user=user, chat=SimpleNamespace(type="private", id=42),
                          answer=AsyncMock(), bot=bot)
    state = SimpleNamespace(clear=AsyncMock())
    monkeypatch.setattr(admin.settings, "mint_extras_enabled", False)
    allowed = AsyncMock(return_value=False)
    monkeypatch.setattr(admin.access, "allowed", allowed)
    home = AsyncMock()
    role = AsyncMock(return_value="editor")
    monkeypatch.setattr(admin.access, "role", role)
    monkeypatch.setattr(admin, "home", home)

    await admin.entry(msg, state)
    bot.set_my_commands.assert_not_awaited()
    home.assert_not_awaited()
    allowed.return_value = True
    await admin.entry(msg, state)
    update = bot.set_my_commands.await_args.kwargs
    assert update["scope"].type == "chat" and update["scope"].chat_id == 42
    assert update["language_code"] == "ru"
    assert [entry.command for entry in update["commands"]] == ["admin", "start", "help"]
    home.assert_awaited_once_with(msg, 42)
    monkeypatch.setattr(admin.settings, "mint_extras_enabled", True)
    await admin.commands(bot, 42)
    assert [entry.command for entry in bot.set_my_commands.await_args.kwargs["commands"]] == [
        "admin", "channel", "start", "help",
    ]
    role.return_value = "owner"
    await admin.commands(bot, 42)
    assert [entry.command for entry in bot.set_my_commands.await_args.kwargs["commands"]] == [
        "admin", "channel", "profit", "pushdiag", "start", "help",
    ]
    bot.set_chat_menu_button.assert_not_awaited()


@pytest.mark.asyncio
async def test_group_start_does_not_load_a_personal_profile(oauth, monkeypatch):
    registration = importlib.import_module("bot.registration")
    user_loader = AsyncMock()
    private_render = AsyncMock()
    monkeypatch.setattr(registration, "ensure_lead", user_loader)
    monkeypatch.setattr(registration, "deliver_entry", private_render)
    group = SimpleNamespace(chat=SimpleNamespace(type="supergroup"), answer=AsyncMock())
    state = SimpleNamespace(clear=AsyncMock())
    await registration.cmd_start(group, state, SimpleNamespace(args="deposit"))
    group.answer.assert_awaited_once()
    state.clear.assert_not_awaited()
    user_loader.assert_not_awaited()
    private_render.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_scoped_list_preserves_effective_localized_commands(oauth, monkeypatch):
    menu = importlib.import_module("bot.command_menu")
    access = importlib.import_module("bot.admin_access")
    monkeypatch.setattr(access, "role", AsyncMock(return_value="editor"))
    bot = fake_bot([])
    existing = BotCommand(command="feedback", description="Мой текст")
    bot.get_my_commands.side_effect = [[], [], [], [], [existing]]
    await menu.ensure_admin_commands(bot, 42, extras=False, language_code="ru-UA")
    scopes = [
        (entry.kwargs["scope"].type, entry.kwargs.get("language_code"))
        for entry in bot.get_my_commands.await_args_list
    ]
    assert scopes == [("chat", "ru"), ("chat", None), ("all_private_chats", "ru"),
                      ("all_private_chats", None), ("default", "ru")]
    update = bot.set_my_commands.await_args.kwargs
    assert update["commands"][0] == existing
    assert update["language_code"] == "ru"
    assert not {"profit", "pushdiag", "channel"} & {command.command for command in update["commands"]}


@pytest.mark.asyncio
async def test_admin_home_does_not_wait_for_command_refresh_or_write_after_revocation(oauth, monkeypatch):
    admin = importlib.import_module("bot.admin_console")
    user = SimpleNamespace(id=42, language_code="ru")
    bot = fake_bot([])
    msg = SimpleNamespace(from_user=user, chat=SimpleNamespace(type="private", id=42), bot=bot)
    state = SimpleNamespace(clear=AsyncMock())
    role = AsyncMock(return_value="editor")
    monkeypatch.setattr(admin.access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(admin.access, "role", role)

    async def home(_msg, _uid):
        # Simulate a revocation after the already-authorized view was rendered.
        bot.get_my_commands.assert_not_awaited()
        role.return_value = None

    monkeypatch.setattr(admin, "home", home)
    await admin.entry(msg, state)
    bot.get_my_commands.assert_not_awaited()
    bot.set_my_commands.assert_not_awaited()
