"""Ссылки бота из админки: менеджер не ведёт на самого бота, правка без деплоя, сброс к env."""
import os
import subprocess
import sys
from pathlib import Path


def test_bot_links_admin_contract(tmp_path):
    script = r'''
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
settings.bot_public_url = 'https://t.me/BLACK_ORBIS_BOT'
settings.support_url = ''
settings.manager_username = ''
settings.community_url = 'https://t.me/env_channel'
from bot.db.database import init_db
from bot.editor import store
from bot import admin_access as access
from bot.services import bot_links as links
from bot.services.track_url import target
from bot.admin_console import action, link_input, Input

class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pathlib import Path
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        settings.admin_tg_ids = '100'
        await init_db(); await store.init(); await access.init(); await links.init()
        for item in links.LINKS:
            await links.reset_link(item.key)

    def test_normalize(self):
        self.assertEqual(links.normalize('manager', '@Pay_Manager'), 'https://t.me/Pay_Manager')
        self.assertEqual(links.normalize('manager', 't.me/Pay_Manager'), 'https://t.me/Pay_Manager')
        self.assertEqual(links.normalize('manager', 'https://wa.me/123'), 'https://wa.me/123')
        for bad in ['', 'javascript:alert(1)', 'http://x.y', 'нет ссылки']:
            with self.assertRaises(ValueError):
                links.normalize('partner_ref_url', bad)

    async def test_manager_never_points_to_bot_itself(self):
        self.assertEqual(links.manager_url(), '')
        settings.support_url = 'https://t.me/black_orbis_bot'
        self.assertEqual(links.manager_url(), '')
        settings.support_url = 'https://t.me/BLACK_ORBIS_BOT?start=help'
        self.assertEqual(links.manager_url(), '')
        # SUPPORT_URL на бота + MANAGER_USERNAME → берём менеджера, а не бота
        settings.manager_username = '@Real_Manager'
        self.assertEqual(links.manager_url(), 'https://t.me/Real_Manager')
        settings.support_url = ''; settings.manager_username = ''

    async def test_set_reset_and_persist(self):
        await links.set_link('manager', 'https://t.me/Pay_Manager', 100)
        self.assertEqual(target('mgr'), 'https://t.me/Pay_Manager')
        self.assertEqual(links.manager_label(), '@Pay_Manager')
        self.assertEqual(links.source('manager'), 'админка')
        await links.set_link('community_url', 'https://t.me/new_channel', 100)
        from bot.services import channel_push_texts as ch
        self.assertEqual(ch.channel_url(), 'https://t.me/new_channel')
        # рестарт: значения из БД снова применяются поверх env
        await links.reset_link('community_url'); settings.manager_username = ''; settings.support_url = ''
        await links.init()
        self.assertEqual(links.manager_url(), 'https://t.me/Pay_Manager')
        self.assertEqual(settings.community_url, 'https://t.me/env_channel')
        await links.reset_link('manager')
        self.assertEqual(links.manager_url(), '')

    async def test_admin_flow_owner_only_and_rejects_bot_link(self):
        cb = SimpleNamespace(from_user=SimpleNamespace(id=200), data='ad:links', answer=AsyncMock(),
                             message=SimpleNamespace(answer=AsyncMock()))
        await action(cb, SimpleNamespace(clear=AsyncMock()))
        cb.message.answer.assert_not_called()
        state = SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock(), update_data=AsyncMock(),
                                get_data=AsyncMock(return_value={'link': 'manager'}))
        cb.from_user.id = 100; cb.data = 'ad:link:manager'
        await action(cb, state)
        state.set_state.assert_awaited_with(Input.link)
        bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='BLACK_ORBIS_BOT')))
        msg = SimpleNamespace(text='@black_orbis_bot', bot=bot, from_user=SimpleNamespace(id=100), answer=AsyncMock())
        await link_input(msg, state)
        self.assertEqual(links.manager_url(), '')
        msg.text = '@Pay_Manager'
        await link_input(msg, state)
        self.assertEqual(links.manager_url(), 'https://t.me/Pay_Manager')
        async with store.connection() as db:
            row = await (await db.execute("SELECT action FROM admin_audit ORDER BY id DESC LIMIT 1")).fetchone()
        self.assertEqual(row['action'], 'link_changed:manager')
unittest.main()
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'mint'), 'DB_PATH': str(tmp_path/'links.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
