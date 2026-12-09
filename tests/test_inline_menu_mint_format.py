"""Default (MINT_EXTRAS_ENABLED off): the inline menu stays, in MINT's format — no rounds, hall, leagues, AI calls."""
import os
import subprocess
import sys
from pathlib import Path


def test_inline_menu_without_rounds(tmp_path):
    script = r'''
import asyncio, time, unittest
from pathlib import Path
from bot.config import settings
from bot.db.database import init_db
from bot.league import store, service
from bot.inline_menu import menu

PAIRS = [
    {"id": 7, "symbol": "EURUSD", "type": "currency", "scheduled_until": 0, "payout": 92,
     "min_timeframe": 5, "max_timeframe": 3600},
    {"id": 3, "symbol": "BTCUSD", "type": "crypto", "scheduled_until": 0, "payout": 95,
     "min_timeframe": 5, "max_timeframe": 3600},
]

class FakeApi:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return None
    async def pairs_binary(self): return PAIRS
    async def chart(self, asset_id, interval="5s", limit=60, start_time=None):
        now = int(time.time())
        return [[(now - 5 * i) * 1000, 0, 0, 0, "1.10000"] for i in range(limit, 0, -1)]

async def fake_api(): return FakeApi()
service._api = fake_api

GAME = ("hall", "round", "ai:", "x:top", "x:vs", "x:leagues", "x:me", "s:rank", "s:group", "post:dare")

class MintFormat(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.bot_public_url = "https://t.me/mint_test_bot"
        await init_db()
        await store.init()
        from bot.floor import store as hall_store
        await hall_store.init()
        from bot.inline_menu import store as inline_store
        await inline_store.init()
        menu._pairs_cache = (0.0, [])

    def x(self):
        return menu.Ctx(tg_id=42, lang="ru", bot="mint_test_bot", img_base="https://mint.example")

    async def test_no_rounds_anywhere(self):
        self.assertFalse(menu.games())
        for q in ("", "раунд", "зал", "топ10", "ии eur", "разделы", "посты", "лиги", "мои"):
            results, _ = await menu.build_results(q, "", self.x())
            got = [r.id for r in results]
            self.assertTrue(got, q)
            self.assertFalse([i for i in got if i.startswith(GAME)], (q, got))
            text = " ".join(r.input_message_content.message_text for r in results)
            self.assertNotIn("раунд", text.lower(), q)
        home, _ = await menu.build_results("", "", self.x())
        self.assertTrue(any(r.id.startswith("pair:") or ":" in r.id for r in home))

    def test_picker_has_no_round_or_hall(self):
        _, kb = menu.picker("ru")
        words = [b.switch_inline_query for row in kb.inline_keyboard for b in row if b.switch_inline_query]
        self.assertNotIn("раунд", words)
        self.assertNotIn("зал", words)
        self.assertIn("пары", words)

unittest.main(argv=["x"], exit=True)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'inline.db'), 'MINT_EXTRAS_ENABLED': '0'}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
