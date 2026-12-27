"""Channel posts in the owner's reference form: fresh banner, rich caption, one section button."""
import faulthandler
import os
import time as _time

_T0 = _time.time()  # TEMPORARY (CI hang hunt on #208): dump stacks into the step's own log if the run stalls.
try:
    _DUMP = open(f"/proc/{os.getppid()}/fd/1", "a")  # noqa: SIM115
    faulthandler.dump_traceback_later(240, exit=True, file=_DUMP)
except OSError:
    pass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto
from test_mint_oauth_admit import oauth  # noqa: F401 - isolated MINT module fixture


def test_aaa_timing_probe(request):  # TEMPORARY: always fails, to report timings from CI
    request.getfixturevalue("oauth")
    from bot.editor import banner_art, channel_funnel, rich_posts

    before = _time.time() - _T0
    post = rich_posts.fresh(channel_funnel.quick_campaign("copy", "ru", 0), 1)
    t = _time.time()
    banner_art.render(post)
    one = _time.time() - t
    import cProfile
    import io
    import pstats
    prof = cProfile.Profile()
    prof.enable()
    banner_art.render(rich_posts.fresh(post, 2))
    prof.disable()
    out = io.StringIO()
    pstats.Stats(prof, stream=out).sort_stats("tottime").print_stats(6)
    lines = [line for line in out.getvalue().splitlines() if line.strip()][-7:]
    raise AssertionError(f"before={before:.1f}s render={one:.2f}s | " + " || ".join(x.strip()[:110] for x in lines))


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
                assert "MINT" not in post.caption and len(bullets.splitlines()) == 3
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
            seeds.add(campaign.rich["seed"])
            picture = service.campaign_images(campaign, rotation)[0]
            assert picture[:8] == b"\x89PNG\r\n\x1a\n"
            assert service.campaign_images(*channel_funnel.unpack(post))[0] == picture
            pictures.add(picture)
    assert len(seeds) == len(pictures) == 15

    # The same wording on another day still gets a new banner.
    same = channel_funnel.quick_campaign("copy", "ru", 0)
    first, second = rich_posts.fresh(same, 1), rich_posts.fresh(same, 2)
    assert first.caption == second.caption
    assert service.campaign_images(first, 0) != service.campaign_images(second, 0)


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
    assert edited.rich == post.rich
