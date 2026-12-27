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
