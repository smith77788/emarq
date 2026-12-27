"""The owner-only diagnostics handler never exports an unconfirmed report or raw exception."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_pushdiag_privacy(tmp_path):
    # MINT has its own ``bot`` package; run its actual handler in an isolated process.
    script = r'''
import os, socket, sqlite3, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
def deny_network(*_args, **_kwargs):
    raise AssertionError("external network denied")

socket.socket.connect = deny_network
socket.socket.connect_ex = deny_network
socket.create_connection = deny_network
socket.getaddrinfo = deny_network
from bot.autopilot import core
from bot.services import push_diag

SECRET = "SYNTHETIC_PRIVATE_DIAGNOSTIC_123"
UID = 900001


def message(chat_type="private", chat_id=UID):
    return SimpleNamespace(from_user=SimpleNamespace(id=UID),
                           chat=SimpleNamespace(type=chat_type, id=chat_id), answer=AsyncMock())


class DiagnosticPrivacy(unittest.IsolatedAsyncioTestCase):
    async def test_success(self):
        msg = message()
        with patch.object(core, "is_owner", AsyncMock(return_value=True)), \
                patch.object(push_diag, "report", AsyncMock(return_value="<b>synthetic report</b>")) as report:
            await push_diag.cmd_pushdiag(msg)
        report.assert_awaited_once()
        self.assertEqual(msg.answer.await_count, 2)
        self.assertIn("synthetic report", msg.answer.await_args_list[1].args[0])

    async def test_denied_sender_or_chat_does_not_build_report(self):
        for chat_type, chat_id, owner in [("private", UID, False), ("group", -1, True),
                                          ("private", UID + 1, True)]:
            with self.subTest(chat_type=chat_type, owner=owner, chat_id=chat_id):
                msg = message(chat_type, chat_id)
                with patch.object(core, "is_owner", AsyncMock(return_value=owner)), \
                        patch.object(push_diag, "report", AsyncMock(return_value=SECRET)) as report:
                    await push_diag.cmd_pushdiag(msg)
                report.assert_not_awaited()
                msg.answer.assert_not_awaited()

    async def test_report_failure_does_not_expose_exception_text(self):
        msg = message()
        with patch.object(core, "is_owner", AsyncMock(return_value=True)), \
                patch.object(push_diag, "report", AsyncMock(side_effect=RuntimeError(SECRET))), \
                self.assertLogs(push_diag.logger, "WARNING") as logs:
            await push_diag.cmd_pushdiag(msg)
        self.assertNotIn(SECRET, "\n".join(logs.output))
        self.assertEqual(msg.answer.await_count, 2)
        sent = msg.answer.await_args_list[1].args[0]
        self.assertIn("Диагностика не собралась", sent)
        self.assertNotIn(SECRET, sent)

    async def test_revoked_while_building_report(self):
        msg = message()
        entitled = True
        async def owner(_uid):
            return entitled
        async def report():
            nonlocal entitled
            entitled = False
            return SECRET
        with patch.object(core, "is_owner", owner), patch.object(push_diag, "report", report):
            await push_diag.cmd_pushdiag(msg)
        self.assertEqual(msg.answer.await_count, 1)
        self.assertNotIn(SECRET, msg.answer.await_args_list[0].args[0])

    async def test_current_database_owner_role_is_rechecked(self):
        msg = message()
        conn = sqlite3.connect(os.environ["DB_PATH"])
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS admin_role(tg_id INTEGER PRIMARY KEY, role TEXT NOT NULL)")
            conn.execute("INSERT INTO admin_role VALUES(?, 'owner')", (UID,))
            conn.commit()
            async def report():
                conn.execute("DELETE FROM admin_role WHERE tg_id=?", (UID,))
                conn.commit()
                return SECRET
            self.assertTrue(await core.is_owner(UID))
            with patch.object(push_diag, "report", report):
                await push_diag.cmd_pushdiag(msg)
            self.assertFalse(await core.is_owner(UID))
            self.assertEqual(msg.answer.await_count, 1)
            self.assertNotIn(SECRET, str(msg.answer.await_args_list))
        finally:
            conn.close()

    async def test_actual_dispatcher_rechecks_owner_after_ack(self):
        from aiogram import Bot, Dispatcher
        from aiogram.client.session.base import BaseSession
        from aiogram.methods import SendMessage
        from aiogram.types import Update

        conn = sqlite3.connect(os.environ["DB_PATH"])
        conn.execute("CREATE TABLE IF NOT EXISTS admin_role(tg_id INTEGER PRIMARY KEY, role TEXT NOT NULL)")
        ack = "Собираю диагностику рассылок, до минуты…"

        class FakeSession(BaseSession):
            def __init__(self):
                super().__init__()
                self.sent = []
                self.revoke_on_ack = False

            async def make_request(self, bot, method, timeout=None):
                if not isinstance(method, SendMessage):
                    raise AssertionError("unexpected fake transport request")
                self.sent.append((method.chat_id, method.text))
                if self.revoke_on_ack and method.text == ack:
                    conn.execute("DELETE FROM admin_role WHERE tg_id=?", (UID,))
                    conn.commit()
                return True

            async def close(self):
                pass

            async def stream_content(self, *_args, **_kwargs):
                if False:
                    yield b""
                raise AssertionError("unexpected fake content request")

        session = FakeSession()
        bot = Bot(token="123456789:synthetic-fixture-key-for-no-network", session=session)
        dispatcher = Dispatcher()
        dispatcher.include_router(push_diag.router)

        def grant():
            conn.execute("INSERT INTO admin_role VALUES(?, 'owner')", (UID,))
            conn.commit()

        def update():
            return Update.model_validate({
                "update_id": 1,
                "message": {
                    "message_id": 10, "date": 1800000000,
                    "chat": {"id": UID, "type": "private"},
                    "from": {"id": UID, "is_bot": False, "first_name": "Synthetic"},
                    "text": "/pushdiag",
                    "entities": [{"type": "bot_command", "offset": 0, "length": 9}],
                },
            })

        try:
            grant()
            valid = AsyncMock(return_value="<b>synthetic report</b>")
            with patch.object(push_diag, "report", valid):
                await dispatcher.feed_update(bot, update())
            self.assertEqual(session.sent, [(UID, ack), (UID, "<b>synthetic report</b>\n")])
            valid.assert_awaited_once()

            session.sent.clear()
            session.revoke_on_ack = True
            forbidden = AsyncMock(side_effect=RuntimeError(SECRET))
            with patch.object(push_diag, "report", forbidden):
                await dispatcher.feed_update(bot, update())
            self.assertFalse(await core.is_owner(UID))
            self.assertEqual(session.sent, [(UID, ack)])
            forbidden.assert_not_awaited()
        finally:
            conn.execute("DELETE FROM admin_role WHERE tg_id=?", (UID,))
            conn.commit()
            conn.close()
            await bot.session.close()

    async def test_revoked_report_failure_does_not_send_failure_response(self):
        msg = message()
        entitled = True

        async def owner(_uid):
            return entitled

        async def report():
            nonlocal entitled
            entitled = False
            raise RuntimeError(SECRET)

        with patch.object(core, "is_owner", owner), patch.object(push_diag, "report", report), \
                self.assertLogs(push_diag.logger, "WARNING") as logs:
            await push_diag.cmd_pushdiag(msg)
        self.assertEqual(msg.answer.await_count, 1)
        self.assertNotIn(SECRET, str(msg.answer.await_args_list))
        self.assertNotIn(SECRET, "\n".join(logs.output))

    async def test_revoked_between_report_chunks(self):
        msg = message()
        entitled = True
        async def owner(_uid):
            return entitled
        async def answer(text, **kwargs):
            nonlocal entitled
            if "first chunk" in text:
                entitled = False
        msg.answer.side_effect = answer
        text = "first chunk " + "a" * 3800 + "\n" + SECRET + "b" * 3800
        with patch.object(core, "is_owner", owner), patch.object(push_diag, "report", AsyncMock(return_value=text)):
            await push_diag.cmd_pushdiag(msg)
        self.assertEqual(msg.answer.await_count, 2)
        self.assertIn("first chunk", msg.answer.await_args_list[1].args[0])
        self.assertNotIn(SECRET, str(msg.answer.await_args_list))

    async def test_failed_recheck_is_not_authorization(self):
        msg = message()
        with patch.object(core, "is_owner", AsyncMock(side_effect=[True, RuntimeError(SECRET)])), \
                patch.object(push_diag, "report", AsyncMock(return_value=SECRET)), \
                self.assertLogs(push_diag.logger, "WARNING") as logs:
            await push_diag.cmd_pushdiag(msg)
        self.assertEqual(msg.answer.await_count, 1)
        self.assertNotIn(SECRET, str(msg.answer.await_args_list))
        self.assertNotIn(SECRET, "\n".join(logs.output))


unittest.main()
'''
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "mint"),
           "DB_PATH": str(tmp_path / "pushdiag.db"), "ALLOW_OFFLINE_FEED": "1",
           "TOKEN_ENCRYPTION_SECRET": Fernet.generate_key().decode()}
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
