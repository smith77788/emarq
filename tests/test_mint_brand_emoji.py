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
@pytest.mark.parametrize("chat_id", [-100, 100])
async def test_short_report_caption_and_actions_use_verified_brand(request, monkeypatch, chat_id):
    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, service
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    campaign = campaign_posts.Campaign("series", "ru", "Пример", "", "",
                                       "🔥🔥🔥 Результат", "", None, report_image="synthetic-image")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", "12345678901"), ("🚀", "12345678902"))),
                          send_photo=AsyncMock(return_value=SimpleNamespace(message_id=5)))
    await service.send_campaign(bot, chat_id, 9, campaign, [b"test"])
    call = bot.send_photo.await_args.kwargs
    fire = '<tg-emoji emoji-id="12345678901">🔥</tg-emoji>'
    assert call["caption"] == f"<b>{fire * 3} Результат</b>"
    assert call["show_caption_above_media"] is True
    demo, deposit = [row[0] for row in call["reply_markup"].inline_keyboard]
    assert demo.icon_custom_emoji_id == "12345678902" and demo.url.endswith("_autotrade")
    assert deposit.url.endswith("_deposit")
    bot.get_sticker_set.assert_awaited_once_with("binodex")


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


def test_join_us_opens_telegram_app_in_channel_and_localized_bot_report(request, monkeypatch):
    from dataclasses import replace

    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, publication_locale, service
    from bot.services import channel_posts

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot/")
    monkeypatch.setattr(mint.settings, "platform_app_url", "https://binodex.app/trade")
    monkeypatch.setattr(mint.settings, "manager_username", "@our_manager")
    report = campaign_posts.Campaign("weekstats", "ru", "Итоги недели", "", "", "Итоги недели", "", None,
                                     report_image="synthetic-image")
    translation = replace(report, language="en", report_image=None)
    keyboards = (service.campaign_buttons(7, report), publication_locale.private_buttons(7, translation, report),
                 channel_posts.keyboard("weekstats", "ru"))
    for keyboard in keyboards:
        joins = [button for row in keyboard.inline_keyboard for button in row if button.text == "JOIN US"]
        assert len(joins) == 1 and joins[0].url == "https://t.me/FixtureMINTBot?startapp"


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


@pytest.mark.asyncio
@pytest.mark.parametrize("report", [False, True])
async def test_private_edition_sends_brand_directly_even_with_existing_channel_photo(request, monkeypatch, report):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import bot_feed, campaign_posts, channel_funnel, service, store
    from bot.services import runtime_flags

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(store, "channel", AsyncMock(return_value={"enabled": True, "owner_id": 1, "chat_id": -100}))
    monkeypatch.setattr(store, "funnel_policy", AsyncMock(return_value={}))
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    campaign = (campaign_posts.Campaign("series", "ru", "Результат", "", "", "💰 Результат", "", None,
                                        report_image="synthetic-image") if report else
                channel_funnel.quick_campaign("deposit", "ru", 0))
    monkeypatch.setattr(bot_feed, "_edition", AsyncMock(return_value={
        "id": 17, "chat_id": -100, "message_id": 27, "last_user": 0,
        "body": campaign.caption, "media_id": channel_funnel.packed(campaign, 0),
    }))
    recipients = [{"tg_id": uid, "lang": "ru", "country": "RU", "lang_locked": True} for uid in (200, 201)]
    monkeypatch.setattr(bot_feed, "_recipients", AsyncMock(return_value=recipients))
    monkeypatch.setattr(bot_feed, "_reserve", AsyncMock(return_value=True))
    monkeypatch.setattr(bot_feed, "_complete", AsyncMock())
    monkeypatch.setattr(bot_feed, "_finished", AsyncMock())
    monkeypatch.setattr(service, "campaign_images", lambda *_: [b"fixture"])
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("💰", "12345678901"), ("✅", "12345678902"))),
                          copy_message=AsyncMock(),
                          send_photo=AsyncMock(return_value=SimpleNamespace(photo=[SimpleNamespace(file_id="cached")])))
    await bot_feed.tick(bot)
    bot.copy_message.assert_not_called()
    bot.get_sticker_set.assert_awaited_once_with("binodex")
    first, second = [call.kwargs for call in bot.send_photo.await_args_list]
    assert [first["chat_id"], second["chat_id"]] == [200, 201]
    for delivery in (first, second):
        assert '<tg-emoji emoji-id="12345678901">💰</tg-emoji>' in delivery["caption"]
        assert delivery["reply_markup"].inline_keyboard[0][0].url.endswith("bbch_17_autotrade" if report else "bbch_17")
    assert second["photo"] == "cached"


@pytest.mark.asyncio
async def test_button_rejection_keeps_verified_caption_emoji(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    rejected = TelegramBadRequest(method=SendPhoto(chat_id=100, photo="x"), message="BUTTON_CUSTOM_EMOJI_INVALID")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("💰", "12345678901"), ("✅", "12345678902"))),
                          send_photo=AsyncMock(side_effect=[rejected, SimpleNamespace(message_id=5)]))
    campaign = channel_funnel.quick_campaign("deposit", "ru", 0)
    await service.send_campaign(bot, 100, 9, campaign, [b"test"])
    first, second = [call.kwargs for call in bot.send_photo.await_args_list]
    assert first["caption"] == second["caption"] and 'emoji-id="12345678901"' in second["caption"]
    assert first["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id == "12345678901"
    assert second["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id is None


@pytest.mark.asyncio
async def test_small_verified_pack_is_used_in_channel_and_bot_without_matching_glyphs(request, monkeypatch, caplog):
    mint = request.getfixturevalue("oauth")
    from datetime import datetime, timezone
    import logging
    from aiogram.types import Chat, Message, MessageEntity
    from bot.editor import channel_funnel, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    caplog.set_level(logging.INFO)
    mark = "🔷"
    icon = "12345678944"
    campaign = channel_funnel.quick_campaign("deposit", "ru", 0)
    channel_receipt = Message(message_id=1, date=datetime.now(timezone.utc), chat=Chat(id=-100, type="channel"),
                              caption="The API accepted the caption but omitted its entities.")
    bot_receipt = Message(message_id=2, date=datetime.now(timezone.utc), chat=Chat(id=100, type="private"),
                          caption="Caption with a native emoji.",
                          caption_entities=[MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id=icon)])
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack((mark, icon))),
                          send_photo=AsyncMock(side_effect=[channel_receipt, bot_receipt]))
    await service.send_campaign(bot, -100, 17, campaign, [b"test"])
    await service.send_campaign(bot, 100, 17, campaign, [b"test"])
    for call in bot.send_photo.await_args_list:
        data = call.kwargs
        assert data["caption"].count("<tg-emoji") == 1
        assert data["caption"].startswith(f'<tg-emoji emoji-id="{icon}">{mark}</tg-emoji>')
        assert data["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id == icon
        assert data["reply_markup"].inline_keyboard[0][0].url.endswith("bbch_17")
    assert "channel post 17 caption requested=1 retained=0" in caplog.text
    assert "bot post 17 caption requested=1 retained=1" in caplog.text
    assert bot.send_photo.await_count == 2  # accepted channel post is never duplicated


@pytest.mark.asyncio
async def test_rich_story_without_a_matching_glyph_gets_verified_heading_mark(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import RichTextCustomEmoji
    from bot.editor import product_story, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "webapp_base", "https://fixture.invalid")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    icon = "12345678945"
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔷", icon))),
                          send_rich_message=AsyncMock(return_value=SimpleNamespace(message_id=9)))
    await service.send_campaign(bot, -100, 18, product_story.market_story("ru"), [b"cover"] * 5)
    heading = bot.send_rich_message.await_args.kwargs["rich_message"].blocks[0].text
    assert isinstance(heading[0], RichTextCustomEmoji)
    assert heading[0].custom_emoji_id == icon and heading[0].alternative_text == "🔷"
    assert heading[1] == " " + product_story.market_story("ru").headline


@pytest.mark.asyncio
async def test_transient_pack_refresh_failure_keeps_only_previously_verified_ids(request, monkeypatch):
    request.getfixturevalue("oauth")
    from aiogram.methods import GetStickerSet
    from bot import premium_emoji as pe

    bot = SimpleNamespace(get_sticker_set=AsyncMock(side_effect=[
        pack(("🔷", "12345678946")),
        TelegramNetworkError(method=GetStickerSet(name="binodex"), message="temporary network issue"),
    ]))
    assert await pe.refresh_brand_pack(bot)
    monkeypatch.setattr(pe, "_refresh_after", 0)
    assert await pe.refresh_brand_pack(bot)
    assert pe.verified_brand_ids() == {"12345678946"}


@pytest.mark.asyncio
async def test_verified_keyboard_preserves_unmatched_leading_glyph_and_exact_match(request):
    request.getfixturevalue("oauth")
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from bot import premium_emoji as pe
    from bot.editor import service

    await pe.refresh_brand_pack(SimpleNamespace(get_sticker_set=AsyncMock(
        return_value=pack(("🔷", "12345678947"), ("✅", "12345678948")))))
    first = InlineKeyboardButton(text="🚀 Открыть", url="https://example.invalid/first")
    second = InlineKeyboardButton(text="✅ Готово", callback_data="fixture")
    only_glyph = InlineKeyboardButton(text="🔷", callback_data="glyph")
    original = InlineKeyboardMarkup(inline_keyboard=[[first], [second], [only_glyph]])
    branded = service._brand_keyboard(original, verified=True)
    primary = branded.inline_keyboard[0][0]
    matched = branded.inline_keyboard[1][0]
    assert primary.text == first.text  # decorative mark must not replace an unmatched semantic glyph
    assert primary.icon_custom_emoji_id == "12345678947"
    assert primary.url == first.url
    assert matched.text == "Готово" and matched.icon_custom_emoji_id == "12345678948"
    assert matched.callback_data == second.callback_data
    assert branded.inline_keyboard[2][0] == only_glyph
    assert original.inline_keyboard[0][0] == first


@pytest.mark.asyncio
async def test_brand_receipt_counts_only_requested_ids_and_matching_button_slots(request, monkeypatch):
    request.getfixturevalue("oauth")
    from datetime import datetime, timezone
    from aiogram.types import Chat, InlineKeyboardButton, InlineKeyboardMarkup, Message, MessageEntity
    from bot import premium_emoji as pe
    from bot.editor import service

    a, b = "12345678949", "12345678950"
    await pe.refresh_brand_pack(SimpleNamespace(get_sticker_set=AsyncMock(
        return_value=pack(("🔷", a), ("✅", b)))))
    receipts = []
    monkeypatch.setattr(service, "_log_brand_receipt", lambda *args: receipts.append(args))
    def button(label, icon, suffix):
        return InlineKeyboardButton(text=label, icon_custom_emoji_id=icon,
                                    url="https://example.invalid/" + suffix)

    # Two A requested; the response has one A and two B. Counter membership in the
    # pack cannot count the substitute or extra B as retained. Buttons A/B are
    # swapped, so neither was retained at its requested location.
    caption = f'<tg-emoji emoji-id="{a}">🔷</tg-emoji><tg-emoji emoji-id="{a}">🔷</tg-emoji>'
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[button("First", a, "1"), button("Second", b, "2")]])
    accepted_keyboard = InlineKeyboardMarkup(inline_keyboard=[[button("First", b, "1"), button("Second", a, "2")]])
    receipt = Message(message_id=1, date=datetime.now(timezone.utc), chat=Chat(id=100, type="private"),
                      caption="🔷✅✅",
                      caption_entities=[MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id=a),
                                        MessageEntity(type="custom_emoji", offset=2, length=1, custom_emoji_id=b),
                                        MessageEntity(type="custom_emoji", offset=3, length=1, custom_emoji_id=b)],
                      reply_markup=accepted_keyboard)
    service._note_brand_receipt(receipt, "bot", 17, ids=pe.verified_brand_ids(), caption=caption, keyboard=keyboard)
    assert receipts == [("bot", 17, "caption", 2, 1), ("bot", 17, "buttons", 2, 0)]
    # A missing row or extra row cannot count as retained either. Existing exact
    # receipt and missing reply markup are also distinct, never a send retry.
    for markup, expected in [(keyboard, 2), (None, 0),
                             (InlineKeyboardMarkup(inline_keyboard=[[button("First", a, "1")]]), 1)]:
        receipts.clear()
        service._note_brand_receipt(receipt.model_copy(update={"reply_markup": markup}),
                                    "bot", 18, ids=pe.verified_brand_ids(), keyboard=keyboard)
        assert receipts == [("bot", 18, "buttons", 2, expected)]


@pytest.mark.asyncio
async def test_brand_rich_receipt_excludes_unrequested_verified_ids(request, monkeypatch):
    request.getfixturevalue("oauth")
    from datetime import datetime, timezone
    from aiogram.types import (Chat, InputRichBlockParagraph, InputRichMessage, Message,
                               RichBlockParagraph, RichMessage, RichTextCustomEmoji)
    from bot import premium_emoji as pe
    from bot.editor import service

    a, b = "12345678951", "12345678952"
    await pe.refresh_brand_pack(SimpleNamespace(get_sticker_set=AsyncMock(
        return_value=pack(("🔷", a), ("✅", b)))))
    requested = InputRichMessage(blocks=[InputRichBlockParagraph(
        text=[RichTextCustomEmoji(custom_emoji_id=a, alternative_text="🔷")])])
    accepted = RichMessage(blocks=[RichBlockParagraph(
        text=[RichTextCustomEmoji(custom_emoji_id=b, alternative_text="✅")])])
    receipt = Message(message_id=1, date=datetime.now(timezone.utc),
                      chat=Chat(id=100, type="private"), rich_message=accepted)
    receipts = []
    monkeypatch.setattr(service, "_log_brand_receipt", lambda *args: receipts.append(args))
    service._note_brand_receipt(receipt, "bot", 19, ids=pe.verified_brand_ids(), story=requested)
    assert receipts == [("bot", 19, "rich", 1, 0)]


@pytest.mark.asyncio
async def test_channel_button_rejection_does_not_discard_caption(request, monkeypatch, caplog):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import Message
    from bot.services import channel_posts
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", "12345678901"), ("🚀", "12345678902"))))
    receipt = Message.model_validate({"message_id": 4, "date": 1, "chat": {"id": -100, "type": "channel"},
        "caption": "🔥 Учебная проверка", "caption_entities": [
            {"type": "custom_emoji", "offset": 0, "length": 2, "custom_emoji_id": "12345678901"}]})
    photo = AsyncMock(side_effect=[TelegramBadRequest(method=SendPhoto(chat_id=-100, photo="x"),
                                                      message="BUTTON_ICON_INVALID"), receipt])
    post = channel_posts.Post("series", "ru", "🔥 Учебная проверка", b"test")
    with caplog.at_level("INFO"):
        assert await channel_posts.send(post, photo, AsyncMock(), premium=True, bot=bot) is receipt
    first, second = [c.args for c in photo.await_args_list]
    assert first[1] == second[1]
    assert "12345678901" in second[1]
    assert first[2].inline_keyboard[0][0].icon_custom_emoji_id == "12345678902"
    assert second[2].inline_keyboard[0][0].icon_custom_emoji_id is None
    assert first[2].inline_keyboard[0][0].url == second[2].inline_keyboard[0][0].url
    assert "caption requested=1 retained=1" in caplog.text
    assert "buttons requested=1 retained=0" in caplog.text


@pytest.mark.asyncio
async def test_channel_missing_emoji_receipt_is_logged_without_reposting(request, monkeypatch, caplog):
    request.getfixturevalue("oauth")
    from aiogram.types import Message
    from bot.services import channel_posts
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", "12345678901"))))
    receipt = Message.model_validate({"message_id": 4, "date": 1, "chat": {"id": -100, "type": "channel"},
                                    "text": "🔥 Учебная проверка"})
    send_text = AsyncMock(return_value=receipt)
    post = channel_posts.Post("morning", "ru", "🔥 Учебная проверка")
    with caplog.at_level("INFO"):
        assert await channel_posts.send(post, AsyncMock(), send_text, premium=True, bot=bot) is receipt
    send_text.assert_awaited_once()
    assert "text requested=1 retained=0" in caplog.text


@pytest.mark.asyncio
async def test_studio_channel_uses_verified_pack_and_does_not_replay_network_error(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import profit_web
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", "12345678901"), ("🚀", "12345678902"))),
                          send_photo=AsyncMock(side_effect=TelegramNetworkError(
                              method=SendPhoto(chat_id=-100, photo="x"), message="synthetic timeout")))
    with pytest.raises(TelegramNetworkError):
        await profit_web._send_binodex(bot, -100, {"text": "🔥 Учебная проверка", "image": b"test"},
                                      ("series", "ru"), None)
    bot.get_sticker_set.assert_awaited_once_with("binodex")
    bot.send_photo.assert_awaited_once()
    assert 'emoji-id="12345678901"' in bot.send_photo.await_args.kwargs["caption"]


@pytest.mark.asyncio
async def test_editor_channel_fallback_receipt_keeps_original_requested_count(request, monkeypatch, caplog):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import Message
    from bot.editor import channel_funnel, service
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    receipt = Message.model_validate({"message_id": 12, "date": 1, "chat": {"id": -100, "type": "channel"},
                                    "caption": "Synthetic example"})
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("✅", "12345678901"))),
                          send_photo=AsyncMock(side_effect=[
                              TelegramBadRequest(method=SendPhoto(chat_id=-100, photo="x"),
                                                 message="invalid custom emoji"), receipt]))
    with caplog.at_level("INFO"):
        assert await service.send_campaign(bot, -100, 99, channel_funnel.quick_campaign("copy", "ru", 0),
                                           [b"fixture"]) is receipt
    assert "channel post 99 caption requested=3 retained=0" in caplog.text
    assert bot.send_photo.await_count == 2


@pytest.mark.asyncio
async def test_channel_receipt_keeps_original_pack_during_fallback(request, monkeypatch, caplog):
    request.getfixturevalue("oauth")
    from aiogram.types import Message
    from bot import premium_emoji as pe
    from bot.services import channel_posts

    a, b = "12345678961", "12345678962"
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔥", a))))
    receipt = Message.model_validate({"message_id": 61, "date": 1, "chat": {"id": -100, "type": "channel"},
        "text": "🔥 Учебная проверка"})
    calls = []

    async def deliver(body, keyboard):
        calls.append(body)
        if len(calls) == 1:
            # A concurrent send refreshes the cached pack during this await.
            bot.get_sticker_set.return_value = pack(("🔥", b))
            monkeypatch.setattr(pe, "_refresh_after", 0)
            assert await pe.refresh_brand_pack(bot)
            raise TelegramBadRequest(method=SendMessage(chat_id=-100, text=body), message="invalid custom emoji")
        return receipt

    post = channel_posts.Post("morning", "ru", "🔥 Учебная проверка")
    with caplog.at_level("INFO"):
        assert await channel_posts.send(post, AsyncMock(), deliver, premium=True, bot=bot) is receipt
    assert calls == [f'<tg-emoji emoji-id="{a}">🔥</tg-emoji> Учебная проверка', post.text]
    assert pe.verified_brand_ids() == {b}
    assert "text requested=1 retained=0" in caplog.text


@pytest.mark.asyncio
async def test_editor_receipt_keeps_original_pack_across_send(request, monkeypatch, caplog):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import Message
    from bot import premium_emoji as pe
    from bot.editor import channel_funnel, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    a, b = "12345678963", "12345678964"
    receipt = Message.model_validate({"message_id": 63, "date": 1, "chat": {"id": -100, "type": "channel"},
        "caption": "✅", "caption_entities": [{"type": "custom_emoji", "offset": 0, "length": 1, "custom_emoji_id": a}]})
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("✅", a))))

    async def deliver(**kwargs):
        assert kwargs["caption"].count(f'emoji-id="{a}"') == 3
        bot.get_sticker_set.return_value = pack(("✅", b))
        monkeypatch.setattr(pe, "_refresh_after", 0)
        assert await pe.refresh_brand_pack(bot)
        return receipt

    bot.send_photo = AsyncMock(side_effect=deliver)
    with caplog.at_level("INFO"):
        assert await service.send_campaign(bot, -100, 63, channel_funnel.quick_campaign("copy", "ru", 0),
                                           [b"fixture"]) is receipt
    bot.send_photo.assert_awaited_once()
    assert pe.verified_brand_ids() == {b}
    assert "channel post 63 caption requested=3 retained=1" in caplog.text


@pytest.mark.asyncio
async def test_editor_rich_receipt_keeps_original_pack_across_send(request, monkeypatch, caplog):
    mint = request.getfixturevalue("oauth")
    from aiogram.types import Message, RichBlockParagraph, RichMessage, RichTextCustomEmoji
    from bot import premium_emoji as pe
    from bot.editor import product_story, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "webapp_base", "https://fixture.invalid")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    a, b = "12345678965", "12345678966"
    receipt = Message.model_validate({"message_id": 65, "date": 1, "chat": {"id": -100, "type": "channel"}})
    receipt = receipt.model_copy(update={"rich_message": RichMessage(blocks=[
        RichBlockParagraph(text=[RichTextCustomEmoji(custom_emoji_id=a, alternative_text="🔷")])])})
    bot = SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(("🔷", a))))

    async def deliver(**kwargs):
        assert kwargs["rich_message"].blocks[0].text[0].custom_emoji_id == a
        bot.get_sticker_set.return_value = pack(("🔷", b))
        monkeypatch.setattr(pe, "_refresh_after", 0)
        assert await pe.refresh_brand_pack(bot)
        return receipt

    bot.send_rich_message = AsyncMock(side_effect=deliver)
    with caplog.at_level("INFO"):
        assert await service.send_campaign(bot, -100, 65, product_story.market_story("ru"), [b"cover"] * 5) is receipt
    bot.send_rich_message.assert_awaited_once()
    assert pe.verified_brand_ids() == {b}
    assert "channel post 65 rich requested=1 retained=1" in caplog.text


def visual_fixture(*, title="Binodex", reverse=False, short=False, duplicate=False):
    """Synthetic API receipt with the four association labels observed in production."""
    labels = ("⚡", "🔥", "❤️", "💎")
    pairs = [(labels[i % 4], str(8000000000000000000 + i)) for i in range(42)]
    if reverse:
        pairs[16], pairs[32] = pairs[32], pairs[16]
    if duplicate:
        pairs[32] = (pairs[32][0], pairs[16][1])
    from aiogram.types import PhotoSize

    fixture = pack(*(pairs[:8] if short else pairs))
    stickers = []
    for sticker in fixture.stickers:
        original_position = int(sticker.custom_emoji_id) - 8000000000000000000
        thumb = PhotoSize(file_id=f"thumb-{original_position}", file_unique_id=f"thumb-unique-{original_position}",
                          width=100, height=100)
        stickers.append(sticker.model_copy(update={"thumbnail": thumb}))
    return fixture.model_copy(update={"title": title, "stickers": stickers})


def visual_bytes(position):
    """Synthetic static thumbnail matching the public reference silhouette."""
    from io import BytesIO

    from PIL import Image
    from bot import premium_emoji as pe
    from bot.brand_visuals import REFERENCE

    shape = pe._VISUAL_SLOTS.get(position, ("check_badge", ()))[0]
    ratio, rows = REFERENCE[shape]
    mask = Image.new("RGBA", (24, 24))
    mask.putdata([(77, 223, 172, 255) if int(rows[y*6:y*6+6], 16) & (1 << x)
                  else (0, 0, 0, 0) for y in range(24) for x in range(24)])
    resized = mask.resize((max(8, round(96 * ratio / 100)), 96), Image.Resampling.NEAREST)
    output = BytesIO()
    resized.save(output, format="PNG")
    return output.getvalue()


async def visual_download(thumb, *, destination, timeout):
    assert timeout == 2
    destination.write(visual_bytes(int(thumb.file_id.split("-")[-1])))
    destination.seek(0)
    return destination


def visual_bot(receipt):
    return SimpleNamespace(get_sticker_set=AsyncMock(return_value=receipt),
                           download=AsyncMock(side_effect=visual_download))


@pytest.mark.asyncio
async def test_brand_visual_check_works_when_set_uses_generic_association_labels(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe
    from bot.services import channel_copy as copy

    receipt = visual_fixture()
    bot = visual_bot(receipt)
    assert await pe.refresh_brand_pack(bot)
    expected = receipt.stickers[32].custom_emoji_id
    assert pe.brand_id_for_glyph("✅") == expected
    assert pe.brand_id_for_glyph("✔️") == expected
    assert pe.brand_id_for_glyph("☑️") == expected
    # Other clearly identifiable icons from the owner's visible layout.
    assert pe.brand_id_for_glyph("📈") == receipt.stickers[6].custom_emoji_id
    assert pe.brand_id_for_glyph("📊") == receipt.stickers[6].custom_emoji_id
    assert pe.brand_id_for_glyph("🌍") == receipt.stickers[13].custom_emoji_id
    assert pe.brand_id_for_glyph("🚀") == receipt.stickers[37].custom_emoji_id
    assert pe.brand_id_for_glyph("🔗") == receipt.stickers[29].custom_emoji_id
    assert pe.brand_id_for_glyph("🔑") == receipt.stickers[17].custom_emoji_id
    assert pe.brand_id_for_glyph("🔓") == receipt.stickers[28].custom_emoji_id
    assert pe.brand_id_for_glyph("🔥") == receipt.stickers[34].custom_emoji_id
    assert pe.brand_id_for_glyph("❌") is None
    caption = copy.premium("⚡ 📈 Опционы в BinoDex App\n✅ Первый пункт\n✅ Второй пункт\n✅ Третий пункт", brand_only=True)
    assert caption.count(f'<tg-emoji emoji-id="{expected}">✅</tg-emoji>') == 3
    assert f'<tg-emoji emoji-id="{receipt.stickers[6].custom_emoji_id}">📈</tg-emoji>' in caption
    assert f'<tg-emoji emoji-id="{receipt.stickers[25].custom_emoji_id}">⚡</tg-emoji>' in caption
    assert copy.split_icon("✅ Готово", brand_only=True) == ("Готово", expected)
    assert copy.premium("<code>✅</code> <a href=\"https://example.invalid\">✅</a>", brand_only=True) == '<code>✅</code> <a href="https://example.invalid">✅</a>'
    assert pe.verified_brand_ids() == frozenset(s.custom_emoji_id for s in receipt.stickers)
    bot.get_sticker_set.assert_awaited_once_with("binodex")


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture_args", [{"short": True}, {"duplicate": True}, {"title": "Another visual layout"}])
async def test_visual_aliases_do_not_guess_on_unverified_layout(request, fixture_args):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe

    bot = visual_bot(visual_fixture(**fixture_args))
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") is None
    assert pe.brand_id_for_glyph("⚡") is not None


@pytest.mark.asyncio
async def test_visual_aliases_retire_when_verified_sticker_order_changes(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe

    get_set = AsyncMock(side_effect=[visual_fixture(), visual_fixture(), visual_fixture(reverse=True), visual_fixture()])
    bot = SimpleNamespace(get_sticker_set=get_set, download=AsyncMock(side_effect=visual_download))
    assert await pe.refresh_brand_pack(bot)
    first = pe.brand_id_for_glyph("✅")
    assert first is not None
    monkeypatch.setattr(pe, "_refresh_after", 0)
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") == first
    monkeypatch.setattr(pe, "_refresh_after", 0)
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") is None
    assert pe.brand_id_for_glyph("🔥") is not None
    # Restoring the verified artwork restores aliases, not merely its position.
    monkeypatch.setattr(pe, "_refresh_after", 0)
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") == first


@pytest.mark.asyncio
async def test_fresh_process_reordered_set_and_missing_thumbnail_never_guess(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe

    bot = visual_bot(visual_fixture(reverse=True))
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") is None
    assert pe.brand_id_for_glyph("🔗") is not None
    monkeypatch.setattr(pe, "_refresh_after", 0)
    bot.get_sticker_set.return_value = visual_fixture()
    bot.download.side_effect = RuntimeError("synthetic unavailable thumbnail")
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") is None
    assert pe.brand_id_for_glyph("⚡") is not None


@pytest.mark.asyncio
async def test_visual_alias_is_verified_even_if_sticker_has_no_association(request):
    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe

    receipt = visual_fixture()
    stickers = list(receipt.stickers)
    expected = stickers[32].custom_emoji_id
    stickers[32] = stickers[32].model_copy(update={"emoji": None})
    receipt = receipt.model_copy(update={"stickers": stickers})
    assert await pe.refresh_brand_pack(visual_bot(receipt))
    assert pe.brand_id_for_glyph("✅") == expected
    assert expected in pe.verified_brand_ids()


@pytest.mark.asyncio
async def test_visual_layout_reaches_real_sender_wire_without_publishing(request, monkeypatch):
    """Real aiogram multipart transport, fake localhost Telegram only."""
    mint = request.getfixturevalue("oauth")
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from aiogram import Bot
    from aiogram.client.telegram import TelegramAPIServer
    from aiogram.client.default import DefaultBotProperties
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from bot.editor import campaign_posts, service
    from bot.middleware.brand_emoji import BrandEmojiMiddleware

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    fixture = visual_fixture()
    check_id = fixture.stickers[32].custom_emoji_id
    calls = []

    async def telegram(req):
        method = req.match_info["method"].lower()
        fields = await req.post() if req.content_type != "application/json" else await req.json()
        calls.append((method, {k: v for k, v in fields.items() if isinstance(v, str)}))
        if method == "getstickerset":
            assert fields["name"] == "binodex"
            return web.json_response({"ok": True, "result": fixture.model_dump(mode="json", exclude_none=True)})
        if method == "getfile":
            index = int(fields["file_id"].split("-")[-1])
            return web.json_response({"ok": True, "result": {"file_id": fields["file_id"],
                "file_unique_id": fields["file_id"], "file_path": f"visual/{index}.png"}})
        assert method in ("sendphoto", "sendmessage")
        result = {"message_id": len(calls), "date": 1, "chat": {"id": 100, "type": "private"}}
        if method == "sendphoto":
            result.update({"caption": "⚡ Проверка\n✅ Первый\n✅ Второй\n✅ Третий",
                           "photo": [{"file_id": "synthetic", "file_unique_id": "synthetic", "width": 1, "height": 1}]})
        else:
            result["text"] = "✅ Готово"
        return web.json_response({"ok": True, "result": result})

    async def artwork(req):
        index = int(req.match_info["index"])
        return web.Response(body=visual_bytes(index), content_type="image/png")

    app = web.Application()
    app.router.add_post("/bot{token}/{method}", telegram)
    app.router.add_get("/file/bot{token}/visual/{index}.png", artwork)
    async with TestServer(app) as server:
        session = AiohttpSession(api=TelegramAPIServer.from_base(str(server.make_url("/")).rstrip("/")))
        session.middleware(BrandEmojiMiddleware())
        async with Bot("123456789:fixture-not-real-token", session=session,
                       default=DefaultBotProperties(parse_mode="HTML")) as bot:
            campaign = campaign_posts.Campaign("feature", "ru", "⚡ Проверка", "", "",
                                              "⚡ Проверка\n✅ Первый\n✅ Второй\n✅ Третий", "", None)
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="✅ Готово", url="https://example.invalid")]])
            await service.send_campaign(bot, 100, 1, campaign, [b"fixture"], reply_markup=keyboard)
            await bot.send_message(100, "✅ Готово")
    assert [method for method, _ in calls if method in ("getstickerset", "sendphoto", "sendmessage")] == ["getstickerset", "sendphoto", "sendmessage"]
    photo = next(body for method, body in calls if method == "sendphoto")
    text = next(body for method, body in calls if method == "sendmessage")
    assert photo["caption"].count(f'<tg-emoji emoji-id="{check_id}">✅</tg-emoji>') == 3
    assert check_id in photo["reply_markup"]
    assert text["text"] == f'<tg-emoji emoji-id="{check_id}">✅</tg-emoji> Готово'


@pytest.mark.asyncio
async def test_visual_read_timeout_keeps_only_completed_confirmations(request, monkeypatch):
    import asyncio

    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe

    async def limited_download(thumb, *, destination, timeout):
        if thumb.file_id == "thumb-32":
            return await visual_download(thumb, destination=destination, timeout=timeout)
        await asyncio.sleep(60)

    bot = visual_bot(visual_fixture())
    bot.download.side_effect = limited_download
    monkeypatch.setattr(pe, "_VISUAL_READ_TIMEOUT", 0.15)
    assert await pe.refresh_brand_pack(bot)
    assert pe.brand_id_for_glyph("✅") == visual_fixture().stickers[32].custom_emoji_id
    assert pe.brand_id_for_glyph("🚀") is None
    assert pe.brand_id_for_glyph("⚡") is not None


def test_visual_shape_distinguishes_the_check_from_a_badge(request):
    request.getfixturevalue("oauth")
    from bot.brand_visuals import confirmed_visual

    assert confirmed_visual(visual_bytes(32), "check")
    assert not confirmed_visual(visual_bytes(16), "check")
    assert not confirmed_visual(visual_bytes(6), "check")
    assert not confirmed_visual(b"not a thumbnail", "check")
    assert not confirmed_visual(b"x" * (256 * 1024 + 1), "check")


@pytest.mark.asyncio
async def test_concurrent_message_can_use_direct_pack_while_visual_reads_pending(request):
    import asyncio

    request.getfixturevalue("oauth")
    from bot import premium_emoji as pe

    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_download(thumb, *, destination, timeout):
        entered.set()
        await release.wait()
        return await visual_download(thumb, destination=destination, timeout=timeout)

    bot = visual_bot(visual_fixture())
    bot.download.side_effect = delayed_download
    first = asyncio.create_task(pe.refresh_brand_pack(bot))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        assert await asyncio.wait_for(pe.refresh_brand_pack(bot), timeout=0.1)
        assert pe.brand_id_for_glyph("⚡") is not None
        assert pe.brand_id_for_glyph("✅") is None
    finally:
        release.set()
        assert await first
    assert pe.brand_id_for_glyph("✅") == visual_fixture().stickers[32].custom_emoji_id
