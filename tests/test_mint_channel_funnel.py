"""Durable channel autopublishing with SQLite and a fake Telegram bot."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendPhoto

from test_mint_oauth_admit import oauth  # noqa: F401 - MINT module fixture


@pytest.mark.usefixtures("oauth")
def test_generated_reports_reconcile_series_day_and_week(monkeypatch):
    from bot.editor import channel_examples
    from bot.services import channel_cards, channel_copy
    from bot.services.result_model import KYIV

    reports = []

    def render(summary, path, lang, *, chart_period=None, **kwargs):
        reports.append((summary, chart_period, lang))
        path.write_bytes(b"card")

    monkeypatch.setattr(channel_cards, "render_series", render)
    monkeypatch.setattr(channel_cards, "render_day", render)

    at = datetime(2026, 12, 31, 20, 30, tzinfo=KYIV)
    image, caption = channel_examples.make("weekstats", at, 1, "ru")
    assert image == b"card"
    week, period, _ = reports[-1]
    assert period == (date(2026, 12, 24), date(2026, 12, 30))
    assert "24.12–30.12" in caption
    assert channel_copy.money(week.net, "ru", sign=True) in caption

    days = []
    for offset in range(7, 0, -1):
        day = at - timedelta(days=offset)
        channel_examples.make("series", day, 9, "en")
        series, _, _ = reports[-1]
        channel_examples.make("series", day.astimezone(timezone.utc), 17, "ru")
        assert reports[-1][0].trades == series.trades
        channel_examples.make("daystats", day + timedelta(days=1), 2, "ru")
        daily, daily_period, _ = reports[-1]
        assert series.trades == daily.trades
        assert daily_period == (day.date(), day.date())
        assert daily.net == series.net > 0
        days.append(daily)

    assert week.trades == [trade for day in days for trade in day.trades]
    for metric in ("net", "volume", "wins", "losses", "refunds", "n"):
        assert getattr(week, metric) == sum(getattr(day, metric) for day in days)
    assert week.losses * 10 <= week.wins + week.losses
    points, _, tip = channel_cards._editorial_buckets(week, "ru", period)
    assert tip == "30 ДЕК"
    assert points[-1][1] == week.net
    assert [pnl for _, pnl in points[1:]] == [sum(day.net for day in days[:n]) for n in range(1, 8)]

    channel_examples.make("series", at.replace(hour=2), 11, "ru")
    assert reports[-1][0].trades == days[-1].trades
    channel_examples.make("series", at, 11, "ru")
    assert all(trade.id not in {t.id for t in week.trades} for trade in reports[-1][0].trades)


@pytest.mark.usefixtures("oauth")
def test_generated_ledger_varies_and_grows_at_each_daily_close():
    from bot.editor import channel_examples
    from bot.services import channel_cards
    from bot.services.result_model import KYIV, summarize

    start = date(2026, 1, 1)
    days = [start + timedelta(days=i) for i in range(366)]
    summaries = [summarize(channel_examples._daily_trades(day), day=day.isoformat()) for day in days]
    assert all(s.net > 0 and s.curve[-1][1] == s.net for s in summaries)
    assert all(s.losses * 10 <= s.wins + s.losses for s in summaries)
    assert any(s.losses == 1 and s.wins == 9 for s in summaries)
    assert any(s.n < 10 for s in summaries)
    assert any(s.refunds for s in summaries)
    assert len({s.net for s in summaries}) > 30
    for day in (date(2026, 3, 29), date(2026, 10, 25)):
        daily = summaries[(day - start).days]
        points, _, tip = channel_cards._editorial_buckets(daily, "en", (day, day))
        last = datetime.fromtimestamp(points[-1][0], KYIV)
        assert (last.date(), last.hour, last.minute, last.second) == (day, 23, 59, 59)
        assert tip.startswith(str(day.day))
        assert points[-1][1] == daily.net


@pytest.mark.asyncio
async def test_channel_funnel_claim_rotation_pause_and_attribution(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.db.database import SCHEMA as LEADS_SCHEMA
    from bot.editor import channel_funnel, service, store
    from bot.services import channel_posts, runtime_flags

    bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=501)))
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "channel.db"))
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "editor_posts_enabled", False)
    monkeypatch.setattr(channel_posts, "promo", lambda: None)
    await store.init()
    async with store.connection() as db:
        await db.executescript(LEADS_SCHEMA)

    # Use a fixed day and align the editor, SQLite and rate-limit clock.
    now = datetime(2027, 1, 6, 10, 1, tzinfo=timezone.utc)
    clock = SimpleNamespace(time=lambda: now.timestamp())
    monkeypatch.setattr(store, "time", clock)
    monkeypatch.setattr(service, "time", clock)
    await store.attach(-10042, 42, "Fixture")
    await store.schedule("UTC", "10:00")
    await store.enable(True)
    await service.tick(bot, now=now)
    bot.send_photo.assert_not_awaited()
    assert await store.configure_funnel(-10042, 42, True, "ru")

    await service.tick(bot, now=now)
    await service.tick(bot, now=now)
    bot.send_photo.assert_awaited_once()
    sent = bot.send_photo.await_args.kwargs
    assert sent["chat_id"] == -10042 and sent["parse_mode"] == "HTML"
    first_caption = sent["caption"]
    first_image = sent["photo"].data
    assert first_image[:8] == b"\x89PNG\r\n\x1a\n"
    button = sent["reply_markup"].inline_keyboard[0][0]
    assert button.style == "success"
    payload = button.url.split("start=", 1)[1]
    await store.visit(payload, 777)
    await store.visit(payload, 777)
    async with store.connection() as db:
        await db.execute("INSERT INTO leads(tg_id,src,created_at,updated_at) VALUES(777,?,?,?)",
                         (payload, int(now.timestamp()), int(now.timestamp())))
        await db.execute("INSERT INTO postbacks(txid,tg_id,event,created_at) VALUES('r',777,'register',?)",
                         (int(now.timestamp()),))
        await db.execute("INSERT INTO postbacks(txid,tg_id,event,created_at) VALUES('d',777,'ftd',?)",
                         (int(now.timestamp()),))
        await db.commit()
    stats = (await store.metrics(-10042, include_conversions=True))[0]
    assert (stats["visitors"], stats["registrations"], stats["first_deposits"]) == (1, 1, 1)

    now += timedelta(days=1)
    bot.send_photo.reset_mock()
    retry = TelegramRetryAfter(method=SendPhoto(chat_id=-10042, photo="fixture"), message="rate", retry_after=4)
    bot.send_photo.side_effect = [retry, SimpleNamespace(message_id=502)]
    await service.tick(bot, now=now)
    await service.tick(bot, now=now)
    bot.send_photo.assert_awaited_once()
    now += timedelta(seconds=10)
    await service.tick(bot, now=now)
    assert bot.send_photo.await_count == 2
    second = bot.send_photo.await_args.kwargs
    assert first_caption != second["caption"] and first_image != second["photo"].data
    assert (await store.metrics(-10042))[0]["status"] == "sent"

    now += timedelta(days=1)
    await store.enable(False)
    await service.tick(bot, now=now)
    assert bot.send_photo.await_count == 2

    cfg = await store.channel()
    assert channel_funnel.current_slot(cfg, now + timedelta(minutes=11)) is None


@pytest.mark.asyncio
async def test_deposit_posts_publish_without_an_offer_and_resume_after_sign_in(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import channel_funnel, service, store
    from bot.services import channel_posts, runtime_flags

    tuesday = datetime(2027, 1, 5, 18, 1, tzinfo=timezone.utc)
    clock = SimpleNamespace(time=tuesday.timestamp)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "deposits.db"))
    monkeypatch.setattr(store, "time", clock)
    monkeypatch.setattr(service, "time", clock)
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(channel_posts, "promo", lambda: None)
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")

    await store.init()
    await store.attach(-10042, 42, "Fixture")
    await store.schedule("UTC", "10:00,18:00")
    await store.enable(True)
    await store.configure_funnel(-10042, 42, True, "ru")

    for language in ("ru", "en"):
        for count in (1, 2, 3):
            slots = [channel_funnel.editorial(language, tuesday + timedelta(days=day), i, count)
                     for day in range(7) for i in range(count)]
            deposits = [(post, creative) for post, creative in slots if post.kind == "deposit"]
            assert len(deposits) == 2
            assert len({post.caption for post, _ in deposits}) == 2
            assert len({creative % 6 for _, creative in deposits}) == 2
            assert all(post.expires is None for post, _ in deposits)

    bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=150)))
    await service.tick(bot, now=tuesday)
    await service.tick(bot, now=tuesday)
    bot.send_photo.assert_awaited_once()
    message = bot.send_photo.await_args.kwargs
    assert "Торговля связана с риском" not in message["caption"]
    button = message["reply_markup"].inline_keyboard[0][0]
    # Reference form: the glyph becomes the button's premium icon.
    from bot import premium_emoji
    assert (button.text, button.icon_custom_emoji_id) == ("Внести депозит", premium_emoji.MONEY)
    assert ("✅" in message["caption"] or "• " in message["caption"]) and "<b>" in message["caption"]
    payload = button.url.split("start=", 1)[1]
    assert payload.startswith("bbch_")
    assert await store.visit(payload, 123) == "deposit"
    assert await store.followup(123) == "deposit"


def test_deposit_caption_speaks_like_a_post_and_preserves_owner_edits(request):
    request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, channel_funnel

    assert channel_funnel.quick_campaign("deposit", "en", 1).caption.startswith("💰 Whose trades would you follow?\n\n")
    for language in ("ru", "en"):
        for variants in (channel_funnel._LEGACY_DEPOSIT_ANGLES, channel_funnel._PREVIOUS_DEPOSIT_ANGLES,
                         channel_funnel._DIRECT_DEPOSIT_ANGLES):
            for index, old in enumerate(variants[language]):
                current = channel_funnel.deposit_campaign(language, index)
                assert current.caption != f"{old.title}\n\n{old.detail}"
                assert "👇" in current.caption
                original = campaign_posts.build("deposit", language, {"title": old.title, "terms": old.detail})
                media = channel_funnel.packed(original, index)
                upgraded, _ = channel_funnel.unpack({"body": original.caption, "media_id": media})
                assert upgraded == current
                edited, _ = channel_funnel.unpack({"body": original.caption + " My edit.", "media_id": media})
                assert edited.caption.endswith(" My edit.")


def test_deposit_rotation_covers_nearly_five_years_without_repeating(request):
    request.getfixturevalue("oauth")
    from bot.editor import channel_funnel

    for language in ("ru", "en"):
        editions = [channel_funnel.deposit_campaign(language, edition) for edition in range(512)]
        captions = {campaign.caption for campaign in editions}
        assert len(captions) == 512
        assert len({(campaign.headline, campaign.highlight) for campaign in editions}) == 8
        assert all(caption.count("👇") == 1 and len(caption) < 480 for caption in captions)


@pytest.mark.asyncio
async def test_bonus_requires_live_terms_and_is_reserved_once(request, monkeypatch, tmp_path):
    request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, store
    from bot.services import channel_copy, channel_posts

    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "offer.db"))
    await store.init()
    await store.attach(-10042, 42, "Fixture")
    await store.schedule("UTC", "10:00")
    await store.enable(True)
    await store.configure_funnel(-10042, 42, True, "en")
    cfg = await store.channel()
    now = datetime(2027, 1, 5, 10, 1, tzinfo=timezone.utc)
    active = channel_copy.Promo("MINTTEST", 25, "Fixture offer, excludes profit guarantees.", date(2027, 2, 1))
    monkeypatch.setattr(channel_posts, "promo", lambda: active)
    ids = []
    for delta in range(8):
        ids.append(await channel_funnel.enqueue_due(cfg, "en", now + timedelta(days=delta)))
    assert len(set(ids)) == 8
    posts = await store.posts(-10042)
    bonus = [p for p in posts if p["category"] == "funnel_bonus"]
    assert len(bonus) == 1
    bonus = bonus[0]
    clock = SimpleNamespace(time=lambda: bonus["due_at"] + 60)
    monkeypatch.setattr(store, "time", clock)
    assert await store.visit(f"bbch_{bonus['id']}", 999) is None  # drafts cannot route readers
    post = await store.claim(bonus["id"], allow_funnel=True)
    await store.finish(post["id"], "sent", message_id=90)
    assert await store.visit(f"bbch_{bonus['id']}", 999) == "deposit"
    assert await store.followup(999) == "deposit"
    assert await store.followup(1000) is None
    monkeypatch.setattr(store, "time", SimpleNamespace(time=lambda: bonus["due_at"] + 4 * 86400))
    assert await store.followup(999) is None
    assert channel_funnel.live_offer(now + timedelta(days=30), "en") is None
    assert await channel_funnel.enqueue_due(cfg, "en", now) is None


@pytest.mark.asyncio
async def test_market_rich_post_publishes_four_tracked_routes(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, product_story, service, store
    from bot.registration import cabinet_mode_button
    from bot.services import runtime_flags

    moment = int(datetime(2027, 1, 7, 10, 0, tzinfo=timezone.utc).timestamp())
    clock = SimpleNamespace(time=lambda: moment)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "album.db"))
    monkeypatch.setattr(store, "time", clock)
    monkeypatch.setattr(service, "time", clock)
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "webapp_base", "https://mint.fixture.invalid")

    await store.init()
    await store.attach(-10042, 42, "Fixture")
    await store.enable(True)
    await store.configure_funnel(-10042, 42, True, "ru")
    cfg = await store.channel()
    campaign = product_story.market_story("ru")
    data = channel_funnel.packed(campaign, 41)
    post_id = await store.enqueue_funnel(cfg, moment, campaign.caption, data)
    bot = SimpleNamespace(send_rich_message=AsyncMock(return_value=SimpleNamespace(message_id=10)),
                          send_media_group=AsyncMock(), send_message=AsyncMock(), send_photo=AsyncMock())
    assert await service.deliver(bot, allow_legacy=False)
    assert await store.enqueue_funnel(cfg, moment, campaign.caption, data) is None
    bot.send_rich_message.assert_awaited_once()
    bot.send_media_group.assert_not_awaited()
    bot.send_message.assert_not_awaited()
    bot.send_photo.assert_not_awaited()
    call = bot.send_rich_message.await_args.kwargs
    assert call["chat_id"] == -10042
    blocks = call["rich_message"].blocks
    assert [block.type for block in blocks] == ["heading", "paragraph", "slideshow", *["buttons", "blockquote"] * 4, "blockquote"]
    photos = blocks[2].blocks
    assert len(photos) == 5 and len({photo.photo.media.data for photo in photos}) == 5
    actions = [block.buttons[0] for block in blocks if block.type == "buttons"]
    assert [button.text for button in actions] == ["Digital Options", "Forex", "Futures", "Predictions"]
    for mode, button in zip(product_story.MARKETS, actions, strict=True):
        payload = button.url.split("start=")[1]
        assert payload == f"bbch_{post_id}_{mode}"
        assert await store.visit(payload, 123) == mode
        assert await store.followup(123) == mode
        assert cabinet_mode_button(mode, "ru").web_app.url.endswith(f"&tab=trade&mode={mode}")
    assert (await store.metrics(-10042))[0]["visitors"] == 1
    assert await store.visit(f"bbch_{post_id}_copy", 123) is None
    assert await store.followup(123) == "predict"

    # An ambiguous receipt never falls back to a second channel message.
    second = await store.enqueue_funnel(cfg, moment-20, campaign.caption, data)
    bot.send_rich_message.side_effect = TimeoutError()
    assert not await service.deliver(bot, allow_legacy=False)
    assert not await service.deliver(bot, allow_legacy=False)
    assert bot.send_rich_message.await_count == 2
    bot.send_media_group.assert_not_awaited()
    bot.send_photo.assert_not_awaited()
    posts = {x["id"]: x for x in await store.metrics(-10042)}
    assert posts[second]["status"] == "uncertain"
    assert not (await store.channel())["enabled"]


def test_copy_story_uses_real_cabinet_terms(request):
    request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, product_story

    for lang, title, text in (("ru", "Перед запуском", "Реально поддерживаемые настройки."),
                              ("en", "Before starting", "Supported settings.")):
        post = campaign_posts.Campaign("copy_guide", lang, title, title, "", text, "Open", None)
        story = product_story.copy_story(post)
        cards = product_story.slides(story)
        assert len(cards) == 5 and product_story.allowed_destinations(story.kind) == ("copy",)
        assert ("реальный счёт" if lang == "ru" else "real account") in story.caption
        assert all(card.headline and card.badge for card, _ in cards)
        assert all(detail for _, detail in cards[1:])
        assert all(slide_line != detail for (_, slide_line), (_, detail)
                   in zip(cards[1:], product_story.sections(story), strict=True))
        assert product_story.footer(story) != product_story.footer(product_story.copy_story(post, edition=1))


@pytest.mark.asyncio
async def test_market_link_selects_cabinet_mode_without_submitting_order(request):
    import shutil
    from urllib.parse import urlsplit

    from playwright.async_api import async_playwright, expect

    request.getfixturevalue("oauth")
    from web import cabinet_app

    browser_path = shutil.which("chromium") or shutil.which("google-chrome")
    if not browser_path:
        pytest.skip("Chromium required for channel entry check")
    markup = cabinet_app.render_page("en")
    labels = cabinet_app.texts("en")
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(executable_path=browser_path)
        try:
            page = await browser.new_page(viewport={"width": 390, "height": 760}, is_mobile=True)
            await page.add_init_script('window.Telegram={WebApp:{initData:"synthetic",ready(){},expand(){}}}')
            calls = []

            async def route_request(route):
                url = urlsplit(route.request.url)
                if url.hostname != "mint.fixture.invalid":
                    return await route.abort()
                if url.path == "/cabinet":
                    return await route.fulfill(body=markup, content_type="text/html")
                action = url.path.rsplit("/", 1)[-1]
                calls.append(action)
                return await route.fulfill(json={"ok": True, "account": {}, "pairs": [], "leaders": [],
                                                "events": [], "items": [], "trades": []})

            await page.route("**/*", route_request)
            for value, label in (("forex", "mode_forex"), ("futures", "mode_futures"),
                                 ("predict", "mode_predict"), ("copy", "mode_copy"),
                                 ("unknown", "mode_options")):
                await page.goto(f"https://mint.fixture.invalid/cabinet?tab=trade&mode={value}")
                chosen = page.locator(".modes [aria-pressed=true]")
                await expect(chosen).to_have_text(labels[label])
            assert not {"open", "fx_order", "fu_open", "pr_order", "copy_start"}.intersection(calls)
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_owner_can_send_next_slot_early_even_when_automation_is_off(request, monkeypatch, tmp_path):
    import asyncio

    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import channel_web, service, store
    from bot.services import admin_ops, channel_posts, runtime_flags

    owner, channel = 42, -10042
    moment = datetime(2027, 1, 7, 9, 0, tzinfo=timezone.utc)
    db_clock = SimpleNamespace(time=lambda: moment.timestamp())
    monkeypatch.setattr(channel_web, "datetime", SimpleNamespace(now=lambda tz: moment.astimezone(tz)))
    monkeypatch.setattr(store, "time", db_clock)
    monkeypatch.setattr(service, "time", db_clock)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "manual.db"))
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(channel_posts, "promo", lambda: None)
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(admin_access, "audit", AsyncMock())
    bot = SimpleNamespace(
        send_photo=AsyncMock(return_value=SimpleNamespace(message_id=100)),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member")),
        session=SimpleNamespace(close=AsyncMock()),
    )
    monkeypatch.setattr(admin_ops, "_bot", lambda: bot)

    await store.init()
    await store.attach(channel, owner, "Fixture")
    await store.schedule("UTC", "10:00,18:00")
    await store.enable(True)
    await store.configure_funnel(channel, owner, False, "ru")

    preview = await channel_web.handle("channel_funnel_next", owner, {"preview": True})
    assert preview["channel"] == "Fixture" and preview["when"].endswith("10:00")
    bot.send_photo.assert_not_awaited()
    assert "error" in await channel_web.handle("channel_funnel_next", owner + 1, {"slot": preview["slot"], "revision": preview["revision"]})
    assert "error" in await channel_web.handle("channel_funnel_next", owner, {"slot": preview["slot"] + 60, "revision": preview["revision"]})
    await store.configure_funnel(channel, owner, False, "en")
    stale = await channel_web.handle(
        "channel_funnel_next", owner, {"slot": preview["slot"], "revision": preview["revision"]},
    )
    assert "Обнови предпросмотр" in stale["error"]
    assert not await store.posts(channel)
    bot.send_photo.assert_not_awaited()
    await store.configure_funnel(channel, owner, False, "ru")
    result = await asyncio.gather(*[
        channel_web.handle("channel_funnel_next", owner, {"slot": preview["slot"], "revision": preview["revision"]}) for _ in range(2)
    ])
    assert sum(row.get("ok", False) for row in result) == 1
    bot.send_photo.assert_awaited_once()
    assert bot.send_photo.await_args.kwargs["chat_id"] == channel
    assert (await store.metrics(channel))[0]["status"] == "sent"

    await store.configure_funnel(channel, owner, True, "ru")
    moment = datetime.fromtimestamp(preview["slot"], timezone.utc) + timedelta(seconds=30)
    await service.tick(bot, now=moment)
    bot.send_photo.assert_awaited_once()
    next_preview = await channel_web.handle("channel_funnel_next", owner, {"preview": True})
    assert next_preview["when"].endswith("18:00")
    await store.enable(False)
    assert "error" in await channel_web.handle("channel_funnel_next", owner, {"slot": next_preview["slot"], "revision": next_preview["revision"]})
    bot.send_photo.assert_awaited_once()


@pytest.mark.asyncio
async def test_connected_channel_uses_verified_publishing_rights_and_full_preview(request, monkeypatch, tmp_path):
    from base64 import b64decode
    from io import BytesIO
    from PIL import Image

    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import channel_web, service, store
    from bot.services import admin_data, admin_ops, channel_posts, runtime_flags

    saved_owner, publisher, chat_id, bot_id = 42, 43, -10042, 99
    moment = datetime(2027, 1, 7, 9, tzinfo=timezone.utc)
    clock = SimpleNamespace(time=moment.timestamp)
    monkeypatch.setattr(channel_web, "datetime", SimpleNamespace(now=lambda tz: moment.astimezone(tz)))
    monkeypatch.setattr(admin_data, "datetime", SimpleNamespace(
        now=lambda tz: moment.astimezone(tz), fromtimestamp=datetime.fromtimestamp,
    ))
    monkeypatch.setattr(service, "time", clock)
    monkeypatch.setattr(store, "time", clock)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "channel-access.db"))
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(channel_posts, "promo", lambda: None)
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(admin_access, "audit", AsyncMock())

    rights = {publisher: True, bot_id: True}

    async def member(channel, uid):
        assert channel == chat_id
        return SimpleNamespace(status="administrator", can_post_messages=rights.get(uid, False))

    bot = SimpleNamespace(
        get_chat_member=AsyncMock(side_effect=member),
        get_me=AsyncMock(return_value=SimpleNamespace(id=bot_id)),
        send_photo=AsyncMock(return_value=SimpleNamespace(message_id=711)),
        session=SimpleNamespace(close=AsyncMock()),
    )
    monkeypatch.setattr(admin_ops, "_bot", lambda: bot)

    await store.init()
    await store.attach(chat_id, saved_owner, "Existing channel")
    await store.enable(True)
    await store.schedule("UTC", "10:00,18:00")
    assert (await channel_web.handle("channel_funnel", publisher, {"enabled": True, "language": "ru"}))["ok"]
    assert (await store.channel())["owner_id"] == saved_owner

    # A previously seeded template stays in the database, while active views
    # contain the full text of usable owner drafts and the actual next creative.
    at = int(datetime(2027, 1, 7, 10, tzinfo=timezone.utc).timestamp())
    await store.enqueue(chat_id, "old template", "education", at, template_id=9)
    body = "Сохранённый " + "длинный текст. " * 26 + "Конец."
    await store.enqueue(chat_id, f"<b>{body}</b>", "custom", at+180, status="draft")
    dashboard = await admin_data.channel()
    assert [post["preview"] for post in dashboard["posts"]] == [body]
    assert dashboard["delivery"] == {"mode": "auto", "next": "07.01.2027 10:00", "last": None}

    preview = await channel_web.handle("channel_funnel_next", publisher, {"preview": True, "render": True})
    assert preview["channel"] == "Existing channel"
    caption = preview["post"]["caption"]
    assert all(text not in caption for text in (
        "Запись", "Сверь названия", "Кнопка ниже", "Торговля связана с риском убытков.",
    ))
    assert preview["post"]["buttons"] == ["⚡ Открыть BinoDex App"]
    assert preview["post"]["caption_html"].startswith("💎 <b>")
    with Image.open(BytesIO(b64decode(preview["post"]["images"][0]))) as image:
        assert image.size == (800, 450)
    bot.send_photo.assert_not_awaited()

    rights[bot_id] = False
    denied = await channel_web.handle("channel_funnel_next", publisher, {"slot": preview["slot"], "revision": preview["revision"]})
    assert "Дай боту право" in denied["error"]
    rights[bot_id] = True
    rights[publisher] = False
    denied = await channel_web.handle("channel_funnel_next", publisher, {"slot": preview["slot"], "revision": preview["revision"]})
    assert "этому аккаунту нужно право" in denied["error"]
    bot.send_photo.assert_not_awaited()

    rights[publisher] = True
    result = await channel_web.handle("channel_funnel_next", publisher, {"slot": preview["slot"], "revision": preview["revision"]})
    assert result["ok"]
    bot.send_photo.assert_awaited_once()
    assert bot.send_photo.await_args.kwargs["chat_id"] == chat_id
    last = preview["post"]["caption"].splitlines()[-1].removeprefix("✅ ").split("**")[0]
    assert last in bot.send_photo.await_args.kwargs["caption"]
    assert (await store.channel())["owner_id"] == saved_owner
    admin_access.audit.assert_any_await(publisher, "channel_funnel_send_now", result["id"])
    assert (await admin_data.channel())["delivery"] == {
        "mode": "auto", "next": "07.01.2027 18:00", "last": "07.01.2027 09:00",
    }


@pytest.mark.asyncio
async def test_quick_deposit_reuses_draft_and_keeps_autopilot_slot(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import channel_funnel, channel_web, store
    from bot.services import admin_ops, post_edit, runtime_flags

    now = datetime(2027, 1, 5, 10, tzinfo=timezone.utc)
    monkeypatch.setattr(channel_web, "token_hex", lambda length: "0" * (length * 2 - 1) + "1")
    monkeypatch.setattr(channel_web, "datetime", SimpleNamespace(now=lambda tz: now.astimezone(tz)))
    monkeypatch.setattr(store, "time", SimpleNamespace(time=now.timestamp))
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "quick.db"))
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(admin_access, "audit", AsyncMock())
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=91)),
                          session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(admin_ops, "_bot", lambda: bot)
    owner, chat = 42, -10042
    await store.init()
    await store.attach(chat, owner, "Fixture")
    await store.schedule("UTC", "10:00")
    await store.enable(True)
    before = await channel_funnel.next_manual_slot(await store.channel(), now)

    async def action(op, **data):
        return await channel_web.handle("channel_quick", owner, {"op": op, "kind": "deposit", **data})

    preview = await action("preview")
    assert preview["post"]["buttons"] == ["💰 Внести депозит"]
    assert not await store.posts(chat)
    bot.send_photo.assert_not_awaited()
    other = await action("preview", previous_request_id=preview["request_id"])
    assert other["post"]["caption"] != preview["post"]["caption"]
    text = "Пополнение счёта\n\nГотовый текст владельца."
    edited = await action("preview", request_id=preview["request_id"], caption=text)
    assert edited["post"]["caption"] == text
    args = {"request_id": edited["request_id"], "revision": edited["revision"], "caption": text}
    assert "error" in await action("send", **(args | {"revision": preview["revision"]}))
    assert "error" in await action("test", **(args | {"revision": preview["revision"]}))
    assert (await action("test", **args))["ok"]
    private = bot.send_photo.await_args.kwargs
    assert private["chat_id"] == owner and post_edit.plain(private["caption"]) == text
    assert not await store.posts(chat)
    bot.send_photo.reset_mock()
    await store.enable(False)
    assert "error" in await action("send", **args)
    draft = await action("save", **args)
    assert draft["status"] == "draft"
    bot.send_photo.assert_not_awaited()
    await store.enable(True)
    assert (await action("send", **args))["id"] == draft["id"]
    assert (await action("send", **args))["id"] == draft["id"]
    bot.send_photo.assert_awaited_once()
    sent = bot.send_photo.await_args.kwargs
    assert sent["chat_id"] == chat
    assert post_edit.plain(sent["caption"]) == text
    assert "<blockquote>" in sent["caption"]
    payload = sent["reply_markup"].inline_keyboard[0][0].url.split("start=")[1]
    assert await store.visit(payload, 555) == "deposit"
    assert await channel_funnel.next_manual_slot(await store.channel(), now) == before


@pytest.mark.asyncio
async def test_queue_pages_edit_and_keep_cancelled_autopilot_slots(request, monkeypatch, tmp_path):
    request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import channel_funnel, channel_web, product_story, store
    from bot.services import admin_data, channel_posts, runtime_flags

    now = datetime(2027, 1, 5, 9, tzinfo=timezone.utc)
    owner, chat = 42, -10042
    actual_clock = SimpleNamespace(now=lambda tz: now.astimezone(tz), fromtimestamp=datetime.fromtimestamp,
                                   fromisoformat=datetime.fromisoformat)
    monkeypatch.setattr(channel_web, "datetime", actual_clock)
    monkeypatch.setattr(channel_web, "time", SimpleNamespace(time=now.timestamp))
    monkeypatch.setattr(admin_data, "datetime", actual_clock)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "full-queue.db"))
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(admin_access, "audit", AsyncMock())
    monkeypatch.setattr(channel_posts, "promo", lambda: None)
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    await store.init()
    await store.attach(chat, owner, "Fixture")
    await store.schedule("UTC", "10:00,18:00")
    await store.enable(True)
    await store.configure_funnel(chat, owner, True, "ru")

    async def action(op, **kwargs):
        return await channel_web.handle("channel_queue_action", owner, {"op": op, **kwargs})

    stamp = int(now.timestamp())
    for i in range(26):
        await store.enqueue(chat, f"Черновик {i}", "custom", stamp + 30 * i, status="draft")
    first, second = await admin_data.channel(), await admin_data.channel(1)
    assert first["pagination"]["total"] == 26
    assert len(first["posts"]) == 20 and len(second["posts"]) == 6
    assert {p["id"] for p in first["posts"]}.isdisjoint(p["id"] for p in second["posts"])

    skipped = first["upcoming"][0]["slot"]
    assert (await action("cancel_slot", slot=skipped))["ok"]
    assert skipped not in {row["slot"] for row in (await admin_data.channel())["upcoming"]}
    cfg = await store.channel()
    assert await channel_funnel.enqueue_due(cfg, "ru", datetime.fromtimestamp(skipped, timezone.utc)) is None

    article = product_story.market_story("ru")
    original = first["upcoming"][1]["slot"]
    pid = await store.enqueue_funnel(cfg, original, article.caption, channel_funnel.packed(article, 12))
    edit = (await action("edit", id=pid))["edit"]
    changed = {"title": "Новый заголовок", "intro": "Выбери рынок", "footer": "",
               "details": ["Первый рынок", "Второй рынок", "Третий рынок", "Четвёртый рынок"]}
    assert (await action("save", id=pid, revision=edit["revision"], **changed))["ok"]
    conflict = await action("save", id=pid, revision=edit["revision"], **changed)
    assert "уже изменился" in conflict["error"]
    edited = (await action("edit", id=pid))["edit"]
    assert edited["title"] == changed["title"]
    assert edited["sections"][0][1] == "Первый рынок"
    moved = datetime.fromtimestamp(original + 1800, timezone.utc)
    assert (await action("schedule", id=pid, when=moved.isoformat()))["ok"]
    assert await channel_funnel.enqueue_due(cfg, "ru", datetime.fromtimestamp(original, timezone.utc)) is None
    assert int(moved.timestamp()) == next(row["due_at"] for row in await store.posts(chat, 100) if row["id"] == pid)
    assert (await action("cancel", id=pid))["ok"]
    assert "Статус" in (await action("edit", id=pid))["error"]
    history = await admin_data.channel(history=True)
    assert {row["id"] for row in history["posts"] if row["status"] == "cancelled"} >= {pid}
    assert history["pagination"]["total"] == 3


def test_copy_guide_serializes_vertical_photos_and_tracked_cta(request, monkeypatch):
    import json
    from aiogram.client.default import DefaultBotProperties
    from aiogram.client.session.aiohttp import AiohttpSession

    mint = request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, product_story, service

    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "webapp_base", "https://mint.fixture.invalid")
    campaign = product_story.copy_story(campaign_posts.build("copy_guide", "en", {
        "title": "Copy trading, step by step", "terms": "Open the menu.\nChoose a trader.",
    }))
    pictures = [f"fixture-{i}".encode() for i in range(5)]
    message = service.story_message(41, campaign, pictures)
    mirror = product_story.copy_story(campaign, mirror=True)
    secondary = service.story_message(41, mirror, pictures).blocks[-1].buttons[0]
    assert secondary.text == "📊 MIRROR MY TRADES" and secondary.url.endswith("?start=bbch_41_copy")
    files = {}
    session = AiohttpSession()
    wire = json.loads(session.prepare_value(message, SimpleNamespace(default=DefaultBotProperties()), files))
    blocks = wire["blocks"]
    assert [block["type"] for block in blocks] == [
        "heading", "photo", "paragraph", *["heading", "photo", "paragraph"] * 4, "blockquote", "buttons",
    ]
    assert blocks[3]["text"] == "01. Open Copy Trading"
    assert blocks[-1]["buttons"] == [{
        "style": "success", "text": "💎 COPY MY SETUP", "url": "https://t.me/FixtureMINTBot?start=bbch_41_copy",
    }]
    refs = [block["photo"]["media"].removeprefix("attach://") for block in blocks if block["type"] == "photo"]
    assert [files[ref].data for ref in refs] == pictures


def test_queued_edition_uses_clean_public_copy(request):
    import json

    request.getfixturevalue("oauth")
    from bot.editor import campaign_posts, channel_funnel

    copy = channel_funnel.ANGLES["ru"][0][1][0]
    campaign = campaign_posts.build("mini_app", "ru", {"title": copy.title, "terms": copy.detail})
    payload = json.loads(channel_funnel.packed(campaign, 12))
    payload["date"] = "26.12.2026 · 06:42"
    legacy = (
        f"{copy.title}\n\n{copy.detail}\n\nКнопка ниже открывает приложение в Telegram."
        "\n\nТорговля связана с риском убытков."
        "\n\nСверь названия разделов в приложении: доступность зависит от типа счёта."
        "\n\nЗапись 26.12.2026 · 06:42"
    )
    rendered, rotation = channel_funnel.unpack({"media_id": json.dumps(payload), "body": legacy})
    assert rotation == 12
    assert rendered.caption == campaign.caption


@pytest.mark.asyncio
async def test_channel_program_keeps_report_snapshot_for_manual_review(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import channel_funnel, service, store
    from bot.services import channel_posts, runtime_flags

    source = AsyncMock(side_effect=AssertionError("editorial examples must never read real account results"))
    monkeypatch.setattr(channel_posts, "build", source)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "program.db"))
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    monkeypatch.setattr(mint.settings, "channel_premium_emoji", False)
    await store.init()
    await store.attach(-10042, 42, "Fixture")
    await store.schedule("UTC", "10:00")
    await store.enable(True)
    program = {"topics": ["series"], "review": True, "offers": False}
    await store.configure_funnel(-10042, 42, True, "ru", program)
    now = datetime(2027, 1, 6, 10, 1, tzinfo=timezone.utc)
    bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=601)))
    await service.tick(bot, now=now)
    await service.tick(bot, now=now)
    bot.send_photo.assert_not_awaited()
    source.assert_not_awaited()
    rows = await store.metrics(-10042)
    assert len(rows) == 1 and rows[0]["status"] == "draft"
    async with store.connection() as db:
        draft = await (await db.execute("SELECT body,media_id FROM editor_post")).fetchone()
    preview, rotation = channel_funnel.unpack(draft)
    for note in channel_funnel._SCENARIO_NOTE.values():
        for legacy_note in (note, note.replace("📊 ", "", 1)):
            restored, _ = channel_funnel.unpack({
                "body": f"{legacy_note}\n\n{preview.caption}", "media_id": draft["media_id"],
            })
            assert restored.caption == preview.caption
    assert await service.deliver(bot, rows[0]["id"], allow_queued_funnel=True)
    message = bot.send_photo.await_args.kwargs
    assert message["photo"].data == service.campaign_images(preview, rotation)[0]
    assert message["show_caption_above_media"] is True
    from bot.services import post_edit
    assert post_edit.plain(message["caption"]) == preview.caption
    assert "Разбор сценария" not in message["caption"]
    assert "Сделки и суммы в этом примере сгенерированы для разбора." not in message["caption"]
    assert "симуляция" not in message["caption"].lower()
    assert "демо" not in message["caption"].lower()
    buttons = [row[0] for row in message["reply_markup"].inline_keyboard]
    assert [(button.style, button.text) for button in buttons] == [
        ("danger", "🚀 Запустить АВТОТРЕЙД ДЕМО"), ("primary", "💰 Внести депозит"),
    ]
    for button, action in zip(buttons, ("autotrade", "deposit"), strict=True):
        assert await store.visit(button.url.rsplit("=", 1)[1], 141) == action
        assert await store.followup(141) == action

    # A new calendar slot gets a new generated series.
    await service.tick(bot, now=now + timedelta(days=1))
    async with store.connection() as db:
        row = await (await db.execute("SELECT body,media_id FROM editor_post ORDER BY id DESC LIMIT 1")).fetchone()
    newer, _ = channel_funnel.unpack(row)
    assert newer.kind == "series"
    assert newer.report_image != preview.report_image


def test_channel_program_conditions_and_product_categories(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, channel_web, service
    from bot.services import channel_copy, channel_posts

    for topic in ("mini_app", "markets", "autotrade", "copy", "deposit", "withdraw", "referral"):
        for language in ("ru", "en"):
            campaign = channel_funnel.quick_campaign(topic, language, 8)
            assert campaign.caption and campaign.button
            assert service.campaign_images(campaign, 8)[0].startswith(b"\x89PNG")

    contest = {"title": "Winter Contest", "terms": "Eligibility and all required entry conditions.",
               "prize_pool": "500000", "expires": "2099-12-31T18:00:00+00:00",
               "source": "https://example.test/rules", "join": "https://example.test/join"}
    program = {"contest": channel_web._validated_contest(contest, "en")}
    now = datetime(2099, 12, 30, tzinfo=timezone.utc)
    offer, _ = channel_funnel.live_contest(program, "en", now)
    assert "$500,000" in offer.caption
    assert service.campaign_buttons(0, offer).inline_keyboard[0][0].url == contest["join"]
    assert channel_funnel.live_contest(program, "en", now + timedelta(days=2)) is None

    promo = channel_copy.Promo("FIXTURE100", 100, "Configured offer conditions.", date(2099, 12, 30))
    monkeypatch.setattr(channel_posts, "promo", lambda: promo)
    assert channel_funnel.live_offer(now, "ru", reminder=True) is None
    offer, _ = channel_funnel.live_offer(now + timedelta(hours=21), "ru", reminder=True)
    assert offer.caption.startswith("⏰ Последние часы: удвойте депозит с FIXTURE100")


@pytest.mark.asyncio
async def test_five_daily_slots_and_editorial_dms_send_once_to_reachable_clients(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.db.database import SCHEMA as LEADS_SCHEMA
    from bot.editor import bot_feed, channel_funnel, channel_web, product_story, publication_locale, service, store
    from bot.services import runtime_flags

    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "dms.db"))
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(admin_access, "audit", AsyncMock())
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")

    await store.init()
    await store.attach(-10042, 42, "Fixture")
    await store.enable(True)
    now = int(bot_feed.time.time())
    program = {"topics": ["deposit"], "review": False, "offers": False, "feed_since": now - 5}
    await store.configure_funnel(-10042, 42, True, "ru", program)
    hours = (await store.channel())["hours"].split(",")
    assert len(hours) >= 5 and {"10:00", "18:00"} <= set(hours)
    async with store.connection() as db:
        await db.executescript(LEADS_SCHEMA)
        await db.execute("ALTER TABLE leads ADD relaunch_at INTEGER NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE leads ADD lang TEXT NOT NULL DEFAULT 'ru'")
        await db.execute("ALTER TABLE leads ADD lang_locked INTEGER NOT NULL DEFAULT 0")
        await db.execute("CREATE TABLE retention_optout(tg_id INTEGER PRIMARY KEY)")
        await db.executemany("INSERT INTO leads(tg_id,created_at,updated_at,relaunch_at) VALUES(?,?,?,?)",
                             [(1, now-10, now, 0), (2, now-10, now, -1), (3, now-10, now, 0),
                              (4, now-10, now, 0), (5, now+1000, now, 0), (6, now-10, now, 0)])
        await db.execute("INSERT INTO retention_optout VALUES(4)")
        await db.execute("INSERT INTO leads(tg_id,lang,country,lang_locked,created_at,updated_at) VALUES(7,'es','PT',1,?,?)",
                         (now - 10, now - 10))
        await db.commit()
    await bot_feed._mute(3, True)

    campaign = channel_funnel.deposit_campaign("ru", 1)
    pid = await store.enqueue(-10042, campaign.caption, "funnel", now, media_type="funnel",
                              media_id=channel_funnel.packed(campaign, 1))
    sender = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=84)))
    assert await service.deliver(sender, pid, allow_queued_funnel=True)
    bot = SimpleNamespace(copy_message=AsyncMock(),
                          send_photo=AsyncMock(return_value=SimpleNamespace(photo=[SimpleNamespace(file_id="es-file")])))
    await bot_feed.tick(bot)
    await bot_feed.tick(bot)
    calls = [call.kwargs for call in bot.copy_message.await_args_list]
    assert [call["chat_id"] for call in calls] == [1, 6]
    assert all(call["from_chat_id"] == -10042 and call["message_id"] == 84 for call in calls)
    localized = bot.send_photo.await_args.kwargs
    assert localized["chat_id"] == 7 and "¿Ya tienes mercado" in localized["caption"]
    assert "Recargar" in localized["reply_markup"].inline_keyboard[0][0].text
    assert localized["reply_markup"].inline_keyboard[0][0].url.endswith(f"bbch_{pid}")
    assert [row[0].text for row in calls[0]["reply_markup"].inline_keyboard] == [
        "💰 Внести депозит",
    ]


    # A bot-only draft can be scheduled with both automatic mirroring and the channel paused.
    await store.configure_funnel(-10042, 42, False, "ru", {**program, "feed_since": 0})
    await store.enable(False)
    approved = await channel_web.handle("channel_quick", 42, {"op": "preview", "kind": "deposit", "audience": "bot"})
    assert approved["audience"] == "bot"
    saved = await channel_web.handle("channel_quick", 42, {
        "op": "save", "kind": "deposit", "audience": "bot",
        "request_id": approved["request_id"], "revision": approved["revision"],
    })
    due = datetime.fromtimestamp((now // 60 + 5) * 60, timezone.utc)
    assert (await channel_web.handle("channel_queue_action", 42, {
        "op": "schedule", "id": saved["id"], "when": due.isoformat(),
    }))["ok"]
    assert await store.enqueue(-10042, "Public channel slot", "funnel", int(due.timestamp()), media_type="funnel",
                               media_id=channel_funnel.packed(campaign, 2)) is not None
    bot.send_photo = AsyncMock(return_value=SimpleNamespace(photo=[SimpleNamespace(file_id="photo-id")]))
    await bot_feed.tick(bot)
    bot.send_photo.assert_not_awaited()
    monkeypatch.setattr(bot_feed, "time", SimpleNamespace(time=lambda: due.timestamp() + 1))
    assert not await service.deliver(sender, allow_legacy=True)
    await bot_feed.tick(bot)
    await bot_feed.tick(bot)
    direct = [call.kwargs for call in bot.send_photo.await_args_list]
    assert [call["chat_id"] for call in direct] == [1, 6, 7]
    assert direct[1]["photo"] == "photo-id"
    sender.send_photo.assert_awaited_once()
    assert bot.copy_message.await_count == 2
    assert await store.visit(f"bbch_{saved['id']}", 1) == "deposit"

    monkeypatch.setattr(mint.settings, "webapp_base", "https://mint.fixture.invalid")
    forex = channel_funnel.quick_campaign("markets", "ru", 0)
    forex_button = publication_locale.private_buttons(7, forex, forex).inline_keyboard[0][0]
    assert forex_button.text == "⚡ Открыть Forex" and forex_button.url.endswith("?start=bbch_7_forex")
    markets = product_story.market_story("ru")
    market_time = int(due.timestamp()) + 2
    market_id = await store.enqueue(-10042, markets.caption, "funnel_bot", market_time,
                                   media_type="funnel", media_id=channel_funnel.packed(markets, 0))
    bot.send_rich_message = AsyncMock()
    monkeypatch.setattr(bot_feed, "time", SimpleNamespace(time=lambda: market_time))
    await bot_feed.tick(bot)
    rich = bot.send_rich_message.await_args_list[0].kwargs
    assert rich["chat_id"] == 1
    controls = [button for block in rich["rich_message"].blocks for button in getattr(block, "buttons", [])]
    assert len(controls) == 4 and controls[0].url.endswith(f"?start=bbch_{market_id}_options")
    direct_button = rich["reply_markup"].inline_keyboard[0][0]
    assert direct_button.text == "Открыть торговлю"
    assert direct_button.web_app.url == "https://mint.fixture.invalid/cabinet?lang=ru&tab=trade"
    assert len(rich["reply_markup"].inline_keyboard) == 1



def test_fixed_slot_preserves_topic_and_private_delivery_rule(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot.editor import channel_funnel, channel_web

    at = datetime(2027, 1, 5, 15, tzinfo=timezone.utc)
    hours = "09:00,12:00,15:00,18:00,21:00"
    rule = {"15:00": {"topic": "withdraw", "channel_only": True}}
    cfg = {"timezone": "UTC", "hours": hours, "policy": {
        "program": {"topics": ["deposit"], "offers": True, "slots": channel_web._validated_slots(rule, hours)},
    }}
    monkeypatch.setattr(channel_funnel, "live_offer", lambda *_a, **_kw: pytest.fail("pinned topic overridden"))
    post, offer = channel_funnel.plan_slot(cfg, "ru", at, (at, 2))
    campaign, _ = channel_funnel.unpack(post)
    assert offer is None
    assert channel_funnel.slot_topic(cfg, (at, 2)) == "withdraw"
    assert campaign.kind == "withdraw" and campaign.channel_only
    assert campaign.button == "💸 Открыть вывод"
    with pytest.raises(ValueError, match="Время слота"):
        channel_web._validated_slots(rule, "09:00")


@pytest.mark.asyncio
async def test_upgrade_automatic_two_slot_schedule_delivers_five_editions_to_each_destination(request, monkeypatch, tmp_path):
    mint = request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.db.database import SCHEMA as LEADS_SCHEMA
    from bot.editor import bot_feed, service, store
    from bot.services import channel_posts, runtime_flags

    day = datetime(2027, 1, 4, tzinfo=timezone.utc)
    clock = SimpleNamespace(time=day.timestamp)
    for mod in (bot_feed, service, store):
        monkeypatch.setattr(mod, "time", clock)
    monkeypatch.setattr(store, "_db_file", lambda: str(tmp_path / "upgrade.db"))
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(channel_posts, "promo", lambda: None)
    monkeypatch.setattr(mint.settings, "bot_public_url", "https://t.me/FixtureMINTBot")
    await store.init()
    await store.attach(-10042, 42, "Fixture")
    await store.schedule("UTC", "10:00,18:00")
    await store.enable(True)
    await store.configure_funnel(-10042, 42, True, "ru")
    assert await store.upgrade_autopilot_schedule() == (5, 5)
    cfg = await store.channel()
    policy = await store.funnel_policy(cfg)
    assert await store.upgrade_autopilot_schedule() == (5, 5)
    assert (await store.funnel_policy(cfg))["program"]["feed_since"] == policy["program"]["feed_since"]
    assert {"10:00", "18:00"} <= set(cfg["hours"].split(","))

    async with store.connection() as db:
        await db.executescript(LEADS_SCHEMA)
        await db.execute("ALTER TABLE leads ADD relaunch_at INTEGER NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE leads ADD lang TEXT NOT NULL DEFAULT 'ru'")
        await db.execute("ALTER TABLE leads ADD lang_locked INTEGER NOT NULL DEFAULT 0")
        await db.execute("CREATE TABLE retention_optout(tg_id INTEGER PRIMARY KEY)")
        await db.execute("INSERT INTO leads(tg_id,created_at,updated_at) VALUES(11,?,?)",
                         (int(day.timestamp()) - 1, int(day.timestamp()) - 1))
        await db.commit()

    publish = AsyncMock(side_effect=[SimpleNamespace(message_id=i) for i in range(1, 6)])
    bot = SimpleNamespace(send_photo=publish, send_rich_message=publish, copy_message=AsyncMock())
    for hour in cfg["hours"].split(","):
        h, m = map(int, hour.split(":"))
        slot = day.replace(hour=h, minute=m)
        clock.time = slot.timestamp
        await service.tick(bot, now=slot)
        await bot_feed.tick(bot)
        await bot_feed.tick(bot)

    assert [call.kwargs["chat_id"] for call in publish.await_args_list] == [-10042] * 5
    assert [call.kwargs["chat_id"] for call in bot.copy_message.await_args_list] == [11] * 5

    custom = {"feed_since": policy["program"]["feed_since"], "slots": {
        "09:00": {"channel_only": True}, "12:00": {"audience": "bot"},
    }}
    times = service.fill_daily_slots("09:00,12:00,15:00,18:00,21:00", custom)
    assert service.daily_destination_counts(times, custom) == (5, 5)
    assert len(times.split(",")) == 6


@pytest.mark.asyncio
async def test_pending_bot_delivery_uses_current_report_caption(request, monkeypatch):
    request.getfixturevalue("oauth")
    from bot import admin_access
    from bot.editor import bot_feed, campaign_posts, channel_funnel, service, store
    from bot.services import runtime_flags

    caption = "CHF/JPY OTC · +$222\n4 сделки"
    campaign = campaign_posts.Campaign("series", "ru", "CHF/JPY OTC", "", "", caption, "", None,
                                       report_image="snapshot")
    monkeypatch.setattr(runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(store, "channel", AsyncMock(return_value={"enabled": True, "owner_id": 1, "chat_id": -100}))
    monkeypatch.setattr(store, "funnel_policy", AsyncMock(return_value={}))
    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(bot_feed, "_edition", AsyncMock(return_value={
        "id": 17, "chat_id": -100, "message_id": 27, "last_user": 0,
        "body": channel_funnel._SCENARIO_NOTE["ru"] + "\n\n" + caption,
        "media_id": channel_funnel.packed(campaign, 0),
    }))
    monkeypatch.setattr(bot_feed, "_recipients", AsyncMock(return_value=[
        {"tg_id": 501, "lang": "ru", "country": "RU", "lang_locked": True},
    ]))
    for step in ("_reserve", "_complete", "_finished"):
        monkeypatch.setattr(bot_feed, step, AsyncMock(return_value=True))
    monkeypatch.setattr(service, "campaign_images", lambda *_: [b"snapshot"])
    monkeypatch.setattr(service, "prefers_direct_brand_delivery", AsyncMock(return_value=False))
    monkeypatch.setattr(service, "send_campaign", AsyncMock())
    monkeypatch.setattr(bot_feed.publication_locale, "private_buttons", lambda *_: None)
    bot = SimpleNamespace(copy_message=AsyncMock())

    await bot_feed.tick(bot)
    bot.copy_message.assert_not_called()
    assert service.send_campaign.await_args.args[1] == 501
    assert service.send_campaign.await_args.args[3].caption == caption
