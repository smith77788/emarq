"""MINT World Round contract, isolated from the legacy package named bot."""
import os
import subprocess
import sys
from pathlib import Path


def test_world_round_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
from bot.db.database import init_db, ensure_lead, get_tokens
from bot.league import store, service, handlers

T0 = 1_764_000_000 - (1_764_000_000 % 300) + 10      # 10 s into a round

class FakeApi:
    """Binodex stand-in: one FX pair, a deterministic 5s candle series."""
    pairs = [{"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0,
              "min_timeframe": 5, "max_timeframe": 3600, "payout": 90},
             {"id": 3, "symbol": "BTCUSD", "type": "crypto", "scheduled_until": 0,
              "min_timeframe": 5, "max_timeframe": 3600, "payout": 95}]
    prices = {}   # unix second -> close
    fail = False
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self):
        if FakeApi.fail: raise OSError("down")
        return FakeApi.pairs
    async def chart(self, asset_id, interval="5s", limit=60, start_time=None):
        if FakeApi.fail: raise OSError("down")
        if start_time is None:
            end = FakeApi.now
            start = end - 5 * (limit - 1)
        else:
            start = start_time // 1000
        out = []
        t = start - start % 5
        for _ in range(limit):
            if t > FakeApi.now: break
            out.append([t * 1000, 0, 0, 0, FakeApi.prices.get(t, "1.10000")])
            t += 5
        return out

async def fake_api(): return FakeApi()
service._api = fake_api

class WorldRound(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db()
        await store.init()
        FakeApi.prices, FakeApi.fail, FakeApi.now = {}, False, T0

    def test_outcome_and_quotes(self):
        self.assertEqual(service.outcome("up", "1.1", "1.2"), "win")
        self.assertEqual(service.outcome("down", "1.1", "1.2"), "loss")
        self.assertEqual(service.outcome("up", "1.10", "1.1"), "draw")
        self.assertEqual(service.outcome("up", "x", "1.1"), "void")
        data = [[1000_000, 0, 0, 0, "1.5"], [1005_000, 0, 0, 0, "1.6"]]
        self.assertEqual(service.price_at(data, 1007), "1.6")
        self.assertIsNone(service.price_at(data, 1011))
        # only FX pairs, and every player sees the same pair in one round
        self.assertEqual(service.featured(FakeApi.pairs, T0)["id"], 7)

    async def test_limits_and_single_open_call(self):
        res = await asyncio.gather(*(store.place(1, "7", "EUR/USD", "up", "1.1", now=T0) for _ in range(5)),
                                   return_exceptions=True)
        self.assertEqual(sum(isinstance(r, int) for r in res), 1)
        self.assertTrue(all(isinstance(r, store.AlreadyOpen) for r in res if not isinstance(r, int)))
        for i in range(store.DAILY_LIMIT - 1):
            pid = (await store.open_call(1))["id"]
            await store.settle(pid, "loss", "1.0")
            await store.place(1, "7", "EUR/USD", "up", "1.1", now=T0 + i + 1)
        await store.settle((await store.open_call(1))["id"], "loss", "1.0")
        with self.assertRaises(store.LimitReached):
            await store.place(1, "7", "EUR/USD", "up", "1.1", now=T0 + 50)
        with self.assertRaises(ValueError):
            await store.place(2, "7", "EUR/USD", "sideways", "1.1", now=T0)

    async def test_resolution_uses_real_quote_once(self):
        FakeApi.prices[T0 + 60 - (T0 + 60) % 5] = "1.10050"
        await store.place(1, "7", "EUR/USD", "up", "1.10000", now=T0)
        await store.place(2, "7", "EUR/USD", "down", "1.10000", now=T0)
        notify = AsyncMock()
        FakeApi.now = T0 + 30
        self.assertEqual(await service.resolve_due(notify, now=T0 + 30), 0)   # not expired yet
        FakeApi.now = T0 + 70
        self.assertEqual(await service.resolve_due(notify, now=T0 + 70), 2)
        self.assertEqual(await service.resolve_due(notify, now=T0 + 75), 0)   # never twice
        got = {c.args[0]["tg_id"]: c.args[0]["status"] for c in notify.await_args_list}
        self.assertEqual(got, {1: "win", 2: "loss"})

    async def test_missing_quote_voids_and_is_not_counted(self):
        await store.place(1, "7", "EUR/USD", "up", "1.1", now=T0)
        FakeApi.fail = True
        self.assertEqual(await service.resolve_due(None, now=T0 + 70), 0)
        self.assertEqual(await service.resolve_due(None, now=T0 + 60 + store.VOID_AFTER_S + 1), 1)
        self.assertEqual(await store.calls_today(1, T0), 0)
        self.assertEqual(await store.board(store.week_key(T0)), [])

    async def test_ai_calls_once_per_round_and_is_scored(self):
        for i in range(60):
            FakeApi.prices[T0 - T0 % 5 - 5 * i] = f"1.{10000 + (i % 7) * 3:05d}"
        r1 = await service.current_round(T0)
        r2 = await service.current_round(T0 + 20)
        self.assertEqual(r1[0]["id"], 7)
        slot = int(T0 // service.ROUND_S)
        ai = await store.ai_call(slot)
        self.assertIsNotNone(ai)
        self.assertEqual((await store.ai_call(slot))["created_at"], ai["created_at"])
        FakeApi.prices[ai["resolve_at"] - ai["resolve_at"] % 5] = "9.99999"
        await store.place(1, "7", "EUR/USD", "up", ai["entry"], now=T0)
        FakeApi.now = T0 + 80
        await service.resolve_due(None, now=T0 + 80)
        vs = await store.humans_vs_ai(store.day_key(T0))
        self.assertEqual((vs["human_wins"], vs["human_n"]), (1, 1))
        self.assertEqual(vs["ai_n"], 1)
        self.assertEqual(vs["ai_pct"], 100 if ai["direction"] == "up" else 0)

    async def _score(self, tg_id, wins, losses, t):
        for i in range(wins + losses):
            await store.place(tg_id, "7", "EUR/USD", "up", "1", now=t + i)
            await store.settle((await store.open_call(tg_id))["id"], "win" if i < wins else "loss", "2")

    async def test_weekly_prizes_paid_exactly_once(self):
        week = store.week_key(T0)
        for uid in (1, 2, 3, 4, 5):
            await ensure_lead(uid)
        await self._score(1, 6, 0, T0)         # 1st
        await self._score(2, 5, 1, T0)         # 2nd
        await self._score(3, 4, 0, T0)         # only 4 calls: not qualified
        await self._score(4, 3, 3, T0)         # 3rd
        await self._score(5, 0, 6, T0)         # zero points: no prize
        paid = await asyncio.gather(*(store.close_week(week) for _ in range(4)))
        paid = [p for batch in paid for p in batch]
        self.assertEqual(sorted((p["place"], p["tg_id"], p["mints"]) for p in paid),
                         [(1, 1, 100), (2, 2, 50), (3, 4, 25)])
        self.assertEqual([await get_tokens(u) for u in (1, 2, 3, 4, 5)], [100, 50, 0, 25, 0])
        self.assertEqual(await store.close_week(week), [])

    async def test_chat_battle_sums_best_members(self):
        await self._score(1, 3, 0, T0)
        await self._score(2, 2, 0, T0)
        await self._score(3, 9, 0, T0)
        await store.remember_group(-1, "Alpha")
        await store.remember_group(-2, "Beta")
        for uid in (1, 2):
            self.assertTrue(await store.join_group(-1, uid))
        self.assertFalse(await store.join_group(-1, 1))
        await store.join_group(-2, 3)
        rows = await store.group_board(store.week_key(T0))
        self.assertEqual([(r["title"], r["points"]) for r in rows], [("Beta", 9), ("Alpha", 5)])
        board = await store.board(store.week_key(T0), chat_id=-1)
        self.assertEqual([r["tg_id"] for r in board], [1, 2])

    async def test_bot_screens(self):
        FakeApi.now = int(time.time())
        text, kb = await handlers.home_view(42)
        self.assertIn("EUR/USD", text)
        self.assertTrue(kb.inline_keyboard[0][0].callback_data.startswith("lg:up:7:"))
        self.assertIn("start%3Dref_42", kb.inline_keyboard[2][0].url)
        user = SimpleNamespace(id=42, first_name="<Ann>", username=None, language_code="ru")
        bot = SimpleNamespace(send_message=AsyncMock(), edit_message_text=AsyncMock())
        cb = SimpleNamespace(data=kb.inline_keyboard[0][0].callback_data, from_user=user, bot=bot,
                             answer=AsyncMock(), inline_message_id="inl-1", message=None)
        await handlers.cb_call(cb)
        self.assertIn("EUR/USD", bot.send_message.await_args.args[1])
        bot.edit_message_text.assert_awaited()          # the chat card shows the new crowd split
        self.assertEqual((await store.open_call(42))["direction"], "up")
        self.assertEqual((await store.board(store.week_key(), limit=1)), [])  # not scored until resolved
        q = SimpleNamespace(from_user=user, answer=AsyncMock())
        await handlers.inline_round(q)
        item = q.answer.await_args.args[0][0]
        self.assertIn("EUR/USD", item.title)
        stale = SimpleNamespace(data="lg:down:7:1", from_user=user, bot=bot, answer=AsyncMock(),
                                inline_message_id=None, message=None)
        await handlers.cb_call(stale)
        self.assertEqual((await store.open_call(42))["direction"], "up")
        FakeApi.fail = True
        text, kb = await handlers.home_view(42)
        self.assertNotIn("lg:up", str(kb))

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'league.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
