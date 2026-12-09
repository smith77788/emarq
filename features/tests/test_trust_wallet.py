import json

import pytest

from features.trust_wallet import (
    CopyRelation, StrategyHistory, compute_trust, eligible_to_copy, revenue_share,
)


def hist(**kw):
    d = dict(strategy_id="s1", age_days=120, trades=100,
             monthly_returns=[0.03, -0.01, 0.02, 0.04], max_drawdown_pct=0.08,
             p_ruin=0.01, declared_profile="balanced",
             realized_max_risk_per_trade=0.006)
    d.update(kw)
    return StrategyHistory(**d)


def test_stable_strategy_scores_higher_than_erratic():
    stable = compute_trust(hist(monthly_returns=[0.02, 0.01, 0.03, 0.02], max_drawdown_pct=0.05, p_ruin=0.005))
    erratic = compute_trust(hist(monthly_returns=[0.3, -0.25, 0.2, -0.2], max_drawdown_pct=0.28, p_ruin=0.18))
    assert stable.score > erratic.score


def test_high_return_does_not_outweigh_high_risk():
    # Две стратегии с одинаковой историей, кроме риска. Доходность в рейтинг
    # напрямую не входит, поэтому рискованная не должна обгонять осторожную.
    base = dict(monthly_returns=[0.04, 0.03, -0.01, 0.05], age_days=120, trades=100)
    safe = compute_trust(hist(max_drawdown_pct=0.06, p_ruin=0.01, **base))
    risky = compute_trust(hist(max_drawdown_pct=0.29, p_ruin=0.19, **base))
    assert risky.score < safe.score
    # штраф за риск ощутим: не меньше 20 пунктов
    assert safe.score - risky.score >= 20


def test_profile_violation_lowers_fit():
    ok = compute_trust(hist(declared_profile="conservative", realized_max_risk_per_trade=0.004))
    violated = compute_trust(hist(declared_profile="conservative", realized_max_risk_per_trade=0.02))
    assert ok.components.profile_fit == 1.0
    assert violated.components.profile_fit < 1.0
    assert ok.score > violated.score
    assert any("выше заявленного" in e for e in violated.explanation)


def test_score_bounds_and_components_range():
    r = compute_trust(hist())
    assert 0 <= r.score <= 100
    for v in r.components.to_dict().values():
        assert 0.0 <= v <= 1.0


def test_tenure_and_sample_saturate():
    young = compute_trust(hist(age_days=10, trades=10))
    seasoned = compute_trust(hist(age_days=365, trades=200))
    assert seasoned.components.tenure > young.components.tenure
    assert seasoned.components.sample > young.components.sample


def test_demo_strategy_zero_score_and_flagged():
    r = compute_trust(hist(is_demo=True))
    assert r.score == 0.0
    assert any("ДЕМО" in e for e in r.explanation)


def test_reliable_flag():
    assert compute_trust(hist(age_days=120, trades=100)).reliable
    assert not compute_trust(hist(age_days=30, trades=100)).reliable
    assert not compute_trust(hist(age_days=120, trades=20)).reliable


def test_eligibility_rules():
    assert eligible_to_copy(hist())[0]
    assert not eligible_to_copy(hist(age_days=30))[0]
    assert not eligible_to_copy(hist(trades=20))[0]
    ok, reason = eligible_to_copy(hist(is_demo=True))
    assert not ok and "Демо" in reason


def test_revenue_share_high_water_mark():
    rel = CopyRelation("f1", "s1", high_water_mark=100.0)
    # прибыль выросла со 100 до 150 => платим с 50
    r = revenue_share(rel, 150.0)
    assert r["fee_usd"] == pytest.approx(5.0)
    assert r["fee_mints"] == pytest.approx(5.0)
    assert r["new_high_water_mark"] == 150.0


def test_revenue_share_no_fee_below_hwm():
    rel = CopyRelation("f1", "s1", high_water_mark=100.0)
    # просадка до 80, затем восстановление до 95 — всё ещё ниже HWM
    r = revenue_share(rel, 95.0)
    assert r["fee_usd"] == 0.0
    assert r["new_high_water_mark"] == 100.0
    assert "Нет новой прибыли" in r["reason"]


def test_revenue_share_validates_rate():
    with pytest.raises(ValueError):
        revenue_share(CopyRelation("f1", "s1"), 50.0, fee_rate=1.5)


def test_to_dict_serialisable():
    json.dumps(compute_trust(hist()).to_dict())
