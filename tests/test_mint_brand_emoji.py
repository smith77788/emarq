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


def test_join_us_opens_platform_in_channel_and_localized_bot_report(request, monkeypatch):
    from dataclasses import replace

    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, publication_locale, service
    from bot.services import channel_posts

    monkeypatch.setattr(mint.settings, "broker_platform_url", "https://binodex.app")
    monkeypatch.setattr(mint.settings, "platform_app_url", "")
    monkeypatch.setattr(mint.settings, "partner_code", "fixture")
    monkeypatch.setattr(mint.settings, "manager_username", "@our_manager")
    report = campaign_posts.Campaign("weekstats", "ru", "Итоги недели", "", "", "Итоги недели", "", None,
                                     report_image="synthetic-image")
    translation = replace(report, language="en", report_image=None)
    keyboards = (service.campaign_buttons(7, report), publication_locale.private_buttons(7, translation, report),
                 channel_posts.keyboard("weekstats", "ru"))
    for keyboard in keyboards:
        joins = [button for row in keyboard.inline_keyboard for button in row if button.text == "JOIN US"]
        assert len(joins) == 1 and joins[0].url == "https://binodex.app/trade?r=fixture"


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
