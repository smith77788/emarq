"""The order-form quote and open-trade mark come from the server and match what open_trade really does."""
from decimal import Decimal

import pytest

import config
from services import autotrader as at
from services import money
from services import order_quote as oq
from services.market_data import market


class _Sig:
    atr = None
    vol_blocked = False


def _stub(monkeypatch, price=100.0):
    async def _price(_pair, **_k):
        return price

    async def _analyze(_pair):
        return _Sig()

    async def _guard(*_a, **_k):
        return None

    async def _unlocked(_u, _m=None):
        return 5

    monkeypatch.setattr(market, "price", _price)
    monkeypatch.setattr(market, "analyze", _analyze)
    monkeypatch.setattr(at, "guard", _guard)
    monkeypatch.setattr(at, "unlocked_levels", _unlocked)
    if "BTC/USDT" not in market.pairs:
        monkeypatch.setattr(market, "pairs", ["BTC/USDT", *market.pairs])


async def _user(database, uid):
    await database.create_user(uid, "q", "Q")
    await database.update_user(uid, mode=config.MODE_DEMO, level=1)
    return await database.get_user(uid)


async def test_preview_matches_the_trade_open_trade_opens(database, monkeypatch):
    _stub(monkeypatch)
    user = await _user(database, 40001)
    q = await oq.preview(user, pair="BTC/USDT", side="buy", level_id=1, amount=Decimal("20"), leverage=2)
    assert q["ok"], q
    trade = await at.open_trade(40001, pair="BTC/USDT", side="buy", level_id=1, expiration=next(iter(config.EXPIRATIONS)),
                                source="manual", stake=20.0, leverage=2)
    assert money.D(q["entry"]) == money.D(trade["entry"])
    assert money.D(q["tp"]) == money.D(trade["tp"]) and money.D(q["sl"]) == money.D(trade["sl"])
    assert money.D(q["stake"]) == money.q_usd(trade["stake"])
    expect = money.net_pnl("buy", trade["entry"], trade["tp"], trade["qty"], at.TAKER_FEE)
    assert money.D(q["gain_tp"]) == money.q_usd(expect)
    assert money.D(q["loss_sl"]) < 0 < money.D(q["gain_tp"])


async def test_preview_percent_of_free_balance_is_decimal(database, monkeypatch):
    _stub(monkeypatch)
    user = await _user(database, 40002)
    q = await oq.preview(user, pair="BTC/USDT", side="sell", level_id=1, amount_pct=Decimal("0.3"))
    assert money.D(q["stake"]) == money.q_usd(money.D(config.DEMO_START_BALANCE) * money.D("0.003"))


async def test_preview_reports_rule_errors_instead_of_raising(database, monkeypatch):
    _stub(monkeypatch)
    user = await _user(database, 40003)
    q = await oq.preview(user, pair="BTC/USDT", side="buy", level_id=1, amount=Decimal("0"))
    assert not q["ok"] and q["error"]
    q = await oq.preview(user, pair="NOPE/USDT", side="buy", level_id=1, amount=Decimal("10"))
    assert not q["ok"] and "пара" in q["error"]
    q = await oq.preview(user, pair="BTC/USDT", side="buy", level_id=1, amount=Decimal("10"), leverage=99)
    assert not q["ok"] and "плечо" in q["error"]


def test_mark_is_net_of_round_trip_fees():
    t = {"side": "buy", "entry": 100.0, "qty": 2.0, "stake": 40.0, "risk_usd": 3.0}
    m = oq.mark(t, 110.0)
    net = money.net_pnl("buy", 100, 110, 2, at.TAKER_FEE)
    assert money.D(m["upnl"]) == money.q_usd(net)
    assert m["upnl_pct"] == str(money.pnl_pct(net, 40))
    assert money.D(m["upnl_r"]) == (net / 3).quantize(Decimal("0.01"))
    assert oq.mark(t, None) == {}
