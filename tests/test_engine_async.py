"""Async engine tests against the offline feed: DB, Mints, guards, kill switch, wheel."""
import pytest

import config
from database import db
from services import autotrader as at

pytestmark = pytest.mark.asyncio


async def _user(database, uid=1001, **over):
    u, _ = await database.create_user(uid, "t", "T")
    if over:
        await database.update_user(uid, **over)
    return await database.get_user(uid)


async def test_new_user_gets_free_mints(database):
    u = await _user(database)
    assert u["mints"] == config.MINTS_ON_REGISTER


async def test_spend_mint_is_atomic_and_bounded(database):
    await _user(database, 2002)
    await db.update_user(2002, **{})
    assert await db.spend_mint(2002, 25)
    assert not await db.spend_mint(2002, 1)  # nothing left
    u = await db.get_user(2002)
    assert u["mints"] == 0


async def test_demo_trade_open_and_manual_close(database):
    await _user(database, 3003)
    trade = await at.open_trade(3003, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                                source="manual", stake=50)
    assert trade["status"] == "open"
    assert trade["sl"] < trade["entry"] < trade["tp"]
    closed = await at.close_trade(3003, trade["id"])
    assert closed["status"] == "closed"
    # demo balance moved by realised pnl
    u = await db.get_user(3003)
    assert u["demo_balance"] != config.DEMO_START_BALANCE


async def test_same_pair_same_side_refused(database):
    # Fixed market input: hourly synthetic volatility is unrelated to this guard.
    await _user(database, 4004)
    await at.open_trade(4004, pair="ETH/USDT", side="buy", level_id=1, expiration="15m", source="manual", stake=20, atr=1)
    with pytest.raises(at.TradeError):
        await at.open_trade(4004, pair="ETH/USDT", side="buy", level_id=1, expiration="15m", source="manual", stake=20, atr=1)


async def test_unlocked_levels_demo_progression(database):
    u = await _user(database, 5005, demo_progress=0)
    assert await at.unlocked_levels(u, config.MODE_DEMO) == 1
    await db.update_user(5005, demo_progress=3)
    u = await db.get_user(5005)
    assert await at.unlocked_levels(u, config.MODE_DEMO) == 4


async def test_locked_level_trade_refused(database):
    u = await _user(database, 6006, demo_progress=0)
    with pytest.raises(at.TradeError):
        await at.open_trade(6006, pair="BTC/USDT", side="buy", level_id=5, expiration="15m",
                            source="manual", stake=10)


async def test_kill_switch_blocks_preflight(database):
    u = await _user(database, 7007)
    await db.update_settings(7007, **{"kill_demo": True, "peak_demo": config.DEMO_START_BALANCE})
    u = await db.get_user(7007)
    rs = await at.risk_state(u, config.MODE_DEMO)
    assert rs["killed"]
    with pytest.raises(at.TradeError):
        await at.preflight(u)
    await at.reset_kill_switch(7007, config.MODE_DEMO)
    u = await db.get_user(7007)
    assert not (await at.risk_state(u, config.MODE_DEMO))["killed"]


async def test_drawdown_halves_risk_multiplier(database):
    u = await _user(database, 8008)
    await db.update_settings(8008, peak_demo=config.DEMO_START_BALANCE)
    await db.update_user(8008, demo_balance=config.DEMO_START_BALANCE * 0.85)  # -15% from peak
    u = await db.get_user(8008)
    rs = await at.risk_state(u, config.MODE_DEMO)
    assert rs["risk_mult"] == 0.5
    assert rs["drawdown"] == pytest.approx(15.0, abs=0.1)


async def test_wheel_cooldown(database):
    await _user(database, 9009)
    first = await at.try_spin(9009)
    assert first["ok"] and first["prize"] >= 1
    second = await at.try_spin(9009)
    assert not second["ok"] and second["wait"] > 0


async def test_no_mints_blocks_session(database):
    u = await _user(database, 1010)
    await db.spend_mint(1010, config.MINTS_ON_REGISTER)
    u = await db.get_user(1010)
    with pytest.raises(at.TradeError):
        await at.preflight(u)

