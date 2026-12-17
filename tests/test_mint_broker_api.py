"""Broker API client: balances in the account's currency are read as USD, reads back off a 429."""
import os
import subprocess
import sys
from pathlib import Path


def test_broker_api_contract(tmp_path):
    script = r'''
import asyncio, json, unittest
import httpx
from bot.services import broker_api
from bot.services.broker_api import BrokerApi, BrokerError, usd_side

RUB = {"id": 1, "min_trade_amount": 1,
       "real": {"available": 9125.0, "held": 456.25, "total": 9581.25, "currency": "RUB", "rate": 91.25,
                "usd": {"available": 100.0, "held": 5.0, "total": 105.0}},
       "demo": {"available": 912.5, "held": 0, "total": 912.5, "currency": "RUB", "rate": 91.25,
                "usd": {"available": 10.0, "held": 0.0, "total": 10.0}}}

def api_with(handler):
    api = BrokerApi()
    api._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return api

class T(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        async def fake_sleep(s):
            self.sleeps.append(s)
        broker_api._sleep = fake_sleep

    def test_usd_account_as_is(self):
        side = usd_side({"demo": {"available": 50, "held": 5, "total": 55}}, "demo")
        self.assertEqual(side, {"available": 50.0, "held": 5.0, "total": 55.0})

    def test_local_currency_uses_usd_block(self):
        self.assertEqual(usd_side(RUB, "real")["available"], 100.0)
        self.assertEqual(usd_side(RUB, "real")["total"], 105.0)

    def test_local_currency_without_usd_block_divides_by_rate(self):
        snap = {"real": {"available": 91.25, "held": 0, "total": 91.25, "currency": "RUB", "rate": 91.25}}
        self.assertEqual(usd_side(snap, "real")["available"], 1.0)

    def test_no_rate_is_unreadable(self):
        snap = {"real": {"available": 5, "held": 0, "total": 5, "currency": "UAH", "rate": None, "usd": None}}
        with self.assertRaises(BrokerError):
            usd_side(snap, "real")

    def test_balances_and_demo_funds_in_usd(self):
        api = api_with(lambda req: httpx.Response(200, json=RUB))
        async def go():
            return await api.balances("t"), await api.demo_funds("t")
        self.assertEqual(asyncio.run(go()), ((100.0, 10.0), (10.0, 10.0)))

    def test_get_retries_once_after_429(self):
        calls = []
        def handler(req):
            calls.append(req.method)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "2"},
                                      json={"error": {"message": "slow down", "details": {"field": "rate_limit"}}})
            return httpx.Response(200, json=RUB)
        api = api_with(handler)
        self.assertEqual(asyncio.run(api.user("t"))["id"], 1)
        self.assertEqual(calls, ["GET", "GET"]); self.assertEqual(self.sleeps, [2.0])

    def test_wait_is_capped_and_read_from_details(self):
        calls = []
        def handler(req):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(429, json={"error": {"details": {"retry_after": 412}}})
            return httpx.Response(200, json=RUB)
        asyncio.run(api_with(handler).user("t"))
        self.assertEqual(self.sleeps, [5.0])

    def test_second_429_surfaces(self):
        api = api_with(lambda req: httpx.Response(429, json={"error": {"details": {"field": "rate_limit"}}}))
        with self.assertRaises(BrokerError) as ctx:
            asyncio.run(api.user("t"))
        self.assertEqual(ctx.exception.status, 429); self.assertEqual(len(self.sleeps), 1)

    def test_write_is_never_repeated(self):
        calls = []
        def handler(req):
            calls.append(req.method)
            return httpx.Response(429, json={"error": {"details": {"field": "rate_limit"}}})
        with self.assertRaises(BrokerError):
            asyncio.run(api_with(handler).open_trade("t", {"amount": 1}))
        self.assertEqual(calls, ["POST"]); self.assertEqual(self.sleeps, [])

unittest.main()
'''
    from cryptography.fernet import Fernet
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'b.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True,
                            capture_output=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
