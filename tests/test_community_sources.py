"""Autopilot stage 6: group welcome, channel-comment answers, traffic sources report."""
import os
import subprocess
import sys
from pathlib import Path


def test_community_and_sources_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
from bot.db.database import init_db
from bot.league import store as lg
from bot.floor import store as hall_store
from bot.inline_menu import store as istore
from bot.autopilot import core, community, sources, channel

CH = -1002543037021

def bot():
    return SimpleNamespace(send_message=AsyncMock(), me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))

def comment(b, tg, text, parent_chat=CH, thread=11):
    return SimpleNamespace(text=text, caption=None, chat=SimpleNamespace(id=-900),
                           from_user=SimpleNamespace(id=tg, is_bot=False), sender_chat=None,
                           reply_to_message=SimpleNamespace(sender_chat=SimpleNamespace(id=parent_chat), message_id=thread),
                           bot=b, reply=AsyncMock())

class Stage6(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.admin_tg_ids = "1"
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db(); await lg.init(); await hall_store.init(); await istore.init()
        settings.channel_id = str(CH)
        core.reset(); await core.init(); await community.init(); await channel.init()
        self.bot = bot(); core.S.bot = self.bot

    async def test_group_welcome_once(self):
        def ev(old, new):
            return SimpleNamespace(bot=self.bot, chat=SimpleNamespace(id=-300, title="Crypto <Club>"),
                                   old_chat_member=SimpleNamespace(status=old), new_chat_member=SimpleNamespace(status=new))
        await community.on_added(ev("left", "member"))
        self.bot.send_message.assert_awaited_once()
        args = self.bot.send_message.await_args
        self.assertEqual(args.args[0], -300); self.assertIn("&lt;Club&gt;", args.args[1])
        self.assertIn("@mint_test_bot зал", args.args[1]); self.assertIn("риском", args.args[1])
        self.assertEqual(args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data, "lg:join")
        await community.on_added(ev("member", "administrator"))        # promotion is not a new arrival
        await community.on_added(ev("left", "member"))                 # re-added within 30 days
        self.assertEqual(self.bot.send_message.await_count, 1)
        async with core.connection() as db:
            self.assertIsNotNone(await (await db.execute("SELECT 1 FROM league_group WHERE chat_id=-300")).fetchone())
        await core.toggle("welcome")
        self.assertFalse(await community.welcome(self.bot, -301, "X"))

    async def test_comment_answers_with_limits(self):
        self.assertEqual(community.topic_of("Это развод?"), "safe")
        self.assertEqual(community.topic_of("как вывести деньги"), "withdraw")
        self.assertEqual(community.topic_of("а демо есть?"), "demo")
        self.assertIsNone(community.topic_of("крутой пост 🔥"))
        m = comment(self.bot, 70, "Как вывести деньги?")
        self.assertEqual(await community.answer_comment(m, 1000.0), "withdraw")
        self.assertIn("Binodex", m.reply.await_args.args[0]); self.assertIn("риском", m.reply.await_args.args[0])
        again = comment(self.bot, 70, "а депозит какой?")
        self.assertIsNone(await community.answer_comment(again, 1100.0))           # one per person per hour
        self.assertEqual(await community.answer_comment(comment(self.bot, 70, "депозит?"), 4700.0), "deposit")
        self.assertIsNone(await community.answer_comment(comment(self.bot, 71, "вывод?", parent_chat=-555), 1000.0))
        self.assertIsNone(await community.answer_comment(comment(self.bot, 72, "огонь"), 1000.0))
        for tg in range(80, 90):                                                  # per-post cap
            await community.answer_comment(comment(self.bot, tg, "как начать?", thread=12), 2000.0)
        async with core.connection() as db:
            n = (await (await db.execute("SELECT COUNT(*) FROM comment_reply WHERE thread=12")).fetchone())[0]
        self.assertEqual(n, community.THREAD_MAX)
        await core.toggle("comments")
        self.assertIsNone(await community.answer_comment(comment(self.bot, 99, "демо?"), 9000.0))

    async def test_sources_report(self):
        now = time.time()
        async with core.connection() as db:
            rows = [(1001, "fb_ua", None, 5), (1002, "fb_ua", None, None), (1003, "channel", None, 6),
                    (1004, None, 1001, None), (1005, None, None, None), (1006, "old", None, None)]
            for tg, src, ref, bx in rows:
                created = now - (40 * 86400 if src == "old" else 3600)
                await db.execute("INSERT INTO leads(tg_id,src,ref_by,binodex_user_id,created_at,updated_at) "
                                 "VALUES(?,?,?,?,?,?)", (tg, src, ref, bx, int(created), int(created)))
            await db.execute("INSERT INTO postbacks(txid,tg_id,usd,event,created_at) VALUES('t1',1001,50,'ftd',?)", (int(now),))
            await db.execute("INSERT INTO postbacks(txid,tg_id,usd,event,created_at) VALUES('t2',1003,0,'reg',?)", (int(now),))
            await db.commit()
        got = {r["source"]: (r["new"], r["reg"], r["dep"]) for r in await sources.by_source(now - 86400, now + 1)}
        self.assertEqual(got, {"fb_ua": (2, 1, 1), "channel": (1, 1, 0), "__ref": (1, 0, 0), "__direct": (1, 0, 0)})
        text = await sources.section(now - 86400, now + 1, "за сутки")
        self.assertIn("🏷 fb_ua: 2 · рег 1 · деп 1", text); self.assertIn("📣 канал MINT: 1", text)
        self.assertIn("Всего: 5 · рег 2 (40%) · деп 1", text)
        self.assertIn("Откуда пришли игроки", await core.report(now + 86400))
        msg = SimpleNamespace(from_user=SimpleNamespace(id=5), answer=AsyncMock())
        await sources.cmd_sources(msg, SimpleNamespace(args="3"))
        msg.answer.assert_not_awaited()
        msg.from_user.id = 1
        await sources.cmd_sources(msg, SimpleNamespace(args="3"))
        self.assertIn("за 3 дн.", msg.answer.await_args.args[0])

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'cs.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
