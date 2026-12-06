"""Financial invariants of the trading core (services/money.py, services/invariants.py).

These are release gates: CI fails if a change lets PnL drift from the balance, lets a plan
exceed its risk cap, or fabricates a trade result.
"""
import asyncio
from decimal import Decimal

import pytest

import config
from database import db
from services import autotrader as at
from services import invariants as inv
from services import money

FEE = at.TAKER_FEE


# ------------------------------------------------------------------ pure money math
def test_pnl_is_exact_decimal_not_binary_float():
    # 0.1 + 0.2 style: the float formula gives 0.30000000000000004-like noise.
    gross, fees, net = money.pnl_breakdown("buy", 0.1, 0.3, 3, 0)
    assert gross == Decimal("0.6000") and fees == 0 and net == Decimal("0.6000")
    assert 0.3 - 0.1 != 0.2  # the float formula's binary noise
    assert money.net_pnl("buy", 0.1, 0.3, 3, FEE) == Decimal("0.59934")
    assert at.pnl_of("buy", 0.1, 0.3, 3) == 0.59934


def test_pnl_sell_mirrors_buy_and_fees_always_cost():
    b = money.pnl_breakdown("buy", 100, 110, 2, FEE)
    s = money.pnl_breakdown("sell", 110, 100, 2, FEE)
    assert b[0] == s[0] == Decimal("20.0000")
    assert b[1] == s[1] > 0
    assert money.pnl_breakdown("buy", 100, 100, 1, FEE)[2] < 0  # flat trade loses the fees


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), "abc"])
def test_non_finite_money_is_rejected(bad):
    with pytest.raises(money.MoneyError):
        money.D(bad)


def test_money_total_is_exact():
    assert money.total([0.1] * 10) == Decimal("1.0")
    assert money.total([0.1, 0.2]) == Decimal("0.3")
    assert 0.1 + 0.2 != 0.3  # the float bug this guards against


# ------------------------------------------------------------------ demo fill model
def test_stop_gap_fills_at_observed_price_not_at_stop():
    # price gapped from above 100 straight to 95: the stop cannot fill at 100
    slip = Decimal(config.SLIPPAGE_BPS) / 10000
    assert at.demo_stop_fill("buy", 100.0, 95.0) == Decimal(95) * (1 - slip)
    assert at.demo_stop_fill("sell", 100.0, 106.0) == Decimal(106) * (1 + slip)
    # touch without gap: still pays stop-market slippage
    assert at.demo_stop_fill("buy", 100.0, 100.0) < 100.0


def test_breakeven_stop_out_is_not_labelled_take_profit():
    trade = {"entry": 100.0, "tp": 110.0, "sl": 100.12}  # stop moved to breakeven + fees
    assert at.exit_reason(trade, 100.12) == "sl"
    assert at.exit_reason(trade, 109.9) == "tp"


# ------------------------------------------------------------------ plan barrier
def test_every_generated_plan_satisfies_the_invariants(levels):
    for lv in levels:
        for price in (0.0123, 1.5, 97.3, 64_000.0):
            for atr in (None, price * 0.002, price * 0.05):
                for side in ("buy", "sell"):
                    for bal in (600.0, 10_000.0, 250_000.0):
                        for mult in (1.0, 0.5):
                            try:
                                plan = at.make_plan("BTC/USDT", side, price, bal, lv, None, atr, mult)
                            except at.TradeError:
                                continue
                            cap = min(lv.risk_pct, config.MAX_RISK_PCT) * mult
                            assert inv.check_plan(plan.side, plan.entry, plan.tp, plan.sl, plan.qty,
                                                  plan.notional, plan.margin, plan.leverage, plan.risk_usd,
                                                  bal, cap) == []


def _ok_plan(**over):
    base = dict(side="buy", entry=100.0, tp=104.0, sl=98.0, qty=2.5, notional=250.0, margin=50.0,
                leverage=5, risk_usd=5.0, balance=1000.0, risk_pct_cap=1.0)
    base.update(over)
    return base


def test_plan_barrier_accepts_a_valid_plan():
    assert inv.check_plan(**_ok_plan()) == []


@pytest.mark.parametrize("over, needle", [
    ({"sl": 101.0}, "SL < entry"),
    ({"side": "sell"}, "TP < entry"),
    ({"leverage": config.MAX_LEVERAGE + 1, "margin": 250.0 / (config.MAX_LEVERAGE + 1)}, "плечо"),
    ({"qty": 6.0, "notional": 600.0, "margin": 120.0, "risk_usd": 12.0}, "превышает лимит"),
    ({"risk_usd": 1.0}, "risk_usd"),
    ({"margin": 10.0}, "маржа × плечо"),
    ({"qty": float("nan")}, "нечисловое"),
])
def test_plan_barrier_rejects_violations(over, needle):
    problems = inv.check_plan(**_ok_plan(**over))
    assert any(needle in p for p in problems), problems


# ------------------------------------------------------------------ ledger: end-to-end
async def _user(database, uid):
    await database.create_user(uid, "t", "T")
    return await database.get_user(uid)


async def test_demo_close_settles_exactly_once_and_audits_clean(database):
    await _user(database, 71001)
    trade = await at.open_trade(71001, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                                source="manual", stake=50)
    closed = await at.close_trade(71001, trade["id"])
    u = await db.get_user(71001)
    assert Decimal(str(u["demo_balance"])) == money.q_usd(config.DEMO_START_BALANCE) + money.D(closed["pnl"])
    rows = await db.demo_ledger(71001)
    assert [r["ref"] for r in rows] == [f"trade:{trade['id']}"]
    assert Decimal(rows[0]["requested"]) == money.D(closed["pnl"])
    # a second settlement of the same trade is a no-op
    await db.adjust_demo_balance(71001, closed["pnl"], "trade", f"trade:{trade['id']}")
    assert (await db.get_user(71001))["demo_balance"] == u["demo_balance"]
    assert await inv.audit_user(db, 71001, FEE) == []


async def test_gap_through_stop_is_capped_at_isolated_margin(database):
    await _user(database, 71002)
    trade = await at.open_trade(71002, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                                source="manual", stake=50)
    crash = trade["entry"] * 0.5  # -50% with 2-5x leverage would lose more than the margin
    closed = await at.finalize_trade(trade, crash, "sl")
    assert closed["close_reason"] == "liquidation"
    assert closed["pnl"] == -money.usd(trade["stake"])
    assert closed["pnl_pct"] == -100.0
    assert await inv.audit_user(db, 71002, FEE) == []


async def test_reset_and_topup_go_through_the_journal(database):
    await _user(database, 71003)
    await db.adjust_demo_balance(71003, -1234.5678, "trade", "trade:manual-test")
    await db.set_demo_balance(71003, config.DEMO_START_BALANCE, "reset")
    assert (await db.get_user(71003))["demo_balance"] == config.DEMO_START_BALANCE
    rows = await db.demo_ledger(71003)
    assert [r["reason"] for r in rows] == ["trade", "reset"]
    assert inv.check_demo_ledger(71003, config.DEMO_START_BALANCE, rows, []) == []


async def test_loss_below_zero_is_clamped_and_explained(database):
    await _user(database, 71004)
    await db.adjust_demo_balance(71004, -(config.DEMO_START_BALANCE + 500), "trade", "trade:x")
    rows = await db.demo_ledger(71004)
    assert Decimal(rows[-1]["balance_after"]) == 0
    assert Decimal(rows[-1]["applied"]) == -money.D(config.DEMO_START_BALANCE)
    assert Decimal(rows[-1]["requested"]) == -money.D(config.DEMO_START_BALANCE + 500)
    assert inv.check_demo_ledger(71004, 0.0, rows, []) == []


async def test_concurrent_settlements_do_not_lose_money(database):
    await _user(database, 71005)
    deltas = [round((-1) ** i * (i * 1.1111), 4) for i in range(1, 41)]
    await asyncio.gather(*(db.adjust_demo_balance(71005, d, "trade", f"trade:c{i}")
                           for i, d in enumerate(deltas)))
    bal = (await db.get_user(71005))["demo_balance"]
    assert money.D(bal) == money.q_usd(config.DEMO_START_BALANCE) + money.total(deltas)
    assert inv.check_demo_ledger(71005, bal, await db.demo_ledger(71005), []) == []


async def test_audit_detects_tampering(database):
    # Use known ATR so synthetic market weather cannot mask the ledger assertion.
    await _user(database, 71006)
    trade = await at.open_trade(71006, pair="ETH/USDT", side="sell", level_id=1, expiration="15m",
                                source="manual", stake=30, atr=1)
    await at.close_trade(71006, trade["id"])
    assert await inv.audit_user(db, 71006, FEE) == []
    # balance edited outside the journal
    await db.execute("UPDATE users SET demo_balance = demo_balance + 1 WHERE id = ?", (71006,))
    assert any("demo_balance" in p for p in await inv.audit_user(db, 71006, FEE))
    await db.execute("UPDATE users SET demo_balance = demo_balance - 1 WHERE id = ?", (71006,))
    # trade result edited after settlement
    await db.execute("UPDATE trades SET pnl = pnl + 5 WHERE id = ?", (trade["id"],))
    problems = await inv.audit_user(db, 71006, FEE)
    assert any("пересчёт" in p for p in problems)
    assert any("проведено" in p for p in problems)


async def test_audit_all_on_fresh_db_is_clean(database):
    assert await inv.audit_all(db, FEE) == []


# ------------------------------------------------------------------ real positions
async def test_real_position_without_keys_is_not_closed_with_fake_pnl(database, monkeypatch):
    await _user(database, 71007)
    alerts = []

    async def capture(msg):
        alerts.append(msg)
    monkeypatch.setattr(at, "on_alert", capture)
    tid = await db.create_trade(user_id=71007, mode=config.MODE_TESTNET, pair="BTC/USDT", side="buy",
                                status="open", stake=20.0, qty=0.001, leverage=5, entry=60000.0,
                                tp=62000.0, sl=59000.0, source="manual", expires_at=None)
    t = await db.get_trade(tid)
    await at.monitor._check_real(t, 0)
    await at.monitor._check_real(t, 0)
    assert (await db.get_trade(tid))["status"] == "open"
    assert len(alerts) == 1 and "удалены" in alerts[0]


async def test_testnet_real_position_is_priced_on_testnet_not_mainnet(monkeypatch):
    """P1-14: a TESTNET position lives on Bybit TESTNET, where the price differs from MAINNET.
    Managing it (breakeven, expiry, exit) must read the TESTNET ticker, never the MAINNET public
    feed — otherwise stops fire on a foreign price and testnet can't validate before MAINNET."""
    async def mainnet_feed(_pair):
        return 90_000.0
    monkeypatch.setattr(at.market, "price", mainnet_feed)

    built: list[str] = []

    class FakeEx:
        async def fetch_ticker(self, _symbol):
            return {"last": 85_000.0}

        async def close(self):
            pass

    def fake_private_client(mode, *_keys):
        built.append(mode)
        return FakeEx()
    monkeypatch.setattr(at.md, "private_client", fake_private_client)

    testnet = await at._real_mark_price(config.MODE_TESTNET, ("k", "s"), "BTC/USDT")
    mainnet = await at._real_mark_price(config.MODE_MAINNET, ("k", "s"), "BTC/USDT")

    assert testnet == 85_000.0          # the account's own testnet price, not the 90k mainnet feed
    assert mainnet == 90_000.0          # MAINNET still prices off the public feed it routes against
    assert built == [config.MODE_TESTNET]  # testnet client used for testnet; mainnet never builds one
