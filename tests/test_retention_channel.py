"""Autopilot stages 2–3: personal reasons to come back, and the channel on autopilot."""
import os
import subprocess
import sys
from pathlib import Path


def test_retention_and_channel_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
import bot.config as _cfg
_cfg.OWNER_TG_IDS = ()   # admin-count assertions below use only the test ADMIN_TG_IDS
from bot.db.database import init_db
from bot.league import store as lg, service
from bot.floor import store as hall_store
from bot.inline_menu import store as istore, menu, quotes
from bot.autopilot import core, handlers, retention, channel, challenge

PAIRS = [{"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0, "payout": 92,
          "min_timeframe": 5, "max_timeframe": 3600}]

class FakeApi:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self): return PAIRS
    async def chart(self, asset_id, interval="5s", limit=60, start_time=None):
        now = int(time.time()); now -= now % 60
        return [[(now - 60 * i) * 1000, "1.1", "1.1", "1.1", "1.1"] for i in range(limit, 0, -1)]

async def fake_api(): return FakeApi()
service._api = fake_api

def kyiv(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=core.KYIV).timestamp()

NOON = kyiv(2026, 11, 25, 12, 30)          # Wednesday
CH = -1002543037021

def bot():
    return SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=5)),
                           me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))

def sent_to(b, chat):
    return [c for c in b.send_message.await_args_list if c.args[0] == chat]

class Stage23(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.admin_tg_ids = "1,2"
        settings.webapp_base = "https://mint.example"
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db(); await lg.init(); await hall_store.init(); await istore.init()
        settings.channel_id = str(CH); settings.community_url = ""   # наш канал задан в переменных
        core.reset(); await core.init(); await retention.init(); await channel.init(); await challenge.init()
        channel._failed.clear()
        self.bot = bot(); core.S.bot = self.bot
        menu._pairs_cache = (0.0, []); quotes._cache.clear()

    async def _beat_ai_yesterday(self, tg):
        call = await istore.ai_place("7-x", "7", "EUR/USD", "up", "1.1", 50, now=NOON - 86400)
        await istore.vote(call["id"], tg, "against")
        await istore.ai_settle(call["id"], "loss", "1.0")

    async def test_defaults_and_switches(self):
        self.assertEqual(core.S.settings["channel_id"], "")              # no hard-coded foreign channel
        self.assertEqual(channel.channel_source(), "CHANNEL_ID")
        self.assertTrue(core.enabled("retention")); self.assertTrue(core.enabled("channel"))
        self.assertEqual(channel.channel_id(), CH)

    async def test_rematch_reason_with_all_limits(self):
        await self._beat_ai_yesterday(500)
        self.assertEqual(await retention.active_players(NOON), [500])
        self.assertEqual(await retention.run_pass(self.bot, kyiv(2026, 11, 25, 23)), 0)   # quiet hours
        self.assertEqual(await retention.run_pass(self.bot, NOON), 1)
        args = self.bot.send_message.await_args
        self.assertEqual(args.args[0], 500); self.assertIn("MINT AI", args.args[1])
        kb = args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(kb[-1][0].callback_data, "rt:off")
        for t in (NOON + 600, NOON + 3600 * 5):                    # one message a day at most
            self.assertEqual(await retention.run_pass(self.bot, t), 0)
        async with core.connection() as db:
            log = await (await db.execute("SELECT kind FROM push_log WHERE tg_id=500")).fetchall()
        self.assertEqual([r[0] for r in log], ["retention:rematch"])          # one push ledger

    async def test_optout_switch_and_funnel_gap(self):
        await self._beat_ai_yesterday(501)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=501), answer=AsyncMock())
        await retention.cb_off(cb)
        self.assertEqual(await retention.run_pass(self.bot, NOON), 0)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=501), answer=AsyncMock())
        await retention.cmd_notify(msg)
        await core.toggle("retention")
        self.assertEqual(await retention.run_pass(self.bot, NOON), 0)          # switched off
        await core.toggle("retention")
        async with core.connection() as db:                                    # funnel pushed 1 h ago
            await db.execute("INSERT INTO leads(tg_id, last_push_at, created_at, updated_at) VALUES(501, ?, ?, ?)", (int(NOON - 3600), int(NOON - 86400), int(NOON - 86400)))
            await db.commit()
        self.assertEqual(await retention.run_pass(self.bot, NOON), 0)
        self.assertEqual(await retention.run_pass(self.bot, NOON + 4 * 3600), 1)

    async def test_blocked_bot_is_opt_out(self):
        from aiogram.exceptions import TelegramForbiddenError
        await self._beat_ai_yesterday(502)
        self.bot.send_message.side_effect = TelegramForbiddenError(method=None, message="blocked")
        self.assertEqual(await retention.run_pass(self.bot, NOON), 0)
        self.bot.send_message.side_effect = None
        self.assertEqual(await retention.run_pass(self.bot, NOON + 86400 * 2), 0)
        self.bot.send_message.assert_awaited_once()

    async def test_near_top_reason(self):
        week, day = lg.week_key(NOON), lg.day_key(NOON)
        async with core.connection() as db:
            for tg in range(1, 12):
                for k in range(5 if tg <= 10 else 3):
                    await db.execute("INSERT INTO league_pred(tg_id,week,day,pair_id,symbol,direction,entry,"
                                     "created_at,resolve_at,status) VALUES(?,?,?,?,?,?,?,?,?,'win')",
                                     (tg, week, day, "7", "EUR/USD", "up", "1.1", int(NOON - 3600 - k), int(NOON - 3000)))
            await db.commit()
        found = await retention.reasons(11, NOON)
        self.assertEqual(found[0][0], "near_top"); self.assertIn("<b>3</b>", found[0][1])
        self.assertIn("#11", found[0][1])
        self.assertEqual([k for k, *_ in await retention.reasons(3, NOON)], [])

    async def test_channel_schedule_and_dedupe(self):
        self.assertIsNone(channel.due("evening", kyiv(2026, 11, 25, 18, 59)))
        self.assertEqual(channel.due("evening", kyiv(2026, 11, 25, 19, 5)), "2026-11-25")
        self.assertIsNone(channel.due("evening", kyiv(2026, 11, 25, 22, 30)))          # window closed
        self.assertEqual(channel.due("weekly", kyiv(2026, 11, 30, 10, 31)), "2026-11-30")  # Monday
        self.assertIsNone(channel.due("weekly", kyiv(2026, 12, 1, 10, 31)))
        t = kyiv(2026, 11, 25, 19, 5)
        self.assertEqual(await channel.tick(self.bot, t), [("evening", "posted")])
        call = sent_to(self.bot, CH)[0]
        self.assertIn("Живого зала", call.args[1]); self.assertIn("риском", call.args[1])
        self.assertIn("?startgroup=league", call.kwargs["reply_markup"].inline_keyboard[0][0].url)
        self.assertEqual(await channel.tick(self.bot, t + 60), [("evening", "duplicate")])
        self.assertEqual(len(sent_to(self.bot, CH)), 1)
        self.assertEqual((await channel.posted())[0]["message_id"], 5)

    async def test_channel_failure_alerts_and_retries(self):
        async def send(chat, text, **kw):
            if chat == CH:
                raise RuntimeError("chat not found")
            return SimpleNamespace(message_id=1)
        self.bot.send_message.side_effect = send
        t = kyiv(2026, 11, 25, 19, 1)
        self.assertEqual(await channel.tick(self.bot, t), [("evening", "failed")])
        admins = [c.args[0] for c in self.bot.send_message.await_args_list if c.args[0] != CH]
        self.assertEqual(admins, [1, 2])
        self.assertEqual(await channel.tick(self.bot, t + 60), [])                      # waits RETRY_S
        self.bot.send_message.side_effect = None
        self.assertEqual(await channel.tick(self.bot, t + channel.RETRY_S + 1), [("evening", "posted")])

    async def test_weekly_skips_empty_and_reports_real(self):
        mon = kyiv(2026, 11, 30, 10, 35)
        self.assertEqual(await channel.publish("weekly", self.bot, mon, "a"), "skipped")
        self.assertEqual(sent_to(self.bot, CH), [])
        week = lg.week_key(mon - 3 * 86400)
        async with core.connection() as db:
            await db.execute("INSERT INTO league_player(tg_id,name,updated_at) VALUES(9,'Neo',0)")
            await db.execute("INSERT INTO league_pred(tg_id,week,day,pair_id,symbol,direction,entry,created_at,"
                             "resolve_at,status) VALUES(9,?,?,?,?,?,?,?,?,'win')",
                             (week, "2026-11-27", "7", "EUR/USD", "up", "1.1", 1, 2))
            await db.commit()
        self.assertEqual(await channel.publish("weekly", self.bot, mon, "b"), "posted")
        text = sent_to(self.bot, CH)[0].args[1]
        self.assertIn(week, text); self.assertIn("Neo", text); self.assertIn("приз 100", text)

    async def test_channel_posts_carry_only_url_buttons(self):
        # Telegram rejects switch_inline_query buttons in channel posts (seen live on 2026-12-01).
        week = lg.week_key(kyiv(2026, 11, 30, 10, 35) - 3 * 86400)
        async with core.connection() as db:
            await db.execute("INSERT INTO league_pred(tg_id,week,day,pair_id,symbol,direction,entry,created_at,"
                             "resolve_at,status) VALUES(9,?,?,?,?,?,?,?,?,'win')",
                             (week, "2026-11-27", "7", "EUR/USD", "up", "1.1", 1, 2))
            await db.commit()
        for kind, t in (("digest", NOON), ("evening", kyiv(2026, 11, 25, 19, 5)), ("weekly", kyiv(2026, 11, 30, 10, 35))):
            text, kb, _ = await channel.build(kind, self.bot, t)
            buttons = [b for row in kb.inline_keyboard for b in row]
            self.assertTrue(buttons)
            for b in buttons:
                self.assertTrue(b.url and b.url.startswith("https://t.me/mint_test_bot?"), (kind, b))
                self.assertIsNone(b.switch_inline_query); self.assertIsNone(b.callback_data)

    async def test_alert_hint_matches_the_error(self):
        from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
        self.assertIn("в самом посте", channel._hint(TelegramBadRequest(method=None, message="can't use switch_inline_query button")))
        self.assertIn("админ канала", channel._hint(TelegramForbiddenError(method=None, message="bot is not a member")))
        self.assertIn("админ канала", channel._hint(TelegramBadRequest(method=None, message="Bad Request: chat not found")))
        self.assertIn("временный", channel._hint(OSError("timeout")))

    async def test_digest_and_switch_off(self):
        self.assertEqual(await channel.publish("digest", self.bot, NOON), "posted")
        self.assertIn("EUR/USD", sent_to(self.bot, CH)[0].args[1])
        await core.toggle("channel")
        self.assertEqual(await channel.tick(self.bot, kyiv(2026, 11, 25, 19, 5)), [("evening", "off")])

    async def test_channel_resolution_order(self):
        settings.channel_id = ""; settings.community_url = "https://t.me/+private_invite"
        self.assertIsNone(channel.channel_id())                          # invite links can't be posted to
        settings.community_url = "https://t.me/our_news"
        self.assertEqual(channel.channel_id(), "@our_news")
        self.assertEqual(channel.channel_source(), "COMMUNITY_URL")
        from bot.editor import store as editor
        await editor.init(); await editor.attach(-100555, 1, "BinoDex App")
        await channel.refresh_editor_channel()
        self.assertEqual(channel.channel_id(), -100555)                  # connected via /channel
        settings.channel_id = "@env_channel"
        self.assertEqual(channel.channel_id(), "@env_channel")
        self.assertEqual(await channel.publish("digest", self.bot, NOON), "posted")
        self.assertEqual(len(sent_to(self.bot, "@env_channel")), 1)
        self.assertTrue(channel.is_our_channel(SimpleNamespace(id=-1, username="Env_Channel")))
        await core.set_setting("channel_id", "-100777")
        self.assertEqual(channel.channel_id(), -100777)                  # /apchannel wins
        msg = SimpleNamespace(from_user=SimpleNamespace(id=1), text="/apchannel reset", answer=AsyncMock())
        await handlers.cmd_channel(msg)
        self.assertEqual(channel.channel_id(), "@env_channel")

    async def test_panel_channel_controls(self):
        msg = SimpleNamespace(from_user=SimpleNamespace(id=99), text="/apchannel -100777", answer=AsyncMock())
        await handlers.cmd_channel(msg)
        msg.answer.assert_not_awaited(); self.assertEqual(channel.channel_id(), CH)
        msg.from_user.id = 1
        await handlers.cmd_channel(msg)
        self.assertEqual(channel.channel_id(), -100777)
        text, kb = await handlers.panel()
        self.assertIn("-100777", text)
        datas = [b.callback_data for row in kb.inline_keyboard for b in row]
        self.assertIn("ap:t:retention", datas); self.assertIn("ap:t:channel", datas); self.assertIn("ap:ch", datas)
        cbm = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
        c = SimpleNamespace(data="ap:ch", from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=cbm, bot=self.bot)
        await handlers.cb_autopilot(c)
        self.assertEqual(len(sent_to(self.bot, -100777)), 1)
        self.assertIn("опубликован", c.answer.await_args.args[0])

    async def test_enrolled_owner_runs_the_panel_and_gets_alerts(self):
        msg = SimpleNamespace(from_user=SimpleNamespace(id=777), answer=AsyncMock())
        await handlers.cmd_autopilot(msg)
        msg.answer.assert_not_awaited()
        async with core.connection() as db:          # owner enrolled with the setup code, not in ADMIN_TG_IDS
            await db.execute("CREATE TABLE IF NOT EXISTS admin_role(tg_id INTEGER PRIMARY KEY, role TEXT NOT NULL, "
                             "granted_by INTEGER NOT NULL, created_at INTEGER NOT NULL)")
            await db.execute("INSERT INTO admin_role VALUES(777,'owner',777,0), (778,'editor',777,0)")
            await db.commit()
        await handlers.cmd_autopilot(msg)
        msg.answer.assert_awaited_once()
        self.assertEqual(await core.owners(), [1, 2, 777])
        await core.alert("x", "test", 1.0)
        self.assertEqual([c.args[0] for c in self.bot.send_message.await_args_list], [1, 2, 777])

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'rc.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
