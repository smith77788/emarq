"""MINT Live Hall contract (a chat-wide living inline message), isolated from the legacy bot package."""
import os
import subprocess
import sys
from pathlib import Path


def test_live_hall_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from aiogram.exceptions import TelegramBadRequest
from bot.config import settings
from bot.db.database import init_db
from bot.league import service, store as league_store
from bot.floor import engine, store, handlers

R = engine.ROUND_S
SLOT = 1_764_000_000 // R + 7
T_VOTE = SLOT * R + 10            # 10 s into voting
T_LOCK = SLOT * R + engine.VOTE_S + 1
T_END = SLOT * R + R + engine.TICK_S + 1

class FakeApi:
    pairs = [{"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0,
              "min_timeframe": 5, "max_timeframe": 3600, "payout": 90}]
    prices = {}          # candle start second -> close
    now = 0
    fail = False
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self):
        if FakeApi.fail: raise OSError("down")
        return FakeApi.pairs
    async def chart(self, asset_id, interval="5s", limit=60, start_time=None):
        if FakeApi.fail: raise OSError("down")
        end = FakeApi.now - FakeApi.now % 5
        start = start_time // 1000 if start_time is not None else end - 5 * (limit - 1)
        start -= start % 5
        out = []
        for i in range(limit):
            t = start + 5 * i
            if t > end: break
            c = FakeApi.prices.get(t, "1.10000" if (t // 5) % 2 else "1.10010")
            out.append([t * 1000, c, c, c, c])
        return out

async def fake_api(): return FakeApi()
service._api = fake_api

def cb(data, user=1, chat="chat-A", msg="inl-A"):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=user, language_code="ru"),
                           chat_instance=chat, inline_message_id=msg, answer=AsyncMock(), bot=BOT)

BOT = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")),
                      edit_message_text=AsyncMock())

class Clock:
    def __init__(self, t): self.t = t
    def time(self): return self.t

class LiveHall(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.bot_public_url = "https://t.me/mint_test_bot"
        settings.webapp_base = "https://mint.example"
        await init_db(); await league_store.init(); await store.init()
        engine._pairs, engine._feed = (0.0, []), {}
        FakeApi.prices, FakeApi.fail, FakeApi.now = {}, False, T_VOTE
        BOT.edit_message_text = AsyncMock()
        self.clock = Clock(T_VOTE)
        handlers.time = self.clock

    async def start(self, hid="h1", chat="chat-A", msg="inl-A", name="Трейдеры"):
        await store.draft(hid, name, 99, "ru", now=self.clock.t)
        await handlers.cb_start(cb(f"fl:go:{hid}", chat=chat, msg=msg))
        return await store.get(hid)

    def test_clock(self):
        self.assertEqual(engine.phase(SLOT * R), ("vote", engine.VOTE_S))
        self.assertEqual(engine.phase(SLOT * R + engine.VOTE_S), ("run", R - engine.VOTE_S))
        self.assertEqual(engine.lock_ts(SLOT), SLOT * R + engine.VOTE_S)
        self.assertEqual([engine.edit_every(n) for n in (10, 100, 200)], [5, 10, 15])

    async def test_start_binds_chat_and_rejects_other_chats(self):
        hall = await self.start()
        self.assertEqual((hall["status"], hall["team"], hall["inline_message_id"]), ("live", "chat-A", "inl-A"))
        BOT.edit_message_text.assert_awaited()
        kw = BOT.edit_message_text.await_args.kwargs
        self.assertIn("Живой зал · Трейдеры", kw["text"])
        self.assertEqual(kw["inline_message_id"], "inl-A")
        self.assertEqual(kw["reply_markup"].inline_keyboard[0][0].callback_data, "fl:v:h1:u")
        self.assertIn("start=ref_99", kw["reply_markup"].inline_keyboard[1][1].url)
        self.assertEqual(kw["reply_markup"].inline_keyboard[1][0].switch_inline_query, "зал")
        self.assertTrue(kw["link_preview_options"].url.startswith(f"https://mint.example/hall-chart/{SLOT}.jpg"))
        # the same card forwarded into another chat cannot take over the hall or vote for it
        other = cb("fl:v:h1:u", chat="chat-B")
        await handlers.cb_vote(other)
        self.assertEqual(await store.tally("chat-A", SLOT), (0, 0))
        await handlers.cb_start(cb("fl:go:h1", chat="chat-B", msg="inl-B"))
        self.assertEqual((await store.get("h1"))["team"], "chat-A")

    async def test_votes_majority_and_late_votes(self):
        await self.start()
        for user, side in ((1, "u"), (2, "u"), (3, "d"), (1, "d"), (1, "u")):   # user 1 changes their mind twice
            await handlers.cb_vote(cb(f"fl:v:h1:{side}", user=user))
        self.assertEqual(await store.tally("chat-A", SLOT), (2, 1))
        self.clock.t += 2                                    # edits are paced to one per second
        await handlers.cb_vote(cb("fl:v:h1:u", user=2))
        text = BOT.edit_message_text.await_args.kwargs["text"]
        self.assertIn("⬆️ 2 · ⬇️ 1", text)
        self.assertIn("ВВЕРХ", text)
        self.clock.t = T_LOCK
        late = cb("fl:v:h1:d", user=4)
        await handlers.cb_vote(late)
        self.assertIn("закрыто", late.answer.await_args.args[0])
        self.assertEqual(await store.tally("chat-A", SLOT), (2, 1))

    async def test_round_lock_settle_score_and_world(self):
        await self.start("h1", "chat-A")
        await self.start("h2", "chat-B", "inl-B", "Бета")
        await self.start("h3", "chat-C", "inl-C", "Гамма")
        for user in (1, 2):
            await handlers.cb_vote(cb("fl:v:h1:u", user=user))
        await handlers.cb_vote(cb("fl:v:h2:d", user=5, chat="chat-B", msg="inl-B"))
        await handlers.cb_vote(cb("fl:v:h3:u", user=6, chat="chat-C", msg="inl-C"))
        await handlers.cb_vote(cb("fl:v:h3:d", user=7, chat="chat-C", msg="inl-C"))   # a tie
        lock = engine.lock_ts(SLOT)
        FakeApi.prices[lock - 5] = "1.20000"                 # the candle that closes at the lock
        FakeApi.now = T_LOCK
        await asyncio.gather(*(engine.lock_due(T_LOCK) for _ in range(3)))   # locks once
        s = await store.slot_get(SLOT)
        self.assertEqual((s["entry"], s["pair_id"]), ("1.20000", "7"))
        self.assertIn(s["ai"], ("up", "down"))
        self.assertEqual((await store.team_round("chat-A", SLOT))["direction"], "up")
        self.assertEqual((await store.team_round("chat-B", SLOT))["direction"], "down")
        self.assertEqual((await store.team_round("chat-C", SLOT))["status"], "tie")
        # running phase shows the hall's call and MINT AI's, no vote buttons
        text, kb, _ = await engine.view(await store.get("h1"), T_LOCK, "mint_test_bot")
        self.assertIn("1.20000", text); self.assertIn("MINT AI", text)
        self.assertFalse(any(b.callback_data for row in kb.inline_keyboard for b in row))
        end = engine.resolve_ts(SLOT)
        FakeApi.prices[end - 5] = "1.25000"
        FakeApi.now = T_END
        self.assertEqual(await engine.settle_due(T_END), 1)
        self.assertEqual(await engine.settle_due(T_END), 0)      # settled once
        self.assertEqual((await store.team_round("chat-A", SLOT))["status"], "win")
        self.assertEqual((await store.team_round("chat-B", SLOT))["status"], "loss")
        week = league_store.week_key(T_END)
        a = await store.score("chat-A", week)
        self.assertEqual((a["wins"], a["losses"]), (1, 0))
        self.assertEqual(a["beat_ai"], 1 if s["ai"] == "down" else 0)
        self.assertEqual(await store.world_rank(week, "chat-A"), (1, 2))
        self.assertEqual(await store.world_rank(week, "chat-C"), (None, 2))
        board = await handlers.board_text("ru", "mint_test_bot", now=T_END)
        self.assertLess(board.index("Трейдеры"), board.index("Бета"))
        # the next voting phase shows last round's result
        text, _, _ = await engine.view(await store.get("h1"), (SLOT + 1) * R + 5, "mint_test_bot")
        self.assertIn("Зал угадал", text)
        self.assertIn("#1", text)

    async def test_no_quote_voids_later(self):
        await self.start()
        await handlers.cb_vote(cb("fl:v:h1:u"))
        FakeApi.now = T_LOCK
        await engine.lock_due(T_LOCK)
        FakeApi.fail = True
        self.assertEqual(await engine.settle_due(T_END), 0)                       # waits for a quote
        self.assertEqual(await engine.settle_due(T_END + engine.VOID_AFTER_S), 1)
        self.assertEqual((await store.team_round("chat-A", SLOT))["status"], "void")

    async def test_tick_edits_pauses_idle_and_drops_deleted(self):
        await self.start()
        BOT.edit_message_text = AsyncMock()
        later = T_VOTE + 6
        FakeApi.now = later
        self.assertEqual(await engine.tick(BOT, later), 1)
        self.assertEqual(await engine.tick(BOT, later + 1), 0)                  # edit pacing
        idle_at = (SLOT + engine.IDLE_ROUNDS) * R + 3                            # three rounds, no votes
        FakeApi.now = idle_at
        await engine.tick(BOT, idle_at)
        self.assertEqual((await store.get("h1"))["status"], "idle")
        self.assertIn("пауз", BOT.edit_message_text.await_args.kwargs["text"])
        await handlers.cb_resume(cb("fl:rs:h1"))
        self.assertEqual((await store.get("h1"))["status"], "live")
        BOT.edit_message_text = AsyncMock(side_effect=TelegramBadRequest(method=None, message="Bad Request: message to edit not found"))
        await engine.push(BOT, await store.get("h1"), idle_at + 20)
        self.assertEqual((await store.get("h1"))["status"], "gone")

    async def test_live_cap(self):
        from bot.autopilot import core as autopilot          # the cap in force comes from the autopilot
        old = autopilot.CAP_MIN, dict(autopilot.S.settings)
        autopilot.CAP_MIN, autopilot.S.settings["hall_cap"] = 1, "1"
        try:
            await self.start("h1")
            await store.draft("h2", "x", 1, "ru")
            c = cb("fl:go:h2", chat="chat-B", msg="inl-B")
            await handlers.cb_start(c)
            self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
            self.assertEqual((await store.get("h2"))["status"], "draft")
        finally:
            autopilot.CAP_MIN, autopilot.S.settings = old

    async def test_inline_article_and_chart(self):
        art = await handlers.hall_article(42, "<Ann>", "  Мой   <b>чат</b> ", "ru")
        self.assertTrue(art.id.startswith("hall:"))
        self.assertIn("&lt;b&gt;", art.input_message_content.message_text)    # names are escaped
        self.assertEqual(art.reply_markup.inline_keyboard[0][0].callback_data, f"fl:go:{art.id[5:]}")
        self.assertIsNotNone(await store.get(art.id[5:]))
        art2 = await handlers.hall_article(42, "Ann", "", "en")
        self.assertIn("Ann's chat", art2.title)
        jpeg = await handlers.hall_chart(SLOT, "ru", now=T_VOTE)
        self.assertTrue(jpeg.startswith(b"\xff\xd8"))
        self.assertIsNone(await handlers.hall_chart(SLOT - 5, "ru", now=T_VOTE))  # only the live round

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'hall.db')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
