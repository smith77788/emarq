"""Trader card numbers come straight from the trader's closed trades (no copies, nothing invented)."""
import time

import config


async def _trade(db, uid, pnl, closed_at, source="auto"):
    await db.create_trade(
        user_id=uid, mode=config.MODE_DEMO, pair="BTC/USDT", side="buy", stake=100, qty=0.01, leverage=2,
        entry=50000, tp=51000, sl=49500, init_sl=49500, exit_price=50000, pnl=pnl, pnl_pct=pnl,
        status="closed", source=source, close_reason="tp" if pnl > 0 else "sl", signal="{}",
        opened_at=closed_at - 600, expires_at=closed_at + 600, closed_at=closed_at, risk_usd=5)


async def test_trader_profile_stats(database):
    db = database
    await db.create_user(901, "lead", "Lead")
    await db.update_user(901, public_profile=1, nickname="Lead")
    now = int(time.time())
    day0 = (now // 86400 - 5) * 86400 + 3600                     # three distinct UTC days
    await _trade(db, 901, 10.0, day0)
    await _trade(db, 901, -4.0, day0 + 86400)
    await _trade(db, 901, 6.0, day0 + 2 * 86400)
    await _trade(db, 901, 99.0, day0 + 2 * 86400, source="copy")  # copies never count
    await _trade(db, 901, 50.0, now - 40 * 86400)               # outside the 30d window

    r = await db.trader_profile(901, now - 30 * 86400)
    assert r["trades"] == 3 and r["wins"] == 2
    assert r["pnl"] == 12.0 and r["best"] == 10.0 and r["worst"] == -4.0
    assert r["winrate"] == round(2 / 3 * 100, 1)
    assert [p["cum"] for p in r["curve"]] == [10.0, 6.0, 12.0]
    assert len(r["recent"]) == 3 and r["recent"][0]["pnl"] == 6.0


async def test_private_profile_hidden(database):
    db = database
    await db.create_user(902, "priv", "Priv")
    assert await db.trader_profile(902, 0) is None
