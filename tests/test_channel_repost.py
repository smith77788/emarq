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


def test_channel_watch_public_feed(tmp_path):
    """Public reference channel without bot admin rights: t.me/s feed → our channel, baseline first, no dupes."""
    script = r'''
import asyncio, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
from bot.config import settings
from bot.services import channel_repost as cr, channel_watch as cw

OUR = -1002000000001

def post(num, body, extra=""):
    return f"""<div class="tgme_widget_message_wrap js-widget_message_wrap">
 <div class="tgme_widget_message text_not_supported_wrap js-widget_message" data-post="RefChan/{num}">
  <div class="tgme_widget_message_bubble">
   <div class="tgme_widget_message_author"><a class="tgme_widget_message_owner_name" href="https://t.me/RefChan"><span dir="auto">MINT TRADE | COMMUNITY</span></a></div>
   {extra}
   <div class="tgme_widget_message_text js-message_text" dir="auto">{body}</div>
  </div>
 </div></div>"""

PAGE1 = post(100, "old post")
PHOTO = ('<a class="tgme_widget_message_photo_wrap" href="https://t.me/RefChan/102" '
         'style="width:800px;background-image:url(\'https://cdn4.cdn-telegram.org/file/p1.jpg\')"></a>')
KB = ('<div class="tgme_widget_message_inline_keyboard"><div class="tgme_widget_message_inline_row">'
      '<a class="tgme_widget_message_inline_button url_button" href="https://t.me/their_bot?start=1">'
      '<span class="tgme_widget_message_inline_button_text">START</span></a></div></div>')
PAGE2 = PAGE1 + post(101, '<b>+$420</b> <i class="emoji" style="background-image:url(x)"><b>🔥</b></i><br/>'
                          'join <a href="https://bdclick.app/smart/THEIRS">here</a> &amp; DM @their_trader') \
              + post(102, "photo day", PHOTO + KB) \
              + '<div class="tgme_widget_message service_message js-widget_message" data-post="RefChan/103"></div>'

class Resp:
    def __init__(self, text=None, data=b""): self._t, self._d = text, data; self.headers = {}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    def raise_for_status(self): pass
    async def text(self): return self._t
    @property
    def content(self):
        d = self._d
        return SimpleNamespace(read=AsyncMock(return_value=d))

class Session:
    page = PAGE1
    def __init__(self, **kw): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    def get(self, url):
        assert url.startswith(("https://t.me/s/refchan", "https://cdn4.cdn-telegram.org/")), url
        return Resp(text=Session.page) if "t.me/s/" in url else Resp(data=b"JPEG")

aiohttp.ClientSession = Session

def bot():
    return SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock(), send_video=AsyncMock(),
                           send_media_group=AsyncMock())

class Watch(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings.channel_repost_enabled = True
        settings.channel_repost_source = "https://t.me/RefChan"
        settings.channel_repost_source_name = ""
        settings.channel_repost_replace = ""
        settings.channel_id = str(OUR)
        settings.bot_public_url = "https://t.me/our_bot"
        settings.partner_ref_url = "https://bdclick.app/smart/OURS"
        settings.community_url = "https://t.me/our_channel"
        settings.manager_username = "@our_manager"
        settings.support_url = ""

    def test_source_accepts_link(self):
        self.assertEqual(cw.source_name(), "refchan")
        self.assertTrue(cr.is_source(SimpleNamespace(id=-1, username="RefChan")))

    def test_parse(self):
        posts = cw.parse_feed(PAGE2, "refchan")
        self.assertEqual([p.id for p in posts], [100, 101, 102])       # service message skipped
        self.assertEqual(posts[1].html.split("\n")[0], "<b>+$420</b> 🔥")
        self.assertEqual(posts[2].media, [("photo", "https://cdn4.cdn-telegram.org/file/p1.jpg")])
        self.assertEqual(posts[2].buttons, [[("START", "https://t.me/their_bot?start=1")]])
        self.assertEqual(posts[0].owner, "MINT TRADE | COMMUNITY")

    async def test_baseline_then_new_posts_once(self):
        b = bot()
        Session.page = PAGE1
        self.assertEqual(await cw.tick(b), 0)                          # first run: only the baseline
        b.send_message.assert_not_awaited()
        Session.page = PAGE2
        self.assertEqual(await cw.tick(b), 2)
        text = b.send_message.await_args.args[1]
        self.assertEqual(b.send_message.await_args.args[0], OUR)
        for bad in ("THEIRS", "their_trader"):
            self.assertNotIn(bad, text)
        self.assertIn("bdclick.app/smart/OURS", text)
        self.assertIn("Trader: MINT TRADE | COMMUNITY", text)
        kw = b.send_photo.await_args.kwargs
        self.assertIn("photo day", kw["caption"])
        self.assertEqual(kw["reply_markup"].inline_keyboard[0][0].url, "https://t.me/our_bot?start=channel")
        self.assertEqual(await cw.tick(b), 0)                          # restart/next tick: no duplicates
        self.assertEqual(b.send_message.await_count, 1)

    async def test_off_and_retry(self):
        settings.channel_repost_enabled = False
        self.assertEqual(await cw.tick(bot()), 0)
        settings.channel_repost_enabled = True
        settings.channel_repost_source = "@retrychan"
        await cw.mark_seen("retrychan", 100)
        Session.page = PAGE2.replace("RefChan/", "retrychan/")
        orig = Session.get
        Session.get = lambda self, url: orig(self, url.replace("retrychan", "refchan"))
        b = bot(); b.send_message = AsyncMock(side_effect=RuntimeError("not admin"))
        for _ in range(3):
            await cw.tick(b)
        self.assertEqual(await cw.last_seen("retrychan"), 102)           # 101 gave up after 3 tries, 102 posted
        Session.get = orig

    async def test_forward_when_off_gets_answer(self):
        import bot.admin_access as acc
        async def allowed(uid, scope="editor"): return uid == 7
        acc.allowed = allowed
        settings.channel_repost_enabled = False
        m = SimpleNamespace(from_user=SimpleNamespace(id=7), forward_origin=SimpleNamespace(type="channel"),
                            media_group_id=None, caption=None, answer=AsyncMock())
        self.assertTrue(await cr._admin_forward(m))
        await cr.on_forward_to_bot(m, bot())
        self.assertIn("Репост выключен", m.answer.await_args.args[0])
        m.forward_origin = SimpleNamespace(type="user")
        self.assertFalse(await cr._admin_forward(m))                    # non-channel forwards: normal flow

unittest.main(argv=["x"], exit=True)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'cw.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    for k in ('CHANNEL_REPOST_ENABLED', 'CHANNEL_ID', 'COMMUNITY_URL', 'CHANNEL_REPOST_SOURCE'):
        env.pop(k, None)
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
