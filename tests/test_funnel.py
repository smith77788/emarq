"""Warm-up funnel: step choice, anti-spam rules, rendering, and the first-deposit bonus."""
import time

import pytest

import config
from services import funnel

H = 3600
DAY_HOUR = 14


def facts(**kw):
    base = dict(age_s=0, demo_sessions=0, real_sessions=0, demo_progress=0, has_real_api=False,
                api_age_s=0, real_balance=0.0, idle_s=0, running=False)
    base.update(kw)
    return funnel.Facts(**base)


def test_fresh_user_gets_nothing_then_start_demo():
    assert funnel.next_step(facts(age_s=60), DAY_HOUR) is None
    assert funnel.next_step(facts(age_s=H, idle_s=H), DAY_HOUR) == "start_demo"


def test_each_step_once_and_min_gap():
    f = facts(age_s=25 * H, idle_s=25 * H, sent={"start_demo"}, since_last_sent_s=2 * H)
    assert funnel.next_step(f, DAY_HOUR) is None  # gap not elapsed
    f.since_last_sent_s = 13 * H
    assert funnel.next_step(f, DAY_HOUR) == "start_demo_24h"
    f.sent.add("start_demo_24h")
    assert funnel.next_step(f, DAY_HOUR) is None


def test_quiet_at_night_but_celebration_goes_through():
    assert funnel.next_step(facts(age_s=H, idle_s=H), 2) is None
    done = facts(age_s=5 * H, demo_sessions=5, demo_progress=5, since_last_sent_s=60)
    assert funnel.next_step(done, 2) == "demo_complete"


def test_path_to_real_money():
    assert funnel.next_step(facts(age_s=9 * H, demo_sessions=1, demo_progress=1, idle_s=3 * H),
                            DAY_HOUR) == "go_real"
    assert funnel.next_step(facts(age_s=9 * H, demo_sessions=1, demo_progress=1, has_real_api=True,
                                  api_age_s=2 * H, real_balance=5), DAY_HOUR) == "deposit_step"
    assert funnel.next_step(facts(age_s=9 * H, demo_sessions=1, demo_progress=1, has_real_api=True,
                                  api_age_s=2 * H, real_balance=50), DAY_HOUR) == "first_real_trade"
    assert funnel.next_step(facts(age_s=9 * H, demo_sessions=1, has_real_api=True, api_age_s=2 * H,
                                  real_balance=50, real_sessions=1), DAY_HOUR) is None


def test_opt_out_and_running_session_silence_everything():
    assert funnel.next_step(facts(age_s=H, idle_s=H, opted_out=True), DAY_HOUR) is None
    assert funnel.next_step(facts(age_s=H, idle_s=H, running=True), DAY_HOUR) is None


@pytest.mark.parametrize("step", funnel.STEPS)
def test_every_step_renders(step):
    from bot import funnel as bf
    user = {"id": 1, "first_name": "Ann", "mints": 25, "demo_balance": 10_641.12}
    f = facts(demo_progress=2 if step != "demo_complete" else 5, real_balance=120)
    text, markup = bf.render(step, user, f)
    assert text and len(text) < 4096
    assert markup.inline_keyboard[-1][0].callback_data == "funnel:off"


async def test_tick_sends_once_and_records(database, monkeypatch):
    from bot import funnel as bf
    db = database
    await db.create_user(777, "u", "Ann")
    await db.update_user(777, chat_id=777)
    sent = []

    class FakeBot:
        async def send_message(self, chat_id, text, reply_markup=None):
            sent.append((chat_id, text))

    monkeypatch.setattr(bf, "_local_hour", lambda user, now: DAY_HOUR)
    later = time.time() + 2 * H
    assert await bf.tick(FakeBot(), now=later) == 1
    assert await bf.tick(FakeBot(), now=later + 60) == 0
    user = await db.get_user(777)
    assert user["settings"]["funnel_sent"] == ["start_demo"]
    assert "Демо-счёт" in sent[0][1]


async def test_first_deposit_bonus_paid_once(database):
    from services import autotrader as at
    db = database
    await db.create_user(778, "u", "Bob")
    calls = []

    async def hook(uid, bal):
        calls.append((uid, bal))
    at.on_first_deposit = hook
    try:
        before = (await db.get_user(778))["mints"]
        await at._check_tier_bonus(778, 50.0)
        await at._check_tier_bonus(778, 150.0)  # next tier: tier bonus only, no second gift
        after = (await db.get_user(778))["mints"]
    finally:
        at.on_first_deposit = None
    tiers = config.LEVELS[0].tier_bonus + config.LEVELS[1].tier_bonus
    assert after - before == tiers + config.FIRST_DEPOSIT_BONUS
    assert calls == [(778, 50.0)]


def test_every_funnel_step_renders_without_literal_placeholders():
    """Regression: three steps once lost their f-string prefix, so users saw the raw
    '{pe('wheel')}' / '{pe('card')}' text. Render every step and assert nothing leaks."""
    from bot import funnel as bf
    user = {"id": 1, "first_name": "Дана", "mints": 25, "demo_balance": 10850.0,
            "real_balance": {}, "settings": {}}
    steps = ["start_demo", "start_demo_24h", "next_level", "go_real", "demo_complete",
             "deposit_step", "first_real_trade"]
    for step in steps:
        text, markup = bf.render(step, user, facts(demo_progress=2, real_balance=250.0))
        assert "{pe(" not in text and "{config" not in text and "{U(" not in text, \
            f"unrendered placeholder in funnel step {step!r}: {text!r}"
    dep_text, _ = bf.first_deposit_text(500.0)
    assert "{pe(" not in dep_text
