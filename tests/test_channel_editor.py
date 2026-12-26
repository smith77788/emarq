"""Channel editor contract, isolated from the legacy package named bot."""
import os
import subprocess
import sys
from pathlib import Path


def test_channel_editor_contract(tmp_path):
    script = r'''
import asyncio, unittest, time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from datetime import datetime, timezone
from pathlib import Path
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from bot.config import settings
from bot.editor import store, service
from bot.editor.content import ARTICLES, render
from bot.editor.handlers import dashboard, connect

class EditorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        settings.bot_public_url = 'https://t.me/binodex_test_bot'
        settings.editor_posts_enabled = True
        await store.init()
        self.bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=42)),
                                   send_photo=AsyncMock(return_value=SimpleNamespace(message_id=43)),
                                   send_video=AsyncMock(return_value=SimpleNamespace(message_id=44)),
                                   pin_chat_message=AsyncMock())
        await store.attach(-100123, 123, 'BinoDex App')
        await store.enable(True)

    async def test_editor_posts_off_by_default_only_mint(self):
        settings.editor_posts_enabled = False
        pid = await store.enqueue(-100123, 'body', 'learn', int(time.time()))
        self.assertFalse(await service.deliver(self.bot, pid))
        self.assertFalse(await service.deliver(self.bot))
        self.bot.send_message.assert_not_awaited(); self.bot.send_photo.assert_not_awaited()
        self.assertEqual((await store.posts(-100123))[0]['status'], 'queued')   # nothing claimed or lost

    async def test_atomic_claim_deduplicates(self):
        pid = await store.enqueue(-100123, 'body', 'learn', int(time.time()))
        results = await asyncio.gather(*(store.claim(pid) for _ in range(6)))
        self.assertEqual(sum(x is not None for x in results), 1)

    async def test_pause_blocks_manual_and_automatic(self):
        pid = await store.enqueue(-100123, 'body', 'learn', 1)
        await store.enable(False)
        self.assertIsNone(await store.claim(pid))
        self.assertIsNone(await store.claim())

    async def test_sent_receipt_and_attribution(self):
        pid = await store.enqueue(-100123, 'body', 'welcome', int(time.time()))
        self.assertTrue(await service.deliver(self.bot, pid))
        self.assertFalse(await service.deliver(self.bot, pid))
        await store.visit('bbch_'+str(pid), 1)
        await store.visit('bbch_'+str(pid), 1)
        await store.visit('bbch_'+str(pid), 2)
        await store.visit('bbch_99999', 3)
        rows = await store.metrics(-100123)
        self.assertEqual(rows[0]['visitors'], 2)
        self.assertEqual(rows[0]['status'], 'sent')
        self.bot.pin_chat_message.assert_awaited_once()

    async def test_unknown_delivery_never_retried(self):
        self.bot.send_photo.side_effect = TimeoutError()
        self.bot.send_message.side_effect = TimeoutError()
        pid = await store.enqueue(-100123, 'body', 'learn', int(time.time()))
        self.assertFalse(await service.deliver(self.bot, pid))
        self.assertEqual((await store.metrics(-100123))[0]['status'], 'uncertain')
        self.assertFalse((await store.channel())['enabled'])
        await store.enable(True)
        self.assertFalse(await service.deliver(self.bot, pid))
        await store.resolve(pid, -100999)
        self.assertEqual((await store.metrics(-100123))[0]['status'], 'uncertain')
        await store.resolve(pid, -100123)
        self.assertEqual((await store.metrics(-100123))[0]['status'], 'reviewed')

    async def test_restart_pauses_ambiguous_delivery(self):
        pid = await store.enqueue(-100123, 'body', 'learn', int(time.time()))
        await store.claim(pid)
        await store.init()
        self.assertEqual((await store.metrics(-100123))[0]['status'], 'uncertain')
        self.assertFalse((await store.channel())['enabled'])

    async def test_restart_does_not_duplicate_calendar(self):
        await service.seed()
        first = await store.posts(-100123, 100)
        await service.seed()
        second = await store.posts(-100123, 100)
        self.assertEqual([p['id'] for p in first], [p['id'] for p in second])
        self.assertGreaterEqual(len(first), 26)
        await store.schedule('Europe/Kyiv', '10:00,18:00')
        await service.seed()
        self.assertEqual(len(await store.posts(-100123, 100)), len(first))

    async def test_downtime_does_not_backfill_old_posts(self):
        await store.enqueue(-100123, 'old', 'learn', 1)
        self.assertIsNone(await store.claim(now=10000))
        self.assertEqual((await store.metrics(-100123))[0]['status'], 'missed')

    async def test_channel_scope_cannot_be_overridden_by_callback(self):
        pid = await store.enqueue(-100999, 'foreign', 'learn', int(time.time()))
        self.assertIsNone(await store.claim(pid))

    async def test_media_is_real_owner_upload(self):
        pid = await store.enqueue(-100123, 'video', 'custom', int(time.time()), status='draft', media_type='video', media_id='owner-video-file-id')
        await service.deliver(self.bot, pid)
        self.bot.send_video.assert_awaited_once()
        self.assertEqual(self.bot.send_video.call_args.args[1], 'owner-video-file-id')

    async def test_explicit_rejection_pauses_without_retry(self):
        error = TelegramBadRequest(method=SendMessage(chat_id=-100123,text='x'), message='not enough rights')
        self.bot.send_photo.side_effect = error
        self.bot.send_message.side_effect = error
        pid = await store.enqueue(-100123, 'body', 'learn', int(time.time()))
        await service.deliver(self.bot, pid)
        self.assertEqual((await store.metrics(-100123))[0]['status'], 'failed')
        self.assertFalse((await store.channel())['enabled'])
        from bot.services import admin_data
        self.assertEqual((await admin_data.channel())['delivery']['mode'], 'rejected')

    async def test_channel_picker_is_owner_only(self):
        async with store.connection() as db:
            await db.execute('DELETE FROM editor_channel')
            await db.commit()
        message = SimpleNamespace(answer=AsyncMock())
        await dashboard(message)
        markup = message.answer.call_args.kwargs['reply_markup']
        request = markup.keyboard[0][0].request_chat
        self.assertTrue(request.chat_is_channel)
        self.assertTrue(request.chat_is_created)
        self.assertTrue(request.bot_administrator_rights.can_post_messages)

    async def test_foreign_channel_is_rejected(self):
        bot = SimpleNamespace(id=999, get_chat=AsyncMock(return_value=SimpleNamespace(id=-100123,type='channel',title='Other')),
                              get_chat_member=AsyncMock(return_value=SimpleNamespace(status='member')))
        message = SimpleNamespace(bot=bot, from_user=SimpleNamespace(id=123), answer=AsyncMock())
        await connect(message, '@other')
        self.assertIn('Не удалось', message.answer.call_args.args[0])

    def test_local_schedule_and_campaign_links(self):
        points = list(service.slots('Europe/Kyiv','10:00,18:00', datetime(2026,11,30,0,0,tzinfo=timezone.utc),days=1))
        self.assertEqual(datetime.fromtimestamp(points[0][0],timezone.utc).hour,8)
        self.assertEqual(service.validate_schedule('Europe/Kyiv','18:00,10:00'), '10:00,18:00')
        for clocks in ['25:00','1:00','12:60','01:00,02:00,03:00,04:00']:
            with self.assertRaises(ValueError): service.validate_schedule('Europe/Kyiv',clocks)
        self.assertIn('start=bbch_123', service.keyboard(123).inline_keyboard[0][0].url)
        self.assertIn('симуляция', render(ARTICLES[0]))
        self.assertNotIn('<pre>', render(ARTICLES[0]))

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'editor.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
