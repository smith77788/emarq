"""Owner enrollment and RBAC are exercised in an isolated MINT interpreter."""
import os
import subprocess
import sys
from pathlib import Path


def test_admin_console_contract(tmp_path):
    script = r'''
import asyncio, hashlib, time, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
from bot.db.database import init_db
from bot.editor import store
from bot import admin_access as access
from bot.admin_console import action, entry, home, TITLE

class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pathlib import Path
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + '.db'))
        settings.admin_tg_ids = '100'
        self.code = 'owner-setup-code-test-012345678901'
        settings.admin_setup_hash = hashlib.sha256(self.code.encode()).hexdigest()
        settings.admin_setup_expires_at = int(time.time())+100
        await init_db()
        await store.init()
        await access.init()

    async def test_root_and_unprivileged(self):
        self.assertEqual(await access.role(100),'owner')
        self.assertFalse(await access.allowed(200))
        self.assertFalse(await access.enroll(200,'wrong'))
        self.assertFalse(await access.allowed(200))

    async def test_schema_backup_and_restart_preserve_roles(self):
        from pathlib import Path
        import sqlite3
        await access.enroll(201,self.code)
        await access.init()
        self.assertEqual(await access.role(201),'owner')
        path=Path(settings.db_path).parent/'backups'/'mint-before-admin-v1.db'
        self.assertTrue(path.exists())
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        async with store.connection() as db:
            self.assertEqual((await (await db.execute('PRAGMA user_version')).fetchone())[0],1)

    async def test_enrollment_command_is_not_dumped_as_emoji_reference(self):
        from bot.middleware.stale_buttons import CustomEmojiSniffer
        from aiogram.types import Message,User,Chat
        from datetime import datetime,timezone
        from unittest.mock import patch
        message=Message(message_id=1,date=datetime.now(timezone.utc),chat=Chat(id=100,type='private'),
                        from_user=User(id=100,is_bot=False,first_name='Owner'),text='/admin_setup '+self.code)
        handler=AsyncMock()
        with patch.object(CustomEmojiSniffer,'_dump') as dump:
            await CustomEmojiSniffer()(handler,message,{})
        dump.assert_not_called()
        handler.assert_awaited_once()

    async def test_single_use_atomic_enrollment(self):
        results = await asyncio.gather(access.enroll(201,self.code),access.enroll(202,self.code))
        self.assertEqual(sum(results),1)
        winner = 201 if results[0] else 202
        self.assertEqual(await access.role(winner),'owner')
        self.assertFalse(await access.enroll(203,self.code))

    async def test_enrolled_owner_can_write_link_drafts_without_spam_ban(self):
        from bot.services import antispam
        from aiogram.types import Message,User,Chat
        from datetime import datetime,timezone
        await access.enroll(201,self.code)
        message=Message(message_id=2,date=datetime.now(timezone.utc),chat=Chat(id=201,type='private'),
                        from_user=User(id=201,is_bot=False,first_name='Owner'),
                        text='New article with https://example.org/reference')
        handler=AsyncMock()
        await antispam.SpamGate()(handler,message,{})
        handler.assert_awaited_once()
        self.assertFalse(await antispam.ban(201,'auto:link'))
        await access.change_role(100,301,'editor')
        self.assertFalse(await antispam.ban(301,'auto:link'))

    async def test_expired_code_has_no_effect(self):
        settings.admin_setup_expires_at = int(time.time())-1
        self.assertFalse(await access.enroll(201,self.code))
        self.assertFalse(await access.allowed(201))

    async def test_editor_cannot_escalate_and_revocation_is_immediate(self):
        self.assertTrue(await access.change_role(100,300,'editor'))
        self.assertTrue(await access.allowed(300,'editor'))
        self.assertFalse(await access.allowed(300,'owner'))
        self.assertFalse(await access.change_role(300,301,'editor'))
        self.assertTrue(await access.change_role(100,300,'revoke'))
        self.assertFalse(await access.allowed(300))

    async def test_owners_cannot_be_removed_from_ui(self):
        self.assertFalse(await access.change_role(100,100,'revoke'))
        await access.enroll(200,self.code)
        self.assertFalse(await access.change_role(100,200,'revoke'))
        self.assertFalse(await access.change_role(200,100,'revoke'))

    async def test_forged_owner_callback_is_denied(self):
        await access.change_role(100,300,'editor')
        cb = SimpleNamespace(from_user=SimpleNamespace(id=300),data='ad:system',answer=AsyncMock(),message=SimpleNamespace(answer=AsyncMock()))
        await action(cb, SimpleNamespace(clear=AsyncMock()))
        self.assertIn('владельцу',cb.message.answer.call_args.args[0])
        cb.from_user.id=999
        cb.answer.reset_mock()
        await action(cb,SimpleNamespace(clear=AsyncMock()))
        self.assertEqual(cb.answer.call_args.args[0],'Нет доступа')

    async def test_entry_explains_invisible_access_without_leaking_owner(self):
        message=SimpleNamespace(from_user=SimpleNamespace(id=999), answer=AsyncMock())
        await entry(message,SimpleNamespace(clear=AsyncMock()))
        text=message.answer.call_args.args[0]
        self.assertIn('999',text)
        self.assertNotIn(self.code,text)
        self.assertNotIn('100',text)

    async def test_home_has_real_sections_and_persistent_button(self):
        message=SimpleNamespace(answer=AsyncMock())
        await home(message,100)
        markup = message.answer.call_args.kwargs['reply_markup']
        labels=[b.text for row in markup.inline_keyboard for b in row]
        for label in ['Пользователи','Доступы','Состояние системы','Расписание','Публикации','База материалов','Журнал действий']:
            self.assertIn(label,labels)
        bottom=message.answer.call_args_list[0].kwargs['reply_markup']
        self.assertEqual(bottom.keyboard[0][0].text,TITLE)

    async def test_cancel_survives_seed_and_restore_stays_draft(self):
        from bot.editor import service
        await store.attach(-100123,100,'BinoDex App')
        await service.seed()
        post=(await store.posts(-100123,100))[0]
        cb=SimpleNamespace(from_user=SimpleNamespace(id=100),data='ad:cancel:'+str(post['id']),answer=AsyncMock(),message=SimpleNamespace(answer=AsyncMock()))
        state=SimpleNamespace(clear=AsyncMock())
        await action(cb,state)
        await service.seed()
        from bot.admin_console import get_post
        self.assertEqual((await get_post(post['id']))['status'],'cancelled')
        cb.data='ad:restore:'+str(post['id'])
        await action(cb,state)
        await service.seed()
        self.assertEqual((await get_post(post['id']))['status'],'draft')

    async def test_reschedule_leaves_original_slot_suppressed(self):
        from bot.editor import service
        from bot.admin_console import get_post
        await store.attach(-100123,100,'BinoDex App')
        await service.seed()
        post=(await store.posts(-100123,100))[0]
        cb=SimpleNamespace(from_user=SimpleNamespace(id=100),data='ad:tomorrow:'+str(post['id']),answer=AsyncMock(),message=SimpleNamespace(answer=AsyncMock()))
        await action(cb,SimpleNamespace(clear=AsyncMock()))
        await service.seed()
        moved=await get_post(post['id'])
        self.assertGreater(moved['due_at'],post['due_at'])
        self.assertEqual(moved['status'],'queued')
        async with store.connection() as db:
            old=await (await db.execute('SELECT status,error FROM editor_post WHERE chat_id=? AND due_at=?',(-100123,post['due_at']))).fetchone()
        self.assertEqual(old['status'],'cancelled')
        self.assertEqual(old['error'],'operator_moved')

    def test_owner_code_is_redacted_by_existing_action_log(self):
        from bot.middleware.action_log import _redact,_classify
        text='/admin_setup '+self.code
        self.assertNotIn(self.code,_redact(text))
        kind, name=_classify(SimpleNamespace(text=text))
        self.assertEqual(name,'/admin_setup')

unittest.main()
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'mint'), 'DB_PATH':str(tmp_path/'admin.db')}
    result = subprocess.run([sys.executable,'-c',script],cwd=tmp_path,env=env,text=True,capture_output=True,timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
