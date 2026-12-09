"""Repost from a source channel: our links only, source line always, off by default."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_channel_repost_contract(tmp_path):
    script = r'''
import asyncio, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from bot.config import settings
from bot.services import channel_repost as cr

OUR = -1002000000001
SRC = -1003000000002

def bot():
    ok = AsyncMock(return_value=SimpleNamespace(message_id=1))
    return SimpleNamespace(send_message=ok, send_photo=AsyncMock(return_value=SimpleNamespace(message_id=2)),
                           send_video=AsyncMock(), send_animation=AsyncMock(), send_document=AsyncMock(),
                           send_media_group=AsyncMock())

def msg(html_text, *, photo=False, kb=None, group=None, origin="MINT TRADE | COMMUNITY", mid=10):
    return SimpleNamespace(
        message_id=mid, chat=SimpleNamespace(id=SRC, username=None), html_text=html_text,
        text=None if photo else html_text, caption=html_text if photo else None,
        photo=[SimpleNamespace(file_id="P")] if photo else None, video=None, animation=None, document=None,
        reply_markup=kb, media_group_id=group,
        forward_origin=SimpleNamespace(chat=SimpleNamespace(title=origin)) if origin else None)

class Repost(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings.channel_repost_enabled = True
        settings.channel_repost_source = str(SRC)
        settings.channel_repost_source_name = ""
        settings.channel_repost_replace = "@their_trader=>@our_manager"
        settings.channel_id = str(OUR)
        settings.bot_public_url = "https://t.me/our_bot"
        settings.partner_ref_url = "https://bdclick.app/smart/OURS"
        settings.community_url = "https://t.me/our_channel"
        settings.manager_username = "@our_manager"
        settings.support_url = ""
        cr._albums.clear()

    def test_off_by_default(self):
        from bot.config import Settings
        self.assertFalse(Settings().channel_repost_enabled)

    def test_only_source_chat(self):
        self.assertTrue(cr.is_source(SimpleNamespace(id=SRC, username=None)))
        self.assertFalse(cr.is_source(SimpleNamespace(id=OUR, username=None)))

    async def test_text_links_mentions_and_source(self):
        b = bot()
        text = ('Copy trading is live ⚡ <a href="https://bdclick.app/smart/THEIRS">register</a> '
                'or https://t.me/binodex_bot?start=XYZ, DM @their_trader and t.me/+TheirChannel')
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="START COPYTRADING", url="https://t.me/their_bot?start=abc")],
            [InlineKeyboardButton(text="JOIN", url="https://bdclick.app/smart/THEIRS")],
            [InlineKeyboardButton(text="cb", callback_data="x")],
            [InlineKeyboardButton(text="site", url="https://their-site.example")]])
        self.assertEqual(await cr.handle(msg(text, kb=kb), b), "posted")
        args, kw = b.send_message.await_args
        self.assertEqual(args[0], OUR)
        out = args[1]
        for bad in ("THEIRS", "binodex_bot", "their_trader", "TheirChannel", "XYZ"):
            self.assertNotIn(bad, out)
        self.assertIn('href="https://bdclick.app/smart/OURS"', out)
        self.assertIn("https://t.me/our_bot?start=channel", out)
        self.assertIn("@our_manager", out)
        self.assertIn("Trader: MINT TRADE | COMMUNITY", out)
        self.assertIn("risk", out.lower())
        urls = [btn.url for row in kw["reply_markup"].inline_keyboard for btn in row]
        self.assertEqual(urls, ["https://t.me/our_bot?start=channel", "https://bdclick.app/smart/OURS"])

    async def test_photo_caption_and_off_switch(self):
        b = bot()
        self.assertEqual(await cr.handle(msg("+$500 today", photo=True), b), "posted")
        kw = b.send_photo.await_args.kwargs
        self.assertIn("Trader:", kw["caption"])
        settings.channel_repost_enabled = False
        self.assertEqual(await cr.handle(msg("x", photo=True), b), "off")
        self.assertEqual(b.send_photo.await_count, 1)

    async def test_album_sent_once_with_caption(self):
        b = bot()
        cr.ALBUM_WAIT_S = 0.05
        await cr.handle(msg("album", photo=True, group="g1", mid=1), b)
        await cr.handle(msg("", photo=True, group="g1", mid=2), b)
        await asyncio.sleep(0.2)
        b.send_media_group.assert_awaited_once()
        items = b.send_media_group.await_args.args[1]
        self.assertEqual(len(items), 2)
        self.assertIn("Trader:", items[0].caption)

    async def test_admin_forward_in_dm(self):
        import bot.admin_access as acc
        async def allowed(uid, scope="editor"): return uid == 7
        acc.allowed = allowed
        b = bot()
        answer = AsyncMock()
        m = msg("from DM https://bdclick.app/smart/THEIRS")
        m.chat = SimpleNamespace(id=7, type="private", username=None)
        m.from_user = SimpleNamespace(id=7)
        m.answer = answer
        self.assertTrue(await cr._admin_forward(m))
        await cr.on_forward_to_bot(m, b)
        self.assertIn("bdclick.app/smart/OURS", b.send_message.await_args.args[1])
        answer.assert_awaited_once_with("✅ Опубликовано в канале")
        stranger = msg("x"); stranger.from_user = SimpleNamespace(id=8)
        self.assertFalse(await cr._admin_forward(stranger))
        plain = msg("x", origin=None); plain.from_user = SimpleNamespace(id=7)
        self.assertFalse(await cr._admin_forward(plain))           # not a forward: normal bot flow

    def test_group_source_filter(self):
        m = msg("x")
        self.assertTrue(cr._from_source_group(m))
        m.chat = SimpleNamespace(id=-100555, username=None)
        self.assertFalse(cr._from_source_group(m))

unittest.main(argv=["x"], exit=True)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'cr.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    for k in ('CHANNEL_REPOST_ENABLED', 'CHANNEL_ID', 'COMMUNITY_URL'):
        env.pop(k, None)
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
