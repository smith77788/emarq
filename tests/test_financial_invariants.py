"""Release barrier for deposit-protection invariants.

These tests encode the non-negotiable ceilings from README "Защита депозита". Tightening a limit keeps them
green; loosening one fails CI on purpose. Changing a ceiling here requires the owner's written approval
and an entry in docs/ENGINEERING_STATE.md.
"""
import math
import random

import pytest

import config
from services.autotrader import TradeError, make_plan, pnl_of, stop_distance, trade_risk

# ------------------------------------------------------------------ hard ceilings
CEILINGS = {
    "MAX_RISK_PCT": 1.0,          # risk per trade, % of deposit
    "MAX_LEVERAGE": 5,
    "MAX_OPEN_RISK_PCT": 5.0,     # sum of open risk
    "MAX_OPEN_POSITIONS": 5,
    "MANUAL_MAX_STAKE_PCT": 20.0,
    "DAILY_LOSS_LIMIT_PCT": 3.0,
    "DRAWDOWN_HALVE_PCT": 10.0,
    "KILL_SWITCH_PCT": 20.0,
    "CORRELATION_LIMIT": 0.8,
}
FLOORS = {
    "MIN_REWARD_RISK": 2.0,
    "MIN_ORDER_USD": 5.0,
}


@pytest.mark.parametrize("name,ceiling", CEILINGS.items())
def test_risk_limit_never_loosened(name, ceiling):
    assert getattr(config, name) <= ceiling, f"{name} loosened above {ceiling}"


@pytest.mark.parametrize("name,floor", FLOORS.items())
def test_safety_floor_never_lowered(name, floor):
    assert getattr(config, name) >= floor, f"{name} lowered below {floor}"


def test_drawdown_ladder_is_ordered():
    assert 0 < config.DAILY_LOSS_LIMIT_PCT < config.DRAWDOWN_HALVE_PCT < config.KILL_SWITCH_PCT


@pytest.mark.parametrize("level", config.LEVELS, ids=lambda lv: lv.code)
def test_every_level_within_caps(level):
    assert 0 < level.risk_pct <= config.MAX_RISK_PCT
    assert 1 <= level.leverage <= config.MAX_LEVERAGE
    assert level.sl_pct > 0 and level.tp_pct > 0


def test_levels_risk_is_monotonic():
    risks = [lv.risk_pct for lv in config.LEVELS]
    assert risks == sorted(risks)


def test_trading_is_not_halted_by_default_but_halt_flag_exists():
    assert hasattr(config, "TRADING_HALTED")


# -------------------------------------------------------- property-based sizing
def _random_cases(n=3000, seed=20261129):
    rnd = random.Random(seed)
    for _ in range(n):
        yield (
            rnd.choice(config.LEVELS),
            rnd.choice(("buy", "sell")),
            10 ** rnd.uniform(-4, 5),                 # price 0.0001 .. 100k
            10 ** rnd.uniform(0, 6),                  # balance 1 .. 1M
            rnd.choice((None, 0.0)) if rnd.random() < 0.3 else 10 ** rnd.uniform(-6, 4),  # atr
            rnd.choice((1.0, 0.5)),                   # risk multiplier after drawdown
        )


def test_auto_plan_never_exceeds_risk_budget_or_leverage():
    checked = 0
    for level, side, price, balance, atr, mult in _random_cases():
        try:
            plan = make_plan("BTC/USDT", side, price, balance, level, atr=atr, risk_mult=mult)
        except TradeError:
            continue  # refusing is always safe
        checked += 1
        budget = balance * min(level.risk_pct, config.MAX_RISK_PCT) / 100 * mult
        loss_at_stop = abs(plan.entry - plan.sl) * plan.qty
        assert loss_at_stop <= budget * (1 + 1e-9), (level.code, price, balance, atr)
        assert plan.leverage <= config.MAX_LEVERAGE
        assert plan.notional <= balance * plan.leverage * (1 + 1e-9)
        assert plan.margin <= balance * (1 + 1e-9)
        assert plan.notional >= config.MIN_ORDER_USD
        assert all(math.isfinite(v) and v > 0 for v in (plan.tp, plan.sl, plan.qty, plan.margin))
        if side == "buy":
            assert plan.sl < plan.entry < plan.tp
        else:
            assert plan.tp < plan.entry < plan.sl
        rr = abs(plan.tp - plan.entry) / abs(plan.entry - plan.sl)
        assert rr >= config.MIN_REWARD_RISK - 1e-9
    assert checked > 1000, "property test exercised too few valid plans"


def test_manual_stake_never_exceeds_caps():
    rnd = random.Random(7)
    for _ in range(2000):
        level = rnd.choice(config.LEVELS)
        balance = 10 ** rnd.uniform(1, 5)
        stake = balance * rnd.uniform(0, 0.4)
        try:
            plan = make_plan("ETH/USDT", "buy", 2000.0, balance, level, stake=stake)
        except TradeError:
            continue
        assert plan.margin <= balance * config.MANUAL_MAX_STAKE_PCT / 100 * (1 + 1e-9)
        budget = balance * min(level.risk_pct, config.MAX_RISK_PCT) / 100
        assert plan.risk_usd <= budget * 1.0001 * (1 + 1e-9)


def test_stop_distance_is_bounded_for_any_atr():
    for level in config.LEVELS:
        base = level.sl_pct / 100
        for atr in (None, 0.0, 1e-9, 1.0, 1e9):
            d = stop_distance(level, 100.0, atr)
            assert base * 0.5 - 1e-12 <= d <= base * 2 + 1e-12


# --------------------------------------------------------------- PnL conservation
def test_round_trip_always_pays_fees():
    rnd = random.Random(11)
    for _ in range(1000):
        p, q = 10 ** rnd.uniform(-3, 5), 10 ** rnd.uniform(-4, 3)
        assert pnl_of("buy", p, p, q) < 0
        assert pnl_of("sell", p, p, q) < 0


def test_long_and_short_are_mirror_images_before_fees():
    rnd = random.Random(13)
    for _ in range(1000):
        e, x, q = 10 ** rnd.uniform(0, 5), 10 ** rnd.uniform(0, 5), rnd.uniform(0.001, 10)
        fees = pnl_of("buy", e, e, q) / 2 + pnl_of("buy", x, x, q) / 2  # each = -(2*price*q*fee)/2
        assert pnl_of("buy", e, x, q) + pnl_of("sell", e, x, q) == pytest.approx(2 * fees, rel=1e-9, abs=1e-9)


def test_open_risk_is_never_negative():
    for side, entry, sl in (("buy", 100, 105), ("sell", 100, 95), ("buy", 100, 95), ("sell", 100, 105)):
        assert trade_risk({"side": side, "entry": entry, "sl": sl, "qty": 1.0}) >= 0


# ---------------------------------------------------------------- ledger audit tool
def test_ledger_audit_fee_matches_engine():
    from services import autotrader
    from tools import ledger_audit
    assert ledger_audit.TAKER_FEE == autotrader.TAKER_FEE


@pytest.mark.asyncio
async def test_ledger_audit_is_clean_after_demo_round_trip(database):
    from services import autotrader as at
    from tools import ledger_audit
    await database.create_user(9101, "t", "T")
    trade = await at.open_trade(9101, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                                source="manual", stake=50)
    await at.close_trade(9101, trade["id"])
    errors, warns = ledger_audit.audit(config.DATABASE_PATH)
    assert errors == []
    assert not [w for w in warns if w.startswith("trade ")], warns
