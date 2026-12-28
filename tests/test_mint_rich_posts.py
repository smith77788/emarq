"""Channel posts in the owner's reference form: fresh banner, rich caption, one section button."""
from datetime import datetime, timedelta, timezone
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto
from test_mint_oauth_admit import oauth  # noqa: F401 - isolated MINT module fixture


def test_every_topic_has_reference_form_and_section_button(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot import premium_emoji
    from bot.editor import channel_funnel, rich_posts, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    for topic in ("mini_app", "markets", "autotrade", "copy", "deposit", "withdraw", "referral"):
        for language in ("ru", "en"):
            for edition in range(4):
                post = channel_funnel.quick_campaign(topic, language, edition)
                title, lead, bullets = post.caption.split("\n\n")
                assert rich_posts.is_post(post) and not title[0].isalnum() and title[1:3].strip()
                assert "**" in lead and all(line.startswith("✅ ") for line in bullets.splitlines())
                assert len(bullets.splitlines()) == (2 if topic == "deposit" else 3)
                if topic != "deposit":
                    assert "MINT" not in post.caption
                button = service.campaign_buttons(7, post, premium=True).inline_keyboard[0][0]
                assert button.style == "success" and button.icon_custom_emoji_id in premium_emoji.ALLOWED
                mode = post.rich.get("mode")
                assert button.url.endswith(f"bbch_7_{mode}" if mode else "bbch_7")

    forex = channel_funnel.quick_campaign("markets", "ru", 0)
    assert forex.button == "⚡ Открыть Forex" and forex.rich["mode"] == "forex"
    text = "📈 Forex теперь в BinoDex App\n\nПары **в одном аккаунте**.\n\n✅ Раз\n✅ Два\n✅ Три"
    html = rich_posts.caption_html(text)
    assert html.startswith("📈 <b>Forex теперь в BinoDex App</b>\n\n") and "<b>в одном аккаунте</b>" in html
    premium = rich_posts.caption_html(text, premium=True)
    assert premium.count(f'emoji-id="{premium_emoji.CHECK}"') == 3 and "<b>Forex теперь в BinoDex App</b>" in premium


def test_wording_walks_every_combination_before_repeating(request):
    request.getfixturevalue("oauth")
    from itertools import permutations

    from bot.editor import rich_posts

    for topic, languages in rich_posts.POOLS.items():
        for language, pools in languages.items():
            for pool in pools:
                total = len(pool.titles) * len(pool.leads) * len(list(permutations(pool.bullets, 3)))
                texts = {rich_posts._wording(pool, number)[0] for number in range(total)}
                assert len(texts) == total >= 100, (topic, language)


def test_banners_are_fresh_for_every_post_and_stable_between_preview_and_send(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, rich_posts, service
    from bot.services import channel_posts

    monkeypatch.setattr(channel_posts, "promo", lambda: None)

    cfg = {"timezone": "UTC", "hours": "09:00,12:00,15:00,18:00,21:00", "policy": {"program": {}}}
    start = datetime(2027, 1, 4, tzinfo=timezone.utc)
    pictures, seeds = set(), set()
    for day in range(3):
        for index, clock in enumerate(cfg["hours"].split(",")):
            at = start + timedelta(days=day, hours=int(clock[:2]))
            post, _ = channel_funnel.plan_slot(cfg, "ru", at, (at, index))
            campaign, rotation = channel_funnel.unpack(post)
            seeds.add((campaign.rich or {}).get("seed", rotation))
            # Compare digests: a byte-by-byte diff of two PNGs takes pytest minutes to print.
            picture = hashlib.sha256(service.campaign_images(campaign, rotation)[0]).hexdigest()
            again = hashlib.sha256(service.campaign_images(*channel_funnel.unpack(post))[0]).hexdigest()
            assert again == picture
            pictures.add(picture)
    assert len(seeds) == len(pictures) == 15

    # The same wording on another day still gets a new banner.
    same = channel_funnel.quick_campaign("copy", "ru", 0)
    first, second = rich_posts.fresh(same, 1), rich_posts.fresh(same, 2)
    assert first.caption == second.caption
    assert hashlib.sha256(service.campaign_images(first, 0)[0]).digest() != hashlib.sha256(
        service.campaign_images(second, 0)[0]).digest()


@pytest.mark.asyncio
async def test_premium_refusal_resends_the_same_post_with_ordinary_emoji(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", True)
    refused = TelegramBadRequest(method=SendPhoto(chat_id=1, photo="x"), message="DOCUMENT_INVALID")
    bot = SimpleNamespace(send_photo=AsyncMock(side_effect=[refused, SimpleNamespace(message_id=5)]))
    post = channel_funnel.quick_campaign("copy", "ru", 0)
    sent = await service.send_campaign(bot, -100, 9, post, service.campaign_images(post, 0))
    assert sent.message_id == 5
    first, second = (call.kwargs for call in bot.send_photo.await_args_list)
    assert "<tg-emoji" in first["caption"] and "<tg-emoji" not in second["caption"]
    assert first["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id
    plain = second["reply_markup"].inline_keyboard[0][0]
    assert plain.text == "⚡ Открыть копитрейдинг" and plain.url.endswith("bbch_9_copy")


def test_owner_edit_keeps_the_banner_headline(request):
    request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, channel_web

    post = channel_funnel.quick_campaign("markets", "ru", 0)
    packed = channel_funnel.packed(post, 3)
    text = "📈 Свой заголовок\n\nСвой **текст**.\n\n✅ Пункт"
    body, media = channel_web._edited_content({"body": post.caption, "media_id": packed, "media_type": "funnel"},
                                              {"caption": text})
    edited, _ = channel_funnel.unpack({"body": body, "media_id": media})
    assert edited.caption == text and (edited.headline, edited.highlight) == (post.headline, post.highlight)
    assert edited.rich == {**post.rich, "owner_edited": True}


@pytest.mark.asyncio
async def test_editorial_localizes_every_product_and_preserves_market_route(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, publication_locale
    from bot.i18n import available_langs
    from bot.services import translate

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    translation = AsyncMock(return_value=None)
    monkeypatch.setattr(translate, "editorial", translation)
    assert publication_locale.recipient_language("ru", "BR") == "pt"
    assert publication_locale.recipient_language("ru", "BR", locked=True) == "ru"
    assert publication_locale.recipient_language("es-MX", "BR") == "es"
    assert publication_locale.recipient_language(None, None) == "en"
    for language in available_langs():
        for topic in ("mini_app", "markets", "autotrade", "copy", "deposit", "withdraw", "referral"):
            source = channel_funnel.quick_campaign(topic, "ru", 0)
            edition = await publication_locale.localize(source, language, 0)
            assert edition.language == language
            if language != "ru":
                assert edition.caption != source.caption
            if topic == "markets":
                button = publication_locale.private_buttons(7, edition, source).inline_keyboard[0][0]
                assert button.url.endswith("bbch_7_forex")
    translation.assert_not_awaited()


@pytest.mark.asyncio
async def test_custom_localization_keeps_approved_offer_values(request, monkeypatch):
    request.getfixturevalue("oauth")
    from dataclasses import replace
    from bot.editor import channel_funnel, publication_locale
    from bot.services import translate

    stock = channel_funnel.quick_campaign("deposit", "ru", 1)
    post = replace(stock, caption="Пополнение от $200 с BIG100", rich={**stock.rich, "owner_edited": True})
    translated = {"headline": "Prepara tu saldo", "highlight": "hoy", "button": "💰 Ingresar",
                  "caption": "Deposita desde $200 con BIG100"}
    engine = AsyncMock(return_value=translated)
    monkeypatch.setattr(translate, "editorial", engine)
    edition = await publication_locale.localize(post, "es", 1)
    engine.assert_awaited_once()
    assert edition.caption == translated["caption"] and edition.button == translated["button"]
    engine.return_value = {**translated, "caption": "Deposita desde $20 con BIG100"}
    assert await publication_locale.localize(post, "es", 1) is None
    engine.return_value = None
    assert await publication_locale.localize(post, "es", 1) is None


@pytest.mark.asyncio
async def test_classic_banners_and_rich_layouts_are_in_rotation(request, monkeypatch):
    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, channel_funnel, product_story, service

    monkeypatch.setattr(mint.settings, "webapp_base", "https://example.invalid")
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    designs = [channel_funnel.quick_campaign("deposit", "ru", edition) for edition in range(3)]
    assert {post.rich["artwork"] for post in designs} == {"classic", "studio", "glass"}
    rotation = [channel_funnel.quick_campaign("deposit", "ru", edition) for edition in range(12)]
    assert len({(post.rich["artwork"], post.rich["composition"]) for post in rotation}) >= 10
    assert len({hashlib.sha256(service.campaign_images(post, i)[0]).digest()
                for i, post in enumerate(rotation)}) == len(rotation)
    formatted = [campaign_posts.publication_caption(post) for post in designs]
    assert "✅ " in formatted[0] and "<blockquote>" in formatted[1] and "• " in formatted[2]
    for topic in ("markets", "copy"):
        story = channel_funnel.quick_campaign(topic, "en", 5)
        assert len(product_story.sections(story)) == 4
        assert len(service.campaign_images(story, 5)) == 5
    telegram = SimpleNamespace(
        send_rich_message=AsyncMock(side_effect=TelegramBadRequest(
            method=SendPhoto(chat_id=1, photo="fixture"), message="unsupported layout")),
        send_photo=AsyncMock(return_value=SimpleNamespace(message_id=33)),
    )
    assert (await service.send_campaign(telegram, 1, 7, story, [b"cover"] * 5)).message_id == 33
    assert telegram.send_photo.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url.endswith("bbch_7_copy")


def test_studio_catalog_uses_each_scene_before_repeating(request):
    request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, rich_posts

    assets = {path.stem.removeprefix("studio-") for path in campaign_posts.ART_DIR.glob("studio-*.jpg")}
    catalog = campaign_posts.STUDIO_LIBRARY
    assert len(assets) == 30
    assert set().union(*map(set, catalog.values())) == assets
    for topic, kind in rich_posts.KINDS.items():
        palette = catalog[kind]
        assert set(campaign_posts.STUDIO_SCENES[kind]) <= set(palette)
        posts = [rich_posts.campaign(topic, "ru", i) for i in range(72)]
        studio = [post for post in posts if post.rich["artwork"] == "studio"]
        assert tuple(post.rich["studio_scene"] for post in studio[:len(palette)]) == palette
        assert studio[len(palette)].rich["studio_scene"] == palette[0]
        fresh = rich_posts.fresh(studio[0], 991)
        assert fresh.rich["studio_scene"] == studio[0].rich["studio_scene"]


def test_banner_typography_prefers_supplied_gilroy_when_glyphs_exist(request):
    request.getfixturevalue("oauth")
    from bot.editor import campaign_posts

    for face in ("SemiBold", "Bold", "BoldItalic", "Black", "BlackItalic"):
        for locale, text in (("ru", "Внести депозит"), ("es", "Añade saldo"), ("uk", "Поповніть рахунок")):
            font = campaign_posts.headline_font(52, face, locale, text)
            assert font.path == str(campaign_posts.BANNER_FONTS / f"Gilroy-{face}.ttf")
    # The fallback is only tried for missing glyphs, irrespective of the publication language.
    assert all(ord(char) not in campaign_posts._GILROY_GLYPHS for char in "入金")


def test_russian_cover_titles_are_localized_in_all_product_pools(request):
    request.getfixturevalue("oauth")
    import re

    from bot.editor import rich_posts

    for topic in rich_posts.KINDS:
        for edition in range(40):
            post = rich_posts.campaign(topic, "ru", edition)
            assert re.search(r"[а-яё]", post.headline + post.highlight, re.IGNORECASE), (topic, edition)


def test_studio_has_readable_titles_inside_each_mobile_safe_area(request):
    request.getfixturevalue("oauth")
    from PIL import Image, ImageDraw
    from bot.editor import rich_posts, studio_art

    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for topic in rich_posts.KINDS:
        for lang in ("ru", "en"):
            for edition in range(12):
                campaign = rich_posts.campaign(topic, lang, edition)
                for (x0, y0, x1, y1), _, _ in studio_art.LAYOUTS:
                    lines, spacing = studio_art.headline_lines(draw, campaign, x1 - x0, y1 - y0)
                    assert lines and len(lines) <= 3 and spacing * len(lines) <= y1 - y0
                    assert min(face.size for _, face, _ in lines) >= 48
                    assert all(width <= x1 - x0 for _, _, width in lines)
