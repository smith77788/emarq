"""Визуальная админка (мини-апп): подпись+роль на каждый запрос, данные, тумблеры, стоп-кран."""
import os
import subprocess
import sys
from pathlib import Path


def test_admin_app_contract(tmp_path):
    script = r'''
import json, time, unittest
from unittest.mock import AsyncMock
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from bot.config import settings
settings.bot_public_url = 'https://t.me/BLACK_ORBIS_BOT'
settings.support_url = ''; settings.manager_username = ''
settings.warm_push_enabled = False
from bot.db.database import init_db
from bot.editor import store
from bot import admin_access as access
from bot.services import bot_links, runtime_flags, admin_ops, antispam, admin_panel
from web.admin_app import register_admin_routes

USERS = {'owner': 100, 'editor': 300, 'lead': 555}

def verify(data, token, max_age):
    return {'user': json.dumps({'id': USERS[data]})} if data in USERS else None

def user_id(pairs):
    return json.loads(pairs['user'])['id']

class AdminAppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pathlib import Path
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        settings.admin_tg_ids = '100'
        await init_db(); await store.init(); await access.init(); await bot_links.init(); await runtime_flags.init(); await admin_ops.init(); await antispam.load()
        await bot_links.reset_link('manager'); await runtime_flags.reset_flag('warm')
        async with store.connection() as db:
            await db.execute("INSERT INTO admin_role VALUES(300,'editor',100,?)", (int(time.time()),))
            now = int(time.time())
            await db.execute("INSERT INTO leads(tg_id,email,first_name,status,created_at,updated_at,funnel_step,step_since) "
                             "VALUES(555,'lead@example.org','Ivan','new',?,?,'C2',?)", (now, now, now))
            await db.execute("INSERT INTO postbacks(txid,tg_id,usd,event,created_at) VALUES('t1',555,20.5,'ftd',?)", (now,))
            await db.commit()
        app = web.Application()
        register_admin_routes(app, verify=verify, user_id=user_id)
        self.client = TestClient(TestServer(app)); await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await runtime_flags.set_flag(runtime_flags.HALT, False, 100)

    async def call(self, who, action, **extra):
        r = await self.client.post('/api/admin/' + action, json={'tgdata': who, **extra})
        return r.status, await r.json()

    async def test_page_has_no_data_and_no_cache(self):
        r = await self.client.get('/admin-app')
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers['Cache-Control'], 'no-store')
        self.assertNotIn('lead@example.org', await r.text())

    async def test_auth_and_roles(self):
        self.assertEqual((await self.call('forged', 'overview'))[0], 403)
        self.assertEqual((await self.call('lead', 'overview'))[0], 403)
        st, d = await self.call('editor', 'overview')
        self.assertEqual(st, 200); self.assertNotIn('deposits', d)
        self.assertEqual((await self.call('editor', 'leads'))[0], 403)
        self.assertEqual((await self.call('owner', 'nope'))[0], 404)

    async def test_owner_overview_leads_card(self):
        st, d = await self.call('owner', 'overview')
        self.assertEqual(d['macro']['total'], 1); self.assertEqual(d['hot'], 1)
        self.assertEqual(d['deposits']['24h']['cents'], 2050)
        self.assertFalse(d['manager_ok']); self.assertEqual(len(d['series']), 14)
        st, d = await self.call('owner', 'leads', q='lead@', segment='hot')
        self.assertEqual(d['total'], 1)
        st, d = await self.call('owner', 'leads', q="x' OR 1=1 --")
        self.assertEqual(d['total'], 0)
        st, d = await self.call('owner', 'lead', tg_id=555)
        self.assertEqual(d['email'], 'lead@example.org'); self.assertNotIn('access_token_enc', d)
        self.assertEqual(d['postbacks'][0]['cents'], 2050)

    async def test_links_flags_halt_audited(self):
        st, d = await self.call('owner', 'link_set', key='manager', value='@black_orbis_bot')
        self.assertIn('error', d)
        st, d = await self.call('owner', 'link_set', key='manager', value='@Pay_Manager')
        self.assertEqual(d['saved'], 'manager'); self.assertEqual(bot_links.manager_url(), 'https://t.me/Pay_Manager')
        st, d = await self.call('owner', 'flag_set', key='warm', on=True)
        self.assertTrue(settings.warm_push_enabled)
        await runtime_flags.init(); self.assertTrue(settings.warm_push_enabled)
        st, d = await self.call('owner', 'halt', on=True)
        self.assertTrue(d['halted'])
        tick = AsyncMock(return_value=5)
        self.assertEqual(await runtime_flags.guarded(tick, None), 0); tick.assert_not_called()
        await self.call('owner', 'halt', on=False)
        self.assertEqual(await runtime_flags.guarded(tick, None), 5)
        st, a = await self.call('owner', 'audit')
        actions = [x['action'] for x in a['items']]
        for x in ('link_changed:manager', 'flag_on:warm', 'pushes_halt', 'pushes_resume'):
            self.assertIn(x, actions)

    async def test_roles_from_panel(self):
        st, d = await self.call('owner', 'role_set', tg_id=777, role='editor')
        self.assertIn(777, [x['tg_id'] for x in d['items']])
        st, d = await self.call('owner', 'role_set', tg_id=100, role='revoke')
        self.assertIn('error', d)

    async def test_system(self):
        st, d = await self.call('owner', 'system')
        self.assertEqual(d['db'], 'ok')
    async def test_mints_notes_ban(self):
        st, d = await self.call('owner', 'mints_adjust', tg_id=555, delta=50, reason='')
        self.assertIn('error', d)
        st, d = await self.call('owner', 'mints_adjust', tg_id=555, delta=50, reason='компенсация')
        self.assertEqual(d['applied'], 50); self.assertEqual(d['tokens'], d['after'])
        st, d = await self.call('owner', 'mints_adjust', tg_id=555, delta=-100000, reason='x')
        self.assertIn('error', d)
        st, d = await self.call('owner', 'mints_adjust', tg_id=555, delta=-9999, reason='обнуление')
        self.assertEqual(d['after'], 0)                       # не уходит в минус
        self.assertEqual(d['mint_history'][0]['delta'], -50)  # списано ровно сколько было
        self.assertEqual((await self.call('editor', 'mints_adjust', tg_id=555, delta=5, reason='x'))[0], 403)
        st, d = await self.call('owner', 'note_add', tg_id=555, text='звонил, ждёт зарплату')
        self.assertEqual(d['notes'][0]['text'], 'звонил, ждёт зарплату')
        st, d = await self.call('owner', 'ban', tg_id=555, on=True)
        self.assertTrue(d['banned'])
        self.assertEqual(await admin_ops.audience('all'), [])   # забаненный не в рассылке
        st, d = await self.call('owner', 'ban', tg_id=555, on=False)
        self.assertFalse(d['banned'])
        st, d = await self.call('owner', 'ban', tg_id=100, on=True)
        self.assertIn('error', d)

    async def test_broadcast(self):
        import asyncio
        st, d = await self.call('owner', 'bc_audience', segment='all')
        self.assertEqual(d['count'], 1)
        st, d = await self.call('owner', 'bc_start', segment='all', text='hi', button_text='Go', button_url='http://x')
        self.assertIn('https', d['error'])
        await runtime_flags.set_flag(runtime_flags.HALT, True, 100)
        st, d = await self.call('owner', 'bc_start', segment='all', text='hi')
        self.assertIn('стоп-кран', d['error'])
        await runtime_flags.set_flag(runtime_flags.HALT, False, 100)
        sent = []
        async def sender(tg):
            sent.append(tg); return 'sent'
        r = await admin_ops.start_broadcast('all', 'hello', '', '', 100, sender=sender)
        await admin_ops._running[r['id']]
        self.assertEqual(sent, [555])
        st, d = await self.call('owner', 'bc_list')
        self.assertEqual((d['items'][0]['status'], d['items'][0]['sent']), ('done', 1))

    async def test_csv_escapes_formulas(self):
        async with store.connection() as db:
            await db.execute("UPDATE leads SET first_name='=HYPERLINK(1)' WHERE tg_id=555"); await db.commit()
        data = (await admin_ops.leads_csv('all')).decode('utf-8-sig')
        self.assertIn("'=HYPERLINK", data); self.assertIn('lead@example.org', data)
    async def test_attention_and_env(self):
        st, d = await self.call('owner', 'attention')
        ids = {x['id'] for x in d['items']}
        self.assertIn('manager', ids); self.assertIn('hot', ids)
        self.assertEqual(d['counts']['leads'], 1); self.assertEqual(d['counts']['links'], 1)
        await runtime_flags.set_flag(runtime_flags.HALT, True, 100)
        st, d = await self.call('owner', 'attention')
        self.assertEqual(d['items'][0]['id'], 'halted')          # самое срочное — первым
        st, d = await self.call('editor', 'attention')
        self.assertEqual(st, 200); self.assertEqual(d['items'], [])  # редактор не видит лидов/ссылок
        self.assertEqual((await self.call('editor', 'env'))[0], 403)
        settings.partner_api_key = 'pk_live_zzqq_VALUE_123'
        settings.telegram_bot_token = '123:zzqq_TOKEN'
        settings.partner_ref_url = 'https://example.test/?auth=zzqq_url_credential'
        try:
            r = await self.client.post('/api/admin/env', json={'tgdata': 'owner'})
            raw = await r.text(); d = json.loads(raw)
        finally:
            settings.partner_api_key = ''; settings.telegram_bot_token = ''; settings.partner_ref_url = ''
        self.assertNotIn('zzqq', raw)
        items = {x['name']: x for g in d['groups'] for x in g['items']}
        self.assertTrue(items['PARTNER_API_KEY']['secret']); self.assertIsNone(items['PARTNER_API_KEY']['value']); self.assertTrue(items['PARTNER_API_KEY']['configured'])
        self.assertIsNone(items['BOT_PUBLIC_URL']['value'])
        self.assertIsNone(items['PARTNER_REF_URL']['value']); self.assertTrue(items['PARTNER_REF_URL']['set'])
        self.assertIs(items['LIVE_TRADING_ENABLED']['value'], False)

    async def test_attention_redacts_errors_and_labels_partial_result(self):
        async with store.connection() as db:
            await db.execute("INSERT INTO editor_channel (id,chat_id,owner_id,title,last_error) VALUES (1,-1001,100,'Test','opaque_private_diagnostic')")
            await db.commit()
        async def broken_source(role):
            raise RuntimeError('sensitive_provider_exception')
        admin_panel.register(broken_source)
        try:
            st, d = await self.call('editor', 'attention')
        finally:
            admin_panel._SOURCES.remove(broken_source)
        self.assertEqual(st, 200)
        self.assertIs(d['complete'], False)
        ids = {x['id'] for x in d['items']}
        self.assertEqual(ids, {'chan_error'})
        self.assertNotIn('opaque_private_diagnostic', json.dumps(d))
        self.assertNotIn('sensitive_provider_exception', json.dumps(d))

    async def test_original_capture_private_only(self):
        import base64
        from io import BytesIO
        from PIL import Image
        from types import SimpleNamespace
        from unittest.mock import patch
        from bot.editor import profit_web
        original=Image.new("RGB",(320,640),"#222939")
        original.putpixel((10,10),(1,2,3))
        buf=BytesIO()
        original.save(buf,format="PNG")
        encoded=base64.b64encode(buf.getvalue()).decode("ascii")
        self.assertEqual((await self.call('editor','profit_capture',image=encoded))[0],403)
        self.assertEqual((await self.call('lead','profit_capture',image=encoded))[0],403)
        st,bad=await self.call('owner','profit_capture',image='not base64')
        self.assertIn('error',bad)
        st,d=await self.call('owner','profit_capture',image=encoded)
        self.assertEqual(st,200)
        self.assertEqual(d['mode'],'capture')
        with Image.open(BytesIO(base64.b64decode(d['image']))) as rendered:
            self.assertEqual(rendered.size,original.size)
            self.assertEqual(rendered.tobytes(),original.tobytes())
        did=d['id']
        bot=SimpleNamespace(session=SimpleNamespace(close=AsyncMock()),
                            send_document=AsyncMock(return_value=SimpleNamespace(message_id=77)))
        with patch.object(admin_ops,'_bot',return_value=bot):
            with patch.object(profit_web,'target_for',AsyncMock(return_value=(-100,'Channel'))):
                st,p=await self.call('owner','profit_prepare',id=did,target='channel')
                self.assertIn('error',p)
            st,p=await self.call('owner','profit_prepare',id=did,target='self')
            self.assertIn('revision',p)
            from datetime import datetime,timedelta,timezone
            st,bad=await self.call('owner','content_schedule',id=did,revision=p['revision'],when=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())
            self.assertIn('error',bad)
            st,sent=await self.call('owner','profit_send',id=did,revision=p['revision'])
            self.assertEqual(sent['status'],'sent')
            bot.send_document.assert_awaited_once()
            self.assertEqual(bot.send_document.call_args.args[0],100)

    async def test_manual_scenario_composer(self):
        from unittest.mock import patch, AsyncMock
        from bot.editor import profit_web
        st,cfg=await self.call('owner','profit_config')
        self.assertEqual(len(cfg['manual_formats']),7)
        self.assertIn('EUR/USD',cfg['pairs'])
        with patch.object(profit_web,'fetch_results',AsyncMock(side_effect=AssertionError("manual mode must not call broker"))):
            st,d=await self.call('owner','profit_generate',mode='example',theme='premium',
                                 manual_layout='desktop',language='en',entries='EUR/USD 125; BTC/USD 250')
        self.assertEqual(st,200)
        self.assertTrue(d['image'])
        self.assertIn('+375.00 USD',d['captions'][0])
        self.assertIn('No actual executions',d['captions'][0])
        self.assertEqual((await self.call('editor','profit_generate',mode='example',theme='premium'))[0],403)
        st,bad=await self.call('owner','profit_generate',mode='example',theme='premium',
                               manual_layout='single',entries='EUR/USD 1; BTC/USD 2')
        self.assertIn('error',bad)

    async def test_binodex_demo_cards_from_trades_table(self):
        """Owner's report 17.12: with «Образец» off the demo card must come from the account's
        demo trades in the trades table; picked trades build exactly that card; no trades → why."""
        import time as _t
        import aiosqlite
        from unittest.mock import patch
        from cryptography.fernet import Fernet
        from bot.db.database import _db_file
        from bot.editor import binodex_studio
        if not settings.token_encryption_secret:      # trade_sync → crypto needs a key at import
            settings.token_encryption_secret = Fernet.generate_key().decode()
        from bot.services import trade_sync
        from bot.services.result_preview import SAMPLE_PAIRS
        self.addCleanup(setattr, settings, 'channel_results_buids', settings.channel_results_buids)
        settings.channel_results_buids = '138307'
        await trade_sync.ensure_table()
        now = int(_t.time())
        # All six trades on one Kyiv day, listed by that day: a run near Kyiv midnight used to
        # put them in «yesterday» and the «today» list came back empty.
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo as _Zone
        kyiv = _Zone('Europe/Kyiv')
        base = now - 1800
        if _dt.fromtimestamp(base, kyiv).date() != _dt.fromtimestamp(base + 600, kyiv).date():
            base -= 900
        day = _dt.fromtimestamp(base, kyiv).strftime('%Y-%m-%d')
        asset = next(iter(SAMPLE_PAIRS))
        async with aiosqlite.connect(_db_file()) as db:
            for i in range(6):
                c = base + i * 120
                await db.execute("INSERT INTO trades (id,buid,is_demo,amount,profit,payout,asset_id,action,open_ts,close_ts) "
                                 "VALUES (?,?,?,?,?,?,?,?,?,?)",
                                 (7000 + i, 138307, 1, 100.0, -100.0 if i == 2 else 85.0, 85, asset, 'up', c - 60, c))
            await db.commit()
        with patch.object(binodex_studio.results,'asset_names',AsyncMock(return_value=SAMPLE_PAIRS)), \
             patch.object(binodex_studio,'status',AsyncMock(return_value=['ok'])):
            st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='ru',account='demo')
            self.assertEqual(st,200)
            self.assertNotIn('error',d)
            self.assertTrue(d['image'])
            self.assertEqual(d['mode'],'binodex:series:ru:demo:app')
            # owner 17.12 (#186): the card's «Демо-счёт» badge is the one demo mark, captions carry none
            self.assertNotIn('демо',d['captions'][0].lower())
            # the real account has no trades: the owner is told the demo account has some
            st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='ru',account='real')
            self.assertIn('демо счёте за это время сделок: 6',d['error'])
            # the trade list and a card from exactly the ticked trades
            st,lst=await self.call('owner','profit_bx_trades',account='demo',range='period',**{'from':day,'to':day})
            self.assertEqual([x['id'] for x in lst['items']],[str(7005-i) for i in range(6)])
            self.assertEqual(lst['items'][3]['profit'],'-$100.00')
            st,lst=await self.call('owner','profit_bx_trades',account='real',range='period',**{'from':day,'to':day})
            self.assertEqual(lst['items'],[])
            self.assertIn('демо счёте за это время сделок: 6',lst['empty'])
            st,d=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='ru',account='demo',
                                 trade_ids=['7000','7001'])
            self.assertIn('+$170',d['captions'][0])
            self.assertIn('выбранные сделки: 2 из 6',d['captions'][0])
            async def draft_count():
                async with store.connection() as db:
                    cur=await db.execute("SELECT count(*) FROM profit_web_draft WHERE owner=100")
                    return (await cur.fetchone())[0]
            before=await draft_count()
            for invalid in ([], None, False, 0, "", {}):
                with self.subTest(trade_ids=invalid):
                    st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='ru',
                                         account='demo',trade_ids=invalid)
                    self.assertEqual(st,200)
                    self.assertTrue(d.get('error'))
                    self.assertNotIn('image',d)
            self.assertEqual(await draft_count(),before)
            st,d=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='ru',account='real',
                                 trade_ids=['7000'])
            self.assertIn('не найдена',d['error'])
        self.assertTrue(trade_sync._is_demo({}, True))
        self.assertFalse(trade_sync._is_demo({'is_demo': False}, True))
        self.assertTrue(trade_sync._is_demo({'is_demo': 'true'}, False))

    async def test_binodex_rejects_unknown_account_before_read_or_render(self):
        from unittest.mock import patch
        from bot.editor import binodex_studio
        with patch.object(binodex_studio,'trade_list',AsyncMock(return_value={"items":[]})) as trade_list, \
             patch.object(binodex_studio,'build',AsyncMock(return_value=(b"fixture","fixture"))) as build:
            for bad in ("live", "DEMO", "", None, False, {}, []):
                for action in ("profit_bx_trades", "profit_generate"):
                    with self.subTest(account=bad, action=action):
                        status,data=await self.call("owner",action,mode="binodex",kind="series",account=bad)
                        self.assertEqual(status,200)
                        self.assertEqual(data.get("error"),"Выбери счёт: реальный или демо.")
                        self.assertNotIn("image",data)
            trade_list.assert_not_awaited()
            build.assert_not_awaited()
            for field, expected in (({},False), ({"account":"real"},False), ({"account":"demo"},True)):
                status,data=await self.call("owner","profit_bx_trades",**field)
                self.assertEqual(status,200)
                self.assertEqual(data.get("items"),[])
                self.assertIs(trade_list.await_args.args[0],expected)
                status,data=await self.call("owner","profit_generate",mode="binodex",kind="series",**field)
                self.assertEqual(status,200)
                self.assertTrue(data.get("id"))
                self.assertIs(build.await_args.kwargs["demo"],expected)

    async def test_binodex_cards_composer(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from bot.editor import profit_web, binodex_studio
        from bot.services.result_model import summarize
        from bot.services.result_preview import SAMPLE_PAIRS, sample_trades
        settings.channel_results_buids = ''
        st,cfg=await self.call('owner','profit_config')
        self.assertEqual([k['id'] for k in cfg['binodex']['kinds']],list(binodex_studio.KINDS))
        self.assertIn('CHANNEL_RESULTS_BUIDS',cfg['binodex']['status'][0])
        # no source account: nothing is built, the owner is told why
        st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='ru')
        self.assertIn('CHANNEL_RESULTS_BUIDS',d['error'])
        self.assertEqual((await self.call('editor','profit_generate',mode='binodex',kind='series'))[0],403)
        # layout sample: stamped, personal preview only
        st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='ru',sample=True)
        self.assertEqual(d['mode'],'binodex:series:ru:sample:app')
        self.assertTrue(d['image'])
        self.assertIn('ОБРАЗЕЦ',d['captions'][0])
        bot=SimpleNamespace(session=SimpleNamespace(close=AsyncMock()),
                            send_photo=AsyncMock(return_value=SimpleNamespace(message_id=51)))
        with patch.object(admin_ops,'_bot',return_value=bot):
            with patch.object(profit_web,'target_for',AsyncMock(return_value=(-100,'Channel'))):
                st,p=await self.call('owner','profit_prepare',id=d['id'],target='channel')
                self.assertIn('error',p)
        # Explicit manual scenario reuses the native renderers without reading any account.
        manual = "EUR/USD | 100 | 90 | up | 2026-12-16 10:00:00 | 15\nEUR/USD | 50 | -50 | down | 2026-12-16 10:01:00 | 15"
        with patch.object(binodex_studio,'_summary',AsyncMock(side_effect=AssertionError('account lookup'))):
            st,md=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='en',
                                  sample=True,manual=manual,style='app')
            self.assertTrue(md['image'])
            self.assertEqual(md['mode'],'binodex:daystats:en:sample:app')
            self.assertIn('+40.00 USD',md['captions'][0])
            st,bad=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='en',
                                   manual=manual)
            self.assertIn('error',bad)
            st,bad=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='en',
                                   sample=True,manual=manual.replace('-50','-51'))
            self.assertIn('error',bad)
        with patch.object(admin_ops,'_bot',return_value=bot):
            with patch.object(profit_web,'target_for',AsyncMock(return_value=(-100,'Channel'))):
                st,bad=await self.call('owner','profit_prepare',id=md['id'],target='channel')
                self.assertIn('error',bad)
        # real account: the channel's trades, channel caption + buttons, Binodex premium emoji
        settings.channel_results_buids = '777'
        settings.channel_premium_emoji = True
        day = sample_trades('2026-12-16')
        real = summarize(day, demo=False, day='2026-12-16')
        with patch.object(binodex_studio,'_summary',AsyncMock(return_value=real)), \
             patch.object(binodex_studio.results,'asset_names',AsyncMock(return_value=SAMPLE_PAIRS)), \
             patch.object(binodex_studio,'status',AsyncMock(return_value=['ok'])):
            st,d=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='ru')
        self.assertEqual(d['mode'],'binodex:daystats:ru:app')
        self.assertNotIn('ОБРАЗЕЦ',d['captions'][0])
        self.assertIn(str(real.n),d['captions'][0])
        with patch.object(admin_ops,'_bot',return_value=bot):
            with patch.object(profit_web,'target_for',AsyncMock(return_value=(-100,'Channel'))):
                st,p=await self.call('owner','profit_prepare',id=d['id'],target='channel',note='<b>от себя</b>')
                self.assertIn('revision',p)
                self.assertIn('&lt;b&gt;от себя&lt;/b&gt;',p['text'])
                from datetime import datetime,timedelta,timezone
                st,bad=await self.call('owner','content_schedule',id=d['id'],revision=p['revision'],when=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())
                self.assertIn('error',bad)
                st,sent=await self.call('owner','profit_send',id=d['id'],revision=p['revision'])
        self.assertEqual(sent['status'],'sent')
        kw=bot.send_photo.call_args.kwargs
        self.assertEqual(bot.send_photo.call_args.args[0],-100)
        self.assertEqual(kw['parse_mode'],'HTML')
        self.assertIn('<tg-emoji',kw['caption'])
        # demo account: identical card, marked the way Binodex marks a demo account
        from dataclasses import replace
        demo = summarize([replace(t, is_demo=True) for t in day], demo=True, day='2026-12-16')
        with patch.object(binodex_studio,'_summary',AsyncMock(return_value=demo)) as got, \
             patch.object(binodex_studio.results,'asset_names',AsyncMock(return_value=SAMPLE_PAIRS)), \
             patch.object(binodex_studio,'status',AsyncMock(return_value=['ok'])):
            st,d=await self.call('owner','profit_generate',mode='binodex',kind='daystats',language='ru',account='demo')
        self.assertTrue(got.await_args.args[2])
        self.assertEqual(d['mode'],'binodex:daystats:ru:demo:app')
        self.assertNotIn('демо',d['captions'][0].lower())   # the card's big «Демо-счёт» badge marks it
        st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='en',account='demo',sample=True)
        self.assertEqual(d['mode'],'binodex:series:en:demo:sample:app')
        self.assertNotIn('demo account',d['captions'][0].lower())
        self.assertEqual(binodex_studio.parse_mode('binodex:series:en:demo:sample'),('series','en',True,True))
        self.assertIsNone(binodex_studio.parse_mode('binodex:series:en:other'))
        # card style: binodex.app screens by default, Broker Desk terminal on request
        st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='en',sample=True,style='app')
        self.assertEqual(d['mode'],'binodex:series:en:sample:app')
        self.assertEqual(binodex_studio.parse_mode(d['mode']),('series','en',True,False))
        self.assertEqual(binodex_studio.results.card_style(),'app')
        self.assertEqual(binodex_studio.results.card_style('nonsense'),'app')
        st,d=await self.call('owner','profit_generate',mode='binodex',kind='series',language='en',sample=True,style='desk')
        self.assertEqual(d['mode'],'binodex:series:en:sample')    # no flag: Broker Desk (older drafts too)
        self.assertEqual(binodex_studio.results.cards('desk').__name__,'bot.services.channel_cards_desk')
        self.assertEqual(binodex_studio.results.cards().__name__,'bot.services.channel_cards')
        settings.channel_results_buids = ''
        settings.channel_premium_emoji = False

    async def test_terminal_report_composer(self):
        from unittest.mock import patch, AsyncMock
        from datetime import datetime, timezone
        from decimal import Decimal
        from bot.editor.profit_studio import Result
        from bot.editor import profit_web
        rows=[Result(1,"EUR/USD OTC",False,Decimal("150"),Decimal("135"),"up",datetime(2025,1,1,tzinfo=timezone.utc),7),
              Result(2,"USD/JPY",False,Decimal("150"),Decimal("-150"),"down",datetime(2025,1,1,tzinfo=timezone.utc),8)]
        st,cfg=await self.call('owner','profit_config')
        self.assertEqual(len(cfg['formats']),3)
        with patch.object(profit_web,'fetch_results',AsyncMock(return_value=rows)):
            for layout in ('history','stats_mobile','stats_desktop'):
                st,d=await self.call('owner','profit_generate',mode='real',theme='premium',ids=['1','2'],layout=layout)
                self.assertEqual(st,200)
                self.assertTrue(d['image'])
                self.assertIn('-$15.00',d['captions'][0])
            st,d=await self.call('owner','profit_generate',mode='demo',theme='premium',ids=['1','2'],layout='history')
            self.assertIn('error',d)
    async def test_profit_visual_composer(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from bot.editor import profit_web
        self.assertEqual((await self.call('editor','profit_config'))[0],403)
        self.assertEqual((await self.call('lead','profit_generate'))[0],403)
        st,cfg=await self.call('owner','profit_config')
        self.assertEqual(st,200)
        self.assertEqual(len(cfg['themes']),6)
        self.assertTrue(cfg['templates'])
        st,d=await self.call('owner','profit_generate',mode='text',theme='premium')
        self.assertEqual(st,200)
        self.assertIn('id',d)
        did=d['id']
        bot=SimpleNamespace(session=SimpleNamespace(close=AsyncMock()),
                            send_message=AsyncMock(return_value=SimpleNamespace(message_id=41)))
        with patch.object(admin_ops,'_bot',return_value=bot):
            st,p=await self.call('owner','profit_prepare',id=did,note='Test',button_text='Go',button_url='http://example.org',target='self')
            self.assertIn('error',p)
            st,p=await self.call('owner','profit_prepare',id=did,note='First',button_text='Go',button_url='https://example.org',target='self')
            self.assertIn('revision',p)
            old=p['revision']
            st,saved=await self.call('owner','profit_save',id=did,note='Saved',button_text='Go',button_url='https://example.org')
            self.assertTrue(saved['ok'])
            st,opened=await self.call('owner','profit_open',id=did)
            self.assertEqual(opened['text'],'Saved')
            st,bad=await self.call('owner','profit_send',id=did,revision=old)
            self.assertIn('error',bad)
            bot.send_message.assert_not_called()
            st,p=await self.call('owner','profit_prepare',id=did,note='Second',button_text='Go',button_url='https://example.org',target='self')
            self.assertNotEqual(p['revision'],old)
            st,bad=await self.call('owner','profit_send',id=did,revision=old)
            self.assertIn('error',bad)
            bot.send_message.assert_not_called()
            await runtime_flags.set_flag(runtime_flags.HALT,True,100)
            st,bad=await self.call('owner','profit_send',id=did,revision=p['revision'])
            self.assertIn('error',bad)
            bot.send_message.assert_not_called()
            await runtime_flags.set_flag(runtime_flags.HALT,False,100)
            st,ok=await self.call('owner','profit_send',id=did,revision=p['revision'])
            self.assertEqual(ok['status'],'sent')
            self.assertEqual(ok['message_id'],41)
            self.assertEqual(bot.send_message.call_args.args,(100,'Second'))
            self.assertEqual(bot.send_message.call_args.kwargs['reply_markup'].inline_keyboard[0][0].url,'https://example.org')
            st,bad=await self.call('owner','profit_send',id=did,revision=p['revision'])
            self.assertIn('error',bad)
            bot.send_message.assert_called_once()
        st,h=await self.call('owner','profit_history')
        self.assertEqual(h['items'][0]['status'],'sent')
        st,d=await self.call('owner','profit_generate',mode='example',theme='gold',entries='EUR/USD +150; BTC/USD -10')
        self.assertTrue(d['image'])
        self.assertIn('Условный пример',d['captions'][0])
        st,opened=await self.call('owner','profit_open',id=d['id'])
        self.assertEqual(opened['image'],d['image'])
        with patch.object(profit_web,'target_for',AsyncMock(return_value=(-1001,'Channel'))),patch.object(admin_ops,'_bot',return_value=bot):
            st,p=await self.call('owner','profit_prepare',id=d['id'],note='',target='channel')
            self.assertIn('error',p)
        st,c=await self.call('owner','profit_cancel',id=d['id'])
        self.assertTrue(c['ok'])
        self.assertIn('error',(await profit_web.handle('profit_open',300,{'id':did})))
        self.assertEqual((await self.call('editor','channel_schedule',zone='UTC',hours='12:00'))[0],403)

    async def test_generated_post_text_is_editable_in_full(self):
        # The AI/editorial wording of any draft is only a start: the owner rewrites all of it.
        from bot.editor import content_automation
        did=await content_automation.save_draft(100,'editorial',b'',['📌 Тема\n\nСырой текст. 🧭'])
        st,p=await self.call('owner','profit_save',id=did,caption='Мой текст поста 🔥',note='')
        self.assertTrue(p['ok'])
        st,opened=await self.call('owner','profit_open',id=did)
        self.assertEqual(opened['text'],'Мой текст поста 🔥')
        # unchanged text keeps the generated variant
        st,p=await self.call('owner','profit_save',id=did,caption='📌 Тема\n\nСырой текст. 🧭',note='')
        st,opened=await self.call('owner','profit_open',id=did)
        self.assertEqual(opened['text'],'📌 Тема\n\nСырой текст. 🧭')
        # a demo selection (its picture has only a small DEMO label) keeps a short marker
        demo=await content_automation.save_draft(100,'demo',b'',['📊 DEMO. Выбрано 3 сделки.'])
        st,p=await self.call('owner','profit_save',id=demo,caption='Три сделки в плюс за утро',note='')
        st,opened=await self.call('owner','profit_open',id=demo)
        self.assertEqual(opened['text'],'Три сделки в плюс за утро\n\nДемо-счёт.')

    async def test_content_studio_automation(self):
        from datetime import datetime, timezone, timedelta
        from zoneinfo import ZoneInfo
        from unittest.mock import patch
        from types import SimpleNamespace
        from bot.editor import content_automation as ca
        self.assertEqual((await self.call('editor','content_config'))[0],403)
        st,c=await self.call('owner','content_config')
        self.assertEqual(len(c['topics']),8)
        self.assertEqual(c['policy']['enabled'],0)
        st,d=await self.call('owner','content_create',kind='guide',theme='gold',language='en')
        self.assertIn('id',d)
        st,p=await self.call('owner','profit_open',id=d['id'])
        self.assertIn('How copy trading works',p['captions'][0])
        self.assertTrue(p['image'])
        self.assertEqual(p['mode'],'editorial')
        st,bad=await self.call('owner','content_create',kind='promo',theme='premium',code='ABC',terms='Terms entered by the editor',source='https://example.org/terms',expires='2020-01-01T00:00:00Z')
        self.assertIn('error',bad)
        st,p=await self.call('owner','content_policy',enabled=True,hours='10:00,18:00',theme='premium',results_mode='off',language='en',button_text='Learn',button_url='https://example.org')
        self.assertTrue(p['ok'])
        async with store.connection() as db:
            policy=await (await db.execute("SELECT * FROM content_policy WHERE owner=100")).fetchone()
        now=datetime(2026,1,5,10,0,tzinfo=ZoneInfo('Europe/Kyiv')).astimezone(timezone.utc)
        first=await ca.generate_due(policy,now)
        self.assertTrue(first)
        self.assertIsNone(await ca.generate_due(policy,now))
        st,auto=await self.call('owner','profit_open',id=first)
        self.assertEqual(auto['button_text'],'Learn')
        # livelier autopilot texts (4938b88): hook emoji on the title, call to action at the end
        self.assertTrue(auto['captions'][0].startswith('⚡ '))
        self.assertIn('👇',auto['captions'][0])
        bot=SimpleNamespace(session=SimpleNamespace(close=AsyncMock()),send_photo=AsyncMock(return_value=SimpleNamespace(message_id=99)))
        with patch.object(admin_ops,'_bot',return_value=bot):
            st,p=await self.call('owner','profit_prepare',id=first,target='self')
            self.assertIn('revision',p)
            future=datetime.now(timezone.utc)+timedelta(minutes=3)
            st,bad=await self.call('owner','content_schedule',id=first,revision='stale',when=future.isoformat())
            self.assertIn('error',bad)
            st,good=await self.call('owner','content_schedule',id=first,revision=p['revision'],when=future.isoformat())
            self.assertTrue(good['ok'])
            bot.send_photo.assert_not_called()
            await ca.deliver_due(int(future.timestamp()))
            bot.send_photo.assert_called_once()
            await ca.deliver_due(int(future.timestamp()))
            bot.send_photo.assert_called_once()
        st,latest=await self.call('owner','content_config')
        self.assertEqual(latest['deliveries'],[])
        st,history=await self.call('owner','content_config',history=True)
        self.assertEqual(history['deliveries'][0]['status'],'sent')
        with patch.object(admin_ops,'_bot',return_value=bot):
            st,prepared=await self.call('owner','profit_prepare',id=d['id'],target='self')
            st,good=await self.call('owner','content_schedule',id=d['id'],revision=prepared['revision'],when=future.isoformat())
            self.assertTrue(good['ok'])
        st,latest=await self.call('owner','content_config')
        self.assertEqual([post['draft_id'] for post in latest['deliveries']],[d['id']])
        self.assertTrue((await self.call('owner','content_unschedule',id=d['id']))[1]['ok'])
        self.assertEqual((await self.call('owner','content_config'))[1]['deliveries'],[])
        self.assertEqual((await self.call('owner','profit_open',id=d['id']))[1]['status'],'draft')
        with patch.object(admin_ops,'_bot',return_value=bot):
            st,prepared=await self.call('owner','profit_prepare',id=d['id'],target='self')
            st,good=await self.call('owner','content_schedule',id=d['id'],revision=prepared['revision'],when=future.isoformat())
            self.assertTrue(good['ok'])
        self.assertTrue((await self.call('owner','profit_cancel',id=d['id']))[1]['ok'])
        self.assertEqual((await self.call('owner','content_config'))[1]['deliveries'],[])


    async def test_result_preview_is_owner_only_and_cannot_send(self):
        from unittest.mock import patch
        from bot.services import notify_test, push_dispatch, result_push
        for who in ('editor', 'lead', 'forged'):
            self.assertEqual((await self.call(who, 'notify_result_preview'))[0], 403)
        before = (await self.call('owner', 'flags'))[1]
        # The live campaign fonts (mint/bot/assets/binfonts) were uploaded by the owner on 17.12; the preview must
        # report them missing on an install without them, so the first check runs against an empty assets dir.
        from pathlib import Path
        from bot.services import result_shot_mobile
        no_fonts = Path(settings.db_path).parent / 'preview-assets-empty'
        no_fonts.mkdir(parents=True, exist_ok=True)
        with patch.object(push_dispatch, 'enabled', return_value=True), \
             patch.object(result_shot_mobile, 'ASSETS', no_fonts), \
             patch.object(admin_ops, '_bot', side_effect=AssertionError('bot constructed')), \
             patch.object(result_push, 'broadcast_once', side_effect=AssertionError('broadcast called')), \
             patch.object(notify_test, 'send', side_effect=AssertionError('delivery called')):
            st, sample = await self.call('owner', 'notify_result_preview', slot='evening', tg_id=555)
            self.assertEqual(st, 200)
            self.assertEqual(sample['mode'], 'synthetic_preview')
            self.assertEqual(sample['route'], 'dispatcher')
            self.assertEqual(sample['slot'], 'evening')
            self.assertIn('Синтетический', sample['label'])
            self.assertTrue(sample['example']['pair'])
            self.assertNotIn('tg_id', sample)
            self.assertNotIn('caption', sample)
            import base64
            self.assertEqual(set(sample['preview_fonts']), {'400', '500', '600', '700'})
            self.assertTrue(all(base64.b64decode(v, validate=True).startswith(b'wOF2')
                                for v in sample['preview_fonts'].values()))
            self.assertIn('Gilroy-Regular.woff2', sample['missing_fonts'])
            st, bad = await self.call('owner', 'notify_result_preview', slot='promo')
            self.assertEqual(st, 200)
            self.assertIn('error', bad)
        font_fixture = Path(settings.db_path).parent / 'preview-assets' / 'binfonts'
        font_fixture.mkdir(parents=True)
        (font_fixture / 'Gilroy-Regular.woff2').write_bytes(b'synthetic fixture')
        with patch.object(result_shot_mobile, 'ASSETS', font_fixture.parent), \
             patch.object(runtime_flags, 'pushes_halted', return_value=True):
            st, halted = await self.call('owner', 'notify_result_preview')
            self.assertEqual(st, 200)
            self.assertEqual(halted['route'], 'halted')
            self.assertFalse(halted['delivery_tested'])
            self.assertNotIn('Gilroy-Regular.woff2', halted['missing_fonts'])
            self.assertEqual(len(halted['missing_fonts']), 3)
        self.assertEqual(before, (await self.call('owner', 'flags'))[1])

    async def test_notify_test_only_to_saved_owner_target(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from aiogram.exceptions import TelegramForbiddenError
        from bot.services import silent_push
        # owner-only; editors and forged callers cannot send or set the target
        self.assertEqual((await self.call('editor', 'notify_test'))[0], 403)
        self.assertEqual((await self.call('editor', 'notify_test_send', kind='silent'))[0], 403)
        st, d = await self.call('owner', 'notify_test')
        self.assertIsNone(d['target'])
        keys = [k['key'] for k in d['kinds']]
        self.assertIn('wheel', keys); self.assertIn('silent', keys); self.assertIn('channel_post', keys)
        for banned in ('result', 'warm', 'promo'):          # fabricated-results / unverified-claim pushes stay out
            self.assertNotIn(banned, keys)
            st, d = await self.call('owner', 'notify_test_send', kind=banned)
            self.assertIn('error', d)
        # nothing is sent before a target is saved
        st, d = await self.call('owner', 'notify_test_send', kind='silent')
        self.assertIn('ID', d['error'])
        st, d = await self.call('owner', 'notify_test_target', tg_id='-1001')
        self.assertIn('error', d)
        st, d = await self.call('owner', 'notify_test_target', tg_id='abc')
        self.assertIn('error', d)
        st, d = await self.call('owner', 'notify_test_target', tg_id=' 777 ')
        self.assertEqual(d['target'], 777); self.assertTrue(d['saved'])
        flags_before = (await self.call('owner', 'flags'))[1]
        bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock()), send_message=AsyncMock())
        with patch.object(admin_ops, '_bot', return_value=bot), patch.object(silent_push, 'GAP_S', 0):
            # a tg_id in the request body is ignored: the saved target is the only recipient
            st, d = await self.call('owner', 'notify_test_send', kind='silent', tg_id=555)
        self.assertEqual(d['result']['status'], 'delivered')
        self.assertEqual(d['target'], 777)
        self.assertEqual(bot.send_message.await_count, 3)
        self.assertEqual({c.args[0] for c in bot.send_message.await_args_list}, {777})
        bot.session.close.assert_awaited()
        # Telegram refusal is shown, not raised
        bot.send_message = AsyncMock(side_effect=TelegramForbiddenError(method=None, message='Forbidden: bot was blocked by the user'))
        with patch.object(admin_ops, '_bot', return_value=bot):
            st, d = await self.call('owner', 'notify_test_send', kind='silent')
        self.assertEqual(d['result']['status'], 'error')
        self.assertIn('blocked', d['result']['detail'])
        # toggles untouched, every attempt in the audit log
        self.assertEqual((await self.call('owner', 'flags'))[1], flags_before)
        st, a = await self.call('owner', 'audit')
        acts = [x['action'] for x in a['items']]
        self.assertIn('notify_test:silent:delivered', acts)
        self.assertIn('notify_test:silent:error', acts)
        self.assertIn('notify_test_target', acts)

    async def test_notify_test_missing_media_still_delivers_text(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from bot.services import channel_push_texts, push_dispatch, wheel_announce, wheel_push
        await self.call('owner', 'notify_test_target', tg_id='777')
        bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock()), send_message=AsyncMock(),
                              send_animation=AsyncMock(), send_photo=AsyncMock())
        gone = Path('/nonexistent/media.mp4')
        push_dispatch._channel_fid.clear()
        with patch.object(admin_ops, '_bot', return_value=bot), patch.object(wheel_push, 'VIDEO', gone), \
                patch.object(wheel_announce, 'VIDEO', gone), \
                patch.dict(channel_push_texts.PHOTOS, {1: Path('/nonexistent/push_1.jpg'), 2: Path('/nonexistent/push_2.jpg')}):
            for kind, extra in (('wheel', {'variant': 2}), ('wheel_announce', {}), ('channel_invite', {'variant': 1})):
                st, d = await self.call('owner', 'notify_test_send', kind=kind, **extra)
                self.assertEqual(d['result']['status'], 'delivered', (kind, d['result']))
                self.assertIn('нет на сервере', d['result']['detail'], kind)
        bot.send_animation.assert_not_awaited(); bot.send_photo.assert_not_awaited()
        self.assertEqual(bot.send_message.await_count, 3)
        self.assertEqual({c.args[0] for c in bot.send_message.await_args_list}, {777})
        for c in bot.send_message.await_args_list:
            self.assertIsNotNone(c.kwargs.get('reply_markup'))

    async def test_page_shell(self):
        text = await (await self.client.get('/admin-app')).text()
        self.assertIn('const SECTIONS=', text); self.assertIn('id="psgenerate"',text); self.assertIn('profit_history',text); self.assertNotIn('/*__JS__*/', text); self.assertNotIn('/*__CSS__*/', text)
unittest.main()
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'mint'), 'DB_PATH': str(tmp_path/'adm.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
