"""Сокет Broker API (Forex в кабинете MINT): протокол Socket.IO, токены по доке, книга позиций."""
import os
import subprocess
import sys
from pathlib import Path


def test_broker_socket_and_forex(tmp_path):
    script = r'''
import asyncio, json, time, unittest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from bot.config import settings
settings.bot_public_url = 'https://t.me/mint_test_bot'
settings.webapp_base = 'https://mint.example.org'
from bot.db.database import init_db, ensure_lead, save_tokens, get_lead
from bot.services import bot_links, broker_sessions, predict_odds
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.broker_socket import BrokerSocket, SocketError, ActionFailed, parse_packet, engine_url
from bot.services.crypto import crypto
from web import cabinet_app, cabinet_modes, cabinet_predict

USERS = {'lead': 555, 'nolead': 556}
def verify(data, token, max_age):
    return {'user': json.dumps({'id': USERS[data]})} if data in USERS else None
def user_id(pairs):
    return json.loads(pairs['user'])['id']
async def lead_lang(_tg):
    return 'ru'

FX_PAIRS = [{"id": 66, "symbol": "EUR/USD", "digits": 5, "pip_size": 0.0001, "contract_size": 100000,
             "min_volume": 0.01, "max_volume": 50, "volume_step": 0.01, "max_leverage": 5000,
             "trade_mode": "full", "is_open": True, "secret": 1},
            {"id": 70, "symbol": "XAU/USD", "digits": 2, "min_volume": 0.01, "max_volume": 10,
             "volume_step": 0.01, "trade_mode": "close_only", "is_open": True}]
ACCOUNT = {"is_demo": True, "currency": "USD", "leverage": 100, "balance": 1000, "margin": 0,
           "equity": 1000, "free_margin": 1000, "margin_level": None}


class FakeBroker:
    """A Socket.IO v5 / Engine.IO v4 server speaking like the broker socket (Buffers as binary)."""
    def __init__(self):
        self.valid = {'AT1'}
        self.received = []
        self.acks = []
        self.pongs = 0
        self.connections = 0
        self.expire_after_auth = False

    async def emit(self, ws, name, payload, ack_id=None, binary=True):
        if not binary:
            await ws.send_str('42' + (str(ack_id) if ack_id is not None else '') + json.dumps([name, payload]))
            return
        head = '451-' + (str(ack_id) if ack_id is not None else '')
        await ws.send_str(head + json.dumps([name, {"_placeholder": True, "num": 0}]))
        await ws.send_bytes(json.dumps(payload).encode())

    async def handler(self, request):
        ws = web.WebSocketResponse(); await ws.prepare(request)
        self.connections += 1
        await ws.send_str('0{"sid":"e1","upgrades":[],"pingInterval":25000,"pingTimeout":20000}')
        async for msg in ws:
            t = msg.data
            if t == '40':
                await ws.send_str('40{"sid":"s1"}'); await ws.send_str('2')
            elif t == '3':
                self.pongs += 1
            elif t.startswith('43'):
                self.acks.append(t)
            elif t.startswith('42'):
                name, payload = json.loads(t[2:])
                self.received.append((name, payload))
                await self.on_event(ws, name, payload)
        return ws

    async def on_event(self, ws, name, payload):
        if name == 'user.auth':
            if payload.get('token') not in self.valid or payload.get('id') != 123456:
                await self.emit(ws, 'user.auth.error', {"message": "Invalid token"}); return
            await self.emit(ws, 'user.auth.success', None, binary=False)
            if self.expire_after_auth:
                await self.emit(ws, 'user.disconnect_token_expired', None, binary=False); return
            await self.emit(ws, 'user.real.close_trade.recent', {"trades": []}, ack_id=7)
            for mode in ('demo', 'real'):
                await self.emit(ws, f'user.{mode}.forex.account', {"account": dict(ACCOUNT, is_demo=mode == 'demo')})
                await self.emit(ws, f'user.{mode}.forex.positions', {"positions": [], "orders": []})
                await self.emit(ws, f'user.{mode}.forex.deals.recent', {"deals": [{"id": 1, "profit": -2.5}]})
        elif name == 'forex.subscribe':
            await self.emit(ws, 'forex.subscribed', {"assets": payload['assets']})
            await self.emit(ws, 'forex.quotes', {"quotes": [{"asset_id": a, "bid": 1.08465, "ask": 1.08477,
                                                             "ts": 1, "usd_rate": 1, "live": True} for a in payload['assets']]})
        elif name.endswith('.forex.place_order'):
            if payload['volume'] > 1:
                await self.emit(ws, name + '.fail', [{"message": "Not enough free margin", "field": "volume"}]); return
            pos = {"id": 104233, "asset_id": payload['asset_id'], "side": payload['side'],
                   "volume": payload['volume'], "open_price": 1.08477}
            await self.emit(ws, name + '.success', {"position": pos, "order": None, "request_id": payload.get('request_id')})
        elif name.endswith('.predict.place_order'):
            if payload.get('shares', 0) > 40:
                await self.emit(ws, name + '.fail', [{"message": "More than you hold", "field": "shares"}]); return
            order = {"id": 88001, "market_id": payload['market_id'], "outcome": payload['outcome'],
                     "side": payload['side'], "type": "market", "status": "filled", "secret": 1,
                     "amount": payload.get('amount', 9), "shares": payload.get('shares', 52.9), "price": 0.189}
            await self.emit(ws, name + '.success', {"order": order, "position": {"id": 1042, "market_id": payload['market_id']}})
        elif name.endswith('.predict.cancel_order'):
            await self.emit(ws, name + '.success', {"order": {"id": payload['order_id'], "status": "cancelled"}})
        elif name.endswith('.forex.close'):
            await self.emit(ws, name + '.success', {"deal": {"id": 900, "position_id": payload['position_id'],
                                                             "profit": -3.2, "reason": "client"}, "position": None})


EVENT = {"id": 30829, "title": "Nominee 2028", "neg_risk": True, "status": "active", "description": "rules",
         "markets": [{"id": 559653, "title": "AOC", "question": "Will AOC win?", "outcomes": ["Yes", "No"],
                      "status": "active", "accepting_orders": True, "min_order_size": 5, "tick_size": 0.001,
                      "best_bid": 0.1, "best_ask": 0.9, "secret": 1},
                     {"id": 559654, "title": "Old", "outcomes": ["Yes", "No"], "status": "resolved",
                      "accepting_orders": False}]}


class FakeOdds:
    """The public odds socket: plain JSON frames."""
    def __init__(self):
        self.subs = []

    async def handler(self, request):
        ws = web.WebSocketResponse(); await ws.prepare(request)
        async for msg in ws:
            m = json.loads(msg.data)
            if m.get('op') == 'sub':
                self.subs.append(m['events'])
                for e in m['events']:
                    await ws.send_str(json.dumps({"t": "snap", "e": e, "q": [[559653, "0.185", "0.189", 1]]}))
                    await ws.send_str(json.dumps({"t": "q", "e": e, "q": [[559653, "0.186", "0.190", 2]]}))
        return ws


class SocketTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pathlib import Path
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        await init_db(); await bot_links.init()
        await ensure_lead(555, 'ru')
        await save_tokens(555, crypto.encrypt('AT1'), crypto.encrypt('RT1'), int(time.time()) + 6 * 86400,
                          123456, 'lead@example.org')
        await ensure_lead(556, 'ru')
        self.broker = FakeBroker()
        self.odds = FakeOdds()
        app = web.Application(); app.router.add_get('/socket.io/', self.broker.handler)
        app.router.add_get('/predict', self.odds.handler)
        self.ws_server = TestServer(app); await self.ws_server.start_server()
        settings.broker_ws_url = str(self.ws_server.make_url('/'))
        predict_odds._feed = predict_odds.OddsFeed(str(self.ws_server.make_url('/predict')))
        cabinet_predict._cache.clear()
        self.rest = []
        self.refreshes = 0
        test = self
        async def _req(api, method, path, *, token=None, **kw):
            if path == '/broker/pairs/forex':
                return FX_PAIRS
            test.rest.append((path, kw.get('params')))
            if path == '/broker/predict/events':
                return {"total": 1, "events": [dict(EVENT, markets=EVENT['markets'][:1], markets_count=2)]}
            if path == '/broker/predict/events/30829':
                return EVENT
            if path == '/broker/user/predict/positions':
                return {"positions": [{"id": 1042, "market_id": 559653, "event_id": 30829, "outcome": 0,
                                       "status": "open", "shares": 40, "reserved_shares": 0, "cost_basis": 10,
                                       "avg_price": 0.25, "is_demo": True, "secret": 1}], "orders": []}
            if path == '/broker/user/predict/orders':
                return {"orders": [{"id": 88213, "market_id": 559653, "event_id": 30829, "outcome": 0, "side": "sell",
                                    "type": "resolution", "status": "filled", "amount": 0, "profit": -10}]}
            if path == '/broker/user-auth/refresh':
                test.refreshes += 1
                if kw['json']['refresh_token'] != 'RT1':
                    raise BrokerError('refresh: invalid', status=401)
                test.broker.valid = {'AT2'}
                return {"access_token": "AT2", "refresh_token": "RT2", "expires_in": 604800}
            raise AssertionError(path)
        self._orig = BrokerApi._request
        BrokerApi._request = _req
        cabinet_modes._fx_cache = (0.0, []); cabinet_modes._open_locks.clear(); cabinet_modes._recent_open.clear()
        broker_sessions._sessions.clear(); broker_sessions._open_locks.clear()
        app2 = web.Application()
        cabinet_app.register_cabinet_routes(app2, verify=verify, user_id=user_id, lead_lang=lead_lang)
        self.client = TestClient(TestServer(app2)); await self.client.start_server()

    async def asyncTearDown(self):
        await broker_sessions.close_all()
        await predict_odds.close()
        BrokerApi._request = self._orig
        await self.client.close(); await self.ws_server.close()

    async def call(self, endpoint, who='lead', **extra):
        r = await self.client.post('/api/cabinet/' + endpoint, json={'tgdata': who, **extra})
        return r.status, await r.json()

    def test_packet_parsing(self):
        self.assertEqual(parse_packet('2["a",1]'), (2, 0, None, ["a", 1]))
        self.assertEqual(parse_packet('217["a"]'), (2, 0, 17, ["a"]))
        self.assertEqual(parse_packet('51-3[{"_placeholder":true,"num":0}]')[:3], (5, 1, 3))
        self.assertEqual(parse_packet('2/admin,["x"]'), (2, 0, None, ["x"]))
        self.assertEqual(engine_url('https://broker-ws.binodex.app'),
                         'wss://broker-ws.binodex.app/socket.io/?EIO=4&transport=websocket')

    async def test_auth_snapshot_buffers_ping_and_ack(self):
        events = []
        sock = BrokerSocket(settings.broker_ws_url, listener=lambda n, d: events.append((n, d)))
        await sock.connect(123456, 'AT1')
        for _ in range(50):
            if any(n == 'user.real.forex.deals.recent' for n, _ in events): break
            await asyncio.sleep(0.02)
        names = [n for n, _ in events]
        self.assertIn('user.demo.forex.account', names)
        acc = dict(events)['user.demo.forex.account']
        self.assertEqual(acc['account']['equity'], 1000)            # Buffer decoded to JSON
        self.assertEqual(self.broker.received[0], ('user.auth', {"id": 123456, "token": "AT1"}))
        self.assertIn('437[]', self.broker.acks)                     # close_trade.recent acknowledged
        self.assertGreaterEqual(self.broker.pongs, 1)                # ping answered
        await sock.close()

    async def test_bad_token_is_an_auth_error(self):
        sock = BrokerSocket(settings.broker_ws_url)
        with self.assertRaises(SocketError) as cm:
            await sock.connect(123456, 'WRONG')
        self.assertEqual(cm.exception.reason, 'auth')
        self.assertTrue(sock.closed)

    async def test_action_fail_carries_the_field(self):
        sock = BrokerSocket(settings.broker_ws_url)
        await sock.connect(123456, 'AT1')
        with self.assertRaises(ActionFailed) as cm:
            await sock.request('user.demo.forex.place_order', {"asset_id": 66, "side": "buy", "volume": 5})
        self.assertEqual(cm.exception.field, 'volume')
        await sock.close()

    async def test_token_expired_closes_the_socket(self):
        self.broker.expire_after_auth = True
        sock = BrokerSocket(settings.broker_ws_url)
        await sock.connect(123456, 'AT1')
        for _ in range(50):
            if sock.closed: break
            await asyncio.sleep(0.02)
        self.assertTrue(sock.closed)

    async def test_rejected_socket_auth_refreshes_once(self):
        self.broker.valid = {'AT_OTHER'}   # AT1 refused; refresh gives AT2, which the fake accepts
        s = await broker_sessions.session(555)
        self.assertIsNotNone(s)
        self.assertEqual(self.refreshes, 1)
        lead = await get_lead(555)
        self.assertEqual(crypto.decrypt(lead['refresh_token_enc']), 'RT2')
        self.assertEqual([p['token'] for n, p in self.broker.received if n == 'user.auth'], ['AT1', 'AT2'])

    async def test_dead_session_means_sign_in(self):
        st, d = await self.call('fx_state', who='nolead', is_demo=True)
        self.assertEqual(d['need'], 'login')

    async def test_fx_state_order_and_close(self):
        st, d = await self.call('fx_pairs')
        self.assertEqual([p['id'] for p in d['pairs']], [66, 70]); self.assertNotIn('secret', d['pairs'][0])
        st, d = await self.call('fx_state', is_demo=True, asset_id=66)
        self.assertEqual(st, 200, d)
        self.assertTrue(d['ready']); self.assertEqual(d['account']['equity'], 1000)
        self.assertEqual(d['deals'][0]['profit'], -2.5)                 # a loss stays a loss
        for _ in range(50):
            st, d = await self.call('fx_state', is_demo=True, asset_id=66)
            if d['quote']: break
            await asyncio.sleep(0.02)
        self.assertEqual(d['quote']['ask'], 1.08477)
        self.assertNotIn('AT1', json.dumps(d))

        st, d = await self.call('fx_order', is_demo=True, asset_id=66, side='buy', volume='0.10',
                                price='1.08477', sl='1.08', nonce='t1')
        self.assertEqual(st, 200, d); self.assertEqual(d['position']['id'], 104233)
        sent = [p for n, p in self.broker.received if n == 'user.demo.forex.place_order'][-1]
        self.assertEqual(sent, {"asset_id": 66, "side": "buy", "volume": 0.1, "type": "market",
                                "request_id": "t1", "price": 1.08477, "deviation": 20, "sl": 1.08})
        st, again = await self.call('fx_order', is_demo=True, asset_id=66, side='buy', volume='0.10', nonce='t1')
        self.assertEqual(len([1 for n, _ in self.broker.received if n.endswith('place_order')]), 1)  # one tap, one order
        st, d = await self.call('fx_state', is_demo=True)
        self.assertEqual([p['id'] for p in d['positions']], [104233])

        st, d = await self.call('fx_close', is_demo=True, position_id=104233, nonce='c1')
        self.assertEqual(st, 200, d); self.assertEqual(d['deal']['profit'], -3.2)
        st, d = await self.call('fx_state', is_demo=True)
        self.assertEqual(d['positions'], [])
        self.assertIn(900, [x['id'] for x in d['deals']])

    async def test_fx_validation_and_refusals(self):
        for over, reason in [({"volume": "0.015"}, "e_volume"), ({"volume": "51"}, "e_volume"),
                             ({"volume": "0"}, "e_volume"), ({"asset_id": 70}, "e_asset"),
                             ({"asset_id": 1}, "e_asset"), ({"side": "long"}, "e_trade"),
                             ({"is_demo": "no"}, "e_trade"), ({"sl": "abc"}, "e_sltp"), ({"nonce": ""}, "e_trade")]:
            body = {"is_demo": True, "asset_id": 66, "side": "buy", "volume": "0.1", "nonce": "v"}
            body.update(over)
            st, d = await self.call('fx_order', **body)
            self.assertEqual((st, d.get('reason')), (400, reason), over)
        self.assertFalse([1 for n, _ in self.broker.received if n.endswith('place_order')])
        st, d = await self.call('fx_order', is_demo=True, asset_id=66, side='buy', volume='5', nonce='big')
        self.assertEqual((st, d.get('reason')), (400, 'e_volume'))       # the API's own refusal

    async def test_predict_catalog_live_odds_and_book(self):
        st, d = await self.call('pr_events', view='live', q='AOC')
        self.assertEqual(st, 200, d)
        self.assertEqual(self.rest[-1], ('/broker/predict/events', {"view": "live", "sort": "volume24h", "limit": 20,
                                                                    "offset": 0, "q": "AOC", "lang": "ru"}))
        self.assertNotIn('secret', json.dumps(d))
        for _ in range(50):   # the snapshot, then the move after it
            st, d = await self.call('pr_event', event_id=30829)
            self.assertEqual(st, 200, d)
            if (d['event']['markets'][0].get('quote') or {}).get('ask') == "0.190":
                break
            await asyncio.sleep(0.02)
        self.assertTrue(d['live'])
        m = d['event']['markets'][0]
        self.assertEqual(m['quote']['ask'], "0.190")      # the live feed, not the catalog snapshot
        self.assertNotIn('best_ask', m); self.assertNotIn('secret', m)
        self.assertEqual(self.odds.subs, [[30829]])
        self.assertEqual(self.odds.subs, [[30829]])        # subscribed once
        st, d = await self.call('pr_book', is_demo=True)
        self.assertEqual(d['positions'][0]['shares'], 40)
        self.assertEqual(d['positions'][0]['market']['title'], 'AOC')
        self.assertEqual(d['recent'][0]['profit'], -10)   # a lost market stays a loss
        self.assertNotIn('secret', json.dumps(d))

    async def test_predict_orders_go_over_the_socket_once(self):
        st, d = await self.call('pr_order', is_demo=True, event_id=30829, market_id=559653, outcome=0,
                                side='buy', amount='9.50', nonce='p1')
        self.assertEqual(st, 200, d)
        sent = [p for n, p in self.broker.received if n == 'user.demo.predict.place_order']
        self.assertEqual(sent, [{"market_id": 559653, "outcome": 0, "side": "buy", "type": "market",
                                 "request_id": "p1", "amount": 9.5}])
        self.assertNotIn('secret', d['order'])
        await self.call('pr_order', is_demo=True, event_id=30829, market_id=559653, outcome=0,
                        side='buy', amount='9.50', nonce='p1')
        self.assertEqual(len([1 for n, _ in self.broker.received if n.endswith('predict.place_order')]), 1)
        st, d = await self.call('pr_order', is_demo=False, event_id=30829, market_id=559653, outcome=0,
                                side='sell', shares='40', nonce='p2')
        self.assertEqual(st, 200, d)
        self.assertEqual([p for n, p in self.broker.received if n == 'user.real.predict.place_order'][-1]['shares'], 40)
        st, d = await self.call('pr_cancel', is_demo=True, order_id=77, nonce='c9')
        self.assertEqual(d['order']['status'], 'cancelled')

    async def test_predict_validation_and_refusals(self):
        base = {"is_demo": True, "event_id": 30829, "market_id": 559653, "outcome": 0, "side": "buy",
                "amount": "5", "nonce": "v"}
        for over, reason in [({"amount": "1.234"}, "e_amount"), ({"amount": "0"}, "e_amount"),
                             ({"outcome": 2}, "e_trade"), ({"outcome": True}, "e_trade"), ({"side": "hold"}, "e_trade"),
                             ({"market_id": 559654}, "e_pr_market"), ({"market_id": 1}, "e_pr_market"),
                             ({"side": "sell", "shares": "-1"}, "e_pr_shares"), ({"nonce": ""}, "e_trade")]:
            body = dict(base); body.update(over)
            st, d = await self.call('pr_order', **body)
            self.assertEqual((st, d.get('reason')), (400, reason), over)
        self.assertFalse([1 for n, _ in self.broker.received if n.endswith('predict.place_order')])
        st, d = await self.call('pr_order', **dict(base, side='sell', shares='41', nonce='big'))
        self.assertEqual((st, d.get('reason')), (400, 'e_pr_shares'))     # the API's own refusal

    def test_book_follows_pushes(self):
        b = broker_sessions.FxBook()
        b.apply('positions', {"positions": [{"id": 1, "volume": 1}], "orders": [{"id": 5, "status": "placed"}]})
        b.apply('position_closed_part', {"deal": {"id": 10, "position_id": 1}, "position": {"id": 1, "volume": 0.5}})
        self.assertEqual(b.positions[1]['volume'], 0.5)
        b.apply('position_closed', {"deal": {"id": 11, "position_id": 1}, "position": None})
        self.assertEqual(b.positions, {})
        b.apply('order_update', {"order": {"id": 5, "status": "cancelled"}})
        self.assertEqual(b.orders, {})
        b.apply('deals.recent', {"deals": [{"id": 10}, {"id": 12}]})
        self.assertEqual(sorted(b.deals), [10, 11, 12])                   # deduplicated by id

unittest.main()
'''
    from cryptography.fernet import Fernet
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'sock.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True,
                            capture_output=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
