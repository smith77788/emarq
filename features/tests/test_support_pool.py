import json

import pytest

from features.support_pool import (
    DISCLAIMER, ClaimRequest, PoolConfig, PoolState, UserRiskConduct,
    assess_claim, contribution_from_spend,
)


def good_conduct(**kw):
    d = dict(guard_respected=True, within_profile_risk=True, news_stop_enabled=True)
    d.update(kw)
    return UserRiskConduct(**d)


def test_contribution_rate():
    assert contribution_from_spend(100) == pytest.approx(10.0)
    with pytest.raises(ValueError):
        contribution_from_spend(-1)


def test_below_drawdown_threshold_not_eligible():
    d = assess_claim(ClaimRequest("u1", 0.05, 100), good_conduct(), PoolState(1000))
    assert not d.eligible and "ниже порога" in d.reason


def test_rule_violations_block_claim():
    d = assess_claim(ClaimRequest("u1", 0.15, 100),
                     good_conduct(guard_respected=False, news_stop_enabled=False),
                     PoolState(1000))
    assert not d.eligible
    assert "Обходился автоматический риск-контроль" in d.rules_failed
    assert "Авто-стоп на новостях был выключен" in d.rules_failed


def test_empty_pool_pays_nothing():
    d = assess_claim(ClaimRequest("u1", 0.2, 100), good_conduct(), PoolState(0))
    assert not d.eligible and "нет средств" in d.reason


def test_eligible_payout_capped_by_loss_rate():
    # убыток $100, ставка 25% => 25 Минтов, в пределах лимитов
    d = assess_claim(ClaimRequest("u1", 0.2, 100), good_conduct(), PoolState(10000))
    assert d.eligible and d.payout_mints == pytest.approx(25.0)


def test_payout_capped_by_user_monthly_limit():
    cfg = PoolConfig(user_monthly_cap_mints=100)
    d = assess_claim(ClaimRequest("u1", 0.5, 10000),
                     good_conduct(paid_this_month_mints=90), PoolState(1_000_000), cfg)
    assert d.eligible and d.payout_mints == pytest.approx(10.0)  # осталось 10 из лимита


def test_payout_capped_by_pool_monthly_rate():
    cfg = PoolConfig(pool_monthly_payout_rate=0.20, user_monthly_cap_mints=1e9)
    # фонд 1000, за месяц можно max 200, уже выплачено 180 => осталось 20
    d = assess_claim(ClaimRequest("u1", 0.5, 10000), good_conduct(),
                     PoolState(1000, paid_this_month_mints=180), cfg)
    assert d.eligible and d.payout_mints == pytest.approx(20.0)


def test_user_limit_reached_message():
    cfg = PoolConfig(user_monthly_cap_mints=100)
    d = assess_claim(ClaimRequest("u1", 0.5, 10000),
                     good_conduct(paid_this_month_mints=100), PoolState(1_000_000), cfg)
    assert not d.eligible and "ваш месячный лимит" in d.reason


def test_disclaimer_present_everywhere():
    d1 = assess_claim(ClaimRequest("u1", 0.2, 100), good_conduct(), PoolState(10000))
    d2 = assess_claim(ClaimRequest("u1", 0.05, 100), good_conduct(), PoolState(10000))
    assert d1.disclaimer == DISCLAIMER == d2.disclaimer
    assert "не страховка" in DISCLAIMER and "Деньги не" in DISCLAIMER


def test_config_validation():
    with pytest.raises(ValueError):
        PoolConfig(contribution_rate=1.5)


def test_decision_serialisable():
    d = assess_claim(ClaimRequest("u1", 0.2, 100), good_conduct(), PoolState(10000))
    json.dumps(d.to_dict())
