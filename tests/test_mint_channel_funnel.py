"""Durable channel autopublishing with SQLite and a fake Telegram bot."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendPhoto

from test_mint_oauth_admit import oauth  # noqa: F401 - MINT module fixture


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
    now = datetime(2027, 1, 5, 10, 1, tzinfo=timezone.utc)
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
