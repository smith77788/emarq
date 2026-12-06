"""End-to-end money paths through the Mini App API (deposit, keys, trade, autotrade, withdraw policy).

The exchange is stubbed at the `services.market_data` boundary; everything above it (auth, rate
limits, guards, DB, audit log, bonuses) is the real code.
"""
import pytest

import config
from database import db
from services import autotrader as at
from services import market_data as md
import httpx

from webapp import api, ratelimit

from tests.test_api_security import h  # signed-initData header helper

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def client(database):
    ratelimit.limiter.reset()
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    ratelimit.limiter.reset()


def _async(value):
    async def _f(*_a, **_k):
        return value() if callable(value) else value
    return _f


async def _connected(uid: int, mode: str = config.MODE_MAINNET, balance: float = 0.0):
    await db.create_user(uid, "t", "T")
    await db.save_api_keys(uid, mode, "key" * 4, "sec" * 4, info={})
    await db.set_real_balance(uid, mode, balance)


async def _audit_actions(uid: int) -> list[str]:
    rows = await db.fetchall("SELECT action FROM audit_log WHERE user_id = ? ORDER BY id", (uid,))
    return [r["action"] for r in rows]


# ------------------------------------------------------------------ deposit
def _stub_sweep(monkeypatch, wallet: dict, calls: list):
    """Fake Bybit: sweep_funding_to_unified moves everything from Funding exactly as md promises."""
    from decimal import Decimal

    async def sweep(_mode, _keys):
        calls.append(1)
        amt = Decimal(str(wallet["funding"])).quantize(Decimal("0.0001"))
        if amt < Decimal("0.01"):
            return {"moved": Decimal(0), "status": "none", "transfer_id": None}
        wallet["unified"] += float(amt)
        wallet["funding"] = 0.0
        return {"moved": amt, "status": "ok", "transfer_id": f"t{len(calls)}"}

    monkeypatch.setattr(md, "sweep_funding_to_unified", sweep)
    monkeypatch.setattr(md, "fetch_usdt_balance", _async(lambda: wallet["unified"]))
    monkeypatch.setattr(at, "ensure_key_safe", _async(None))


async def test_deposit_sync_moves_funding_and_pays_tier_bonus_once(client, monkeypatch):
    uid = 61_001
    await _connected(uid)
    wallet = {"funding": 500.0, "unified": 0.0}
    calls: list = []
    _stub_sweep(monkeypatch, wallet, calls)
    mints0 = (await db.get_user(uid))["mints"]

    r = await client.post("/api/deposit/sync?mode=mainnet", headers=h(uid))
    assert r.status_code == 200, r.text
    assert r.json()["moved"] == "500.0000" and r.json()["status"] == "ok" and r.json()["balance"] == 500.0
    # second sync: nothing left in Funding -> nothing moved, no second bonus, no second audit row
    r = await client.post("/api/deposit/sync?mode=mainnet", headers=h(uid))
    assert r.status_code == 200 and r.json()["status"] == "none"

    reached = at.tier_for_balance(500.0)
    bonus = sum(lv.tier_bonus for lv in config.LEVELS[:reached]) + config.FIRST_DEPOSIT_BONUS
    assert (await db.get_user(uid))["mints"] - mints0 == bonus
    assert (await db.get_user(uid))["real_balance"][config.MODE_MAINNET] == 500.0
    assert (await _audit_actions(uid)).count("deposit.sync") == 1


async def test_deposit_sync_refuses_unsafe_key_before_moving_money(client, monkeypatch):
    uid = 61_002
    await _connected(uid)
    calls: list = []
    _stub_sweep(monkeypatch, {"funding": 100.0, "unified": 0.0}, calls)

    async def unsafe(*_a, **_k):
        raise at.TradeError("У ключа включено право Withdraw")
    monkeypatch.setattr(at, "ensure_key_safe", unsafe)
    r = await client.post("/api/deposit/sync?mode=mainnet", headers=h(uid))
    assert r.status_code == 400 and not calls
    assert "deposit.sync" not in await _audit_actions(uid)


@pytest.mark.parametrize("path,method", [("/api/deposit/sync", "post"), ("/api/deposit/funding", "get"),
                                         ("/api/deposit-address", "get"), ("/api/deposit-networks", "get")])
async def test_deposit_endpoints_refuse_demo_and_missing_keys(client, path, method):
    uid = 61_003
    await db.create_user(uid, "t", "T")
    call = getattr(client, method)
    assert (await call(f"{path}?mode=demo", headers=h(uid))).status_code == 400
    r = await call(f"{path}?mode=mainnet", headers=h(uid))
    assert r.status_code == 400 and "API" in r.json()["detail"]


async def test_deposit_address_returns_address_and_qr(client, monkeypatch):
    uid = 61_004
    await _connected(uid)
    monkeypatch.setattr(md, "fetch_deposit_address",
                        _async({"address": "TXyz123", "tag": None, "network": "TRC20", "label": "TRON"}))
    r = await client.get("/api/deposit-address?network=TRC20&mode=mainnet", headers=h(uid))
    assert r.status_code == 200
    assert r.json()["address"] == "TXyz123" and r.json()["qr"].startswith("data:image/png;base64,")


async def test_exchange_failure_on_deposit_is_a_clean_502(client, monkeypatch):
    uid = 61_005
    await _connected(uid)

    async def boom(*_a, **_k):
        raise md.ExchangeError("Bybit недоступен")
    monkeypatch.setattr(at, "ensure_key_safe", _async(None))
    monkeypatch.setattr(md, "sweep_funding_to_unified", boom)
    r = await client.post("/api/deposit/sync?mode=mainnet", headers=h(uid))
    assert r.status_code == 502 and "Bybit" in r.json()["detail"]


# -------------------------------------------------------- withdraw policy
async def test_key_with_withdraw_permission_is_never_stored(client, monkeypatch):
    """Funds leave only via Bybit itself: a key that can withdraw must be refused and not saved."""
    uid = 61_006
    await db.create_user(uid, "t", "T")
    monkeypatch.setattr(md, "validate_keys",
                        _async({"balance": 10.0, "withdraw": True, "read_only": False, "uid": 9001}))
    r = await client.post("/api/keys", headers=h(uid),
                          json={"mode": "mainnet", "api_key": "k" * 12, "api_secret": "s" * 12})
    assert r.status_code == 400 and "Withdraw" in r.json()["detail"]
    assert await db.get_api_keys(uid, config.MODE_MAINNET) is None


async def test_read_only_key_is_refused(client, monkeypatch):
    uid = 61_007
    await db.create_user(uid, "t", "T")
    monkeypatch.setattr(md, "validate_keys",
                        _async({"balance": 10.0, "withdraw": False, "read_only": True, "uid": 9002}))
    r = await client.post("/api/keys", headers=h(uid),
                          json={"mode": "mainnet", "api_key": "k" * 12, "api_secret": "s" * 12})
    assert r.status_code == 400 and await db.get_api_keys(uid, config.MODE_MAINNET) is None


async def test_keys_cannot_be_deleted_with_open_positions(client):
    uid = 61_008
    await _connected(uid, config.MODE_TESTNET)
    await db.create_trade(user_id=uid, mode=config.MODE_TESTNET, pair="BTC/USDT", side="buy", source="manual",
                          status="open", stake=10, qty=0.001, leverage=2, entry=100, tp=110, sl=95)
    r = await client.delete("/api/keys/testnet", headers=h(uid))
    assert r.status_code == 400
    assert await db.get_api_keys(uid, config.MODE_TESTNET) is not None


# ----------------------------------------------------------------- trading
async def test_manual_demo_trade_open_and_close_over_api(client):
    uid = 61_010
    await db.create_user(uid, "t", "T")
    r = await client.post("/api/trade", headers=h(uid), json={"pair": "BTC/USDT", "side": "BUY", "amount": 50})
    assert r.status_code == 200, r.text
    tid = r.json()["trade"]["id"]
    assert len((await client.get("/api/trades/open", headers=h(uid))).json()["trades"]) == 1
    r = await client.post(f"/api/trade/{tid}/close", headers=h(uid))
    assert r.status_code == 200
    pnl = (await db.get_trade(tid))["pnl"]
    assert float((await db.get_user(uid))["demo_balance"]) == pytest.approx(config.DEMO_START_BALANCE + pnl, abs=1e-6)
    hist = (await client.get("/api/trades/history", headers=h(uid))).json()
    assert hist["stats"]["trades"] == 1 and float(hist["stats"]["pnl"]) == pytest.approx(pnl, abs=0.005)
    # closing twice is refused, balance unchanged
    assert (await client.post(f"/api/trade/{tid}/close", headers=h(uid))).status_code == 400


async def test_user_cannot_close_someone_elses_trade(client):
    await db.create_user(61_011, "a", "A")
    await db.create_user(61_012, "b", "B")
    # Deterministic setup; this test checks ownership of close, not volatility.
    trade = await at.open_trade(61_011, pair="ETH/USDT", side="sell", level_id=1,
                                expiration="15m", source="manual", stake=40, atr=1)
    tid = trade["id"]
    r = await client.post(f"/api/trade/{tid}/close", headers=h(61_012))
    assert r.status_code in (400, 404)
    assert (await db.get_trade(tid))["status"] == "open"


@pytest.mark.parametrize("body", [
    {"pair": "BTC/USDT", "side": "buy", "amount": 0},
    {"pair": "BTC/USDT", "side": "buy", "amount": -5},
    {"pair": "FAKE/USDT", "side": "buy", "amount": 50},
    {"pair": "BTC/USDT", "side": "hold", "amount": 50},
    {"pair": "BTC/USDT", "side": "buy", "amount": 5_000},  # over 20% manual cap
])
async def test_invalid_trade_requests_are_refused_without_side_effects(client, body):
    uid = 61_013
    await db.create_user(uid, "t", "T")
    r = await client.post("/api/trade", headers=h(uid), json=body)
    assert r.status_code in (400, 422)
    assert await db.open_trades(uid) == []
    assert float((await db.get_user(uid))["demo_balance"]) == config.DEMO_START_BALANCE


# --------------------------------------------------------------- autotrade
async def test_autotrade_start_requires_running_bot(client, monkeypatch):
    uid = 61_020
    await db.create_user(uid, "t", "T")
    monkeypatch.setattr(api.app.state, "bot", None)
    assert (await client.post("/api/autotrade/start", headers=h(uid))).status_code == 503


async def test_autotrade_start_runs_preflight_and_launches(client, monkeypatch):
    uid = 61_021
    await db.create_user(uid, "t", "T")
    launched = []
    monkeypatch.setattr(api.app.state, "bot", object())

    async def fake_launch(_bot, chat_id, user_id):
        launched.append((chat_id, user_id))
    import bot.handlers as handlers
    monkeypatch.setattr(handlers, "launch_autotrade", fake_launch)
    r = await client.post("/api/autotrade/start", headers=h(uid))
    assert r.status_code == 200 and r.json()["ok"] is True
    import asyncio
    await asyncio.sleep(0)
    assert launched == [(uid, uid)]


async def test_autotrade_start_refused_when_kill_switch_tripped(client, monkeypatch):
    uid = 61_022
    await db.create_user(uid, "t", "T")
    await db.update_settings(uid, kill_demo=True)
    monkeypatch.setattr(api.app.state, "bot", object())
    r = await client.post("/api/autotrade/start", headers=h(uid))
    assert r.status_code == 400 and "Kill switch" in r.json()["detail"]


async def test_autotrade_stop_without_session_is_harmless(client):
    uid = 61_023
    await db.create_user(uid, "t", "T")
    r = await client.post("/api/autotrade/stop", headers=h(uid))
    assert r.status_code == 200 and r.json()["ok"] is False
