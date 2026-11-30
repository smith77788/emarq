"""Autopilot stages 4–5: personal goal of the week, and weekly results in chat leagues."""
import os
import subprocess
import sys
from pathlib import Path


def test_challenge_and_chats_contract(tmp_path):
    script = r'''
import asyncio, unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
from bot.db.database import init_db
from bot.league import store as lg
from bot.floor import store as hall_store
from bot.inline_menu import store as istore
from bot.autopilot import core, retention, challenge, chats

def kyiv(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=core.KYIV).timestamp()

MON = kyiv(2026, 11, 30, 12, 0)            # Monday; the previous week is 2026-W48
THU = kyiv(2026, 12, 3, 12, 0)

async def calls(tg, at, wins, losses):
    async with core.connection() as db:
        for i in range(wins + losses):
            await db.execute("INSERT INTO league_pred(tg_id,week,day,pair_id,symbol,direction,entry,created_at,"
                             "resolve_at,status) VALUES(?,?,?,?,?,?,?,?,?,?)",
                             (tg, lg.week_key(at), lg.day_key(at), "7", "EUR/USD", "up", "1.1", int(at) - i,
                              int(at) + 60, "win" if i < wins else "loss"))
        await db.commit()

async def lead(tg, tokens=100):
    async with core.connection() as db:
        await db.execute("INSERT INTO leads(tg_id,tokens,created_at,updated_at) VALUES(?,?,0,0)", (tg, tokens))
        await db.commit()

async def tokens(tg):
    async with core.connection() as db:
        return (await (await db.execute("SELECT tokens FROM leads WHERE tg_id=?", (tg,))).fetchone())[0]

def bot():
    return SimpleNamespace(send_message=AsyncMock(), me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))

class Stage45(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.admin_tg_ids = "1"
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db(); await lg.init(); await hall_store.init(); await istore.init()
        core.reset(); await core.init()
        for m in (retention, challenge, chats):
            await m.init()
        self.bot = bot(); core.S.bot = self.bot

    async def test_goal_is_built_from_own_last_week(self):
        self.assertEqual(challenge.design({"calls": 0, "wins": 0, "hall": 0}), ("calls", 5))
        self.assertEqual(challenge.design({"calls": 4, "wins": 2, "hall": 0}), ("calls", 7))
        self.assertEqual(challenge.design({"calls": 20, "wins": 11, "hall": 3}), ("wins", 13))
        self.assertEqual(challenge.design({"calls": 2, "wins": 1, "hall": 40}), ("hall", 48))
        await calls(10, MON - 4 * 86400, wins=8, losses=6)            # last week: 14 calls, 8 right
        ch = await challenge.ensure(10, MON)
        self.assertEqual((ch["kind"], ch["goal"], ch["reward"]), ("wins", 10, 30))
        again = await challenge.ensure(10, MON + 86400)               # fixed for the week
        self.assertEqual(again["created_at"], ch["created_at"])

    async def test_reached_goal_is_paid_once(self):
        await lead(20)
        await calls(20, MON - 4 * 86400, wins=1, losses=1)
        await challenge.ensure(20, MON)                                # calls goal: max(5, 2+3) = 5
        await calls(20, MON + 3600, wins=2, losses=1)
        self.assertEqual(await challenge.run_pass(self.bot, MON + 7200), 0)
        await calls(20, MON + 7000, wins=1, losses=1)
        self.assertEqual(await challenge.run_pass(self.bot, MON + 7200), 1)
        self.assertEqual(await tokens(20), 120)
        self.assertEqual(await challenge.run_pass(self.bot, MON + 7300), 0)
        self.assertFalse(await challenge.pay(await challenge.get(20, MON), MON + 7400))
        self.assertEqual(await tokens(20), 120)
        self.assertIn("+20 Минтов", self.bot.send_message.await_args.args[1])
        text, _ = await challenge.card(20, MON + 7500)
        self.assertIn("Выполнена", text)

    async def test_switch_off_pays_nothing(self):
        await lead(21)
        await challenge.ensure(21, MON)
        await calls(21, MON + 60, wins=3, losses=3)
        await core.toggle("challenge")
        self.assertEqual(await challenge.run_pass(self.bot, MON + 3600), 0)
        self.assertEqual(await tokens(21), 100)

    async def test_card_and_retention_nudges(self):
        await calls(30, MON + 60, wins=1, losses=0)                    # active this week, starter goal 5
        text, kb = await challenge.card(30, MON + 120)
        self.assertIn("1/5", text); self.assertIn("20 Минтов", text)
        self.assertEqual(kb.inline_keyboard[0][0].callback_data, "lg:home")
        await calls(30, THU - 600, wins=2, losses=0)                   # 3/5 by Thursday
        found = await retention.reasons(30, THU)
        self.assertEqual(found[0][0], "goal_close"); self.assertIn("осталось 2", found[0][1])
        await calls(31, MON - 5 * 86400, wins=1, losses=0)             # played last week, not yet this week
        self.assertEqual((await retention.reasons(31, MON + 3600))[0][0], "goal_new")

    async def test_chat_league_week_posts_once(self):
        await lg.remember_group(-500, "Traders"); await lg.remember_group(-600, "Silent")
        await lg.remember_group(-700, "Gone")
        for tg in (40, 41):
            await lg.join_group(-500, tg); await lg.join_group(-700, tg)
        await lg.remember_player(40, "Neo")
        await calls(40, MON - 4 * 86400, wins=3, losses=1)
        await calls(41, MON - 4 * 86400, wins=1, losses=2)
        self.assertEqual(await chats.run_pass(self.bot, kyiv(2026, 11, 30, 10, 0)), 0)   # before 11:00
        self.assertEqual(await chats.run_pass(self.bot, kyiv(2026, 12, 1, 12, 0)), 0)    # Tuesday
        from aiogram.exceptions import TelegramForbiddenError
        async def send(chat, text, **kw):
            if chat == -700:
                raise TelegramForbiddenError(method=None, message="bot was kicked")
        self.bot.send_message.side_effect = send
        self.assertEqual(await chats.run_pass(self.bot, MON), 1)
        call = next(c for c in self.bot.send_message.await_args_list if c.args[0] == -500)
        self.assertIn("Neo", call.args[1]); self.assertIn("2026-W48", call.args[1]); self.assertIn("#2", call.args[1])   # tie with -700, lower chat_id first
        self.assertEqual(call.kwargs["reply_markup"].inline_keyboard[0][1].switch_inline_query_current_chat, "зал")
        self.assertEqual(await chats.run_pass(self.bot, MON + 600), 0)                  # once a week
        self.assertEqual(self.bot.send_message.await_count, 2)                          # -500 sent, -700 refused
        async with core.connection() as db:
            off = await (await db.execute("SELECT chat_id FROM chat_autopost WHERE off=1")).fetchall()
        self.assertEqual([r[0] for r in off], [-700])

    async def test_chat_admin_quiet(self):
        await lg.remember_group(-800, "Club"); await lg.join_group(-800, 50)
        await calls(50, MON - 4 * 86400, wins=1, losses=0)
        def msg(text, status):
            b = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status=status)))
            return SimpleNamespace(text=text, bot=b, chat=SimpleNamespace(id=-800), from_user=SimpleNamespace(id=50),
                                   answer=AsyncMock())
        m = msg("/mint_quiet", "member"); await chats.cmd_quiet(m)
        self.assertIn("только админ", m.answer.await_args.args[0])
        m = msg("/mint_quiet@mint_test_bot", "administrator"); await chats.cmd_quiet(m)
        self.assertEqual(await chats.run_pass(self.bot, MON), 0)
        m = msg("/mint_loud", "creator"); await chats.cmd_quiet(m)
        self.assertEqual(await chats.run_pass(self.bot, MON), 1)

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'cc.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
