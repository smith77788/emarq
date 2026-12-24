"""The 25 inline-menu upgrades (charts, live MINT AI, favourites, movers, calculator, …)."""
import os
import subprocess
import sys
from pathlib import Path


def test_inline_upgrades_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from decimal import Decimal
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bot.config import settings
from bot.db.database import init_db, ensure_lead, set_ref_by
from bot.league import store as lg, service
from bot.floor import store as hall_store
from bot.inline_menu import menu, extras, live_ai, quotes, store

PAIRS = [
    {"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0, "payout": 92},
    {"id": 8, "symbol": "GBPUSD", "type": "currency", "scheduled_until": 0, "payout": 88},
    {"id": 3, "symbol": "BTCUSD", "type": "crypto", "scheduled_until": 0, "payout": 95},
    {"id": 4, "symbol": "XAUUSD", "type": "commodity", "scheduled_until": 0, "payout": 80},
]
SLOPE = {"7": 1, "8": -1, "3": 2, "4": 0}     # per-candle move in 1e-5: rising, falling, rising, flat

class FakeApi:
    now = 0
    origin = 0
    charts = 0
    fail = False
    exit_override = {}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self):
        if FakeApi.fail: raise OSError("down")
        return PAIRS
    async def chart(self, asset_id, interval="1m", limit=60, start_time=None):
        if FakeApi.fail: raise OSError("down")
        FakeApi.charts += 1
        step = {"5s": 5, "1m": 60, "5m": 300, "15m": 900, "1h": 3600}[interval]
        end = FakeApi.now - FakeApi.now % step
        start = (start_time // 1000) if start_time is not None else end - step * (limit - 1)
        start -= start % step
        out = []
        for i in range(limit):
            t = start + step * i
            if t > end: break
            # Keep each synthetic slope continuous across clock boundaries.
            k = 1000 + (t - FakeApi.origin) // step
            v = Decimal("1.10000") + Decimal(SLOPE[str(asset_id)] * k) / Decimal(100000)
            v = FakeApi.exit_override.get((str(asset_id), t), v)
            c = f"{v:.5f}"
            out.append([t * 1000, c, c, c, c])
        return out

async def fake_api(): return FakeApi()
service._api = fake_api

def x(lang="ru", uid=42):
    return menu.Ctx(tg_id=uid, lang=lang, bot="mint_test_bot", img_base="https://mint.example", first_name="Ann")

def ids(rs): return [r.id for r in rs]

BOT = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")), edit_message_text=AsyncMock())

def cb(data, uid=1, msg="inl-1"):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, language_code="ru"), inline_message_id=msg,
                           message=None, answer=AsyncMock(), bot=BOT)

class Upgrades(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.bot_public_url = "https://t.me/mint_test_bot"
        settings.webapp_base = "https://mint.example"
        await init_db(); await lg.init(); await hall_store.init(); await store.init()
        menu._pairs_cache = (0.0, []); quotes._cache.clear(); menu._charts.clear()
        FakeApi.now, FakeApi.fail, FakeApi.charts, FakeApi.exit_override = int(time.time()), False, 0, {}
        FakeApi.origin = FakeApi.now
        BOT.edit_message_text = AsyncMock()

    def test_query_language(self):
        p = menu.parse_query
        it = p("eur 5м")
        self.assertEqual((it.category, it.words, it.interval), ("pairs", ["eur"], "5m"))
        self.assertEqual(p("евро доллар").words, ["eur", "usd"])               # 12
        self.assertEqual(p("биткоин 1ч").words, ["btc"]); self.assertEqual(p("золото").words, ["xau"])
        for q, cat in (("ии eur", "ai"), ("избранное", "fav"), ("недавние", "recent"), ("сессии", "sessions"),
                       ("топ10", "board"), ("люди", "vs"), ("лиги", "leagues"), ("статистика", "stats"),
                       ("пригласить", "invite"), ("дайджест", "digest"), ("помощь", "help"),
                       ("популярное", "popular"), ("зал Киев", "hall"), ("hall", "hall")):
            self.assertEqual(p(q).category, cat, q)
        self.assertTrue(p("растут").rising); self.assertTrue(p("падают").falling)
        self.assertEqual(p("100 92").calc, (Decimal("100"), 92))
        self.assertEqual(p("$50,5 80%").calc, (Decimal("50.5"), 80))
        self.assertEqual(p("100").calc, (Decimal("100"), None))
        self.assertIsNone(p("100 150").calc)

    def test_calculator_is_decimal(self):                                       # 21
        self.assertEqual(extras.calc(Decimal("100"), 92), {"stake": "100.00", "win": "92.00", "back": "192.00", "be": "52.08"})
        self.assertEqual(extras.calc(Decimal("10.5"), 85)["win"], "8.93")

    async def test_calc_card(self):
        res, _ = await menu.build_results("100 92", "", x())
        self.assertIn("+$92.00", res[0].input_message_content.message_text)
        self.assertIn("52.08%", res[0].input_message_content.message_text)
        res, _ = await menu.build_results("100", "", x())                        # best payout now: 95 %
        self.assertIn("95%", res[0].title)

    async def test_pair_card_live_chart_and_refresh(self):                      # 1–5
        res, _ = await menu.build_results("eur 5м", "", x())
        c = next(r for r in res if r.id == "p:7:5m")
        self.assertIn("EUR/USD · 1.", c.title); self.assertIn("%) · выплата 92%", c.title)
        url = c.input_message_content.link_preview_options.url
        self.assertIn("/inline-chart/7.jpg?i=5m&l=ru", url)
        self.assertTrue(c.thumbnail_url.endswith("&s=t"))
        self.assertIn("за 5 ч", c.input_message_content.message_text)
        refresh = c.reply_markup.inline_keyboard[1][0].callback_data
        self.assertEqual(refresh, "ip:r:7:5m:42")
        await menu.on_refresh(cb(refresh))
        kw = BOT.edit_message_text.await_args.kwargs
        self.assertEqual(kw["inline_message_id"], "inl-1")
        self.assertIn("&r=", kw["link_preview_options"].url)
        self.assertIn("start=ref_42", kw["reply_markup"].inline_keyboard[0][0].url)   # the sender's referral stays
        jpeg = await menu.chart_jpeg("7", "5m", "ru", False)
        self.assertTrue(jpeg.startswith(b"\xff\xd8"))
        self.assertIsNone(await menu.chart_jpeg("999", "1m", "ru", False))

    async def test_favourites_and_recent(self):                                 # 10–11
        c = cb("ip:f:3", uid=42)
        await menu.on_fav(c)
        self.assertIn("избранном", c.answer.await_args.args[0])
        res, _ = await menu.build_results("избранное", "", x())
        self.assertEqual(ids(res), ["p:3"])
        await menu.build_results("gbp", "", x())                                 # a precise search is remembered
        res, _ = await menu.build_results("недавние", "", x())
        self.assertEqual(ids(res), ["p:8"])
        home, _ = await menu.build_results("", "", x())
        pairs = [i for i in ids(home) if i.startswith("p:")]
        self.assertEqual(pairs[:2], ["p:3", "p:8"])                              # favourites, then recent
        self.assertEqual(len(ids(home)), len(set(ids(home))))
        await menu.on_fav(cb("ip:f:3", uid=42))
        res, _ = await menu.build_results("избранное", "", x())
        self.assertEqual(ids(res), ["fav-empty"])

    async def test_movers(self):                                                # 13
        boundary = FakeApi.now // 60_000 * 60_000
        for offset in (120, 6_000):
            with self.subTest(offset=offset):
                FakeApi.now = boundary + offset
                quotes._cache.clear()
                res, _ = await menu.build_results("растут", "", x())
                self.assertEqual(res[0].id, "mv:up")
                self.assertEqual([i for i in ids(res) if i.startswith("p:")], ["p:3", "p:7"])
                res, _ = await menu.build_results("падают", "", x())
                self.assertEqual([i for i in ids(res) if i.startswith("p:")], ["p:8"])

    def test_sessions(self):                                                    # 14
        mon_noon = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Europe/Kyiv")).timestamp()
        lines = extras.session_lines("ru", mon_noon)
        self.assertTrue(lines[2].startswith("🟢 Лондон"))
        self.assertTrue(lines[3].startswith("⚪ Нью-Йорк") and "15:00" in lines[3])
        sat = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Europe/Kyiv")).timestamp()
        self.assertTrue(all(l.startswith("⚪") for l in extras.session_lines("en", sat)))

    async def test_live_ai_card_votes_and_settlement(self):                     # 6–9
        res, _ = await menu.build_results("ии eur", "", x())
        card = res[0]
        self.assertTrue(card.id.startswith("ai:7-"))
        again, _ = await menu.build_results("ии eur", "", x(uid=77))
        self.assertEqual(again[0].id, card.id)                                   # one call per pair per minute
        cid = card.id[3:]
        call = await store.ai_get(cid)
        vote = card.reply_markup.inline_keyboard[0][0].callback_data
        self.assertEqual(vote, f"ia:v:{cid}:a:42")
        for uid in (1, 1, 2):
            await menu.on_ai(cb(vote, uid=uid))
        await menu.on_ai(cb(f"ia:v:{cid}:x:42", uid=3, msg="inl-2"))
        self.assertEqual(await store.votes(cid), (2, 1))
        self.assertIn("согласны 2", BOT.edit_message_text.await_args.kwargs["text"])
        # a minute later the card settles itself on the real quote, in every chat that carries it
        FakeApi.now = call["resolve_at"] + 10
        wrong = Decimal(call["entry"]) - Decimal("0.001") if call["direction"] == "up" else Decimal(call["entry"]) + Decimal("0.001")
        FakeApi.exit_override[("7", call["resolve_at"] - 5)] = wrong
        BOT.edit_message_text = AsyncMock()
        self.assertEqual(await live_ai.resolve_due(BOT, FakeApi.now), 1)
        self.assertEqual(await live_ai.resolve_due(BOT, FakeApi.now), 0)
        self.assertEqual((await store.ai_get(cid))["status"], "loss")
        self.assertEqual(BOT.edit_message_text.await_count, 2)
        text = BOT.edit_message_text.await_args.kwargs["text"]
        self.assertIn("MINT AI ошибся", text); self.assertIn("Правы против ИИ: 1", text)
        self.assertIn("0 из 1", text)                                            # honest accuracy, misses included
        late = cb(vote, uid=9)
        await menu.on_ai(late)
        self.assertEqual(await store.votes(cid), (2, 1))

    async def test_ai_void_without_quote(self):
        res, _ = await menu.build_results("ии btc", "", x())
        cid = res[0].id[3:]
        call = await store.ai_get(cid)
        FakeApi.fail = True
        self.assertEqual(await live_ai.resolve_due(BOT, call["resolve_at"] + 10), 0)
        self.assertEqual(await live_ai.resolve_due(BOT, call["resolve_at"] + store.AI_VOID_AFTER_S + 10), 1)
        self.assertEqual((await store.ai_get(cid))["status"], "void")

    async def test_league_and_personal_cards(self):                             # 15–20
        now = time.time()
        # «Люди … сегодня» counts the Kyiv day: near Kyiv midnight now-120 was yesterday.
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo as _Zone
        midnight = _dt.fromtimestamp(now, _Zone("Europe/Kyiv")).replace(hour=0, minute=0, second=0, microsecond=0)
        placed = max(now - 120, midnight.timestamp() + 1)
        await lg.remember_player(42, "Ann")
        pid = await lg.place(42, "7", "EUR/USD", "up", "1.1", now=placed)
        await lg.settle(pid, "win", "1.2")
        await ensure_lead(42, "ru"); await ensure_lead(500, "ru"); await set_ref_by(500, 42)
        texts = {}
        for q in ("топ10", "люди", "лиги", "статистика", "пригласить"):
            res, _ = await menu.build_results(q, "", x())
            texts[q] = (res[0].title, res[0].input_message_content.message_text)
        self.assertIn("🥇 Ann — 1 из 1", texts["топ10"][1])
        self.assertIn("100%", texts["люди"][1])
        self.assertIn("Ни одной лиги", texts["лиги"][1])
        self.assertIn("Верных: <b>1</b> из 1 (100%)", texts["статистика"][1])
        self.assertIn("приглашено 1", (await menu.build_results("пригласить", "", x()))[0][0].description)
        rnd = await menu.round_cards(x())
        self.assertIn("⏱", rnd[0].title)
        self.assertIn("Демо", await menu.console_text(42, "ru"))                  # not registered yet

    async def test_digest_help_and_sections(self):                              # 22–23
        res, _ = await menu.build_results("дайджест", "", x())
        self.assertIn("BTC/USD · 95%", res[0].input_message_content.message_text)
        res, _ = await menu.build_results("помощь", "", x())
        self.assertIn("@mint_test_bot eur 5м", res[0].input_message_content.message_text)
        res, _ = await menu.build_results("разделы", "", x())
        for need in ("x:me", "x:invite", "x:top", "x:vs", "x:leagues", "x:sessions", "x:digest", "x:help", "s:safe"):
            self.assertIn(need, ids(res))

    async def test_share_counters_stats_and_popularity(self):                   # 24–25
        for rid in ("post:how", "post:how", "p:7", "x:help"):
            await menu.on_chosen(SimpleNamespace(result_id=rid, inline_message_id=None,
                                                 from_user=SimpleNamespace(id=42, language_code="ru")))
        self.assertEqual(dict(await store.share_stats(7)), {"post:how": 2, "pair": 1, "x:help": 1})
        self.assertEqual(await store.recent(42), ["7"])
        res, _ = await menu.build_results("посты", "", x())
        self.assertEqual(res[0].id, "post:how")                                  # most sent first
        res, _ = await menu.build_results("популярное", "", x())
        self.assertEqual(ids(res)[:2], ["post:how", "x:help"])
        settings.admin_tg_ids = "1"
        msg = SimpleNamespace(from_user=SimpleNamespace(id=1, language_code="ru"), answer=AsyncMock())
        await menu.on_stats(msg)
        self.assertIn("post:how", msg.answer.await_args.args[0])
        stranger = SimpleNamespace(from_user=SimpleNamespace(id=2, language_code="ru"), answer=AsyncMock())
        await menu.on_stats(stranger)
        stranger.answer.assert_not_awaited()

    async def test_quotes_are_fetched_once_per_minute(self):
        await menu.build_results("eur", "", x())
        n = FakeApi.charts
        await menu.build_results("eur", "", x())
        await menu.chart_jpeg("7", "1m", "ru", True)
        self.assertEqual(FakeApi.charts, n)

    async def test_honest_copy_everywhere(self):
        blob = ""
        for lang in ("ru", "en"):
            for q in ("", "разделы", "посты", "ии eur", "дайджест", "100 92", "растут", "помощь"):
                res, _ = await menu.build_results(q, "", x(lang))
                blob += " ".join(r.title + (r.description or "") + r.input_message_content.message_text for r in res)
        for word in ("гарант", "guarante", "прибыль", "profit", "заработ", "earn"):
            self.assertNotIn(word, blob.lower())

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'), 'DB_PATH': str(tmp_path / 'up.db'), 'MINT_EXTRAS_ENABLED': '1'}  # rounds/hall/AI contract
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
