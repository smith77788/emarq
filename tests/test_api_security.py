"""Mini App API hardening (audit P0-11, P1-2, P1-3, P1-6, P1-24, P1-26)."""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest

import config
from webapp import api, ratelimit

pytestmark = pytest.mark.asyncio


def sign(user_id: int, auth_date: float | None = None, token: str | None = None) -> str:
    fields = {"auth_date": str(int(auth_date if auth_date is not None else time.time())),
              "query_id": "q", "user": json.dumps({"id": user_id, "first_name": "T", "username": "t"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", (token or config.BOT_TOKEN).encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


@pytest.fixture
async def client(database):
    ratelimit.limiter.reset()
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    ratelimit.limiter.reset()


def h(uid: int, **kw) -> dict:
    return {"X-Telegram-Init-Data": sign(uid, **kw)}


async def test_valid_init_data_authenticates(client):
    r = await client.get("/api/user", headers=h(40001))
    assert r.status_code == 200 and r.json()["id"] == 40001


async def test_forged_init_data_is_rejected(client):
    r = await client.get("/api/user", headers=h(40002, token="999:other-bot"))
    assert r.status_code == 401


async def test_tampered_user_id_is_rejected(client):
    data = sign(40003).replace("40003", "40004")
    r = await client.get("/api/user", headers={"X-Telegram-Init-Data": data})
    assert r.status_code == 401


async def test_expired_and_future_init_data_rejected(client):
    old = time.time() - config.INIT_DATA_MAX_AGE - 10
    assert (await client.get("/api/user", headers=h(40005, auth_date=old))).status_code == 401
    future = time.time() + 3600
    assert (await client.get("/api/user", headers=h(40005, auth_date=future))).status_code == 401


async def test_no_auth_and_dev_header_rejected(client):
    assert (await client.get("/api/user")).status_code == 401
    assert (await client.get("/api/user", headers={"X-Dev-Uid": "1"})).status_code == 401


async def test_sensitive_action_needs_fresh_init_data(client, monkeypatch):
    stale = time.time() - config.SENSITIVE_AUTH_MAX_AGE - 60
    r = await client.post("/api/keys", headers=h(40006, auth_date=stale),
                          json={"mode": "mainnet", "api_key": "k" * 12, "api_secret": "s" * 12})
    assert r.status_code == 401 and "переоткройте" in r.json()["detail"]


async def test_bybit_uid_cannot_be_shared_between_accounts(client, monkeypatch, database):
    async def fake_validate(_mode, _keys):
        return {"balance": 50.0, "withdraw": False, "read_only": False, "uid": 777}

    async def fake_balance(user, mode=None, refresh=False):
        return 50.0

    from services import market_data as md
    from services import autotrader as at
    monkeypatch.setattr(md, "validate_keys", fake_validate)
    monkeypatch.setattr(at, "get_balance", fake_balance)
    body = {"mode": "mainnet", "api_key": "k" * 12, "api_secret": "s" * 12}
    assert (await client.post("/api/keys", headers=h(40007), json=body)).status_code == 200
    r = await client.post("/api/keys", headers=h(40008), json=body)
    assert r.status_code == 409
    # the owner can re-save their own key
    assert (await client.post("/api/keys", headers=h(40007), json=body)).status_code == 200
    actions = [a["action"] for a in await database.audit_tail()]
    assert "keys.save" in actions and "keys.rejected_uid_taken" in actions


async def test_exchange_endpoints_are_rate_limited_per_user(client, monkeypatch):
    from services import autotrader as at

    async def fake_balance(user, mode=None, refresh=False):
        return 0.0

    monkeypatch.setattr(at, "get_balance", fake_balance)
    codes = [(await client.post("/api/balance/refresh", headers=h(40009))).status_code for _ in range(8)]
    assert codes[0] == 200 and 429 in codes
    # another user is not affected
    assert (await client.post("/api/balance/refresh", headers=h(40010))).status_code == 200


async def test_public_heavy_endpoints_are_rate_limited_per_ip(client):
    codes = [(await client.get("/api/signal?pair=XXX/USDT")).status_code for _ in range(15)]
    assert codes[0] == 400 and 429 in codes


async def test_security_headers_present(client):
    r = await client.get("/api/config")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


async def test_health_reports_components_and_fails_without_monitor(client):
    r = await client.get("/api/health")
    body = r.json()
    assert {"db", "monitor", "feed", "halted"} <= set(body)
    assert r.status_code == 503 and body["monitor"] is False  # monitor is not started in tests


async def test_halted_platform_refuses_autotrade_start(client, database, monkeypatch):
    monkeypatch.setattr(api.app.state, "bot", object())
    await database.set_trading_halted(True, "проверка", by=1)
    r = await client.post("/api/autotrade/start", headers=h(40011))
    assert r.status_code == 503 and "остановлена" in r.json()["detail"]


async def test_token_bucket_refills():
    rl = ratelimit.RateLimiter()
    assert rl.hit("s", "k", 60, 1) == 0
    assert rl.hit("s", "k", 60, 1) > 0


async def test_deposit_address_is_mainnet_only(client):
    # Real coins sent to a Bybit TESTNET address are never credited: the API must refuse.
    r = await client.get("/api/deposit-address?network=TRC20&mode=testnet", headers=h(40090))
    assert r.status_code == 400 and "MAINNET" in r.json()["detail"]
    r = await client.get("/api/deposit-networks?mode=testnet", headers=h(40090))
    assert r.status_code == 400


async def test_deposit_address_unknown_network_rejected(client):
    r = await client.get("/api/deposit-address?network=SOL&mode=mainnet", headers=h(40091))
    assert r.status_code == 400
