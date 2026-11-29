"""Warm-up funnel: reminders are capped, silent, stop on «Не напоминать» and for real accounts."""
import time

import pytest


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text, kw))


@pytest.mark.asyncio
async def test_reminders_capped_and_silent(database):
    from bot import funnel

    await database.create_user(501, "u", "U")
    await database.update_user(501, chat_id=501)
    await funnel.start(501)
    bot = FakeBot()
    assert await funnel.tick(bot) == 0  # too early

    for n, delay in enumerate(funnel.REMIND_AFTER):
        await database.update_settings(501, funnel={"at": time.time() - delay - 1, "n": n})
        assert await funnel.tick(bot) == 1
    await database.update_settings(501, funnel={"at": 0, "n": len(funnel.REMIND_AFTER)})
    assert await funnel.tick(bot) == 0
    assert len(bot.sent) == 3
    assert all(kw.get("disable_notification") for _, _, kw in bot.sent)
    for _, text, _ in bot.sent:
        assert "гарант" not in text.lower() or "не гарант" in text.lower()


@pytest.mark.asyncio
async def test_reminders_off(database):
    from bot import funnel

    await database.create_user(502, "u", "U")
    await database.update_user(502, chat_id=502)
    await funnel.start(502)
    await database.update_settings(502, funnel={"at": 0, "n": 0})
    await funnel.stop(502)
    bot = FakeBot()
    assert await funnel.tick(bot) == 0


@pytest.mark.asyncio
async def test_reward_text_uses_real_tiers(database):
    import config
    from bot import funnel

    await database.create_user(503, "u", "U")
    text = await funnel.reward_text(503)
    for lv in config.LEVELS:
        assert f"+{lv.tier_bonus} Orbis" in text
    assert "не обещание" in text
