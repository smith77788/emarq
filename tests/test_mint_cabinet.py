"""Кабинет MINT (мини-апп поверх Binodex Broker API): подпись, реальные данные, токены по доке."""
import os
import subprocess
import sys
from pathlib import Path


def test_cabinet_contract(tmp_path):
    script = r'''
import asyncio, json, time, unittest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from bot.config import settings
settings.bot_public_url = 'https://t.me/mint_test_bot'
settings.webapp_base = 'https://mint.example.org'
settings.support_url = ''; settings.manager_username = ''
settings.binodex_support_url = ''
from bot.db.database import init_db, ensure_lead, save_tokens, get_lead
from bot.services import broker_api, bot_links
from bot.services.broker_api import BrokerApi, BrokerError, _error_parts
from bot.services.crypto import crypto
from bot.services import auth
from web import cabinet_app

USERS = {'lead': 555, 'nolead': 556, 'stranger': 557}

def verify(data, token, max_age):
    return {'user': json.dumps({'id': USERS[data]})} if data in USERS else None

def user_id(pairs):
    return json.loads(pairs['user'])['id']

async def lead_lang(_tg):
    return 'ru'

USER = {"id": 123456, "level": {"code": "standard", "rank": 2}, "min_trade_amount": 1,
        "real": {"available": 100.0, "held": 5.0, "total": 105.0},
        "demo": {"available": 10000, "held": 0, "total": 10000}, "secret_new_field": "x"}
SUMMARY = {"deposits": {"count": 2, "total": 250.5}, "withdrawals": {"count": 1, "total": 40.0},
           "last_deposit": {"sum": 200.0, "timestamp": 1756296000000}}


class Fake:
    """Routes BrokerApi._request; `valid` is the set of access tokens the API accepts."""
    def __init__(self):
        self.valid = {'AT1'}
        self.refresh_ok = True
        self.summary_status = None
        self.calls = []
        self.refreshes = 0

    async def __call__(self, api, method, path, *, token=None, **kw):
        self.calls.append((method, path, token))
        if path == '/broker/user-auth/refresh':
            self.refreshes += 1
            if not self.refresh_ok or kw['json']['refresh_token'] != 'RT1':
                raise BrokerError('refresh: invalid', status=401)
            self.valid = {'AT2'}
            return {"access_token": "AT2", "refresh_token": "RT2", "token_type": "Bearer", "expires_in": 604800}
        if token not in self.valid:
            raise BrokerError(path + ': unauthorized', status=401)
        if path == '/broker/user':
            return USER
        if path == '/broker/user/payments/summary':
            if self.summary_status:
                raise BrokerError(path + ': nope', status=self.summary_status)
            return SUMMARY
        raise AssertionError(path)


class CabinetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pathlib import Path
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        await init_db(); await bot_links.init()
        await ensure_lead(555, 'ru')
        await save_tokens(555, crypto.encrypt('AT1'), crypto.encrypt('RT1'),
                          int(time.time()) + 6 * 86400, 123456, 'lead@example.org')
        await ensure_lead(556, 'ru')   # bot started, never signed in
        self.fake = Fake()
        fake = self.fake
        async def _req(api, method, path, *, token=None, **kw):
            return await fake(api, method, path, token=token, **kw)
        self._orig = BrokerApi._request
        BrokerApi._request = _req
        app = web.Application()
        cabinet_app.register_cabinet_routes(app, verify=verify, user_id=user_id, lead_lang=lead_lang)
        self.client = TestClient(TestServer(app)); await self.client.start_server()

    async def asyncTearDown(self):
        BrokerApi._request = self._orig
        await self.client.close()

    async def call(self, who, action='me'):
        r = await self.client.post('/api/cabinet/' + action, json={'tgdata': who})
        return r.status, await r.json()

    async def test_page_shell_has_no_data(self):
        r = await self.client.get('/cabinet?lang=ru')
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers['Cache-Control'], 'no-store')
        text = await r.text()
        self.assertNotIn('/*__JS__*/', text); self.assertNotIn('@@', text)
        self.assertIn('Binodex', text)            # custody line is on the page
        self.assertNotIn('lead@example.org', text)
        self.assertNotIn('binodex.app', text)     # no proxy/mirror/iframe of the platform

    async def test_auth(self):
        self.assertEqual((await self.call('forged'))[0], 403)
        self.assertEqual((await self.call('lead', 'nope'))[0], 404)
        r = await self.client.post('/api/cabinet/me', data='x')
        self.assertEqual(r.status, 400)

    async def test_profile_is_real_api_data(self):
        st, d = await self.call('lead')
        self.assertEqual(st, 200, d)
        a = d['account']
        self.assertEqual(a['id'], 123456)
        self.assertEqual(a['real'], {"available": 100.0, "held": 5.0, "total": 105.0})
        self.assertEqual(a['demo'], {"available": 10000, "held": 0, "total": 10000})
        self.assertEqual(a['level'], {"code": "standard", "rank": 2})
        self.assertEqual(a['email'], 'lead@example.org')
        self.assertNotIn('secret_new_field', json.dumps(d))
        self.assertNotIn('AT1', json.dumps(d))     # token never leaves the server
        self.assertEqual(d['payments']['deposits'], {"count": 2, "total": 250.5})
        self.assertEqual(d['links']['deposit'], '/pay-app?mode=deposit&lang=ru')
        self.assertEqual(d['links']['withdraw'], '/pay-app?mode=withdraw&lang=ru')
        self.assertEqual(d['links']['binodex_support'], '')
        self.assertEqual(d['t']['title'], 'Кабинет MINT')

    async def test_summary_failure_is_not_fatal(self):
        self.fake.summary_status = 503
        st, d = await self.call('lead')
        self.assertEqual(st, 200); self.assertIsNone(d['payments'])
        self.assertEqual(d['account']['id'], 123456)

    async def test_401_refreshes_once_and_persists_the_new_pair(self):
        self.fake.valid = {'AT_OTHER'}   # API rejects AT1 now
        # first call 401 → refresh (RT1 → AT2/RT2) → retry with AT2
        st, d = await self.call('lead')
        self.assertEqual(st, 200, d)
        self.assertEqual(self.fake.refreshes, 1)
        lead = await get_lead(555)
        self.assertEqual(crypto.decrypt(lead['access_token_enc']), 'AT2')
        self.assertEqual(crypto.decrypt(lead['refresh_token_enc']), 'RT2')
        self.assertGreater(int(lead['token_expires_at']), int(time.time()) + 6 * 86400)
        # a stale caller still holding AT1 must not spend RT2 again
        self.assertEqual(await auth.force_refresh(555, 'AT1'), 'AT2')
        self.assertEqual(self.fake.refreshes, 1)

    async def test_concurrent_refresh_spends_the_token_once(self):
        await save_tokens(555, crypto.encrypt('AT1'), crypto.encrypt('RT1'), int(time.time()) + 60, None)
        toks = await asyncio.gather(*[auth.ensure_fresh_token(555) for _ in range(5)])
        self.assertEqual(set(toks), {'AT2'})
        self.assertEqual(self.fake.refreshes, 1)

    async def test_dead_refresh_means_sign_in_again(self):
        self.fake.valid = set(); self.fake.refresh_ok = False
        st, d = await self.call('lead')
        self.assertEqual(st, 200); self.assertEqual(d['need'], 'login')
        self.assertTrue(d['links']['login'].startswith('/reg-app'))
        self.assertEqual(self.fake.refreshes, 1)   # never retried

    async def test_no_session_and_no_lead(self):
        st, d = await self.call('nolead')
        self.assertEqual(d['need'], 'login')
        st, d = await self.call('stranger')
        self.assertEqual(d['need'], 'bot')

    async def test_support_links_are_only_configured_ones(self):
        await bot_links.set_link('binodex_support_url', bot_links.normalize('binodex_support_url', 'https://support.example.org/help'), 100)
        await bot_links.set_link('manager', bot_links.normalize('manager', '@Mint_Help'), 100)
        st, d = await self.call('lead')
        self.assertEqual(d['links']['binodex_support'], 'https://support.example.org/help')
        self.assertEqual(d['links']['mint_support'], 'https://t.me/Mint_Help')
        await bot_links.reset_link('binodex_support_url'); await bot_links.reset_link('manager')

    async def test_broker_down_is_reported(self):
        async def boom(api, method, path, **kw):
            raise BrokerError(path + ': down', status=503)
        BrokerApi._request = boom
        st, d = await self.call('lead')
        self.assertEqual(st, 502); self.assertEqual(d['error'], 'broker')

    def test_error_envelope_is_read_from_details(self):
        msg, field, code, det = _error_parts({"error": {"message": "Trading disabled", "details": {"field": "trading"}}})
        self.assertEqual((msg, field), ("Trading disabled", "trading"))
        msg, field, code, det = _error_parts({"error": {"message": "x", "details": {"code": "DEMO_TOPUP_COOLDOWN", "retry_after": 412}}})
        self.assertEqual(code, "DEMO_TOPUP_COOLDOWN"); self.assertEqual(det["retry_after"], 412)
        self.assertEqual(_error_parts({"field": "rate_limit"})[1], "rate_limit")   # legacy top-level

unittest.main()
'''
    from cryptography.fernet import Fernet
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'cab.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True,
                            capture_output=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
