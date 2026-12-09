"""Channel autoposts: off by default, our links only, real trades only (losses shown), no repeats."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_channel_autoposts_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
from bot.config import settings
from bot.db.database import init_db, _db_file
from bot.autopilot import core, channel
from bot.inline_menu import menu
from bot.services import channel_posts as cp, channel_results as res, trade_sync

def kyiv(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=res.KYIV).timestamp()

CH = -1002000000001

def mkbot():
    return SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=5)),
                           send_photo=AsyncMock(return_value=SimpleNamespace(message_id=6)))

async def add(tid, buid, amount, profit, open_ts, demo=0, asset=7):
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("INSERT INTO trades (id,buid,is_demo,amount,profit,payout,asset_id,action,open_ts,close_ts) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)", (tid, buid, demo, amount, profit, 92, asset, "up",
                                                         int(open_ts), int(open_ts) + 15))
        await db.commit()

class Autoposts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.bot_public_url = "https://t.me/our_bot"
        settings.partner_ref_url = "https://bdclick.app/smart/OURS"
        settings.channel_id = str(CH)
        settings.channel_posts_enabled = True
        settings.channel_posts_lang = "en"
        settings.channel_results_buids = ""
        settings.channel_results_demo = False
        await init_db(); core.reset(); await core.init(); await channel.init()
        trade_sync._ready = False; await trade_sync.ensure_table()
        await cp.init(); cp._failed.clear()
        menu._pairs_cache = (time.monotonic(), [{"id": 7, "symbol": "EURUSD"}])
        self.bot = mkbot()

    def test_off_by_default_in_config(self):
        from bot.config import Settings
        self.assertFalse(Settings().channel_posts_enabled)

    async def test_disabled_posts_nothing(self):
        settings.channel_posts_enabled = False
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 5)), [])
        self.bot.send_message.assert_not_awaited()

    async def test_morning_once_with_our_links(self):
        now = kyiv(2026, 12, 10, 10, 5)
        self.assertEqual(await cp.tick(self.bot, now), [("morning", "posted")])
        self.assertEqual(await cp.tick(self.bot, now + 60), [("morning", "duplicate")])
        self.bot.send_message.assert_awaited_once()
        args, kw = self.bot.send_message.await_args
        self.assertEqual(args[0], CH)
        urls = [b.url for row in kw["reply_markup"].inline_keyboard for b in row]
        self.assertEqual(urls, ["https://t.me/our_bot?start=channel", "https://bdclick.app/smart/OURS"])
        self.assertIn("risk", args[1].lower())
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 13, 0)), [])   # outside every window

    async def test_no_source_no_result_posts(self):
        await add(1, 555, 100, 92, kyiv(2026, 12, 10, 13, 0))
        out = await cp.tick(self.bot, kyiv(2026, 12, 10, 14, 5))
        self.assertEqual(out, [])
        self.bot.send_photo.assert_not_awaited()

    async def test_real_series_with_loss_and_recovery(self):
        settings.channel_results_buids = "555"
        t0 = kyiv(2026, 12, 10, 13, 0)
        await add(1, 555, 100, -100, t0)
        await add(2, 555, 200, 184, t0 + 60)
        await add(3, 999, 900, 828, t0 + 90)          # someone else's account: never shown
        out = await cp.tick(self.bot, kyiv(2026, 12, 10, 14, 5))
        self.assertEqual(out, [("series", "posted")])
        cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("first trade ❌ but recovery ✅", cap)
        self.assertIn("+$84", cap)
        self.assertIn("Losing trades: 1", cap)
        # the same series is not posted again at 20:00
        out = await cp.tick(self.bot, kyiv(2026, 12, 10, 20, 5))
        self.assertEqual(out, [("series", "skipped")])
        self.assertEqual(self.bot.send_photo.await_count, 1)

    async def test_day_stats_yesterday(self):
        settings.channel_results_buids = "555"
        settings.channel_posts_lang = "ru"
        await add(1, 555, 100, 92, kyiv(2026, 12, 9, 15, 0))
        await add(2, 555, 100, -100, kyiv(2026, 12, 9, 16, 0))
        out = await cp.tick(self.bot, kyiv(2026, 12, 10, 9, 35))
        self.assertEqual(out, [("daystats", "posted")])
        cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("Итог дня 09.12: −$8", cap)
        self.assertIn("в минус: 1", cap)

    async def test_failed_send_releases_slot(self):
        self.bot.send_message.side_effect = RuntimeError("chat not found")
        now = kyiv(2026, 12, 10, 10, 5)
        self.assertEqual(await cp.tick(self.bot, now), [("morning", "failed")])
        self.assertEqual(await cp.tick(self.bot, now + 60), [])            # retry backoff
        self.bot.send_message.side_effect = None
        self.assertEqual(await cp.tick(self.bot, now + cp.RETRY_S + 1), [("morning", "posted")])

unittest.main(argv=["x"], exit=True)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'cp.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    for k in ('CHANNEL_POSTS_ENABLED', 'CHANNEL_ID', 'COMMUNITY_URL'):
        env.pop(k, None)
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
