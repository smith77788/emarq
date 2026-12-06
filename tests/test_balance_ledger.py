"""create_trade column whitelist, journal-only DEMO balance writes, ledger_audit conservation (docs/AUDIT.md)."""
import pytest

import config
from tools import ledger_audit

pytestmark = pytest.mark.asyncio


async def test_create_trade_rejects_unknown_columns(database):
    await database.create_user(40006, "u", "U")
    with pytest.raises(ValueError):
        await database.create_trade(user_id=40006, mode="demo", pair="BTC/USDT:USDT", side="buy",
                                    stake=10, qty=1, entry=1, **{"pnl) VALUES (1); --": 1})
    row = await database.fetchone("SELECT COUNT(*) AS n FROM trades WHERE user_id = ?", (40006,))
    assert row["n"] == 0


async def test_update_user_cannot_bypass_the_demo_journal(database):
    await database.create_user(40007, "u", "U")
    await database.update_user(40007, demo_balance=1, lang="en")
    last = (await database.demo_ledger(40007))[-1]
    assert last["reason"] == "set" and float(last["balance_after"]) == 1
    assert (await database.get_user(40007))["demo_balance"] == 1


async def test_ledger_audit_flags_an_out_of_band_balance_write(database):
    await database.create_user(40008, "u", "U")
    await database.set_demo_balance(40008, config.DEMO_START_BALANCE, "reset")
    await database.adjust_demo_balance(40008, 5, "trade", "trade:x1")
    errors, _ = ledger_audit.audit(config.DATABASE_PATH)
    assert not [e for e in errors if "40008" in e]
    await database.conn().execute("UPDATE users SET demo_balance = demo_balance + 1 WHERE id = ?", (40008,))
    await database.conn().commit()
    errors, warns = ledger_audit.audit(config.DATABASE_PATH)
    assert any("user 40008" in e and "journal" in e for e in errors)
    assert not any("NOT verifiable" in w for w in warns)
