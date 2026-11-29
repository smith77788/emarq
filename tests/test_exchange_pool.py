"""Private Bybit clients are pooled and markets are loaded once per mode (audit P1-21)."""
import asyncio

import ccxt.async_support as ccxt
import pytest

from services import market_data as md

pytestmark = pytest.mark.asyncio


class FakeEx:
    created = 0

    def __init__(self, *_a, **_k):
        FakeEx.created += 1
        self.markets = None
        self.currencies = None
        self.loads = 0
        self.closed = False
        self.fail_auth = False

    async def load_markets(self, reload=False):
        self.loads += 1
        self.markets = {"BTC/USDT:USDT": {"id": "BTCUSDT"}}
        return self.markets

    def set_markets(self, markets, currencies=None):
        self.markets = markets

    async def fetch_balance(self, *_a, **_k):
        if self.fail_auth:
            raise ccxt.AuthenticationError("bad key")
        return {"USDT": {"total": 42.0}}

    async def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def fresh_pool(monkeypatch):
    FakeEx.created = 0
    monkeypatch.setattr(md, "private_client", lambda mode, k, s: FakeEx())
    md.markets_cache.clear()
    pool = md._ClientPool()
    monkeypatch.setattr(md, "client_pool", pool)
    yield pool


async def test_client_reused_and_markets_loaded_once(fresh_pool):
    keys = ("key-a", "secret-a")
    results = await asyncio.gather(*(md.fetch_usdt_balance("mainnet", keys) for _ in range(20)))
    assert results == [42.0] * 20
    assert FakeEx.created == 1
    ex = fresh_pool.get("mainnet", keys)
    assert ex.loads == 1


async def test_markets_shared_between_users(fresh_pool):
    await md.fetch_usdt_balance("mainnet", ("a", "1"))
    await md.fetch_usdt_balance("mainnet", ("b", "2"))
    a, b = fresh_pool.get("mainnet", ("a", "1")), fresh_pool.get("mainnet", ("b", "2"))
    assert a.loads + b.loads == 1 and b.markets is not None


async def test_markets_are_per_mode(fresh_pool):
    await md.fetch_usdt_balance("mainnet", ("a", "1"))
    await md.fetch_usdt_balance("testnet", ("a", "1"))
    assert FakeEx.created == 2
    assert fresh_pool.get("testnet", ("a", "1")).loads == 1


async def test_rotated_secret_gets_new_client(fresh_pool):
    await md.fetch_usdt_balance("mainnet", ("a", "1"))
    await md.fetch_usdt_balance("mainnet", ("a", "2"))
    assert FakeEx.created == 2


async def test_auth_error_drops_client(fresh_pool):
    keys = ("a", "1")
    ex = fresh_pool.get("mainnet", keys)
    ex.fail_auth = True
    with pytest.raises(md.ExchangeError):
        await md.fetch_usdt_balance("mainnet", keys)
    await asyncio.sleep(0)
    assert ex.closed and len(fresh_pool) == 0
    assert await md.fetch_usdt_balance("mainnet", keys) == 42.0  # a new client is created


async def test_idle_clients_are_evicted(fresh_pool, monkeypatch):
    ex = fresh_pool.get("mainnet", ("a", "1"))
    monkeypatch.setattr(md, "CLIENT_IDLE_TTL", -1)
    fresh_pool.get("mainnet", ("b", "2"))
    await asyncio.sleep(0)
    assert ex.closed and len(fresh_pool) == 1


async def test_pool_close(fresh_pool):
    ex = fresh_pool.get("mainnet", ("a", "1"))
    await fresh_pool.close()
    assert ex.closed and len(fresh_pool) == 0
