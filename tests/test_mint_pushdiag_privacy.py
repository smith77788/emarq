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
