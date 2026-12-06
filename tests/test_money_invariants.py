"""Stateful money invariants (QA release gate): DB + engine + monitor, not just pure math.

Complements tests/test_financial_invariants.py (pure sizing/fee/ceiling properties) with
ledger conservation over every exit path, gap fills, and exactly-once crediting under concurrency. A failure here
blocks the release (see tools/release_gate.py).
"""
import asyncio
import random

import pytest

import config
from database import db
from services import autotrader as at
from services.autotrader import pnl_of

pytestmark = pytest.mark.asyncio

EPS = 1e-6


async def _demo_user(uid: int) -> dict:
    await db.create_user(uid, "t", "T")
    return await db.get_user(uid)


async def _ledger_sum(uid: int, mode: str = config.MODE_DEMO) -> float:
    row = await db.fetchone("SELECT COALESCE(SUM(pnl), 0) AS s FROM trades WHERE user_id = ? AND mode = ? "
                            "AND status = 'closed'", (uid, mode))
    return float(row["s"])


def _monitor() -> at.PositionMonitor:
    m = at.PositionMonitor()
    m._last_reconcile = float("inf")  # no exchange reconciliation in unit runs
    return m


# ------------------------------------------------------- ledger conservation
async def test_demo_balance_equals_start_plus_sum_of_trade_pnl(database, monkeypatch):
    """After many opens/closes through every exit path (manual, TP, SL, gap, expiry) the demo balance
    must equal DEMO_START_BALANCE + SUM(trades.pnl) — no unexplained cent anywhere."""
    uid = 50_001
    await _demo_user(uid)
    rnd = random.Random(7)
    pairs = list(config.PAIRS)
    mon = _monitor()
    real_tickers = at.market.tickers
    for i in range(30):
        pair = rnd.choice(pairs)
        side = rnd.choice(["buy", "sell"])
        try:
            t = await at.open_trade(uid, pair=pair, side=side, level_id=1, expiration="15m", source="manual",
                                    stake=rnd.uniform(10, 100))
        except at.TradeError:
            continue
        path = i % 5
        if path == 0:
            await at.close_trade(uid, t["id"])
            continue
        if path == 1:
            last = t["tp"] * (1.001 if side == "buy" else 0.999)
        elif path == 2:
            last = t["sl"]
        elif path == 3:  # gap through the stop
            last = t["sl"] * (0.97 if side == "buy" else 1.03)
        else:  # expiry at an in-between price
            await db.execute("UPDATE trades SET expires_at = 1 WHERE id = ?", (t["id"],))
            last = (t["entry"] + t["tp"]) / 2

        async def _tickers(p=pair, v=last):
            return {p: {"last": v}}
        monkeypatch.setattr(at.market, "tickers", _tickers)
        await mon.tick()
        monkeypatch.setattr(at.market, "tickers", real_tickers)
        assert (await db.get_trade(t["id"]))["status"] == "closed"

    for t in await db.open_trades(uid):
        await at.close_trade(uid, t["id"])
    closed = await db.trade_history(uid, limit=200)
    assert len(closed) >= 20
    bal = float((await db.get_user(uid))["demo_balance"])
    assert bal == pytest.approx(config.DEMO_START_BALANCE + await _ledger_sum(uid), abs=EPS)


async def test_stop_gap_fills_at_market_not_at_stop(database, monkeypatch):
    """Regression: a price gap through the stop used to fill at the stop, hiding the real loss."""
    uid = 50_002
    await _demo_user(uid)
    for side in ("buy", "sell"):
        t = await at.open_trade(uid, pair="BTC/USDT", side=side, level_id=1, expiration="15m",
                                source="manual", stake=50)
        gap = t["sl"] * (0.9 if side == "buy" else 1.1)

        async def _tickers(v=gap):
            return {"BTC/USDT": {"last": v}}
        monkeypatch.setattr(at.market, "tickers", _tickers)
        await _monitor().tick()
        c = await db.get_trade(t["id"])
        assert c["close_reason"] in ("sl", "liquidation")
        # filled at the market or worse (slippage), never at the better stop price
        if side == "buy":
            assert c["exit_price"] <= gap * (1 + 1e-9)
        else:
            assert c["exit_price"] >= gap * (1 - 1e-9)
        assert c["pnl"] <= pnl_of(side, t["entry"], gap, t["qty"]) + 1e-4


async def test_take_profit_fills_at_limit_price(database, monkeypatch):
    uid = 50_003
    await _demo_user(uid)
    t = await at.open_trade(uid, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                            source="manual", stake=50)

    async def _tickers():
        return {"BTC/USDT": {"last": t["tp"] * 1.05}}
    monkeypatch.setattr(at.market, "tickers", _tickers)
    await _monitor().tick()
    c = await db.get_trade(t["id"])
    assert c["close_reason"] == "tp" and c["exit_price"] == pytest.approx(t["tp"]) and c["pnl"] > 0


# ---------------------------------------------------------- exactly-once money
async def test_concurrent_close_credits_balance_once(database):
    uid = 50_004
    await _demo_user(uid)
    t = await at.open_trade(uid, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                            source="manual", stake=50)
    res = await asyncio.gather(*(at.close_trade(uid, t["id"]) for _ in range(6)), return_exceptions=True)
    assert sum(isinstance(r, dict) for r in res) == 1
    assert all(isinstance(r, (dict, at.TradeError)) for r in res)
    bal = float((await db.get_user(uid))["demo_balance"])
    assert bal == pytest.approx(config.DEMO_START_BALANCE + (await db.get_trade(t["id"]))["pnl"], abs=EPS)


async def test_concurrent_balance_refresh_pays_tier_bonus_once(database):
    """N concurrent balance refreshes must pay the tier, first-deposit and referral bonus once
    (before db.claim_tier: 5 refreshes paid 5x the units)."""
    await db.create_user(50_010, "ref", "R")
    await db.create_user(50_011, "f", "F", ref_by=50_010)
    ref0 = (await db.get_user(50_010))["mints"]
    u0 = (await db.get_user(50_011))["mints"]
    await asyncio.gather(*(at._check_tier_bonus(50_011, 500.0) for _ in range(8)))
    reached = at.tier_for_balance(500.0)
    expected = sum(lv.tier_bonus for lv in config.LEVELS[:reached]) + config.FIRST_DEPOSIT_BONUS
    assert (await db.get_user(50_011))["mints"] - u0 == expected
    assert (await db.get_user(50_010))["mints"] - ref0 == config.REFERRAL_FUNDED_BONUS
    # a later, higher tier pays only the difference; a lower balance pays nothing
    await at._check_tier_bonus(50_011, 100.0)
    await at._check_tier_bonus(50_011, 5_000.0)
    extra = sum(lv.tier_bonus for lv in config.LEVELS[reached:at.tier_for_balance(5_000.0)])
    assert (await db.get_user(50_011))["mints"] - u0 == expected + extra
    assert (await db.get_user(50_010))["mints"] - ref0 == config.REFERRAL_FUNDED_BONUS
    # every unit movement is in the ledger
    row = await db.fetchone("SELECT COALESCE(SUM(delta),0) AS s FROM mint_ledger WHERE user_id = ?", (50_011,))
    assert int(row["s"]) == (await db.get_user(50_011))["mints"]


# ---------------------------------------------------------------- risk guards
async def test_concurrent_opens_respect_open_risk_and_position_caps(database):
    uid = 50_005
    await _demo_user(uid)
    await asyncio.gather(*(at.open_trade(uid, pair=p, side="buy", level_id=1, expiration="15m", source="auto")
                           for p in list(config.PAIRS)[:8]), return_exceptions=True)
    opened = await db.open_trades(uid)
    assert len(opened) <= config.MAX_OPEN_POSITIONS
    bal = float((await db.get_user(uid))["demo_balance"])
    assert sum(at.trade_risk(t) for t in opened) <= bal * config.MAX_OPEN_RISK_PCT / 100 + EPS
    assert sum(float(t["stake"]) for t in opened) <= bal + EPS


async def test_daily_loss_limit_blocks_new_trades(database):
    # Fixed ATR keeps the daily-stop assertion independent of synthetic volatility.
    uid = 50_006
    await _demo_user(uid)
    loss = -config.DEMO_START_BALANCE * config.DAILY_LOSS_LIMIT_PCT / 100 - 1
    tid = await db.create_trade(user_id=uid, mode=config.MODE_DEMO, pair="BTC/USDT", side="buy", source="manual",
                                status="open", stake=10, qty=1, leverage=1, entry=100, tp=110, sl=90)
    await db.close_trade(tid, 90, loss, -10, "sl")
    await db.adjust_demo_balance(uid, loss)
    with pytest.raises(at.TradeError, match="Дневной стоп"):
        await at.open_trade(uid, pair="ETH/USDT", side="buy", level_id=1, expiration="15m",
                            source="manual", stake=20, atr=1)


async def test_breakeven_stop_never_loses_money(database, monkeypatch):
    """After +1R the stop moves past entry by the fees: being stopped there is not a loss."""
    uid = 50_007
    await _demo_user(uid)
    t = await at.open_trade(uid, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                            source="manual", stake=50)
    r = t["entry"] - t["sl"]
    calls = {"n": 0}

    async def _tickers():
        calls["n"] += 1
        if calls["n"] == 1:  # +1R: stop moves to breakeven + fees
            return {"BTC/USDT": {"last": t["entry"] + r * config.BREAKEVEN_AT_R * 1.01}}
        cur = await db.get_trade(t["id"])  # then price comes back exactly to the new stop
        return {"BTC/USDT": {"last": cur["sl"]}}
    monkeypatch.setattr(at.market, "tickers", _tickers)
    mon = _monitor()
    await mon.tick()
    moved = await db.get_trade(t["id"])
    assert moved["be_moved"] == 1 and moved["sl"] > t["entry"]
    await mon.tick()
    c = await db.get_trade(t["id"])
    assert c["status"] == "closed" and c["pnl"] >= 0
