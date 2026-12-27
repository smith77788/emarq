"""Campaign editor contracts exercised with SQLite and a fake Telegram sender."""
from base64 import b64decode
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image
from test_mint_oauth_admit import oauth  # noqa: F401 - isolated MINT module fixture


@pytest.fixture
def campaign_oauth(request):
    return request.getfixturevalue("oauth")


@pytest.mark.asyncio
async def test_campaign_draft_and_delivery(campaign_oauth, monkeypatch, tmp_path):
    from bot.editor import campaign_posts, content_automation as content, profit_web as composer

    now = datetime.now(timezone.utc)
    ends = now + timedelta(days=2)
    fixture = {
        "theme": "premium", "language": "ru", "code": "FIXTURE50",
        "terms": "Тестовые условия без действующего предложения.",
        "source": "https://example.org/terms", "button_url": "https://binodex.app/trade/deposit",
        "expires": ends.isoformat(), "percent": "50", "minimum": "25", "cap": "500",
        "prize_pool": "30000",
    }
    uid = 42
    bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock()),
                          send_photo=AsyncMock(return_value=SimpleNamespace(message_id=11)))
    monkeypatch.setattr(content.store, "_db_file", lambda: str(tmp_path / "campaign.db"))
    monkeypatch.setattr(content.admin_access, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(content.admin_access, "audit", AsyncMock())
    monkeypatch.setattr(composer.runtime_flags, "pushes_halted", lambda: False)
    monkeypatch.setattr(composer.admin_ops, "_bot", lambda: bot)
    monkeypatch.setattr(composer, "target_for", AsyncMock(return_value=(-10010, "Тестовый канал")))
    monkeypatch.setattr(campaign_oauth.settings, "broker_platform_url", "https://binodex.app")
    monkeypatch.setattr(campaign_oauth.settings, "partner_code", "fixture-partner")

    for kind in ("promo_bonus", "promo_reminder", "contest"):
        created = await content.handle("content_create", uid, {**fixture, "kind": kind})
        draft = await composer.handle("profit_open", uid, created)
        assert draft["button_text"].startswith({
            "promo_bonus": "Пополнить с ", "promo_reminder": "Активировать ", "contest": "Участвовать",
        }[kind])
        assert draft["button_url"].endswith("?r=fixture-partner")
        assert "FIXTURE50" in draft["text"]
        assert ends.strftime("%d.%m.%Y") in draft["text"]
        with Image.open(BytesIO(b64decode(draft["image"]))) as image:
            assert image.size == (1200, 675)
            image.verify()
        prepared = await composer.handle("profit_prepare", uid, {
            "id": draft["id"], "target": "-10010",
            "button_text": draft["button_text"], "button_url": draft["button_url"],
        })
        payload = {"id": draft["id"], "revision": prepared["revision"]}
        bot.send_photo.reset_mock()
        if kind == "promo_reminder":
            early = (now + timedelta(days=1)).isoformat()
            accepted = (ends - timedelta(hours=2)).isoformat()
            assert "последние 3 часа" in (await content.handle(
                "content_schedule", uid, {**payload, "when": early}))["error"]
            assert (await content.handle("content_schedule", uid, {**payload, "when": accepted}))["ok"]
            assert "последние 3 часа" in (await composer.handle("profit_send", uid, payload))["error"]
            bot.send_photo.assert_not_awaited()
        else:
            assert (await composer.handle("profit_send", uid, payload))["status"] == "sent"
            message = bot.send_photo.await_args.kwargs
            button = message["reply_markup"].inline_keyboard[0][0]
            assert button.style == "success"
            assert button.text == draft["button_text"]
            assert "<code>FIXTURE50</code>" in message["caption"]
            assert message["parse_mode"] == "HTML"
    assert campaign_posts.telegram_caption("<quote>\nApply TEST50 for the bonus") == (
        "<b>&lt;quote&gt;</b>\nApply <code>TEST50</code> for the bonus")
    assert "error" in await content.handle("content_create", uid, {
        **fixture, "kind": "promo_bonus", "expires": now.isoformat(),
    })


def test_announcement_layout_and_copy_guide(campaign_oauth):
    from bot.editor import campaign_posts as campaigns

    terms = "Открой раздел копитрейдинга.\nПроверь условия выбранного трейдера."
    for kind in ("feature", "mini_app", "referral", "copy_guide"):
        for language in ("ru", "en"):
            post = campaigns.build(kind, language, {"title": "Your next step", "terms": terms})
            assert post.caption.startswith("Your next step")
            assert post.button
            assert post.expires is None
            with Image.open(BytesIO(campaigns.artwork(post, "premium"))) as image:
                assert image.size == (1200, 675)
                image.verify()
    assert campaigns._font(44).getname() == ("Gilroy", "Bold")
    assert campaigns._font(44, "BoldItalic").getname() == ("Gilroy", "Bold Italic")
    assert campaigns._font(44, "Black").getname() == ("Gilroy", "Black")
    guide = campaigns.build("copy_guide", "ru", {"title": "Копитрейдинг", "terms": terms})
    assert "1. Открой" in guide.caption and "2. Проверь" in guide.caption
    assert guide.button == "💎 ПОВТОРИТЬ НАСТРОЙКИ"
    assert "До запуска проверь" in guide.caption


def test_reminder_uses_configured_offer_in_reference_wording(campaign_oauth):
    from bot.editor import campaign_posts

    now = datetime.now(timezone.utc)
    campaign = campaign_posts.build("promo_reminder", "ru", {
        "code": "FIXTURE100", "percent": "100", "minimum": "200", "cap": "10000",
        "terms": "Условия из подтверждённой акции.", "source": "https://example.org/terms",
        "expires": (now + timedelta(hours=2)).isoformat(),
    }, now=now)
    caption = campaign_posts.telegram_caption(campaign.caption)
    assert caption.startswith("<b>Последние часы: удвойте депозит с FIXTURE100</b>")
    assert "Пополните счёт от $200 с промокодом <code>FIXTURE100</code> и получите +100% сверху" in caption
    assert "$10 000 бонуса" in caption
    assert "Нажмите на <code>FIXTURE100</code>, чтобы скопировать код" in caption
    assert campaign.button == "Удвоить депозит"
