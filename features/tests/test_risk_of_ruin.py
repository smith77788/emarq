from datetime import datetime, timedelta, timezone

import pytest

from features.risk_of_ruin import (
    AccountState, Decision, GuardConfig, OrderRisk, RiskParams, RiskStatus,
    estimate_stats, evaluate, simulate, wilson_lower_bound,
)

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


def test_wilson_lower_bound_is_conservative():
    assert wilson_lower_bound(0, 0) == 0.0
    lb = wilson_lower_bound(8, 10)
    assert 0.5 < lb < 0.8
    # больше данных при том же винрейте — граница ближе к наблюдаемому
    assert wilson_lower_bound(800, 1000) > lb


def test_estimate_stats_from_r_multiples():
    rs = [1.5, -1, 1.5, -1, -1, 1.5]
    st = estimate_stats(rs, min_sample=30)
    assert st.sample_size == 6 and st.wins == 3
    assert st.win_rate_observed == pytest.approx(0.5)
    assert st.win_rate_conservative < 0.5
    assert st.reward_risk == pytest.approx(1.5)
    assert not st.reliable


def test_ev_breakeven_and_kelly():
    p = RiskParams(risk_per_trade=0.01, reward_risk=2.0, win_rate=0.5)
    assert p.ev_r == pytest.approx(0.5)
    assert p.breakeven_win_rate == pytest.approx(1 / 3)
    assert p.kelly_fraction == pytest.approx(0.25)


def test_params_validation():
    with pytest.raises(ValueError):
        RiskParams(risk_per_trade=0, reward_risk=1, win_rate=0.5)
    with pytest.raises(ValueError):
        RiskParams(risk_per_trade=0.01, reward_risk=1, win_rate=0.5, martingale_multiplier=0.5)


def test_simulation_is_reproducible():
    p = RiskParams(risk_per_trade=0.05, reward_risk=1.5, win_rate=0.4)
    assert simulate(p, paths=500, seed=1) == simulate(p, paths=500, seed=1)


def test_small_risk_with_edge_is_safe():
    rep = simulate(RiskParams(risk_per_trade=0.005, reward_risk=1.5, win_rate=0.45), paths=2000)
    assert rep.p_ruin == 0.0
    assert rep.status is RiskStatus.OK
    assert rep.max_drawdown_p95 < 0.15


def test_high_risk_without_edge_ruins():
    # Уровень HIGH-PROFIT базы: 10% риска, R:R 2, винрейт ровно безубыточный
    rep = simulate(RiskParams(risk_per_trade=0.10, reward_risk=2.0, win_rate=1 / 3), paths=2000)
    assert rep.p_ruin > 0.5
    assert rep.status is RiskStatus.HALT


def test_martingale_is_much_riskier_than_fixed_fraction():
    base = dict(risk_per_trade=0.01, reward_risk=1.0, win_rate=0.5, horizon=300)
    fixed = simulate(RiskParams(**base), paths=2000)
    mart = simulate(RiskParams(**base, martingale_multiplier=2.0), paths=2000)
    assert mart.p_ruin > fixed.p_ruin + 0.2


def _state(**kw):
    d = dict(balance=1000, peak_equity=1000, day_start_balance=1000)
    d.update(kw)
    return AccountState(**d)


def test_kill_switch_halts():
    r = evaluate(_state(balance=840, peak_equity=1000, day_start_balance=840),
                 OrderRisk(0.005, 1.5), now=NOW)
    assert r.decision is Decision.HALT and "Kill switch" in r.reason


def test_daily_stop_halts_until_tomorrow():
    r = evaluate(_state(balance=965, day_start_balance=1000), OrderRisk(0.005, 1.5), now=NOW)
    assert r.decision is Decision.HALT
    assert r.halt_until == datetime(2026, 11, 30, tzinfo=timezone.utc)


# Стратегия с реальным перевесом (RR 1.5, винрейт ~0.5): без серии убытков guard её
# пропускает. Так видно, что именно пауза за серию убытков снята, а не сработал риск-гард.
_EDGE_RS = tuple([1.5, -1.0] * 20)


def test_loss_streak_does_not_pause_by_default():
    # Продуктовое решение: серия убытков больше НЕ ставит автотрейд на паузу.
    st = _state(consecutive_losses=5, last_loss_at=NOW - timedelta(hours=1), r_multiples=_EDGE_RS)
    r = evaluate(st, OrderRisk(0.005, 1.5), now=NOW)
    assert r.decision is not Decision.HALT          # пауза снята
    assert "убытков подряд" in r.reason             # но предупреждение остаётся видимым


def test_loss_streak_pause_still_available_via_config():
    # Паузу можно вернуть явной настройкой (на случай, если владелец передумает).
    from features.risk_of_ruin.guard import GuardConfig

    st = _state(consecutive_losses=5, last_loss_at=NOW - timedelta(hours=1), r_multiples=_EDGE_RS)
    cfg = GuardConfig(pause_on_loss_streak=True)
    assert evaluate(st, OrderRisk(0.005, 1.5), cfg, now=NOW).decision is Decision.HALT


def test_no_edge_on_reliable_sample_halts():
    rs = [1.0] * 40 + [-1.0] * 60  # винрейт 40% при R:R 1
    r = evaluate(_state(r_multiples=rs), OrderRisk(0.005, 1.0), now=NOW)
    assert r.decision is Decision.HALT and "нет перевеса" in r.reason


def test_default_risk_is_allowed():
    rs = [1.5] * 50 + [-1.0] * 50
    r = evaluate(_state(r_multiples=rs), OrderRisk(0.005, 1.5), now=NOW)
    assert r.decision is Decision.ALLOW
    assert r.risk_per_trade == 0.005
    assert r.report.p_ruin < 0.05


def test_risk_above_profile_ceiling_is_reduced():
    rs = [1.5] * 50 + [-1.0] * 50
    r = evaluate(_state(r_multiples=rs), OrderRisk(0.05, 1.5), now=NOW)
    assert r.decision is Decision.REDUCE
    assert r.risk_per_trade <= 0.005


def test_dangerous_risk_reduced_to_safe_level():
    cfg = GuardConfig(max_risk_per_trade=0.10)
    r = evaluate(_state(), OrderRisk(0.10, 2.0, fee_r=0.05), cfg, now=NOW)
    assert r.decision is Decision.REDUCE
    assert r.risk_per_trade < 0.10
    assert r.report.p_ruin < cfg.p_ruin_reduce
    assert "Данных мало" in r.reason


def test_aggressive_martingale_halts_with_explanation():
    cfg = GuardConfig(max_risk_per_trade=0.05, horizon=300)
    r = evaluate(_state(), OrderRisk(0.05, 1.0, fee_r=0.05, martingale_multiplier=2.5), cfg, now=NOW)
    assert r.decision is Decision.HALT
    assert "мартингейл" in r.reason
    assert r.to_dict()["decision"] == "halt"
