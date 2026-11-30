"""Backend resilience: atomic Orbis economy (P1-4), no silent background failures (P1-7, P1-13),
and a dispatcher-wide bot error handler that always answers the user."""
import asyncio
import logging
from types import SimpleNamespace

import pytest

import config
from services import autotrader as at
from services import tasks

pytestmark = pytest.mark.asyncio


async def _ledger_sum(db, uid: int) -> int:
    row = await db.fetchone("SELECT COALESCE(SUM(delta), 0) AS s FROM mint_ledger WHERE user_id = ?", (uid,))
    return int(row["s"])


# ------------------------------------------------------------------ Orbis economy (P1-4)
async def test_parallel_wheel_spins_pay_exactly_one_prize(database):
    await database.create_user(41001, "u", "U")
    before = (await database.get_user(41001))["mints"]
    results = await asyncio.gather(*(at.try_spin(41001) for _ in range(10)))
    wins = [r for r in results if r["ok"]]
    assert len(wins) == 1
    assert all(r["wait"] > 0 for r in results if not r["ok"])
    after = (await database.get_user(41001))["mints"]
    assert after == before + wins[0]["prize"]
    assert after == await _ledger_sum(database, 41001)


async def test_concurrent_balance_refreshes_pay_tier_bonus_once(database):
    await database.create_user(41002, "u", "U")
    before = (await database.get_user(41002))["mints"]
    bal = config.LEVELS[1].min_deposit  # reaches two tiers
    await asyncio.gather(*(at._check_tier_bonus(41002, bal) for _ in range(8)))
    user = await database.get_user(41002)
    reached = at.tier_for_balance(bal)
    expected = sum(lv.tier_bonus for lv in config.LEVELS[:reached]) + config.FIRST_DEPOSIT_BONUS
    assert user["tier_claimed"] == reached
    assert user["mints"] == before + expected
    tier_rows = await database.fetchall("SELECT * FROM mint_ledger WHERE user_id = ? AND reason LIKE 'tier:%'",
                                        (41002,))
    assert len(tier_rows) == 1
    assert user["mints"] == await _ledger_sum(database, 41002)


async def test_referral_funded_bonus_paid_once_under_concurrency(database):
    await database.create_user(41003, "ref", "Ref")
    await database.create_user(41004, "u", "U", ref_by=41003)
    ref_before = (await database.get_user(41003))["mints"]
    bal = config.LEVELS[0].min_deposit
    await asyncio.gather(*(at._check_tier_bonus(41004, bal) for _ in range(8)))
    assert (await database.get_user(41003))["mints"] == ref_before + config.REFERRAL_FUNDED_BONUS
    assert not await database.claim_referral_funded(41004)


async def test_mint_ledger_records_the_applied_delta_when_clamped(database):
    await database.create_user(41005, "u", "U")
    bal = (await database.get_user(41005))["mints"]
    assert await database.add_mints(41005, -(bal + 50), "admin:clawback") == 0
    assert await _ledger_sum(database, 41005) == 0
    assert await database.add_mints(41005, 7, "gift") == 7
    assert await _ledger_sum(database, 41005) == 7


# ------------------------------------------------------------------ background tasks (P1-7)
async def test_spawn_keeps_reference_and_logs_failures(caplog):
    async def boom():
        await asyncio.sleep(0)
        raise ValueError("hook exploded")

    with caplog.at_level(logging.ERROR, logger="services.tasks"):
        t = tasks.spawn(boom(), name="boom")
        assert tasks.pending() >= 1
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0)
    assert tasks.pending() == 0
    assert any("boom" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------ real-position monitor (P1-13)
async def _real_trade(db, uid: int) -> dict:
    await db.create_user(uid, "u", "U")
    tid = await db.create_trade(user_id=uid, mode=config.MODE_TESTNET, pair="BTC/USDT", side="buy",
                                stake=10.0, qty=0.001, leverage=5, entry=50000.0, tp=51000.0, sl=49500.0)
    return await db.get_trade(tid)


async def test_missing_keys_do_not_fabricate_a_close(database, monkeypatch):
    t = await _real_trade(database, 41006)
    alerts: list[str] = []

    async def alert(msg):
        alerts.append(msg)
    monkeypatch.setattr(at, "on_alert", alert)
    mon = at.PositionMonitor()
    await mon._check_real(t, 0)
    await mon._check_real(t, 0)  # throttled: one alert per interval
    fresh = await database.get_trade(t["id"])
    assert fresh["status"] == "open" and fresh["pnl"] is None
    assert len(alerts) == 1 and str(t["id"]) in alerts[0]


async def test_undecryptable_keys_alert_instead_of_silently_stopping(database, monkeypatch):
    t = await _real_trade(database, 41007)
    alerts: list[str] = []

    async def alert(msg):
        alerts.append(msg)

    async def broken_keys(_uid, _mode):
        raise RuntimeError("Cannot decrypt API key: ENCRYPTION_KEY changed?")
    monkeypatch.setattr(at, "on_alert", alert)
    monkeypatch.setattr(at, "keys_for", broken_keys)
    await at.PositionMonitor()._check_real(t, 0)
    assert len(alerts) == 1 and "ENCRYPTION_KEY" in alerts[0]
    assert (await database.get_trade(t["id"]))["status"] == "open"


async def test_unexpected_check_error_is_alerted(database, monkeypatch):
    t = await _real_trade(database, 41008)
    alerts: list[str] = []

    async def alert(msg):
        alerts.append(msg)

    async def keys(_uid, _mode):
        return ("k", "s")

    async def bad_size(*_a, **_k):
        raise KeyError("contracts")

    async def price(_pair):
        return 50000.0

    async def testnet_price(_keys, _pair):  # P1-14: testnet is priced on the testnet ticker
        return 50000.0
    monkeypatch.setattr(at, "on_alert", alert)
    monkeypatch.setattr(at, "keys_for", keys)
    monkeypatch.setattr(at.md, "position_size", bad_size)
    monkeypatch.setattr(at.market, "price", price)
    monkeypatch.setattr(at, "_testnet_price", testnet_price)
    await at.PositionMonitor()._check_real(t, 0)
    assert len(alerts) == 1 and "KeyError" in alerts[0]


# ------------------------------------------------------------------ bot error handler
class _Answerable:
    def __init__(self, fail: Exception | None = None):
        self.calls: list[tuple] = []
        self.fail = fail

    async def answer(self, text, **kw):
        if self.fail:
            raise self.fail
        self.calls.append((text, kw))


async def test_error_handler_answers_callback_with_trade_error_text():
    from bot.handlers import on_error
    cb = _Answerable()
    cb.message = _Answerable()
    upd = SimpleNamespace(update_id=1, callback_query=cb, message=None)
    assert await on_error(SimpleNamespace(update=upd, exception=at.TradeError("Недостаточно Orbis")))
    assert cb.calls[0][0] == "Недостаточно Orbis" and cb.calls[0][1]["show_alert"]


async def test_error_handler_falls_back_to_chat_and_hides_internals():
    from aiogram.exceptions import TelegramBadRequest
    from bot.handlers import ERROR_TEXT, on_error
    cb = _Answerable(fail=TelegramBadRequest(method=None, message="query is too old"))
    cb.message = _Answerable()
    upd = SimpleNamespace(update_id=2, callback_query=cb, message=None)
    assert await on_error(SimpleNamespace(update=upd, exception=RuntimeError("db path /secret")))
    assert cb.message.calls[0][0] == ERROR_TEXT


async def test_error_handler_replies_to_command():
    from bot.handlers import ERROR_TEXT, on_error
    msg = _Answerable()
    upd = SimpleNamespace(update_id=3, callback_query=None, message=msg)
    assert await on_error(SimpleNamespace(update=upd, exception=ValueError("x")))
    assert msg.calls[0][0] == ERROR_TEXT
