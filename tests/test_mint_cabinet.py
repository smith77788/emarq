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

PAIRS = [{"id": 66, "symbol": "EURUSD", "is_otc": True, "type": "currency", "digits": 5, "payout": 92,
          "max_payout": 92, "min_timeframe": 15, "max_timeframe": 3600, "scheduled_until": 0, "extra": 1},
         {"id": 67, "symbol": "GBPUSD", "type": "currency", "digits": 5, "payout": 80,
          "min_timeframe": 60, "max_timeframe": 3600, "scheduled_until": 1753448160000}]
CLOSED_TRADE = {"id": 1, "asset_id": 66, "action": "up", "amount": 200, "payout": 92, "profit": -200,
                "open_price": 1.14561, "close_price": 1.1455, "open_timestamp": 1753448177737,
                "close_timestamp": 1753448182255, "is_demo": False}


class Fake:
    """Routes BrokerApi._request; `valid` is the set of access tokens the API accepts."""
    def __init__(self):
        self.valid = {'AT1'}
        self.refresh_ok = True
        self.summary_status = None
        self.calls = []
        self.refreshes = 0
        self.opened = []
        self.open_error = None
        self.trade_queries = []
        self.charts = []
        self.copy_posts = []
        self.copy_deletes = []
        self.copy_error = None
        self.copy_params = []

    async def __call__(self, api, method, path, *, token=None, **kw):
        self.calls.append((method, path, token))
        if path == '/broker/user-auth/refresh':
            self.refreshes += 1
            if not self.refresh_ok or kw['json']['refresh_token'] != 'RT1':
                raise BrokerError('refresh: invalid', status=401)
            self.valid = {'AT2'}
            return {"access_token": "AT2", "refresh_token": "RT2", "token_type": "Bearer", "expires_in": 604800}
        if path == '/broker/pairs/binary':
            return PAIRS
        if path.startswith('/broker/chart?'):
            self.charts.append(path)
            return [[1753448100000, 1.1, 1.2, 1.0, 1.15], [1753448105000, 1.15, 1.2, 1.1, 1.16]]
        if token not in self.valid:
            raise BrokerError(path + ': unauthorized', status=401)
        if path == '/broker/user':
            return USER
        if path == '/broker/user/payments/summary':
            if self.summary_status:
                raise BrokerError(path + ': nope', status=self.summary_status)
            return SUMMARY
        if path == '/broker/user/trades' and method == 'GET':
            self.trade_queries.append(kw.get('params'))
            return {"trades": [dict(CLOSED_TRADE, secret="x")]}
        if path == '/broker/user/trades' and method == 'POST':
            self.opened.append(kw['json'])
            if self.open_error:
                raise self.open_error
            return {"id": 4521907, "asset_id": 66, "action": kw['json']['action'], "amount": 2,
                    "payout": 92, "potential_profit": 1.84, "open_price": 1.14561,
                    "open_timestamp": 1753448177737, "close_timestamp": 1753448192737, "is_demo": kw['json']['is_demo']}
        if path == '/broker/user/copy/leaders':
            self.copy_params.append(kw.get('params'))
            return {"leaders": [dict(LEADER, internal="x")]}
        if path == '/broker/user/copy/leaders/' + LEADER['id']:
            return dict(LEADER, subscription=dict(SUB, internal="x"))
        if path == '/broker/user/copy/subscriptions' and method == 'GET':
            return {"subscriptions": [dict(SUB, internal="x")]}
        if path == '/broker/user/copy/subscriptions' and method == 'POST':
            self.copy_posts.append(kw['json'])
            if self.copy_error:
                raise self.copy_error
            return dict(SUB, **{k: v for k, v in kw['json'].items() if k != 'leader_id'})
        if path == '/broker/user/copy/subscriptions/' + LEADER['id'] and method == 'DELETE':
            self.copy_deletes.append(path)
            return dict(SUB, status="stopped")
        raise AssertionError(path)


LEADER = {"id": "6f1c2f0e-3b7a-4a55-9d0e-2c1f7f0b9a11", "display_name": "Alex", "avatar_url": None,
          "country_flag": "DE", "level": "pro", "active": True, "rank": 1, "followers": 120, "likes": 48,
          "products": {"binary": True, "futures": False},
          "copy_terms": {"min_balance": 200, "min_proportion_percent": 10, "max_proportion_percent": 500,
                         "allow_multiplier": True, "allow_balance_percent": False},
          "stats": {"7d": {"roi": -3.5, "profit": -40, "trades": 9, "win_rate": 44.4},
                    "30d": {"roi": 12.4, "profit": 310.5, "trades": 96, "win_rate": 61.5, "max_drawdown": 84.2}},
          "created_at": 1753448136250}
SUB = {"leader_id": LEADER["id"], "status": "active", "leader_paused": False, "sizing_mode": "proportion",
       "proportion_percent": 50, "fixed_amount": 0, "balance_percent": None, "stop_balance": 0,
       "min_trade_amount": 0, "max_trade_amount": 0, "copy_binary": True, "copy_futures": False,
       "copied_trades": 14, "profit": -4.2, "turnover": 80,
       "leader": {"id": LEADER["id"], "display_name": "Alex", "avatar_url": None, "active": True}}


class CabinetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pathlib import Path
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        await init_db(); await bot_links.init()
        await ensure_lead(555, 'ru')
        await save_tokens(555, crypto.encrypt('AT1'), crypto.encrypt('RT1'),
                          int(time.time()) + 6 * 86400, 123456, 'lead@example.org')
        await ensure_lead(556, 'ru')   # bot started, never signed in
        cabinet_app._open_locks.clear(); cabinet_app._recent_open.clear()
        cabinet_app._pairs_cache = (0.0, [])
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

    async def call(self, who, endpoint='me', **extra):
        r = await self.client.post('/api/cabinet/' + endpoint, json={'tgdata': who, **extra})
        return r.status, await r.json()

    def trade(self, **over):
        body = {"asset_id": 66, "amount": "2", "action": "up", "duration": 60, "is_demo": True,
                "currency": "USD", "nonce": "n1"}
        body.update(over)
        return self.call('lead', 'open', **body)

    async def test_pairs_and_chart_are_documented_fields_only(self):
        cabinet_app._pairs_cache = (0.0, [])
        st, d = await self.call('lead', 'pairs')
        self.assertEqual(st, 200)
        self.assertEqual([p['id'] for p in d['pairs']], [66, 67])
        self.assertNotIn('extra', d['pairs'][0])
        st, d = await self.call('lead', 'chart', asset_id=66, interval='5s')
        self.assertEqual(st, 200); self.assertEqual(len(d['candles']), 2)
        self.assertIn('interval=5s', self.fake.charts[-1])
        st, d = await self.call('lead', 'chart', asset_id=66, interval='1d')   # not offered → 5s
        self.assertIn('interval=5s', self.fake.charts[-1])

    async def test_history_shows_losses_as_the_api_reports_them(self):
        st, d = await self.call('lead', 'trades', status='closed', is_demo=False)
        self.assertEqual(st, 200)
        self.assertEqual(d['trades'][0]['profit'], -200)
        self.assertNotIn('secret', d['trades'][0])
        q = self.fake.trade_queries[-1]
        self.assertEqual((q['status'], q['is_demo'], q['limit']), ('closed', 'false', 30))

    async def test_open_trade_sends_the_documented_payload(self):
        cabinet_app._pairs_cache = (0.0, []); cabinet_app._recent_open.clear()
        st, d = await self.trade(amount="2.50", is_demo=False, currency="EUR")
        self.assertEqual(st, 200, d)
        self.assertEqual(self.fake.opened[-1], {"asset_id": 66, "amount": 2.5, "action": "up",
                                                "duration": 60, "is_demo": False, "currency": "EUR"})
        self.assertEqual(d['trade']['id'], 4521907)

    async def test_open_trade_never_opens_twice_for_one_tap(self):
        cabinet_app._pairs_cache = (0.0, []); cabinet_app._recent_open.clear()
        r1, r2 = await asyncio.gather(self.trade(nonce="tap"), self.trade(nonce="tap"))
        self.assertEqual(len(self.fake.opened), 1)
        self.assertEqual(r1[1], r2[1])

    async def test_open_trade_validation(self):
        cabinet_app._pairs_cache = (0.0, []); cabinet_app._recent_open.clear()
        for over, reason in [({"amount": "0"}, "e_amount"), ({"amount": "1.234"}, "e_amount"),
                             ({"amount": "-1"}, "e_amount"), ({"asset_id": 67}, "e_asset"),
                             ({"asset_id": 999}, "e_asset"), ({"duration": 5}, "e_duration"),
                             ({"currency": "BTC"}, "e_currency"), ({"action": "sideways"}, "e_trade"),
                             ({"is_demo": "yes"}, "e_trade"), ({"nonce": ""}, "e_trade")]:
            st, d = await self.trade(**over)
            self.assertEqual((st, d.get('reason')), (400, reason), over)
        self.assertEqual(self.fake.opened, [])

    async def test_open_trade_maps_api_refusals(self):
        cabinet_app._pairs_cache = (0.0, []); cabinet_app._recent_open.clear()
        cases = [(BrokerError('x', status=403, field='trading'), 400, 'e_trading'),
                 (BrokerError('x', status=429, field='rate_limit'), 429, 'e_rate'),
                 (BrokerError('x', status=400, field='amount'), 400, 'e_amount'),
                 (BrokerError('x', status=400, field='weird'), 400, 'e_trade')]
        for i, (err, status, reason) in enumerate(cases):
            self.fake.open_error = err
            st, d = await self.trade(nonce=f"n{i}")
            self.assertEqual((st, d.get('error'), d.get('reason')), (status, 'trade', reason))
        self.fake.open_error = BrokerError('x', status=503)
        st, d = await self.trade(nonce="down")
        self.assertEqual((st, d['error']), (502, 'broker'))

    async def test_trading_needs_a_session(self):
        st, d = await self.call('nolead', 'trades', status='open')
        self.assertEqual(d['need'], 'login')
        cabinet_app._pairs_cache = (0.0, [])
        r = await self.client.post('/api/cabinet/open', json={'tgdata': 'nolead', "asset_id": 66, "amount": "2",
                                    "action": "up", "duration": 60, "is_demo": True, "nonce": "z"})
        self.assertEqual((await r.json())['need'], 'login')
        self.assertEqual(self.fake.opened, [])

    async def test_copy_leaders_show_the_api_period_as_is(self):
        st, d = await self.call('lead', 'copy_leaders', period='7d')
        self.assertEqual(st, 200, d)
        self.assertEqual(self.fake.copy_params[-1], {"period": "7d", "limit": 30, "offset": 0})
        ld = d['leaders'][0]
        self.assertEqual(ld['stats'], {"7d": LEADER['stats']['7d']})   # losses stay losses, one period
        self.assertNotIn('internal', ld); self.assertNotIn('avatar_url', ld)
        st, d = await self.call('lead', 'copy_leaders', period='1y')
        self.assertEqual(d['period'], '30d')

    async def test_copy_mine_and_leader(self):
        st, d = await self.call('lead', 'copy_mine')
        self.assertEqual(d['subscriptions'][0]['profit'], -4.2)
        self.assertNotIn('internal', d['subscriptions'][0])
        st, d = await self.call('lead', 'copy_leader', leader_id=LEADER['id'])
        self.assertEqual(d['subscription']['status'], 'active')
        st, d = await self.call('lead', 'copy_leader', leader_id='../user')
        self.assertEqual((st, d.get('reason')), (400, 'e_leader'))

    async def test_copy_start_sends_the_documented_payload_once(self):
        body = dict(leader_id=LEADER['id'], sizing_mode='proportion', proportion_percent='50',
                    stop_balance='100.5', max_trade_amount='', copy_binary=True, nonce='c1')
        r1, r2 = await asyncio.gather(self.call('lead', 'copy_start', **body),
                                      self.call('lead', 'copy_start', **body))
        self.assertEqual(r1, r2)
        self.assertEqual(self.fake.copy_posts, [{"leader_id": LEADER['id'], "sizing_mode": "proportion",
                                                 "proportion_percent": 50, "stop_balance": 100.5,
                                                 "copy_binary": True}])
        st, d = await self.call('lead', 'copy_start', leader_id=LEADER['id'], sizing_mode='fixed',
                                fixed_amount='12.25', nonce='c2')
        self.assertEqual(self.fake.copy_posts[-1], {"leader_id": LEADER['id'], "sizing_mode": "fixed",
                                                    "fixed_amount": 12.25})

    async def test_copy_start_validation_and_refusals(self):
        for over, reason in [({"sizing_mode": "martingale"}, "e_trade"), ({"nonce": ""}, "e_trade"),
                             ({"proportion_percent": "0"}, "e_copy_range"),
                             ({"sizing_mode": "fixed", "fixed_amount": "1.234"}, "e_amount"),
                             ({"stop_balance": "-5"}, "e_amount"), ({"leader_id": "a b"}, "e_leader")]:
            body = dict(leader_id=LEADER['id'], sizing_mode='proportion', proportion_percent='50', nonce='v')
            body.update(over)
            st, d = await self.call('lead', 'copy_start', **body)
            self.assertEqual((st, d.get('reason')), (400, reason), over)
        self.assertEqual(self.fake.copy_posts, [])
        self.fake.copy_error = BrokerError('x', status=400, field='balance', details={"field": "balance", "min_balance": 200})
        st, d = await self.call('lead', 'copy_start', leader_id=LEADER['id'], sizing_mode='proportion',
                                proportion_percent='50', nonce='r1')
        self.assertEqual((st, d['reason'], d['extra']), (400, 'e_copy_balance', {"min_balance": 200}))
        self.fake.copy_error = BrokerError('x', status=403, field='trading')
        st, d = await self.call('lead', 'copy_start', leader_id=LEADER['id'], sizing_mode='proportion',
                                proportion_percent='50', nonce='r2')
        self.assertEqual(d['reason'], 'e_trading')

    async def test_copy_stop(self):
        st, d = await self.call('lead', 'copy_stop', leader_id=LEADER['id'], nonce='s1')
        self.assertEqual((st, d['subscription']['status']), (200, 'stopped'))
        self.assertEqual(len(self.fake.copy_deletes), 1)
        st, d = await self.call('nolead', 'copy_stop', leader_id=LEADER['id'], nonce='s2')
        self.assertEqual(d['need'], 'login')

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
