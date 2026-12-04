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
from bot.services import bot_links, runtime_flags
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
        await init_db(); await store.init(); await access.init(); await bot_links.init(); await runtime_flags.init()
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
unittest.main()
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'mint'), 'DB_PATH': str(tmp_path/'adm.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
