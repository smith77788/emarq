"""Диспетчер основы не встаёт из-за нашей ошибки (нет файла кружка, не собралась картинка резов),
а /pushdiag показывает владельцу, что с каждой рассылкой. Без настоящего Telegram."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_push_dispatch_resilience(tmp_path):
    script = r'''
import time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendMessage
from bot.config import settings
from bot.db import database as db
from bot.services import base_push_texts as bp, push_dispatch as pd, push_health, runtime_flags


def lead(tg, **kw):
    c = {"tg_id": tg, "lang": "ru", "country": "UA", "registered": True, "has_token": False, "tokens": 50,
         "wheel_last_at": 0, "wheel_flag": None, "silent_at": 1, "created": 0, "chan_n": 1,
         "base_last": "result", "base_day": None, "base_results": 0, "dep_idx": 0, "depositor": False,
         "joined": True, "unlocked": False, "promo_n": 0, "wu_level": 0, "last_push_at": 0, "last_act": 0}
    c.update(kw)
    return c


def fake_bot():
    msg = SimpleNamespace(video_note=None, photo=[SimpleNamespace(file_id="F")])
    return SimpleNamespace(send_message=AsyncMock(return_value=msg), send_video_note=AsyncMock(return_value=msg),
                           send_photo=AsyncMock(return_value=msg))


class Resilience(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        pd._pause_until = 0
        pd._render_broken_until = 0
        pd._render_alerted = False
        push_health.reset()
        await db.init_db()

    def patches(self, rows):
        return [patch.object(pd, "enabled", return_value=True),
                patch.object(db, "chain_active_ids", AsyncMock(return_value=set())),
                patch.object(db, "stuck_active_ids", AsyncMock(return_value=set())),
                patch.object(db, "base_candidates", AsyncMock(return_value=rows)),
                patch.object(db, "set_lead_fields", AsyncMock()),
                patch.object(db, "set_base", AsyncMock()),
                patch.object(db, "note_push", AsyncMock()),
                patch.object(pd, "is_due", return_value=True)]

    async def run_tick(self, bot, rows, extra=()):
        ps = self.patches(rows) + list(extra)
        for p in ps:
            p.start()
        try:
            return await runtime_flags.guarded(pd._tick, bot)
        finally:
            for p in ps:
                p.stop()

    async def test_missing_promo_video_sends_text_and_marks_promo(self):
        bot = fake_bot()
        gone = [("note1", Path("/nonexistent/note_1.mp4"))]
        with patch.object(bp, "PROMOS", gone), patch.object(bp, "_FID_FILE", Path("/nonexistent/fid.json")):
            ok = await bp.send(bot, 7, "note1", "ru", state="reg")
        self.assertTrue(ok)
        bot.send_video_note.assert_not_awaited()
        bot.send_message.assert_awaited_once()

    async def test_local_errors_do_not_pause_dispatcher(self):
        # было: 5 «наших» ошибок подряд → пауза всего диспетчера на 10 минут, лид №6 не получал ничего
        bot = fake_bot()
        rows = [lead(i) for i in range(1, 8)]
        calls = []

        async def deliver(_bot, c, kind, *_a):
            calls.append((c["tg_id"], kind))
            if c["tg_id"] < 7:
                raise FileNotFoundError("note_1.mp4")
            return True

        sent = await self.run_tick(bot, rows, [patch.object(pd, "_deliver", deliver)])
        self.assertEqual(sent, 1)
        self.assertEqual(len(calls), 7)
        self.assertEqual(pd._pause_until, 0)
        st = push_health.snapshot()["push_dispatch"]
        self.assertEqual(st.last_sent, 1)
        self.assertIn("FileNotFoundError", st.last_error)

    async def test_telegram_outage_still_pauses(self):
        bot = fake_bot()
        rows = [lead(i) for i in range(1, 8)]

        async def deliver(*_a):
            raise TelegramNetworkError(method=SendMessage(chat_id=1, text="x"), message="502")

        sent = await self.run_tick(bot, rows, [patch.object(pd, "_deliver", deliver)])
        self.assertEqual(sent, 0)
        self.assertGreater(pd._pause_until, time.time())
        self.assertIn("пауза", push_health.snapshot()["push_dispatch"].notes["breaker"])

    async def test_result_render_failure_falls_back_to_onetime(self):
        bot = fake_bot()
        rows = [lead(1, base_last="channel"), lead(2, base_last="channel")]
        kinds = []
        real = pd._deliver

        async def deliver(b, c, kind, *a):
            kinds.append((c["tg_id"], kind))
            if kind == "promo":
                return True
            return await real(b, c, kind, *a)

        def boom(*_a, **_k):
            raise RuntimeError("Executable doesn't exist at /root/.cache/ms-playwright/chromium")

        with patch("bot.services.result_shot_mobile.render", boom):
            sent = await self.run_tick(bot, rows, [patch.object(pd, "_deliver", deliver)])
        self.assertEqual(sent, 2)
        # лид 1: рез не собрался → ему промо; лид 2: резы уже на паузе → сразу промо, Chromium не дёргаем
        self.assertEqual(kinds, [(1, "result"), (1, "promo"), (2, "promo")])
        self.assertGreater(pd.render_paused_until(), time.time())
        self.assertEqual(pd._pause_until, 0)

    async def test_render_failure_alerts_owner_once_and_recovery_once(self):
        from bot.autopilot import core
        bot = fake_bot()
        alert = AsyncMock(return_value=True)
        real = pd._deliver

        async def deliver(b, c, kind, *a):
            if kind == "promo":
                return True
            return await real(b, c, kind, *a)

        def boom(*_a, **_k):
            raise RuntimeError("Executable doesn't exist at <path>")

        try:
            with patch.object(core, "alert", alert), patch("bot.services.result_shot_mobile.render", boom):
                await self.run_tick(bot, [lead(1, base_last="channel")], [patch.object(pd, "_deliver", deliver)])
                pd._render_broken_until = 0        # пауза прошла, а Chromium так и нет
                await self.run_tick(bot, [lead(2, base_last="channel")], [patch.object(pd, "_deliver", deliver)])
            self.assertEqual(alert.await_count, 1)          # одно оповещение на поломку, а не на каждую паузу
            key, text = alert.await_args.args
            self.assertEqual(key, "render-broken")
            self.assertIn("&lt;path&gt;", text)              # текст исключения экранирован для HTML
            self.assertIn("/pushdiag", text)

            pd._render_broken_until = 0
            pd._result_cache.clear()
            ok = lambda img, **_k: (img, "EUR/USD", 3, 12)   # noqa: E731
            with patch.object(core, "alert", alert), patch("bot.services.result_shot_mobile.render", ok), \
                    patch("bot.services.result_push_texts.caption", return_value="cap"):
                sent = await self.run_tick(bot, [lead(3, base_last="channel")], [patch.object(pd, "_deliver", deliver)])
            self.assertEqual(sent, 1)
            self.assertEqual(alert.await_count, 2)
            self.assertEqual(alert.await_args.args[0], "render-ok")
            self.assertFalse(pd._render_alerted)
        finally:
            pd._result_cache.clear()           # удачный кадр не должен перейти в другие тесты

    def test_pick_without_results(self):
        c = lead(1, base_last="channel")
        self.assertEqual(pd.pick(c, "2026-12-22", 10**10, 3600, 5), "result")
        self.assertEqual(pd.pick(c, "2026-12-22", 10**10, 3600, 5, allow_result=False), "promo")
        done = lead(1, base_last="channel", promo_n=1, silent_at=1)
        self.assertIsNone(pd.pick(done, "2026-12-22", 10**10, 3600, 5, allow_result=False))

    async def test_guarded_records_errors_and_halt(self):
        async def tick(_bot):
            raise ValueError("boom")
        tick.__module__ = "bot.services.warm_push"
        with self.assertRaises(ValueError):
            await runtime_flags.guarded(tick, None)
        self.assertIn("ValueError: boom", push_health.snapshot()["warm_push"].last_error)
        runtime_flags._state[runtime_flags.HALT] = True
        try:
            self.assertEqual(await runtime_flags.guarded(tick, None), 0)
            self.assertEqual(push_health.snapshot()["warm_push"].notes["halted"], "стоп-кран")
        finally:
            runtime_flags._state[runtime_flags.HALT] = False

    async def test_pushdiag_report(self):
        from bot.services import push_diag
        now = int(time.time())
        await db.note_push(555, "warm:A2")
        await db.note_push(556, "base:result")
        push_health.note_tick("push_dispatch", 0, now=now - 60)
        push_health.note_error("push_dispatch", "promo: FileNotFoundError: note_1.mp4", now=now - 30)
        with patch.object(pd, "enabled", return_value=True), patch.object(bp, "PROMOS", [("note1", Path("/nonexistent/n.mp4"))]), \
                patch.object(bp, "_FID_FILE", Path("/nonexistent/fid.json")):
            text = await push_diag.report(now=now, check_browser=False)
        self.assertIn("Пушей лидам за 24 ч: <b>2</b>", text)
        self.assertIn("note_1.mp4", text)
        self.assertIn("промо уходит только текстом", text)
        self.assertIn("Итоги дня (старый планировщик)", text)

    async def test_pushdiag_owner_only(self):
        from bot.services import push_diag
        from bot.autopilot import core
        msg = SimpleNamespace(from_user=SimpleNamespace(id=999), chat=SimpleNamespace(type="private", id=999),
                              answer=AsyncMock())
        with patch.object(core, "is_owner", AsyncMock(return_value=False)):
            await push_diag.cmd_pushdiag(msg)
        msg.answer.assert_not_awaited()
        with patch.object(core, "is_owner", AsyncMock(return_value=True)), \
                patch.object(push_diag, "report", AsyncMock(return_value="<b>ok</b>")):
            await push_diag.cmd_pushdiag(msg)
        self.assertEqual(msg.answer.await_count, 2)

unittest.main()
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'push.db'), 'ALLOW_OFFLINE_FEED': '1',
           'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True,
                            capture_output=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
