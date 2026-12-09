"""MINT autopilot: supervisor, load control, quote health, housekeeping, report, switches, panel."""
import os
import subprocess
import sys
from pathlib import Path


def test_autopilot_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
import bot.config as _cfg
_cfg.OWNER_TG_IDS = ()   # admin-count assertions below use only the test ADMIN_TG_IDS
from bot.db.database import init_db
from bot.league import store as lg, service
from bot.floor import store as hall_store, engine
from bot.inline_menu import store as istore, menu, quotes
from bot.autopilot import core, handlers

PAIRS = [{"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0, "payout": 92,
          "min_timeframe": 5, "max_timeframe": 3600}]

class FakeApi:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self): return PAIRS
    async def chart(self, asset_id, interval="5s", limit=60, start_time=None):
        now = int(time.time()); now -= now % 5
        return [[(now - 5 * i) * 1000, "1.1", "1.1", "1.1", "1.1"] for i in range(limit, 0, -1)]

async def fake_api(): return FakeApi()
service._api = fake_api

class Autopilot(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.admin_tg_ids = "1,2"
        settings.webapp_base = "https://mint.example"
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db(); await lg.init(); await hall_store.init(); await istore.init()
        core.reset(); await core.init()
        self.bot = SimpleNamespace(send_message=AsyncMock(), edit_message_text=AsyncMock(),
                                   me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))
        core.S.bot = self.bot
        menu._pairs_cache = (0.0, []); quotes._cache.clear(); engine._pairs, engine._feed = (0.0, []), {}

    async def asyncTearDown(self):
        for svc in core.S.services.values():
            if svc.task and not svc.task.done():
                svc.task.cancel()

    async def test_switches_persist(self):
        self.assertTrue(core.enabled("hall")); self.assertEqual(core.configured_cap(), 200)
        self.assertFalse(await core.toggle("hall", who=1))
        await core.set_setting("hall_cap", "120")
        core.reset(); await core.init()
        self.assertFalse(core.enabled("hall")); self.assertEqual(core.configured_cap(), 120)
        with self.assertRaises(KeyError):
            await core.set_setting("rm_rf", "1")
        self.assertIn("hall → 0 (admin 1)", [e["text"] for e in await core.events(5)])

    async def test_crashed_service_restarts_with_backoff_and_alerts(self):
        runs = []
        async def crashy():
            runs.append(1)
            raise RuntimeError("boom")
        core.register("crashy", crashy, period=1)
        t = 1000.0
        await core.watch(t)                         # first start
        await asyncio.sleep(0)
        await core.watch(t + 1)                     # crashed → restart at once
        await asyncio.sleep(0)
        await core.watch(t + 2)                     # crashed again → backoff 5 s, not yet
        await asyncio.sleep(0)
        self.assertEqual(len(runs), 2)
        await core.watch(t + 8)
        await asyncio.sleep(0)
        self.assertEqual(len(runs), 3)
        await core.watch(t + 20)                    # 2 restarts so far → backoff 15 s from t+8
        await asyncio.sleep(0)
        self.assertEqual(len(runs), 3)
        await core.watch(t + 30)
        await asyncio.sleep(0)
        self.assertEqual(len(runs), 4)
        svc = core.S.services["crashy"]
        self.assertIn("RuntimeError: boom", svc.last_error)
        self.assertEqual(self.bot.send_message.await_count, 2)            # 3rd restart → both admins, once
        await core.watch(t + 400); await asyncio.sleep(0)
        self.assertEqual(self.bot.send_message.await_count, 2)            # cooldown

    async def test_hung_service_is_restarted_and_cancelled_is_not(self):
        starts = []
        async def sleeper():
            starts.append(1)
            await asyncio.sleep(3600)
        core.register("sleeper", sleeper, period=5)
        t = time.time()
        await core.watch(t); await asyncio.sleep(0)
        core.beat("sleeper", t + 50)
        await core.watch(t + 100); await asyncio.sleep(0)               # beat 50 s ago: fine
        self.assertEqual(len(starts), 1)
        await core.watch(t + 50 + core.MIN_HANG_S + 1); await asyncio.sleep(0)
        self.assertEqual(len(starts), 2)
        self.assertIn("завис", core.S.services["sleeper"].last_error)
        core.S.services["sleeper"].task.cancel(); await asyncio.sleep(0)
        await core.watch(t + 10000); await asyncio.sleep(0)
        self.assertEqual(len(starts), 2)                                   # shutdown is not a crash

    async def test_load_shedding_and_recovery(self):
        t = 5000.0
        for i in range(3):
            core.note_flood(1, t + i)
        await core.regulate(t + 3)
        self.assertEqual((core.live_cap(), core.pace()), (150, 1.5))
        self.assertEqual(self.bot.send_message.await_count, 2)
        await core.regulate(t + 10)                                        # not again within a minute
        self.assertEqual(core.live_cap(), 150)
        await core.regulate(t + 3 + core.CALM_S)
        self.assertEqual((core.live_cap(), core.pace()), (170, 1.0))
        for k in range(1, 4):
            await core.regulate(t + 3 + core.CALM_S * (k + 1))
        self.assertEqual(core.live_cap(), 200)

    async def test_quote_health_alerts_once_and_recovers(self):
        t = 9000.0
        core.note_quote(True, t)
        core.note_quote(False, t + 10)
        core.note_quote(False, t + 100)
        await core.regulate(t + 200)
        self.assertEqual(self.bot.send_message.await_count, 0)
        await core.regulate(t + 10 + core.QUOTE_ALERT_S)
        await core.regulate(t + 20 + core.QUOTE_ALERT_S)
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertIn("недоступны", self.bot.send_message.await_args.args[1])
        core.note_quote(True, t + 1000)
        await core.regulate(t + 1001)
        self.assertIn("снова идут", self.bot.send_message.await_args.args[1])

    async def test_housekeeping_and_report(self):
        now = time.time()
        old_slot, new_slot = int((now - 20 * 86400) // 90), int(now // 90)
        await hall_store.vote("t1", old_slot, 1, "up", now=now)
        await hall_store.vote("t1", new_slot, 1, "up", now=now)
        await hall_store.draft("old", "x", 1, "ru", now=now - 10 * 86400)
        await istore.ai_place("7-1", "7", "EUR/USD", "up", "1.1", 50, now=now - 40 * 86400)
        await istore.ai_place("7-2", "7", "EUR/USD", "up", "1.1", 50, now=now)
        removed = await core.housekeeping(now)
        self.assertEqual(removed["hall_vote"], 1); self.assertEqual(removed["inline_ai"], 1)
        self.assertEqual(await hall_store.tally("t1", new_slot), (1, 0))
        self.assertIsNotNone(await istore.ai_get("7-2"))
        text = await core.report(now)
        self.assertIn("Автопилот MINT · отчёт", text); self.assertIn("Лимит залов сейчас: 200", text)

    async def test_engine_obeys_cap_and_switch(self):
        now = time.time()
        for i in range(3):
            await hall_store.draft(f"h{i}", f"H{i}", 1, "ru", now=now)
            await hall_store.bind(f"h{i}", f"chat{i}", f"inl{i}", now=now)
            await hall_store.set_status(f"h{i}", "live", now=now + i)
        core.S.settings["hall_cap"] = "2"; core.S.shed = 1.0
        core.CAP_MIN, old_min = 1, core.CAP_MIN
        try:
            await engine.tick(self.bot, now + 1)
            self.assertEqual([(await hall_store.get(f"h{i}"))["status"] for i in range(3)], ["live", "live", "idle"])
            await core.toggle("hall")
            await engine.tick(self.bot, now + 2)
            self.assertEqual(await hall_store.count_live(), 0)
            from bot.floor import handlers as fh
            await hall_store.draft("h9", "H9", 1, "ru", now=now)
            c = SimpleNamespace(data="fl:go:h9", chat_instance="c9", inline_message_id="i9", answer=AsyncMock(),
                                bot=self.bot, from_user=SimpleNamespace(id=1, language_code="ru"))
            await fh.cb_start(c)
            self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        finally:
            core.CAP_MIN = old_min

    async def test_inline_menu_respects_switches(self):
        x = menu.Ctx(tg_id=42, lang="ru", bot="mint_test_bot", img_base="https://mint.example")
        home, _ = await menu.build_results("", "", x)
        self.assertTrue(any(r.id.startswith("hall:") for r in home))
        for f in ("hall", "round", "ai_cards", "charts"):
            await core.toggle(f)
        home, _ = await menu.build_results("", "", x)
        self.assertFalse(any(r.id.startswith(("hall:", "round-")) for r in home))
        self.assertEqual((await menu.build_results("ии eur", "", x))[0], [])
        pair = next(r for r in (await menu.build_results("eur", "", x))[0] if r.id == "p:7")
        self.assertNotIn("inline-chart", pair.input_message_content.link_preview_options.url or "")
        self.assertIsNone(await menu.chart_jpeg("7", "1m", "ru", False))

    async def test_panel_is_admin_only(self):
        core.register("hall", lambda: asyncio.sleep(3600), period=5)
        await core.watch(); await asyncio.sleep(0)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=99), answer=AsyncMock())
        await handlers.cmd_autopilot(msg)
        msg.answer.assert_not_awaited()
        msg.from_user.id = 1
        await handlers.cmd_autopilot(msg)
        text = msg.answer.await_args.args[0]
        self.assertIn("🟢 hall", text)
        kb = msg.answer.await_args.kwargs["reply_markup"]
        self.assertEqual(kb.inline_keyboard[0][0].callback_data, "ap:t:hall")
        cbm = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
        for data in ("ap:t:hall", "ap:cap:+", "ap:clean"):
            await handlers.cb_autopilot(SimpleNamespace(data=data, from_user=SimpleNamespace(id=1), answer=AsyncMock(),
                                                       message=cbm))
        self.assertFalse(core.enabled("hall")); self.assertEqual(core.configured_cap(), 250)
        stranger = SimpleNamespace(data="ap:t:round", from_user=SimpleNamespace(id=99), answer=AsyncMock(), message=cbm)
        await handlers.cb_autopilot(stranger)
        self.assertTrue(core.enabled("round"))

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'ap.db'), 'MINT_EXTRAS_ENABLED': '1'}  # rounds/hall/AI contract
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
