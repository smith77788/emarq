"""Deposit-safety guards that must hold before real money (audit P0-1, P0-4)."""
import pytest

import config
from services import autotrader as at
from services import market_data as md

pytestmark = pytest.mark.asyncio


async def _mainnet_user(database, uid):
    await database.create_user(uid, "t", "T")
    await database.update_user(uid, mode=config.MODE_MAINNET, level=1)
    return await database.get_user(uid)


async def test_mainnet_order_blocked_when_feed_is_synthetic(database, monkeypatch):
    """P0-1: with no live Bybit feed, a MAINNET order must be refused (not priced off synth)."""
    await _mainnet_user(database, 20001)

    async def _unlocked(_u, _m):
        return 5

    monkeypatch.setattr(at, "unlocked_levels", _unlocked)
    monkeypatch.setattr(md.market, "_live_ok", False)
    with pytest.raises(at.TradeError) as e:
        await at.open_trade(20001, pair="BTC/USDT", side="buy", level_id=1,
                            expiration="15m", source="manual", stake=10, atr=1.0)
    msg = str(e.value).lower()
    assert "котиров" in msg or "приостановлен" in msg


async def test_mainnet_feed_guard_passes_when_live(database, monkeypatch):
    """With a live feed the feed-guard is clear; it then stops for missing keys, not the feed."""
    await _mainnet_user(database, 20002)

    async def _unlocked(_u, _m):
        return 5

    monkeypatch.setattr(at, "unlocked_levels", _unlocked)
    monkeypatch.setattr(md.market, "_live_ok", True)
    with pytest.raises(at.TradeError) as e:
        await at.open_trade(20002, pair="BTC/USDT", side="buy", level_id=1,
                            expiration="15m", source="manual", stake=10, atr=1.0)
    assert "ключ" in str(e.value).lower()  # reached key check, i.e. past the feed guard


async def test_validate_keys_rejects_when_permissions_unreadable(monkeypatch):
    """P0-4: if the key's permissions can't be read, reject it (never default to withdraw=False)."""
    class FakeEx:
        async def fetch_balance(self, *_a, **_k):
            return {}

        async def privateGetV5UserQueryApi(self):
            raise RuntimeError("network blip")

    async def fake_with_client(_mode, _keys, run):
        return await run(FakeEx())

    monkeypatch.setattr(md, "_with_client", fake_with_client)
    monkeypatch.setattr(md, "_usdt_from_balance", lambda _b: 0.0)
    with pytest.raises(md.ExchangeError):
        await md.validate_keys(config.MODE_MAINNET, ("key", "secret"))


async def test_real_expiration_never_below_signal_horizon():
    """P0-5: a real position must not be force-closed before the 1h-signal horizon, which would
    bleed taker fees every cycle. DEMO keeps the chosen short expiration (it pays no fees)."""
    assert at.expiration_seconds(config.MODE_DEMO, "15m") == config.EXPIRATIONS["15m"]
    assert at.expiration_seconds(config.MODE_DEMO, "1m") == config.EXPIRATIONS["1m"]
    for short in ("1m", "5m", "15m", "1h"):
        for mode in (config.MODE_TESTNET, config.MODE_MAINNET):
            assert at.expiration_seconds(mode, short) >= config.REAL_MIN_EXPIRATION_S
    # a real expiration already at/above the floor is left untouched
    assert at.expiration_seconds(config.MODE_MAINNET, "4h") == max(
        config.EXPIRATIONS["4h"], config.REAL_MIN_EXPIRATION_S)
