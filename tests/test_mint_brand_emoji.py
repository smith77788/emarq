"""Real Bot API schema, synthetic set data; no messages or external requests."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendMessage, SendPhoto
from aiogram.types import StickerSet
from test_mint_oauth_admit import oauth  # noqa: F401


def pack(*pairs, name="Binodex", kind="custom_emoji"):
    return StickerSet.model_validate({"name": name, "title": "Synthetic BinoDex test set", "sticker_type": kind,
        "stickers": [{"file_id": f"file-{i}", "file_unique_id": f"unique-{i}", "type": kind,
                      "width": 100, "height": 100, "is_animated": False, "is_video": False,
                      "emoji": glyph, "custom_emoji_id": icon} for i, (glyph, icon) in enumerate(pairs)]})


@pytest.mark.asyncio
async def test_only_named_set_is_cached_and_validated(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe
    get_set = AsyncMock(return_value=pack(("✅", "12345678901"), ("🪙", "12345678902"),
                                          ("✅", "12345678903"), ("x", "12345678904"), ("🚀", "not-an-id")))
    bot = SimpleNamespace(get_sticker_set=get_set)
    assert await pe.refresh_brand_pack(bot)
    assert await pe.refresh_brand_pack(bot)
    get_set.assert_awaited_once_with("binodex")
    assert pe.brand_id_for_glyph("✅") == "12345678901"
    assert pe.brand_id_for_glyph("🪙") == "12345678902"
    assert pe.brand_id_for_glyph("x") is None and pe.brand_id_for_glyph("🚀") is None
    assert pe.emoji("12345678901", "✅") == "✅"  # never accept arbitrary ids through the legacy registry
    monkeypatch.setattr(pe, "_refresh_after", 0)
    get_set.return_value = pack(("✅", "67890"), name="another_set")
    assert not await pe.refresh_brand_pack(bot)
    assert not pe.brand_glyphs()
    assert not await pe.refresh_brand_pack(bot)
    assert get_set.await_count == 2  # failure is also rate limited


def test_brand_html_leaves_tags_fallback_and_sequences_unchanged(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe
    from bot.services import channel_copy as copy
    monkeypatch.setattr(pe, "_pack", {"✅": ("12345678901",), "🪙": ("12345678902",), "👋": ("12345678903",)})
    original = '✅ 🪙 <code>✅</code> <a href="https://example.invalid/?q=>✅">✅</a> 👋🏽'
    rendered = copy.premium(original)
    assert rendered.startswith('<tg-emoji emoji-id="12345678901">✅</tg-emoji> <tg-emoji emoji-id="12345678902">🪙</tg-emoji>')
    assert rendered.endswith('<code>✅</code> <a href="https://example.invalid/?q=>✅">✅</a> 👋🏽')
    assert copy.premium(rendered) == rendered
    assert copy.split_icon("🪙 Баланс") == ("Баланс", "12345678902")
    assert copy.split_icon("👋🏽 Здравствуйте") == ("👋🏽 Здравствуйте", None)


@pytest.mark.asyncio
async def test_editor_posts_use_brand_and_preserve_plain_fallback(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, service
    from bot import premium_emoji as pe
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    bad = TelegramBadRequest(method=SendPhoto(chat_id=-100, photo="x"), message="invalid custom emoji")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("✅", "12345678901"), ("⚡️", "12345678902"))),
                          send_photo=AsyncMock(side_effect=[bad, SimpleNamespace(message_id=5), SimpleNamespace(message_id=6)]))
    campaign = channel_funnel.quick_campaign("copy", "ru", 0)
    await service.send_campaign(bot, -100, 9, campaign, [b"fixture-image"])
    await service.send_campaign(bot, 100, 9, campaign, [b"fixture-image"])
    first, second, third = [c.kwargs for c in bot.send_photo.await_args_list]
    assert first["caption"].count('emoji-id="12345678901"') == 3
    assert third["caption"] == first["caption"]
    assert first["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id == "12345678902"
    assert "<tg-emoji" not in second["caption"]
    assert second["reply_markup"].inline_keyboard[0][0].url == first["reply_markup"].inline_keyboard[0][0].url
    assert pe.emoji(pe.MINT) == f'<tg-emoji emoji-id="{pe.MINT}">🔥</tg-emoji>'
    bot.get_sticker_set.assert_awaited_once_with("binodex")


@pytest.mark.asyncio
async def test_ordinary_private_bot_text_is_decorated_with_exact_fallback(request):
    request.getfixturevalue("oauth")
    from bot.middleware.brand_emoji import BrandEmojiMiddleware
    from bot import premium_emoji as pe
    bot = SimpleNamespace(default=SimpleNamespace(parse_mode="HTML"),
                          get_sticker_set=AsyncMock(return_value=pack(("✅", "12345678901"))))
    middleware = BrandEmojiMiddleware()
    original = SendMessage(chat_id=100, text="✅ <b>Готово</b>")
    rejected = TelegramBadRequest(method=original, message="custom emoji refused")
    make = AsyncMock(side_effect=[rejected, "ok"])
    assert await middleware(make, bot, original) == "ok"
    first, second = [c.args[1] for c in make.await_args_list]
    assert first.text == '<tg-emoji emoji-id="12345678901">✅</tg-emoji> <b>Готово</b>'
    assert second is original and original.text == "✅ <b>Готово</b>"
    tagged = SendMessage(chat_id=100, text=pe.emoji(pe.CHECK) + " " + pe.emoji(pe.MINT))
    decorated = AsyncMock(return_value="ok")
    assert await middleware(decorated, bot, tagged) == "ok"
    assert decorated.await_args.args[1].text == ('<tg-emoji emoji-id="12345678901">✅</tg-emoji> ' + pe.emoji(pe.MINT))
    unknown = AsyncMock(side_effect=TelegramNetworkError(method=original, message="timeout"))
    with pytest.raises(TelegramNetworkError):
        await middleware(unknown, bot, original)
    assert unknown.await_count == 1  # uncertain delivery must never be replayed
    make = AsyncMock(return_value="ok")
    for method in (SendMessage(chat_id=-100, text="✅"), SendMessage(chat_id=100, text="✅", parse_mode=None),
                   SendMessage(chat_id=100, text="✅ https://example.invalid"),
                   SendMessage(chat_id=100, text="✅", entities=[]),
                   SendMessage(chat_id=100, text="<code>✅</code>")):
        assert await middleware(make, bot, method) == "ok"
        assert make.await_args.args[1] is method


@pytest.mark.asyncio
async def test_report_photo_uses_brand_and_explicit_training_scope(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, service
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    campaign = campaign_posts.Campaign("series", "ru", "Учебная серия", "", "",
                                       "Учебный пример · симуляция, не реальные сделки\n🔥🔥🔥 Учебная серия\n3 позиции", "", None,
                                       report_image="synthetic-image")
    rejected = TelegramBadRequest(method=SendPhoto(chat_id=-100, photo="x"), message="custom emoji refused")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", "12345678901"), ("🚀", "12345678902"))),
                          send_photo=AsyncMock(side_effect=[rejected, SimpleNamespace(message_id=5)]))
    await service.send_campaign(bot, -100, 9, campaign, [b"test"])
    first, plain = [call.kwargs for call in bot.send_photo.await_args_list]
    assert first["caption"].count('emoji-id="12345678901"') == 3
    assert "Учебный пример" in first["caption"] and "не реальные сделки" in first["caption"]
    assert "Учебный пример" in plain["caption"] and "<tg-emoji" not in plain["caption"]
    first_button, = first["reply_markup"].inline_keyboard[0]
    plain_button, = plain["reply_markup"].inline_keyboard[0]
    assert len(first["reply_markup"].inline_keyboard) == len(plain["reply_markup"].inline_keyboard) == 2
    assert first_button.icon_custom_emoji_id == "12345678902"
    assert plain_button.text.startswith("🚀") and plain_button.url == first_button.url
    assert first_button.url.endswith("_autotrade")
    assert first["reply_markup"].inline_keyboard[1][0].url == plain["reply_markup"].inline_keyboard[1][0].url


@pytest.mark.asyncio
async def test_plain_editorial_caption_and_explicit_keyboard_are_branded(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from bot.editor import campaign_posts, service
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    campaign = campaign_posts.Campaign("feature", "ru", "✅ Готово", "", "",
                                       "✅ Готово", "🚀 Открыть", None)
    button = InlineKeyboardButton(text="🚀 Открыть", url="https://example.invalid")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[button]])
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("✅", "12345678901"), ("🚀", "12345678902"))),
                          send_photo=AsyncMock(return_value=SimpleNamespace(message_id=5)))
    await service.send_campaign(bot, 100, 9, campaign, [b"test"], reply_markup=keyboard)
    payload = bot.send_photo.await_args.kwargs
    assert 'emoji-id="12345678901"' in payload["caption"]
    branded = payload["reply_markup"].inline_keyboard[0][0]
    assert branded.icon_custom_emoji_id == "12345678902" and branded.text == "Открыть"
    assert branded.url == button.url and button.text == "🚀 Открыть"


@pytest.mark.asyncio
async def test_unlabelled_generated_results_keep_original_payload(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, service
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    campaign = campaign_posts.Campaign("series", "ru", "Пример", "", "",
                                       "🔥🔥🔥 Результат", "", None, report_image="synthetic-image")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(), send_photo=AsyncMock(return_value=SimpleNamespace(message_id=5)))
    await service.send_campaign(bot, -100, 9, campaign, [b"test"])
    call = bot.send_photo.await_args.kwargs
    assert call["caption"] == campaign_posts.telegram_caption(campaign.caption)
    assert all(button.icon_custom_emoji_id is None for row in call["reply_markup"].inline_keyboard for button in row)
    bot.get_sticker_set.assert_not_awaited()


@pytest.mark.asyncio
async def test_verified_channel_sender_refreshes_pack_and_uses_icons(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.services import channel_posts
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", "12345678901"), ("🚀", "12345678902"))))
    photo, text = AsyncMock(return_value=SimpleNamespace(message_id=7)), AsyncMock()
    post = channel_posts.Post("series", "ru", "<b>🔥 Учебная проверка</b>", b"test")
    await channel_posts.send(post, photo, text, premium=True, bot=bot)
    caption, keyboard = photo.await_args.args[1:]
    assert 'emoji-id="12345678901"' in caption
    assert keyboard.inline_keyboard[0][0].icon_custom_emoji_id == "12345678902"
    bot.get_sticker_set.assert_awaited_once_with("binodex")


@pytest.mark.asyncio
async def test_rich_story_brand_nodes_and_same_layout_fallback(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from dataclasses import replace
    from aiogram.types import RichTextCustomEmoji
    from bot.editor import product_story, service
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "webapp_base", "https://fixture.invalid")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    campaign = replace(product_story.market_story("ru"), headline="🚀 Открыть рынки")
    rejected = TelegramBadRequest(method=SendPhoto(chat_id=-100, photo="x"), message="custom emoji refused")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🚀", "12345678902"))),
                          send_rich_message=AsyncMock(side_effect=[rejected, SimpleNamespace(message_id=5)]),
                          send_photo=AsyncMock())
    await service.send_campaign(bot, -100, 9, campaign, [b"cover"] * 5)
    first, plain = [call.kwargs["rich_message"] for call in bot.send_rich_message.await_args_list]
    assert isinstance(first.blocks[0].text[0], RichTextCustomEmoji)
    assert first.blocks[0].text[0].custom_emoji_id == "12345678902"
    assert first.blocks[0].text[0].alternative_text == "🚀"
    assert plain.blocks[0].text == "🚀 Открыть рынки"
    assert [block.type for block in first.blocks] == [block.type for block in plain.blocks]
    bot.send_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_nonrich_network_unknown_is_not_replayed_and_optout_preserved(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from bot.editor import campaign_posts, service
    campaign = campaign_posts.Campaign("feature", "ru", "✅ Готово", "", "", "✅ Готово", "", None)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚀", url="https://example.invalid")]])
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("✅", "12345678901"), ("🚀", "12345678902"))),
                          send_photo=AsyncMock(side_effect=TelegramNetworkError(
                              method=SendPhoto(chat_id=100, photo="x"), message="unknown delivery")))
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    with pytest.raises(TelegramNetworkError):
        await service.send_campaign(bot, 100, 9, campaign, [b"test"], reply_markup=keyboard)
    bot.send_photo.assert_awaited_once()
    sent = bot.send_photo.await_args.kwargs
    assert sent["reply_markup"] == keyboard  # emoji-only text may not become an empty button
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", False)
    bot.send_photo.side_effect = None
    bot.send_photo.return_value = SimpleNamespace(message_id=9)
    await service.send_campaign(bot, 100, 9, campaign, [b"test"], reply_markup=keyboard)
    assert bot.send_photo.await_args.kwargs["caption"] == campaign_posts.telegram_caption(campaign.caption)
