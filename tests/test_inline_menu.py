"""MINT inline menu (ported from Trump Curves), isolated from the legacy package named bot."""
import os
import subprocess
import sys
from pathlib import Path


def test_inline_menu_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
from bot.db.database import init_db, ensure_lead
from bot.league import store, service
from bot.inline_menu import menu

PAIRS = [
    {"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0, "payout": 92,
     "min_timeframe": 5, "max_timeframe": 3600},
    {"id": 8, "symbol": "EURUSD_OTC", "type": "currency", "is_otc": True, "scheduled_until": 0, "payout": 85,
     "min_timeframe": 5, "max_timeframe": 3600},
    {"id": 9, "symbol": "GBPJPY_OTC", "type": "currency", "is_otc": True, "scheduled_until": 0, "payout": 80,
     "min_timeframe": 5, "max_timeframe": 3600},
    {"id": 3, "symbol": "BTCUSD", "type": "crypto", "scheduled_until": 0, "payout": 95,
     "min_timeframe": 5, "max_timeframe": 3600},
    {"id": 4, "symbol": "ETHUSD", "type": "crypto", "scheduled_until": 0, "payout": 91,
     "min_timeframe": 5, "max_timeframe": 3600},
    {"id": 5, "symbol": "CLOSED", "type": "currency", "scheduled_until": 99, "payout": 99},
    {"id": 6, "symbol": "ZERO", "type": "currency", "scheduled_until": 0, "payout": 0},
] + [{"id": 100 + i, "symbol": f"AAA{i:03d}", "type": "stock", "scheduled_until": 0, "payout": 70,
      "min_timeframe": 5, "max_timeframe": 3600} for i in range(30)]

class FakeApi:
    calls = 0
    fail = False
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self):
        FakeApi.calls += 1
        if FakeApi.fail: raise OSError("down")
        return PAIRS
    async def chart(self, asset_id, interval="5s", limit=60, start_time=None):
        now = int(time.time())
        return [[(now - 5 * i) * 1000, 0, 0, 0, "1.10000"] for i in range(limit, 0, -1)]

async def fake_api(): return FakeApi()
service._api = fake_api

def x(lang="ru", img="https://mint.example"):
    return menu.Ctx(tg_id=42, lang=lang, bot="mint_test_bot", img_base=img)

def ids(results): return [r.id for r in results]

class InlineMenu(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db()
        await store.init()
        from bot.floor import store as hall_store
        await hall_store.init()
        from bot.inline_menu import store as inline_store, quotes
        await inline_store.init()
        quotes._cache.clear()
        menu._pairs_cache = (0.0, [])
        FakeApi.calls, FakeApi.fail = 0, False

    def test_parse_query(self):
        self.assertTrue(menu.parse_query("").empty)
        self.assertEqual(menu.parse_query("Раунд").category, "round")
        self.assertEqual(menu.parse_query("посты").category, "posts")
        self.assertEqual(menu.parse_query("разделы").category, "menu")
        it = menu.parse_query("otc eur")
        self.assertEqual((it.category, it.otc, it.words), ("pairs", True, ["eur"]))
        it = menu.parse_query("пары топ крипто")
        self.assertEqual((it.category, it.top, it.kind), ("pairs", True, "crypto"))
        self.assertEqual(menu.parse_query("EUR/USD").words, ["eurusd"])

    def test_pair_filters(self):
        pairs = menu.tradable(PAIRS)
        syms = [menu.pretty(p) for p in pairs]
        self.assertNotIn("CLOSED", syms)              # scheduled → not tradable now
        self.assertNotIn("ZERO", syms)                # no payout → hidden
        self.assertEqual(syms[0], "BTC/USD")          # best payout first
        pick = lambda q: [menu.pretty(p) for p in menu.pick_pairs(pairs, menu.parse_query(q))]
        self.assertEqual(pick("otc eur"), ["EUR/USD OTC"])
        self.assertEqual(pick("топ"), ["BTC/USD", "EUR/USD", "ETH/USD"])
        self.assertEqual(pick("крипто"), ["BTC/USD", "ETH/USD"])
        self.assertEqual(pick("eurusd"), ["EUR/USD", "EUR/USD OTC"])

    async def test_home_list_and_paging(self):
        res, nxt = await menu.build_results("", "", x())
        got = ids(res)
        self.assertTrue(got[0].startswith("hall:"))       # the Live Hall leads
        self.assertTrue(got[1].startswith("round-"))
        self.assertIn("qf:top", got); self.assertIn("qf:otc", got); self.assertIn("qf:crypto", got)
        self.assertIn("post:dare", got); self.assertIn("s:safe", got)
        self.assertEqual(sum(i.startswith("p:") for i in got), menu.HOME_PAIRS)
        self.assertLessEqual(len(res), 50)
        self.assertEqual(nxt, str(menu.HOME_PAIRS))
        # scrolling reaches every pair exactly once
        seen = [i for i in got if i.startswith("p:")]
        while nxt:
            page, nxt = await menu.build_results("", nxt, x())
            seen += ids(page)
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), len(menu.tradable(PAIRS)))
        self.assertEqual(FakeApi.calls, 2)    # pairs cached: one for the round + one for the menu

    async def test_cards_carry_referral_and_picture(self):
        res, _ = await menu.build_results("пары", "", x())
        pair = next(r for r in res if r.id == "p:3")
        self.assertIn("BTC/USD", pair.title); self.assertIn("95%", pair.title)
        self.assertIn("start=ref_42", pair.reply_markup.inline_keyboard[0][0].url)
        self.assertEqual(pair.reply_markup.inline_keyboard[2][0].switch_inline_query_current_chat, "пары")
        lp = pair.input_message_content.link_preview_options
        self.assertTrue(lp.url.startswith("https://mint.example/inline-chart/3.jpg?i=1m&l=ru"))
        self.assertTrue(lp.show_above_text and lp.prefer_large_media)
        self.assertEqual(pair.thumbnail_url, lp.url + "&s=t")
        self.assertIn("риском", pair.input_message_content.message_text)   # every pitch carries the risk line
        top = next(r for r in res if r.id == "qf:top")
        self.assertEqual(top.reply_markup.inline_keyboard[0][0].switch_inline_query_current_chat, "топ")
        # without an https host: clean text cards, no preview, no thumbnail
        res, _ = await menu.build_results("посты", "", x(img=""))
        self.assertTrue(all(r.input_message_content.link_preview_options.is_disabled for r in res))
        self.assertTrue(all(r.thumbnail_url is None for r in res))

    async def test_honest_copy(self):
        for lang in ("ru", "en"):
            texts = []
            for q in ("", "пары", "посты", "разделы"):
                res, _ = await menu.build_results(q, "", x(lang))
                texts += [r.input_message_content.message_text + r.title for r in res]
            blob = " ".join(texts).lower()
            for word in ("гарант", "guarante", "прибыль", "profit", "заработ", "earn"):
                self.assertNotIn(word, blob)

    async def test_sections_show_real_rank(self):
        res, _ = await menu.build_results("разделы", "", x())
        self.assertNotIn("s:rank", ids(res))           # no calls yet → no brag card
        week = store.week_key()
        pid = await store.place(42, "7", "EUR/USD", "up", "1.1", now=time.time() - 120)
        await store.settle(pid, "win", "1.2")
        res, _ = await menu.build_results("разделы", "", x())
        rank = next(r for r in res if r.id == "s:rank")
        self.assertIn("#1", rank.title)
        self.assertIn(week, rank.input_message_content.message_text)

    async def test_nothing_found_and_broker_down(self):
        res, _ = await menu.build_results("zzz", "", x())
        self.assertEqual(ids(res)[0], "nothing")
        FakeApi.fail = True
        res, _ = await menu.build_results("пары", "", x())
        self.assertIn("p:3", ids(res))                  # a broker blip serves the last good list
        menu._pairs_cache = (0.0, [])
        res, nxt = await menu.build_results("пары", "", x())
        self.assertEqual(ids(res)[0], "nothing")       # still answers, never raises
        res, _ = await menu.build_results("", "", x())
        self.assertIn("post:short", ids(res))

    async def test_handler_console_and_picker(self):
        await ensure_lead(42, "ru")
        bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))
        q = SimpleNamespace(from_user=SimpleNamespace(id=42, language_code="ru", first_name="Ann"), query="посты", offset="",
                            bot=bot, answer=AsyncMock())
        await menu.on_inline(q)
        kw = q.answer.await_args.kwargs
        self.assertTrue(kw["is_personal"])
        self.assertEqual(kw["button"].start_parameter, "cats")
        self.assertIn("Демо", kw["button"].text)        # unregistered → the demo offer
        text, kb = menu.picker("ru")
        words = [row[0].switch_inline_query for row in kb.inline_keyboard[:-1]]
        self.assertEqual(words, ["зал", "раунд", "пары", "посты", "разделы"])
        self.assertEqual(kb.inline_keyboard[-1][0].callback_data, "trade:start")
        _, kb_en = menu.picker("en")
        self.assertEqual(kb_en.inline_keyboard[0][0].switch_inline_query, "hall")
        for w in ("hall", "round", "pairs", "posts", "sections"):
            self.assertIsNotNone(menu.parse_query(w).category)

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'inline.db'), 'MINT_EXTRAS_ENABLED': '1'}  # rounds/hall/AI contract
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
