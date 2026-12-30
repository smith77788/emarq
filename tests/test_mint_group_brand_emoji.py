"""Ordinary group emoji routing, using mock-only Bot API receipts and neutral text."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import CopyMessage, ForwardMessage, SendMessage, SendPhoto
from aiogram.types import ChatFullInfo, Message
from test_mint_brand_emoji import pack
from test_mint_oauth_admit import oauth  # noqa: F401


ICON = "12345678901"
PLAIN = "✅ <b>Готово</b>"
BRAND = f'<tg-emoji emoji-id="{ICON}">✅</tg-emoji> <b>Готово</b>'


def chat_info(chat_id, kind, **extra):
    return ChatFullInfo.model_validate({
        "id": chat_id, "type": kind, "accent_color_id": 0,
        "max_reaction_count": 1,
        "accepted_gift_types": {key: False for key in (
            "unlimited_gifts", "limited_gifts", "unique_gifts",
            "premium_subscription", "gifts_from_channels")},
        **extra,
    })


def message(chat_id, kind):
    return Message.model_validate({"message_id": 12, "date": 1,
        "chat": {"id": chat_id, "type": kind}, "text": "✅ Готово"})


class MockBot:
    def __init__(self, chat):
        self.default = SimpleNamespace(parse_mode="HTML")
        self.get_sticker_set = AsyncMock(return_value=pack(("✅", ICON)))
        self.get_chat = AsyncMock(return_value=chat)


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_id,kind,decorated", [
    (100, "private", True), (-31, "group", True),
    (-1000000000032, "supergroup", True), (-1000000000033, "channel", False),
])
async def test_signed_chat_type_controls_ordinary_decoration(oauth, chat_id, kind, decorated):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    bot = MockBot(chat_info(chat_id, kind))
    sent = message(chat_id, kind)
    make = AsyncMock(return_value=sent)
    original = SendMessage(chat_id=chat_id, text=PLAIN,
                           disable_notification=True, message_thread_id=7 if kind == "supergroup" else None)
    assert await BrandEmojiMiddleware()(make, bot, original) is sent
    make.assert_awaited_once()
    actual = make.await_args.args[1]
    assert actual.text == (BRAND if decorated else PLAIN)
    assert actual.model_dump(exclude={"text"}) == original.model_dump(exclude={"text"})
    assert sent.chat.type == kind and sent.chat.id == chat_id
    if chat_id < 0:
        bot.get_chat.assert_awaited_once_with(chat_id, request_timeout=2)
    else:
        bot.get_chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["network", "bad", "mismatch", "private", "direct_messages", "malformed"])
async def test_unknown_group_lookup_sends_original_once(oauth, failure):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    original = SendMessage(chat_id=-35, text=PLAIN)
    bot = MockBot(chat_info(-35, "group"))
    if failure == "network":
        bot.get_chat.side_effect = TelegramNetworkError(method=original, message="fixture timeout")
    elif failure == "bad":
        bot.get_chat.side_effect = TelegramBadRequest(method=original, message="fixture denied")
    elif failure == "mismatch":
        bot.get_chat.return_value = chat_info(-36, "group")
    elif failure == "private":
        bot.get_chat.return_value = chat_info(-35, "private")
    elif failure == "direct_messages":
        bot.get_chat.return_value = chat_info(-35, "supergroup", is_direct_messages=True)
    else:
        bot.get_chat.return_value = SimpleNamespace(id=-35, type="group")
    make = AsyncMock(return_value=message(-35, "group"))
    await BrandEmojiMiddleware()(make, bot, original)
    bot.get_chat.assert_awaited_once_with(-35, request_timeout=2)
    make.assert_awaited_once_with(bot, original)
    assert make.await_args.args[1] is original


@pytest.mark.asyncio
async def test_non_direct_or_unchanged_payload_never_queries_chat(oauth):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    bot = MockBot(chat_info(-35, "group"))
    middleware = BrandEmojiMiddleware()
    make = AsyncMock(return_value=message(-35, "group"))
    originals = [
        SendMessage(chat_id=-35, text="Готово"),
        SendMessage(chat_id=-35, text="✅", parse_mode=None),
        SendMessage(chat_id=-35, text="✅", entities=[]),
        SendMessage(chat_id=-35, text="✅ https://example.invalid"),
        SendMessage(chat_id=-35, text="<code>✅</code>"),
        SendMessage(chat_id=-35, text=PLAIN, business_connection_id="fixture"),
        SendMessage(chat_id=-35, text=PLAIN, direct_messages_topic_id=4),
        SendMessage(chat_id="@fixture_group", text=PLAIN),
        SendMessage(chat_id=0, text=PLAIN),
        ForwardMessage(chat_id=-35, from_chat_id=100, message_id=1),
        CopyMessage(chat_id=-35, from_chat_id=100, message_id=1, caption=PLAIN),
        SendPhoto(chat_id=-35, photo="fixture", caption=PLAIN),
    ]
    for original in originals:
        await middleware(make, bot, original)
        assert make.await_args.args[1] is original
    bot.get_chat.assert_not_awaited()
    assert make.await_count == len(originals)


@pytest.mark.asyncio
async def test_group_rejected_decoration_falls_back_but_unknown_delivery_never_replays(oauth):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    original = SendMessage(chat_id=-35, text=PLAIN)
    bot = MockBot(chat_info(-35, "group"))
    middleware = BrandEmojiMiddleware()
    rejected = TelegramBadRequest(method=original, message="fixture invalid emoji")
    sent = message(-35, "group")
    make = AsyncMock(side_effect=[rejected, sent])
    assert await middleware(make, bot, original) is sent
    first, second = [c.args[1] for c in make.await_args_list]
    assert first.text == BRAND and second is original
    assert first.chat_id == second.chat_id == -35
    bot.get_chat.assert_awaited_once()
    unknown = AsyncMock(side_effect=TelegramNetworkError(method=original, message="fixture unknown"))
    with pytest.raises(TelegramNetworkError):
        await middleware(unknown, bot, original)
    unknown.assert_awaited_once()
    assert unknown.await_args.args[1].text == BRAND
    bot.get_chat.assert_awaited_once()  # valid same-destination receipt cached briefly


@pytest.mark.asyncio
async def test_cancelled_chat_lookup_does_not_send(oauth):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    bot = MockBot(chat_info(-35, "group"))
    bot.get_chat.side_effect = asyncio.CancelledError
    make = AsyncMock()
    with pytest.raises(asyncio.CancelledError):
        await BrandEmojiMiddleware()(make, bot, SendMessage(chat_id=-35, text=PLAIN))
    make.assert_not_awaited()


@pytest.mark.asyncio
async def test_chat_receipt_is_bounded_expiring_and_per_instance(oauth, monkeypatch):
    from bot.middleware import brand_emoji as module

    now = 100.0
    monkeypatch.setattr(module, "monotonic", lambda: now)
    monkeypatch.setattr(module, "_CHAT_TYPE_LIMIT", 2)
    bot = MockBot(chat_info(-35, "group"))
    other = MockBot(chat_info(-35, "channel"))
    middleware = module.BrandEmojiMiddleware()
    make = AsyncMock(return_value=message(-35, "group"))
    for chat_id in (-35, -36, -37):
        bot.get_chat.return_value = chat_info(chat_id, "group")
        await middleware(make, bot, SendMessage(chat_id=chat_id, text=PLAIN))
        assert make.await_args.args[1].text == BRAND
    assert bot.get_chat.await_count == 3
    bot.get_chat.return_value = chat_info(-35, "group")
    await middleware(make, bot, SendMessage(chat_id=-35, text=PLAIN))
    assert bot.get_chat.await_count == 4  # eldest receipt was evicted
    await middleware(make, bot, SendMessage(chat_id=-35, text=PLAIN))
    assert bot.get_chat.await_count == 4
    now += module._CHAT_TYPE_TTL + 1
    bot.get_chat.side_effect = TelegramBadRequest(method=SendMessage(chat_id=-35, text=PLAIN), message="fixture denied")
    await middleware(make, bot, SendMessage(chat_id=-35, text=PLAIN))
    assert make.await_args.args[1].text == PLAIN and bot.get_chat.await_count == 5
    # A different bot instance cannot consume the previous instance's type.
    bot.get_chat.side_effect = None
    await middleware(make, bot, SendMessage(chat_id=-35, text=PLAIN))
    assert make.await_args.args[1].text == BRAND
    await middleware(make, other, SendMessage(chat_id=-35, text=PLAIN))
    assert make.await_args.args[1].text == PLAIN
    other.get_chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_held_type_read_cannot_seed_another_bot_instance(oauth):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    started, release = asyncio.Event(), asyncio.Event()
    first = MockBot(chat_info(-35, "group"))
    second = MockBot(chat_info(-35, "channel"))

    async def held(*_args, **_kwargs):
        started.set()
        await release.wait()
        return chat_info(-35, "group")

    first.get_chat.side_effect = held
    one, two = AsyncMock(return_value=message(-35, "group")), AsyncMock(return_value=message(-35, "channel"))
    middleware = BrandEmojiMiddleware()
    original = SendMessage(chat_id=-35, text=PLAIN)
    old = asyncio.create_task(middleware(one, first, original))
    try:
        await asyncio.wait_for(started.wait(), 2)
        await middleware(two, second, original)
        assert two.await_args.args[1] is original
        release.set()
        await old
        assert one.await_args.args[1].text == BRAND
        await middleware(two, second, original)
        assert two.await_args.args[1] is original
        second.get_chat.assert_awaited_once()
    finally:
        release.set()
        await old


@pytest.mark.asyncio
async def test_real_aiogram_group_transport_is_direct_and_exact(oauth, caplog):
    """Wire format against local fake Telegram only, including actual Message.chat.type."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    caplog.set_level("INFO", logger="bot.middleware.brand_emoji")
    kinds = {100: "private", -31: "group", -1000000000032: "supergroup",
             -1000000000033: "channel", -35: "group"}
    calls = []

    async def telegram(req):
        method = req.match_info["method"].lower()
        fields = await req.post()
        calls.append((method, dict(fields)))
        if method == "getstickerset":
            assert fields["name"] == "binodex"
            return web.json_response({"ok": True, "result": pack(("✅", ICON)).model_dump(mode="json", exclude_none=True)})
        chat_id = int(fields["chat_id"])
        if method == "getchat":
            if chat_id == -35:
                return web.json_response({"ok": False, "error_code": 403, "description": "fixture forbidden"}, status=403)
            return web.json_response({"ok": True, "result": chat_info(chat_id, kinds[chat_id]).model_dump(mode="json", exclude_none=True)})
        assert method == "sendmessage"
        return web.json_response({"ok": True, "result": {
            "message_id": len(calls), "date": 1, "chat": {"id": chat_id, "type": kinds[chat_id]},
            "text": "✅ Готово",
        }})

    app = web.Application()
    app.router.add_post("/bot{token}/{method}", telegram)
    async with TestServer(app) as server:
        session = AiohttpSession(api=TelegramAPIServer.from_base(str(server.make_url("/")).rstrip("/")))
        session.middleware(BrandEmojiMiddleware())
        async with Bot("123456789:fixture-not-real-token", session=session,
                       default=DefaultBotProperties(parse_mode="HTML")) as bot:
            for chat_id, kind in kinds.items():
                sent = await bot.send_message(chat_id, PLAIN, disable_notification=True,
                    message_thread_id=7 if kind == "supergroup" else None)
                assert sent.chat.id == chat_id and sent.chat.type == kind
    sends = [f for method, f in calls if method == "sendmessage"]
    assert [int(f["chat_id"]) for f in sends] == list(kinds)
    assert [f["text"] for f in sends] == [BRAND, BRAND, BRAND, PLAIN, PLAIN]
    assert [int(f["chat_id"]) for method, f in calls if method == "getchat"] == list(kinds)[1:]
    assert all(f["parse_mode"] == "HTML" and f["disable_notification"] == "true" for f in sends)
    assert sends[2]["message_thread_id"] == "7"

    receipts = [r.getMessage() for r in caplog.records if r.name == "bot.middleware.brand_emoji"]
    assert receipts == [
        "Ordinary group brand receipt: type=group requested=1 retained=0 fallback=False",
        "Ordinary group brand receipt: type=supergroup requested=1 retained=0 fallback=False",
    ]


@pytest.mark.asyncio
async def test_receipt_counts_exact_requested_ids_only_after_typed_matching_message(oauth, caplog):
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    caplog.set_level("INFO", logger="bot.middleware.brand_emoji")
    original = SendMessage(chat_id=-35, text=PLAIN)
    bot = MockBot(chat_info(-35, "group"))
    second_id = "12345678902"
    bot.get_sticker_set.return_value = pack(("✅", ICON), ("🚀", second_id))
    middleware = BrandEmojiMiddleware()
    typed = Message.model_validate({"message_id": 12, "date": 1, "chat": {"id": -35, "type": "group"},
        "text": "✅", "entities": [
            {"type": "custom_emoji", "offset": 0, "length": 1, "custom_emoji_id": ICON},
            {"type": "custom_emoji", "offset": 0, "length": 1, "custom_emoji_id": ICON},
            {"type": "custom_emoji", "offset": 0, "length": 1, "custom_emoji_id": second_id},
        ]})
    wrong_id = typed.model_copy(update={"chat": message(-36, "group").chat})
    wrong_kind = typed.model_copy(update={"chat": message(-35, "channel").chat})
    pending = typed.model_copy(update={"message_id": 0})
    make = AsyncMock(side_effect=[wrong_id, wrong_kind, pending, typed, typed,
        TelegramBadRequest(method=original, message="fixture refusal"), typed])
    for expected in (wrong_id, wrong_kind, pending, typed, typed, typed):
        assert await middleware(make, bot, original) is expected
    assert make.await_count == 7  # one explicit-rejection fallback only
    assert make.await_args.args[1] is original
    receipts = [r.getMessage() for r in caplog.records if r.name == "bot.middleware.brand_emoji"]
    assert receipts == [
        "Ordinary group brand receipt: type=group requested=1 retained=1 fallback=False",
        "Ordinary group brand receipt: type=group requested=1 retained=1 fallback=True",
    ]


@pytest.mark.asyncio
async def test_group_receipt_diagnostic_cannot_invalidate_accepted_send(oauth, monkeypatch):
    from bot.middleware import brand_emoji as module

    def fail(*_args):
        raise RuntimeError("synthetic log failure")

    monkeypatch.setattr(module, "_log_group_receipt", fail)
    original = SendMessage(chat_id=-35, text=PLAIN)
    bot = MockBot(chat_info(-35, "group"))
    sent = message(-35, "group")
    make = AsyncMock(return_value=sent)
    assert await module.BrandEmojiMiddleware()(make, bot, original) is sent
    make.assert_awaited_once()
    assert make.await_args.args[1].text == BRAND
