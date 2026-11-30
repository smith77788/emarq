"""Bybit key permission policy: fail-closed parsing and re-checks of stored keys (security)."""
import time

import pytest
from starlette.requests import Request

import config
from services import autotrader as at
from services import key_guard as kg
from services import market_data as md



GOOD = {"readOnly": 0, "userID": 555, "ips": ["203.0.113.7"],
        "permissions": {"ContractTrade": ["Order", "Position"], "Wallet": ["AccountTransfer"], "Spot": []}}


def with_wallet(*perms):
    return {**GOOD, "permissions": {**GOOD["permissions"], "Wallet": list(perms)}}


def test_assess_accepts_trade_and_transfer_key():
    c = kg.assess(GOOD)
    assert c.ok and not c.withdraw and c.uid == "555" and c.ip_bound
    assert "Spot" not in c.permissions  # empty groups dropped


@pytest.mark.parametrize("res", [
    with_wallet("AccountTransfer", "Withdraw"),
    {**GOOD, "permissions": {"ContractTrade": ["Order"], "Other": ["FiatWithdrawal"]}},  # any group
])
def test_assess_refuses_withdraw_anywhere(res):
    c = kg.assess(res)
    assert not c.ok and c.withdraw and c.problem == kg.WITHDRAW_TEXT


@pytest.mark.parametrize("res", [None, {}, {"permissions": None}, {"permissions": "Order"},
                                 {"permissions": {"Wallet": "Withdraw"}}])
def test_assess_fails_closed_on_malformed(res):
    c = kg.assess(res)
    assert not c.ok and c.problem == kg.UNREADABLE_TEXT


def test_assess_read_only_and_unbound_ip():
    c = kg.assess({**GOOD, "readOnly": "1", "ips": ["*"]})
    assert not c.ok and c.read_only and not c.ip_bound


async def test_validate_keys_refuses_missing_permissions(monkeypatch):
    """A query-api answer without a permissions block must not default to 'no withdraw'."""
    class FakeEx:
        async def fetch_balance(self, *_a, **_k):
            return {}

        async def privateGetV5UserQueryApi(self):
            return {"retCode": 0, "result": {"userID": 1}}

    async def fake_with_client(_mode, _keys, run):
        return await run(FakeEx())

    monkeypatch.setattr(md, "_with_client", fake_with_client)
    with pytest.raises(md.ExchangeError):
        await md.validate_keys(config.MODE_MAINNET, ("key", "secret"))


async def _stored_key(db, uid):
    await db.create_user(uid, "u", "U")
    await db.save_api_keys(uid, config.MODE_MAINNET, "k" * 12, "s" * 12, {"uid": "1", "checked_at": time.time()})
    kg.forget(uid, config.MODE_MAINNET)


async def test_recheck_blocks_key_that_gained_withdraw(database, monkeypatch):
    await _stored_key(database, 51001)
    answer = {"res": with_wallet("Withdraw")}

    async def fake_perms(_mode, _keys):
        return answer["res"]

    monkeypatch.setattr(md, "fetch_key_permissions", fake_perms)
    with pytest.raises(at.TradeError) as e:
        await at.ensure_key_safe(51001, config.MODE_MAINNET)
    assert "Withdraw" in str(e.value)
    info = await database.get_api_key_info(51001, config.MODE_MAINNET)
    assert info["blocked"] == kg.WITHDRAW_TEXT and info["withdraw"] is True
    assert "keys.blocked" in [a["action"] for a in await database.audit_tail(51001)]
    # the owner removes Withdraw on bybit.com -> the next check unblocks
    answer["res"] = GOOD
    await at.ensure_key_safe(51001, config.MODE_MAINNET)
    info = await database.get_api_key_info(51001, config.MODE_MAINNET)
    assert "blocked" not in info and info["withdraw"] is False


async def test_recheck_is_cached(database, monkeypatch):
    await _stored_key(database, 51002)
    calls = []

    async def fake_perms(_mode, _keys):
        calls.append(1)
        return GOOD

    monkeypatch.setattr(md, "fetch_key_permissions", fake_perms)
    await at.ensure_key_safe(51002, config.MODE_MAINNET)
    await at.ensure_key_safe(51002, config.MODE_MAINNET)
    assert len(calls) == 1


async def test_recheck_outage_grace_then_fail_closed(database, monkeypatch):
    await _stored_key(database, 51003)

    async def down(_mode, _keys):
        raise md.ExchangeError("Bybit не отвечает")

    monkeypatch.setattr(md, "fetch_key_permissions", down)
    await at.ensure_key_safe(51003, config.MODE_MAINNET)  # recent OK check -> grace
    await database.update_api_key_info(51003, config.MODE_MAINNET,
                                       {"checked_at": time.time() - config.KEY_RECHECK_GRACE - 10})
    with pytest.raises(at.TradeError):
        await at.ensure_key_safe(51003, config.MODE_MAINNET)


async def test_demo_never_rechecks(monkeypatch):
    async def boom(*_a):
        raise AssertionError("must not be called")

    monkeypatch.setattr(md, "fetch_key_permissions", boom)
    await at.ensure_key_safe(1, config.MODE_DEMO)


def _req(xff: str | None, peer="10.0.0.5"):
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_client_ip_ignores_spoofed_leftmost_forwarded_for(monkeypatch):
    from webapp import api
    monkeypatch.setattr(config, "TRUST_FORWARDED_FOR", True)
    assert api.client_ip(_req("1.2.3.4, 93.184.216.34")) == "93.184.216.34"
    assert api.client_ip(_req("1.2.3.4, 93.184.216.34, 10.1.2.3")) == "93.184.216.34"  # internal hop skipped
    assert api.client_ip(_req("garbage")) == "10.0.0.5"
    monkeypatch.setattr(config, "TRUST_FORWARDED_FOR", False)
    assert api.client_ip(_req("1.2.3.4")) == "10.0.0.5"
