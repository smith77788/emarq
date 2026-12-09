"""Data-integrity guards from docs/AUDIT.md (P0-6/7/8, P0-9, P1-4, P1-5, P1-19)."""
import asyncio
import json

import aiosqlite
import pytest

import config

pytestmark = pytest.mark.asyncio


async def test_wheel_claim_is_atomic_under_concurrency(database):
    await database.create_user(30001, "u", "U")
    results = await asyncio.gather(*(database.claim_wheel(30001, 3600) for _ in range(10)))
    assert sum(results) == 1
    assert not await database.claim_wheel(30001, 3600)


async def test_purchase_is_credited_once_and_atomically(database):
    await database.create_user(30002, "u", "U")
    before = (await database.get_user(30002))["mints"]
    first = await database.credit_purchase(30002, "m25", 50, 25, "charge-1")
    again = await database.credit_purchase(30002, "m25", 50, 25, "charge-1")
    assert first == before + 25
    assert again is None
    assert (await database.get_user(30002))["mints"] == before + 25
    rows = await database.fetchall("SELECT * FROM mint_ledger WHERE user_id = ? AND reason LIKE 'purchase:%'",
                                   (30002,))
    assert len(rows) == 1


async def test_concurrent_settings_updates_are_not_lost(database):
    await database.create_user(30003, "u", "U")
    keys = [f"k{i}" for i in range(20)]
    await asyncio.gather(*(database.update_settings(30003, **{k: True}) for k in keys))
    settings = (await database.get_user(30003))["settings"]
    assert all(settings.get(k) for k in keys)


async def test_real_balance_cache_merges_modes(database):
    await database.create_user(30004, "u", "U")
    await asyncio.gather(database.set_real_balance(30004, "testnet", 10),
                         database.set_real_balance(30004, "mainnet", 20))
    assert (await database.get_user(30004))["real_balance"] == {"testnet": 10.0, "mainnet": 20.0}


async def test_trading_halt_flag_roundtrip_and_audit(database):
    assert await database.trading_halted() is None
    await database.set_trading_halted(True, "инцидент", by=1)
    assert await database.trading_halted() == "инцидент"
    await database.set_trading_halted(False, by=1)
    assert await database.trading_halted() is None
    actions = [r["action"] for r in await database.audit_tail()]
    assert actions[:2] == ["admin.resume", "admin.halt"]


async def test_halt_blocks_new_trades(database, monkeypatch):
    from services import autotrader as at
    from run import _halt_guard

    monkeypatch.setattr(at, "pre_order_hooks", [_halt_guard])
    await database.create_user(30005, "u", "U")
    await database.set_trading_halted(True, "тест", by=1)
    with pytest.raises(at.TradeError) as exc:
        await at.open_trade(30005, pair="BTC/USDT", side="buy", level_id=1, expiration="15m",
                            source="manual", stake=10, atr=1.0)
    assert "остановлена" in str(exc.value)


async def test_missing_columns_are_added_to_an_old_database(database, tmp_path, monkeypatch):
    """An existing prod DB must gain columns that were added to SCHEMA later."""
    old = tmp_path / "old.db"
    async with aiosqlite.connect(old) as c:
        await c.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
                        "mode TEXT NOT NULL, pair TEXT NOT NULL, side TEXT NOT NULL, stake REAL NOT NULL, "
                        "qty REAL NOT NULL, entry REAL NOT NULL, status TEXT NOT NULL DEFAULT 'open', "
                        "opened_at REAL NOT NULL)")
        await c.commit()
        added = await database._add_missing_columns(c)
        await c.commit()
        async with c.execute("PRAGMA table_info(trades)") as cur:
            cols = {r[1] for r in await cur.fetchall()}
    assert {"be_moved", "parent_id", "risk_usd"} <= cols
    assert "trades.be_moved" in added


async def test_schema_version_is_recorded(database):
    row = await database.fetchone("PRAGMA user_version")
    assert list(row.values())[0] == database.SCHEMA_VERSION


async def test_backup_is_consistent_and_rotated(database, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BACKUP_DIR", str(tmp_path))
    await database.create_user(30007, "u", "U")
    paths = [await database.backup(tag=f"t{i}", keep=2) for i in range(3)]
    assert await database.verify_backup(paths[-1])
    assert len(list(tmp_path.glob("mint-*.db"))) == 2
    async with aiosqlite.connect(paths[-1]) as c:
        async with c.execute("SELECT COUNT(*) FROM users WHERE id = 30007") as cur:
            assert (await cur.fetchone())[0] == 1


async def test_key_owner_lookup_by_bybit_uid(database):
    await database.create_user(30008, "u", "U")
    await database.save_api_keys(30008, "mainnet", "k" * 10, "s" * 10, info={"uid": 123456})
    assert await database.find_key_owner("mainnet", "123456") == 30008
    assert await database.find_key_owner("testnet", "123456") is None


async def test_production_refuses_missing_encryption_key(monkeypatch):
    from database import db
    monkeypatch.setattr(config, "ENCRYPTION_KEY", "")
    monkeypatch.setattr(config, "ON_RAILWAY", True)
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        db._load_fernet()


async def test_production_refuses_database_off_volume(monkeypatch):
    from database import db
    monkeypatch.setattr(config, "ON_RAILWAY", True)
    monkeypatch.setattr(config, "DB_ON_VOLUME", False)
    monkeypatch.setattr(config, "ALLOW_EPHEMERAL_DB", False)
    with pytest.raises(RuntimeError, match="volume"):
        db._check_storage()
    monkeypatch.setattr(config, "ALLOW_EPHEMERAL_DB", True)
    db._check_storage()

