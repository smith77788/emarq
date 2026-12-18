"""«@бот сделки»: owner-only trade posts from the account's real closed trades, AI words checked."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_inline_trade_posts_contract(tmp_path):
    script = r'''
import asyncio, time, unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import aiosqlite
from bot.config import settings
from bot.db.database import init_db, _db_file
from bot.autopilot import core
from bot.inline_menu import menu, trade_posts as tp
from bot.inline_menu import store as inline_store
from bot.services import trade_sync
from bot.services.result_model import Trade

OWNER, STRANGER, BUID = 424242, 777, 555
NOW = int(time.time())

async def add(tid, profit, *, buid=BUID, demo=1, age=3600, action="up"):
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("INSERT INTO trades (id,buid,is_demo,amount,profit,payout,asset_id,action,open_ts,close_ts) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)", (tid, buid, demo, 10, profit, 85, 7, action,
                                                         NOW - age - 60, NOW - age))
        await db.commit()

def x(uid, img="https://mint.example"):
    return menu.Ctx(tg_id=uid, lang="ru", bot="mint_test_bot", img_base=img)

class TradePosts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.db_path = str(Path(settings.db_path).parent / (self._testMethodName + ".db"))
        settings.bot_public_url = "https://t.me/our_bot"
        settings.webapp_base = "https://mint.example"
        settings.partner_ref_url = "https://bdclick.app/smart/OURS"
        settings.platform_deposit_url = ""
        settings.admin_tg_ids = str(OWNER)
        settings.telegram_bot_token = "123:test"
        settings.channel_results_buids = str(BUID)
        settings.channel_results_demo = True
        settings.channel_cards_style = "app"
        await init_db(); core.reset(); await core.init(); await inline_store.init()
        trade_sync._ready = False; await trade_sync.ensure_table()
        menu._pairs_cache = (time.monotonic(), [{"id": 7, "symbol": "EURUSD"}])
        tp._cache.clear(); tp._inflight.clear(); tp._pictures.clear()
        async def no_ai(prompt): return None
        tp._ask_llm = no_ai
        self.enterContext(patch.object(menu.quotes, "snapshots", new=AsyncMock(return_value={})))

    def test_query_words(self):
        self.assertEqual(menu.parse_query("сделки").category, "trades")
        self.assertEqual(menu.parse_query("мои сделки eur").category, "trades")
        self.assertEqual(menu.parse_query("мои сделки eur").words, ["eur"])
        self.assertEqual(menu.parse_query("trades").category, "trades")
        self.assertEqual(menu.parse_query("пары").category, "pairs")

    async def test_owner_sees_only_real_profitable_trades_of_the_source(self):
        await add(1, 8.5)                       # win, demo
        await add(2, -10)                       # loss: not offered
        await add(3, 0)                         # refund: not offered
        await add(4, 9.2, buid=999)             # another account: never
        await add(5, 7.0, demo=0)               # other account kind than CHANNEL_RESULTS_DEMO
        await add(6, 8.0, age=40 * 86400)       # older than the list window
        res, _ = await menu.build_results("сделки", "", x(OWNER))
        self.assertEqual([r.id for r in res], ["t:1"])
        r = res[0]
        self.assertEqual(r.type, "photo")
        self.assertIsNone(r.input_message_content)
        text = r.caption
        self.assertIn("+$8.50", text); self.assertIn("$10", text); self.assertIn("+85%", text)
        self.assertIn("EUR/USD", r.title)
        self.assertNotIn("демо", text.casefold())
        self.assertNotIn("demo", text.casefold())
        self.assertIn("гарантируют", text)     # the risk line closes every post
        self.assertTrue(r.photo_url.startswith("https://mint.example/inline-trade-demo/1-ru-"))
        urls = [b.url for row in r.reply_markup.inline_keyboard for b in row]
        self.assertEqual(urls, ["https://t.me/our_bot"])
        self.assertEqual(r.reply_markup.inline_keyboard[0][0].text, "Открыть бота")

    async def test_stranger_gets_the_ordinary_menu(self):
        await add(1, 8.5)
        res, _ = await menu.build_results("сделки", "", x(STRANGER))
        self.assertFalse(any(r.id.startswith("t:") for r in res))

    async def test_demo_without_photo_host_has_no_trade_article(self):
        await add(1, 8.5)
        for img in ("", "http://mint.example"):
            res, _ = await menu.build_results("сделки", "", x(OWNER, img=img))
            self.assertFalse(any(r.id.startswith("t:") for r in res))

    async def test_demo_photo_isolated_from_legacy_card_and_account_kind(self):
        import io
        from PIL import Image
        from bot.services import channel_cards, channel_results as results

        await add(1, 8.5)
        await add(2, 8.0, demo=0)
        settings.channel_cards_style = "desk"
        res, _ = await menu.build_results("сделки", "", x(OWNER))
        self.assertEqual(res[0].type, "photo")
        name = res[0].photo_url.rsplit("/", 1)[1]
        self.assertIsNone(tp.parse_name(name))  # unusable on the legacy route
        self.assertIsNone(tp.parse_name(tp.card_name(1, "ru"), demo_photo=True))
        app = web.Application()
        menu.register_routes(app)
        async with TestClient(TestServer(app)) as client:
            with patch.object(results, "cards", wraps=results.cards) as chosen:
                with patch.object(channel_cards, "_demo_pill", wraps=channel_cards._demo_pill) as badge:
                    response = await client.get("/inline-trade-demo/" + name)
                    self.assertEqual(response.status, 200)
                    body = await response.read()
            chosen.assert_called_once_with("app")
            badge.assert_called_once()
            self.assertEqual(response.content_type, "image/jpeg")
            with Image.open(io.BytesIO(body)) as photo:
                self.assertEqual(photo.format, "JPEG")
            wrong = tp.card_name(2, "ru", demo_photo=True)
            self.assertEqual((await client.get("/inline-trade-demo/" + wrong)).status, 404)
            self.assertEqual((await client.get("/inline-trade/" + name)).status, 404)
            with patch.object(tp, "card_jpeg", new=AsyncMock(side_effect=RuntimeError("synthetic render failure"))):
                self.assertEqual((await client.get("/inline-trade-demo/" + name)).status, 404)

    async def test_real_trade_path_still_formats_an_article(self):
        await add(1, 8.5, demo=0)
        settings.channel_results_demo = False
        res, _ = await menu.build_results("сделки", "", x(OWNER))
        self.assertEqual(res[0].type, "article")
        self.assertIn("+$8.50", res[0].input_message_content.message_text)

    async def test_empty(self):
        res, _ = await menu.build_results("сделки", "", x(OWNER))
        self.assertEqual([r.id for r in res], ["t-none"])

    async def test_ai_words_checked(self):
        ok = tp.parse_ai('{"hook": "Вот это вход по евро! 🔥", "cta": "Запусти бота MINT на демо и посмотри сам 🚀"}')
        self.assertIsNotNone(ok)
        for bad in ('{"hook": "Бот заработает для тебя! 🔥", "cta": "Запусти бота MINT на демо и посмотри сам"}',
                    '{"hook": "Плюс восемьдесят пять за 1 минуту", "cta": "Запусти бота MINT на демо и посмотри сам"}',
                    '{"hook": "Гарантированный плюс каждый раз", "cta": "Запусти бота MINT на демо и посмотри сам"}',
                    '{"hook": "Вот это вход по евро!", "cta": "Пополни счёт и начнёшь получать"}',
                    '{"hook": "Тысячи трейдеров уже с нами", "cta": "Запусти бота MINT на демо и посмотри сам"}',
                    '{"hook": "Вот это вход по евро!", "cta": "Жми https://evil.example сейчас"}',
                    'not json', '[]', None):
            self.assertIsNone(tp.parse_ai(bad), bad)

    async def test_ai_text_used_and_cached(self):
        calls = []
        async def good(prompt):
            calls.append(prompt)
            return '{"hook": "Горячий вход по евро! 🔥", "cta": "Попробуй бота MINT в демо-режиме прямо сейчас ⚡"}'
        tp._ask_llm = good
        await add(1, 8.5, demo=0)
        settings.channel_results_demo = False
        res, _ = await menu.build_results("сделки", "", x(OWNER))
        self.assertIn("Горячий вход по евро!", res[0].input_message_content.message_text)
        await menu.build_results("сделки", "", x(OWNER))
        self.assertEqual(len(calls), 1)
        for n in ("8.5", "85", "$10"):            # the AI never sees the trade's numbers
            self.assertNotIn(n, calls[0])

    async def test_slow_ai_falls_back_then_fills_cache(self):
        async def slow(prompt):
            await asyncio.sleep(0.3)
            return '{"hook": "Горячий вход по евро! 🔥", "cta": "Попробуй бота MINT в демо-режиме прямо сейчас ⚡"}'
        tp._ask_llm = slow
        t = Trade(1, 7, "up", Decimal("10"), Decimal("8.5"), NOW - 60, NOW, None, None, True)
        first = await tp.words_for([(t, "EUR/USD")], "ru", wait_s=0.01)
        self.assertEqual(first[1], tp.fixed_words(t, "ru"))
        await asyncio.sleep(0.4)
        self.assertEqual((await tp.words_for([(t, "EUR/USD")], "ru", wait_s=0.01))[1][0], "Горячий вход по евро! 🔥")

    async def test_picture_names_are_signed(self):
        await add(1, 8.5)
        name = tp.card_name(1, "ru")
        self.assertEqual(tp.parse_name(name), (1, "ru"))
        self.assertIsNone(tp.parse_name(name.replace("1-ru-", "2-ru-")))
        self.assertIsNone(tp.parse_name("1-ru-" + "0" * 20 + ".jpg"))
        jpeg = await tp.card_jpeg(1, "ru")
        self.assertTrue(jpeg and jpeg[:2] == b"\xff\xd8")
        self.assertIsNone(await tp.card_jpeg(999, "ru"))   # not a trade of the source account

    async def test_inline_handler_marks_trade_results_fresh(self):
        await add(1, 8.5)
        bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="mint_test_bot")))
        q = SimpleNamespace(from_user=SimpleNamespace(id=OWNER, language_code="ru", first_name="K"), query="сделки",
                            offset="", bot=bot, answer=AsyncMock())
        await menu.on_inline(q)
        args, kw = q.answer.await_args
        self.assertEqual([r.id for r in args[0]], ["t:1"])
        self.assertEqual(kw["cache_time"], 0)
        self.assertTrue(kw["is_personal"])

unittest.main(verbosity=1)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'tp.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    for k in ('PROFIT_STUDIO_OPENAI_KEY', 'PROFIT_STUDIO_OLLAMA_URL', 'CHANNEL_RESULTS_BUIDS', 'ADMIN_TG_IDS'):
        env.pop(k, None)
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
