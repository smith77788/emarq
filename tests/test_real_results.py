"""Channel/push results come only from real synced trades: losses shown, nothing generated."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_real_results_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from cryptography.fernet import Fernet
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
import bot.config as _cfg
_cfg.OWNER_TG_IDS = ()
from bot.db.database import init_db, _db_file
from bot.inline_menu import menu
from bot.autopilot import core, channel, handlers, results
from bot.services import trade_sync, push_dispatch
import aiosqlite

def kyiv(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=core.KYIV).timestamp()

EVE = kyiv(2026, 11, 25, 20, 5)
MORNING = kyiv(2026, 11, 26, 9, 35)
CH = -1002543037021

def bot():
    return SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=5)),
                           send_photo=AsyncMock(return_value=SimpleNamespace(message_id=6, photo=[SimpleNamespace(file_id="F")])),
                           me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))

async def add(tid, buid, amount, profit, open_ts, demo=0, asset=7, action="up"):
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("INSERT INTO trades (id,buid,is_demo,amount,profit,payout,asset_id,action,open_ts,close_ts) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)", (tid, buid, demo, amount, profit, 95, asset, action,
                                                         int(open_ts), int(open_ts) + 15))
        await db.commit()

def photo(out):
    return [x for x in out if x[0] in channel.PHOTO_KINDS]

class Results(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.admin_tg_ids = "1"
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db(); core.reset(); await core.init(); await channel.init()
        trade_sync._ready = False; await trade_sync.ensure_table()
        channel._failed.clear(); push_dispatch._result_cache.clear()
        menu._pairs_cache = (time.monotonic(), [{"id": 7, "symbol": "EURAUD", "is_otc": True}])
        self.bot = bot(); core.S.bot = self.bot
        base = kyiv(2026, 11, 25, 19, 0)
        await add(1, 500, 300, 285, base - 3 * 3600, asset=9)              # older, other asset
        await add(2, 500, 300, -300, base)                                   # loss inside the series
        await add(3, 500, 300, 285, base + 20, action="down")
        await add(4, 500, 300, 285, base + 40)
        await add(5, 999, 300, 285, base + 60)                               # not the named account
        await add(6, 500, 300, 285, base + 80, demo=1)                       # demo, not shown on real

    async def test_nothing_without_named_account(self):
        self.assertFalse(results.configured())
        self.assertIsNone(await results.series(EVE))
        self.assertEqual(photo(await channel.tick(self.bot, EVE)), [])              # photo kinds not scheduled
        self.bot.send_photo.assert_not_awaited()

    async def test_series_is_real_and_keeps_losses(self):
        msg = SimpleNamespace(from_user=SimpleNamespace(id=1), text="/apresults 500", answer=AsyncMock())
        await handlers.cmd_results(msg)
        self.assertEqual(results.source_buids(), [500])
        s = await results.series(EVE)
        self.assertEqual([t.id for t in s.trades], [2, 3, 4])
        self.assertEqual((s.wins, s.losses, s.net, s.volume), (2, 1, Decimal("270.00"), Decimal("900.00")))
        self.assertEqual(s.asset, "EUR/AUD OTC")
        cap = results.series_caption(s)
        self.assertIn("2 из 3", cap); self.assertIn("Минусовых сделок: 1", cap); self.assertIn("высокий риск", cap.lower())
        self.assertEqual(photo(await channel.tick(self.bot, EVE)), [("series", "posted")])
        call = self.bot.send_photo.await_args
        self.assertEqual(call.args[0], CH)
        self.assertTrue(Path(call.args[1].path).stat().st_size > 10_000)
        self.assertEqual(photo(await channel.tick(self.bot, EVE + 60)), [("series", "duplicate")])

    async def test_day_stats_next_morning(self):
        await core.set_setting("results_buids", "500")
        self.assertEqual(photo(await channel.tick(self.bot, MORNING)), [("daystats", "posted")])
        cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("Сделок: 4", cap); self.assertIn("в минус: 1", cap); self.assertIn("+$555", cap)

    async def test_demo_is_labelled(self):
        await core.set_setting("results_buids", "500"); await core.set_setting("results_demo", "1")
        s = await results.series(EVE)
        self.assertEqual([t.id for t in s.trades], [6])
        self.assertIn("демо", results.series_caption(s))

    async def test_stale_series_is_not_today(self):
        await core.set_setting("results_buids", "500")
        self.assertIsNone(await results.series(EVE + 2 * 86400))

    async def test_push_dispatch_uses_real_series_only(self):
        c = {"depositor": False, "unlocked": False, "dep_idx": 0, "has_token": False, "base_results": 0,
             "base_day": "", "joined": True, "chan_n": 2, "promo_n": 10**6, "silent_at": 1, "created": 0,
             "base_last": None, "wheel_last_at": 0, "tokens": 100, "wheel_flag": None}
        self.assertIsNone(push_dispatch.pick(c, "d", 0, 1, 1, results_available=False))
        self.assertEqual(push_dispatch.pick(c, "d", 0, 1, 1, results_available=True), "result")
        lead = {"tg_id": 42, "lang": "en", **c}
        self.assertFalse(await push_dispatch._send_result(self.bot, lead, "UTC", datetime.now()))
        await core.set_setting("results_buids", "500")
        results_series = results.series
        async def at_eve(now=None): return await results_series(EVE)
        results.series = at_eve
        try:
            self.assertTrue(await push_dispatch._send_result(self.bot, lead, "UTC", datetime.now()))
        finally:
            results.series = results_series
        self.assertIn("2 of 3", self.bot.send_photo.await_args.kwargs["caption"])

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'rr.db'),
           'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
