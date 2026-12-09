"""P0-3: order idempotency and orphan reconciliation — a lost ack must never orphan a position."""
import pytest

import config
from services import autotrader as at
from services import market_data as md

pytestmark = pytest.mark.asyncio


async def _mainnet_user(database, uid):
    await database.create_user(uid, "t", "T")
    await database.update_user(uid, mode=config.MODE_MAINNET, level=5)
    return await database.get_user(uid)


def _stub_entry(monkeypatch):
    """Clear every guard so a test reaches the order-send step deterministically and offline."""
    async def _unlocked(_u, _m=None):
        return 5

    async def _balance(_u, _m=None, refresh=False):
        return 1000.0

    async def _guard(*_a, **_k):
        return None

    async def _price(_pair):
        return 100.0

    monkeypatch.setattr(at, "unlocked_levels", _unlocked)
    monkeypatch.setattr(at, "keys_for", lambda *_a, **_k: _ret(("key", "secret")))
    monkeypatch.setattr(at, "get_balance", _balance)
    monkeypatch.setattr(at, "guard", _guard)
    monkeypatch.setattr(at.market, "_live_ok", True)  # market.source == "bybit"
    monkeypatch.setattr(at.market, "price", _price)


def _ret(value):
    async def _coro(*_a, **_k):
        return value
    return _coro()


async def test_lost_ack_adopts_position_instead_of_orphaning(database, monkeypatch):
    """open_position times out AFTER the exchange accepts it → trade is adopted as open, not lost."""
    await _mainnet_user(database, 30001)
    _stub_entry(monkeypatch)

    sent = {}

    async def _open_position(mode, keys, pair, side, qty_usd, leverage, tp, sl, link=None):
        sent["link"] = link
        raise md.ExchangeError("Bybit не отвечает")  # ack lost to a timeout

    async def _order_by_link(mode, keys, pair, link):
        return {"status": "Filled", "live": True, "order_id": "OID-1", "entry": 101.0, "qty": 0.5}

    monkeypatch.setattr(md, "open_position", _open_position)
    monkeypatch.setattr(md, "order_by_link", _order_by_link)

    trade = await at.open_trade(30001, pair="BTC/USDT", side="buy", level_id=5,
                                expiration="15m", source="manual", stake=10, atr=1.0)
    assert trade["status"] == "open"
    assert trade["order_id"] == "OID-1"
    assert sent["link"] and sent["link"].startswith("bb-30001-")  # idempotency key was sent
    assert len(await database.open_trades(30001)) == 1
    assert await database.pending_trades() == []


async def test_order_never_placed_is_marked_failed(database, monkeypatch):
    """open_position fails and the exchange never saw the order → pending row fails, no open trade."""
    await _mainnet_user(database, 30002)
    _stub_entry(monkeypatch)

    async def _open_position(*_a, **_k):
        raise md.ExchangeError("network blip")

    async def _order_by_link(*_a, **_k):
        return None  # exchange never received it

    monkeypatch.setattr(md, "open_position", _open_position)
    monkeypatch.setattr(md, "order_by_link", _order_by_link)

    with pytest.raises(at.TradeError):
        await at.open_trade(30002, pair="BTC/USDT", side="buy", level_id=5,
                            expiration="15m", source="manual", stake=10, atr=1.0)
    assert await database.open_trades(30002) == []
    assert await database.pending_trades() == []  # the pending row was resolved to failed
    rows = await database.fetchall("SELECT status FROM trades WHERE user_id = 30002")
    assert rows and rows[0]["status"] == "failed"


async def test_happy_path_promotes_pending_to_open(database, monkeypatch):
    await _mainnet_user(database, 30003)
    _stub_entry(monkeypatch)

    async def _open_position(mode, keys, pair, side, qty_usd, leverage, tp, sl, link=None):
        return {"order_id": "OID-9", "qty": 0.4, "entry": 100.5}

    monkeypatch.setattr(md, "open_position", _open_position)

    trade = await at.open_trade(30003, pair="BTC/USDT", side="buy", level_id=5,
                                expiration="15m", source="manual", stake=10, atr=1.0)
    assert trade["status"] == "open"
    assert trade["order_id"] == "OID-9"
    assert trade["order_link_id"] and trade["order_link_id"].startswith("bb-30003-")


async def test_reconcile_pending_adopts_live_and_fails_dead(database, monkeypatch):
    import time as _t
    await _mainnet_user(database, 30004)
    live_id = await database.create_trade(
        user_id=30004, mode=config.MODE_MAINNET, pair="BTC/USDT", side="buy", stake=10, qty=0.1,
        leverage=5, entry=100.0, tp=110.0, sl=95.0, source="manual", status="pending",
        order_link_id="bb-30004-live", opened_at=_t.time() - 60, expires_at=_t.time() + 900)
    dead_id = await database.create_trade(
        user_id=30004, mode=config.MODE_MAINNET, pair="ETH/USDT", side="buy", stake=10, qty=0.1,
        leverage=5, entry=100.0, tp=110.0, sl=95.0, source="manual", status="pending",
        order_link_id="bb-30004-dead", opened_at=_t.time() - 60, expires_at=_t.time() + 900)

    monkeypatch.setattr(at, "keys_for", lambda *_a, **_k: _ret(("key", "secret")))

    async def _order_by_link(mode, keys, pair, link):
        if link.endswith("live"):
            return {"status": "Filled", "live": True, "order_id": "OID", "entry": 101.0, "qty": 0.1}
        return None

    monkeypatch.setattr(md, "order_by_link", _order_by_link)
    await at.reconcile_pending()

    assert (await database.get_trade(live_id))["status"] == "open"
    assert (await database.get_trade(dead_id))["status"] == "failed"


async def test_reconcile_orphans_alerts_on_unknown_position(database, monkeypatch):
    await _mainnet_user(database, 30005)
    await database.create_trade(
        user_id=30005, mode=config.MODE_MAINNET, pair="BTC/USDT", side="buy", stake=10, qty=0.1,
        leverage=5, entry=100.0, tp=110.0, sl=95.0, source="manual", status="open", opened_at=0.0)

    monkeypatch.setattr(at, "keys_for", lambda *_a, **_k: _ret(("key", "secret")))
    monkeypatch.setattr(at.market, "_live_ok", True)

    async def _pairs(mode, keys):
        return {"BTC/USDT", "ETH/USDT"}  # ETH is on the exchange but not in the DB

    monkeypatch.setattr(md, "open_position_pairs", _pairs)

    alerts = []

    async def _alert(msg):
        alerts.append(msg)

    monkeypatch.setattr(at, "on_alert", _alert)
    await at.reconcile_orphans()

    assert any("ETH/USDT" in a for a in alerts)
    assert not any("BTC/USDT" in a for a in alerts)
