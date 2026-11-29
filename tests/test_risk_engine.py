"""Deposit-protection invariants of the trading engine (no network, no exchange)."""
import pytest

import config
from services import autotrader as at
from services.autotrader import make_plan, pnl_of, stop_distance, trade_risk, tier_for_balance


L1 = config.LEVELS[0]   # NEWBIE, 0.5% risk, 2x
L5 = config.LEVELS[-1]  # HIGH-PROFIT, 1% risk, 5x


def test_position_size_matches_risk_budget():
    """Auto size risks exactly level.risk_pct of balance at the stop (while not capped by leverage)."""
    balance, price, atr = 10_000.0, 100.0, 0.0  # atr=0 -> stop distance = level.sl_pct
    plan = make_plan("BTC/USDT", "buy", price, balance, L1, atr=atr)
    loss_at_stop = abs(plan.entry - plan.sl) * plan.qty
    assert loss_at_stop == pytest.approx(balance * L1.risk_pct / 100, rel=1e-6)
    assert plan.risk_usd == pytest.approx(loss_at_stop, rel=1e-6)


def test_leverage_is_capped():
    for lv in config.LEVELS:
        plan = make_plan("BTC/USDT", "buy", 100.0, 10_000.0, lv)
        assert plan.leverage <= config.MAX_LEVERAGE
        assert plan.leverage == min(lv.leverage, config.MAX_LEVERAGE)


def test_risk_multiplier_halves_size():
    full = make_plan("ETH/USDT", "buy", 100.0, 10_000.0, L1, risk_mult=1.0)
    half = make_plan("ETH/USDT", "buy", 100.0, 10_000.0, L1, risk_mult=0.5)
    assert half.risk_usd == pytest.approx(full.risk_usd / 2, rel=1e-6)


def test_tp_is_at_least_min_reward_risk():
    plan = make_plan("SOL/USDT", "buy", 100.0, 10_000.0, L1)
    rr = (plan.tp - plan.entry) / (plan.entry - plan.sl)
    assert rr >= config.MIN_REWARD_RISK - 1e-9


def test_manual_stake_over_risk_cap_is_refused():
    # A huge manual stake would risk far more than the level allows.
    with pytest.raises(at.TradeError):
        make_plan("BTC/USDT", "buy", 100.0, 10_000.0, L1, stake=5_000.0)


def test_manual_stake_over_margin_cap_is_refused():
    with pytest.raises(at.TradeError):
        make_plan("BTC/USDT", "buy", 100.0, 1_000.0, L5, stake=1_000.0)  # > 20% of balance


def test_short_tp_sl_orientation():
    plan = make_plan("BTC/USDT", "sell", 100.0, 10_000.0, L1)
    assert plan.tp < plan.entry < plan.sl


def test_stop_distance_follows_atr_within_bounds():
    price, base = 100.0, L1.sl_pct / 100
    wide = stop_distance(L1, price, atr=price * 0.05)   # huge ATR -> clamped to 2x base
    tight = stop_distance(L1, price, atr=price * 0.0001)  # tiny ATR -> clamped to 0.5x base
    assert tight == pytest.approx(base * 0.5, rel=1e-6)
    assert wide == pytest.approx(base * 2, rel=1e-6)


def test_pnl_includes_fees():
    # A flat round trip (entry == exit) loses the taker fees, never zero.
    assert pnl_of("buy", 100.0, 100.0, 1.0) < 0


def test_trade_risk_zero_after_breakeven():
    buy = {"side": "buy", "entry": 100.0, "sl": 100.0, "qty": 2.0}  # stop at entry
    assert trade_risk(buy) == 0.0
    losing = {"side": "buy", "entry": 100.0, "sl": 98.0, "qty": 2.0}
    assert trade_risk(losing) == pytest.approx(4.0)


@pytest.mark.parametrize("balance,expected", [(0, 0), (20, 1), (100, 2), (400, 3), (1000, 4), (2500, 5), (5000, 5)])
def test_deposit_tiers(balance, expected):
    assert tier_for_balance(balance) == expected
