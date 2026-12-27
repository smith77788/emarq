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
        settings.platform_deposit_url = ""
        settings.manager_username = ""; settings.support_url = ""
        settings.channel_promo_code = ""; settings.channel_promo_percent = 0
        settings.channel_promo_terms = ""; settings.channel_promo_until = ""
        settings.channel_promo_min_deposit = ""; settings.channel_promo_max_bonus = ""
        settings.channel_website_url = ""; settings.channel_ios_url = ""; settings.channel_android_url = ""
        settings.channel_posts_targets = ""; settings.channel_premium_emoji = False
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
        self.assertIn("demo", args[1].lower())
        labels = [b.text for row in kw["reply_markup"].inline_keyboard for b in row]
        self.assertTrue(labels[0].endswith("LET'S GO"))
        self.assertTrue(labels[1].endswith("SIGN ME UP"))
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 13, 0)), [])   # outside every window

    async def test_one_rhythm_with_the_autopilot(self):
        """An autopilot post 10 minutes ago holds the morning post back; it goes after the gap."""
        async with aiosqlite.connect(_db_file()) as db:
            await db.execute("INSERT INTO channel_post(kind,key,at,message_id) VALUES('digest','x',?,9)",
                             (int(kyiv(2026, 12, 10, 9, 55)),))
            await db.commit()
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 5)), [])
        self.bot.send_message.assert_not_awaited()
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 41)), [("morning", "posted")])
        # and the autopilot waits for the autoposts the same way
        from bot.services import channel_gap
        self.assertTrue(await channel_gap.too_soon(kyiv(2026, 12, 10, 11, 0), CH))
        self.assertFalse(await channel_gap.too_soon(kyiv(2026, 12, 10, 11, 27), CH))

    async def test_autopilot_posts_stay_out_while_autoposts_run(self):
        self.assertTrue(channel.autoposts_cover())
        self.assertEqual(await channel.publish("evening", self.bot, kyiv(2026, 12, 10, 19, 5)), "replaced")
        self.assertEqual(await channel.tick(self.bot, kyiv(2026, 12, 10, 19, 5)), [("evening", "replaced")])
        self.bot.send_message.assert_not_awaited()
        settings.channel_posts_targets = "-1003000000001:ru"       # autoposts go to another chat only
        self.assertFalse(channel.autoposts_cover())
        settings.channel_posts_targets = ""
        settings.channel_posts_enabled = False                     # toggle off: the autopilot posts again
        self.assertFalse(channel.autoposts_cover())

    async def test_owner_hears_when_source_account_has_no_trades(self):
        from bot.services import channel_alerts as al
        now = kyiv(2026, 12, 10, 12, 0)
        # pure rules: never signed in / sign-in expired / a day without trades / fine
        self.assertEqual(al.problem(555, None, None, now, False)[0], "signin")
        self.assertEqual(al.problem(555, int(now) - 60, int(now) - 60, now, False)[0], "expired")
        self.assertEqual(al.problem(555, res.NO_EXPIRY, int(now) - 25 * 3600, now, True)[0], "quiet")
        self.assertIn("демо-сделок", al.problem(555, res.NO_EXPIRY, None, now, True)[1])
        self.assertIsNone(al.problem(555, res.NO_EXPIRY, int(now) - 3600, now, False))
        # the account never signed in to the bot: the owner is told once, again only after a day
        settings.admin_tg_ids = "4242"
        settings.channel_results_buids = "555"
        await add(1, 555, 100, 92, now - 3600)
        sent = await al.check(self.bot, now, force=True)
        self.assertEqual(len(sent), 1)
        self.assertIn("не вошёл в бота", sent[0])
        # every owner gets it (ADMIN_TG_IDS plus the built-in project owner)
        self.assertIn(4242, [c.args[0] for c in self.bot.send_message.await_args_list])
        self.assertEqual(await al.check(self.bot, now + 3600, force=True), [])
        self.assertEqual(len(await al.check(self.bot, now + al.REPEAT_S + 1, force=True)), 1)
        settings.channel_posts_enabled = False                    # autoposts off: nothing to warn about
        self.assertEqual(await al.check(self.bot, now + 3 * al.REPEAT_S, force=True), [])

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
        kw = self.bot.send_photo.await_args.kwargs
        cap = kw["caption"]
        self.assertTrue(cap.startswith("🔥🔥🔥 <b>"), cap)
        self.assertIn("+$84", cap.splitlines()[0])
        self.assertIn("2 trades · 1 won · 1 lost", cap)
        self.assertIn("The first trade lost. The run still closed in profit.", cap)
        self.assertIn("lose your deposit", cap)
        self.assertNotIn("earn", cap.lower())
        urls = [b.url for row in kw["reply_markup"].inline_keyboard for b in row]
        self.assertEqual(urls, ["https://t.me/our_bot?start=channel", "https://bdclick.app/smart/OURS"])
        # the same series is not posted again at 20:00
        out = await cp.tick(self.bot, kyiv(2026, 12, 10, 20, 5))
        self.assertEqual(out, [("series", "skipped")])
        self.assertEqual(self.bot.send_photo.await_count, 1)

    async def test_day_stats_yesterday(self):
        settings.channel_results_buids = "555"
        settings.channel_posts_lang = "ru"
        await add(1, 555, 100, 92, kyiv(2026, 12, 9, 15, 0))
        await add(2, 555, 100, -100, kyiv(2026, 12, 9, 16, 0))
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 5)), [("morning", "posted")])
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 30)), [("morning", "duplicate")])  # gap
        out = await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 51))
        self.assertEqual(out, [("morning", "duplicate"), ("daystats", "posted")])
        cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertTrue(cap.startswith("<b>"), cap)   # no 🔥 on a red day
        self.assertIn("−$8", cap.splitlines()[0])
        self.assertIn("9 декабря", cap.splitlines()[0])
        self.assertIn("2 сделки · 1 в плюс · 1 в минус", cap)
        self.assertNotIn("blockquote", cap)        # no manager configured → no «напиши нам»
        self.assertNotIn("зарабат", cap)

    async def test_week_stats_on_monday(self):
        settings.channel_results_buids = "555"
        settings.manager_username = "@our_manager"
        await add(1, 555, 100, 92, kyiv(2026, 12, 7, 15, 0))       # Mon of the last full week
        await add(2, 555, 100, 92, kyiv(2026, 12, 13, 22, 0))      # Sun
        await add(3, 555, 100, -100, kyiv(2026, 12, 14, 8, 0))     # this week: not counted
        tue = await cp.tick(self.bot, kyiv(2026, 12, 15, 11, 55))
        self.assertNotIn("weekstats", [k for k, _ in tue])                          # Tuesday: no week post
        first = await cp.tick(self.bot, kyiv(2026, 12, 14, 11, 5))                  # Sunday's day stats first
        self.assertEqual(first, [("daystats", "posted")])
        out = await cp.tick(self.bot, kyiv(2026, 12, 14, 11, 51))                   # 45 min later: the week
        self.assertIn(("weekstats", "posted"), out)
        cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("Dec 7–13", cap.splitlines()[0])
        self.assertIn("+$184", cap.splitlines()[0])
        self.assertIn("<blockquote>", cap)
        urls = [b.url for row in self.bot.send_photo.await_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertIn("https://t.me/our_manager", urls)

    async def test_promo_only_with_real_config(self):
        mon = kyiv(2026, 12, 14, 13, 5)
        settings.channel_promo_code = "MINT50"; settings.channel_promo_percent = 50
        self.assertNotIn(("promo", "posted"), await cp.tick(self.bot, mon))   # no terms → no post
        settings.channel_promo_terms = "Min deposit $20. Bonus needs x50 trading volume within 14 days."
        settings.channel_promo_until = "2026-12-13"
        self.assertNotIn(("promo", "posted"), await cp.tick(self.bot, mon + 3600))   # expired
        settings.channel_promo_until = "2026-12-20"
        cp_mon2 = kyiv(2026, 12, 17, 13, 5)                                         # Thursday: official form
        self.assertIn(("promo", "posted"), await cp.tick(self.bot, cp_mon2))
        text = self.bot.send_message.await_args.args[1]
        self.assertIn("<code>MINT50</code>", text)
        self.assertIn("+50%", text)
        self.assertIn("x50 trading volume", text)
        self.assertIn("Valid until Dec 20, inclusive.", text)
        self.assertNotIn("earn", text.lower())

    async def test_postpreview_goes_to_owner_not_channel(self):
        settings.channel_results_buids = "555"
        settings.admin_tg_ids = "4242"
        await add(1, 555, 100, 92, time.time() - 600)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=4242), answer=AsyncMock(), answer_photo=AsyncMock())
        await cp.cmd_postpreview(msg, SimpleNamespace(args="series"))
        msg.answer_photo.assert_awaited_once()
        self.assertIn("🔥🔥🔥", msg.answer_photo.await_args.kwargs["caption"])
        self.bot.send_photo.assert_not_awaited()
        async with aiosqlite.connect(_db_file()) as db:
            n = (await (await db.execute("SELECT COUNT(*) FROM channel_autopost")).fetchone())[0]
        self.assertEqual(n, 0)                                       # no slot taken
        stranger = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock(), answer_photo=AsyncMock())
        await cp.cmd_postpreview(stranger, SimpleNamespace(args="series"))
        stranger.answer.assert_not_awaited()
        stranger.answer_photo.assert_not_awaited()

    async def test_failed_send_releases_slot(self):
        self.bot.send_message.side_effect = RuntimeError("chat not found")
        now = kyiv(2026, 12, 10, 10, 5)
        self.assertEqual(await cp.tick(self.bot, now), [("morning", "failed")])
        self.assertEqual(await cp.tick(self.bot, now + 60), [])            # retry backoff
        self.bot.send_message.side_effect = None
        self.assertEqual(await cp.tick(self.bot, now + cp.RETRY_S + 1), [("morning", "posted")])

    async def test_premium_emoji_in_caption_and_buttons(self):
        settings.channel_premium_emoji = True
        now = kyiv(2026, 12, 10, 10, 5)
        self.assertEqual(await cp.tick(self.bot, now), [("morning", "posted")])
        args, kw = self.bot.send_message.await_args
        self.assertIn('<tg-emoji emoji-id="', args[1])
        btn = kw["reply_markup"].inline_keyboard[0][0]
        from bot import premium_emoji as pe
        self.assertEqual(btn.icon_custom_emoji_id, pe.GREEN)
        self.assertEqual(btn.text, "LET'S GO")

    async def test_premium_refused_falls_back_to_plain(self):
        from aiogram.exceptions import TelegramBadRequest
        settings.channel_premium_emoji = True
        ok = SimpleNamespace(message_id=9)
        self.bot.send_message.side_effect = [TelegramBadRequest(method=None, message="Bad Request: DOCUMENT_INVALID"), ok]
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 10, 5)), [("morning", "posted")])
        self.assertEqual(self.bot.send_message.await_count, 2)
        args, kw = self.bot.send_message.await_args
        self.assertNotIn("tg-emoji", args[1])
        btn = kw["reply_markup"].inline_keyboard[0][0]
        self.assertIsNone(btn.icon_custom_emoji_id)
        self.assertEqual(btn.text, "🟢 LET'S GO")

    async def test_several_targets_each_once_in_own_language(self):
        settings.channel_posts_targets = "-1003000000001:ru, @our_channel_en:en, junk"
        now = kyiv(2026, 12, 10, 10, 5)
        self.assertEqual(await cp.tick(self.bot, now), [("morning", "posted"), ("morning", "posted")])
        sent = {c.args[0]: c.args[1] for c in self.bot.send_message.await_args_list}
        self.assertEqual(set(sent), {-1003000000001, "@our_channel_en"})
        self.assertIn("демо", sent[-1003000000001].lower())
        self.assertIn("demo", sent["@our_channel_en"].lower())
        self.assertEqual(await cp.tick(self.bot, now + 60), [("morning", "duplicate"), ("morning", "duplicate")])

    async def test_one_target_failing_does_not_block_another(self):
        settings.channel_posts_targets = "-1003000000001:ru,@our_channel_en:en"
        async def flaky(chat, text, **kw):
            if chat == -1003000000001:
                raise RuntimeError("chat not found")
            return SimpleNamespace(message_id=7)
        self.bot.send_message.side_effect = flaky
        now = kyiv(2026, 12, 10, 10, 5)
        self.assertEqual(await cp.tick(self.bot, now), [("morning", "failed"), ("morning", "posted")])
        self.bot.send_message.side_effect = None
        out = await cp.tick(self.bot, now + cp.RETRY_S + 1)
        self.assertEqual(out, [("morning", "posted"), ("morning", "duplicate")])

    async def test_series_goes_to_each_target_once(self):
        settings.channel_results_buids = "555"
        settings.channel_posts_targets = "-1003000000001:ru,@our_channel_en:en"
        t0 = kyiv(2026, 12, 10, 13, 0)
        await add(1, 555, 100, 92, t0)
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 14, 5)), [("series", "posted"), ("series", "posted")])
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 20, 5)), [("series", "skipped"), ("series", "skipped")])
        self.assertEqual(self.bot.send_photo.await_count, 2)

    async def test_demo_trades_only_with_flag_and_marked_on_the_card(self):
        settings.channel_results_buids = "555"
        t0 = kyiv(2026, 12, 10, 13, 0)
        await add(1, 555, 900, 828, t0, demo=1)                   # a demo win
        # flag off: the channel shows the real account only, the demo trade is not posted
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 14, 5)), [("series", "skipped")])
        self.bot.send_photo.assert_not_awaited()
        # flag on (owner's choice while there is no real account): posted with a card that carries
        # the big «Демо-счёт» badge, so the text itself says nothing about the demo
        settings.channel_results_demo = True
        post = await cp.build("series", kyiv(2026, 12, 10, 14, 6), "en", "#t")
        self.assertIsNotNone(post)
        self.assertTrue(post.demo and post.photo)
        self.assertTrue(post.photo.startswith(b"\x89PNG"))
        self.assertIn("+$828", post.text)
        self.assertNotIn("demo", post.text.lower())
        self.assertNotIn("our real account", post.text)
        ru = await cp.build("series", kyiv(2026, 12, 10, 14, 6), "ru", "#t2")
        self.assertNotIn("демо", ru.text.lower())
        self.assertNotIn("виртуал", ru.text.lower())
        # the Broker Desk card has no big badge: its caption keeps one short demo line
        settings.channel_cards_style = "desk"
        try:
            desk = await cp.build("series", kyiv(2026, 12, 10, 14, 6), "ru", "#t4")
            self.assertIn("Демо-счёт.", desk.text)
            self.assertNotIn("виртуал", desk.text.lower())
        finally:
            settings.channel_cards_style = "app"
        # an explicit real request never shows the demo trade
        self.assertIsNone(await cp.build("series", kyiv(2026, 12, 10, 14, 6), "en", "#t3", demo=False))
        settings.channel_results_demo = False
        await add(2, 555, 100, 92, t0 + 3 * 3600)                 # a real trade
        self.assertEqual(await cp.tick(self.bot, kyiv(2026, 12, 10, 20, 5)), [("series", "posted")])
        cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("+$92", cap)
        self.assertIn("Make a deposit.", cap)
        self.assertNotIn("demo account", cap.lower())

    async def test_postnow_demo_argument_builds_demo_post(self):
        settings.admin_tg_ids = "4242"
        settings.channel_results_buids = "555"
        settings.channel_posts_targets = "-1003000000001:en"
        t0 = time.time() - 600
        await add(11, 555, 300, 270, int(t0), demo=1)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=4242), answer=AsyncMock(), answer_photo=AsyncMock(),
                              bot=self.bot)
        await cp.cmd_postnow(msg, SimpleNamespace(args="series demo"))
        cap = msg.answer_photo.await_args.kwargs["caption"]
        self.assertIn("+$270", cap)
        self.assertNotIn("demo", cap.lower())             # the card carries the demo badge
        token = next(iter(cp._pending))
        self.assertTrue(all(p.demo and p.photo for _c, _t, p in cp._pending[token]["items"]))
        cp._pending.clear()

    async def test_postnow_preview_then_confirm_publishes(self):
        settings.admin_tg_ids = "4242"
        settings.channel_promo_code = "MINT50"; settings.channel_promo_percent = 50
        settings.channel_promo_terms = "Min deposit $20."
        settings.channel_posts_targets = "-1003000000001:ru,@our_channel_en:en"
        msg = SimpleNamespace(from_user=SimpleNamespace(id=4242), answer=AsyncMock(), answer_photo=AsyncMock(),
                              bot=self.bot)
        await cp.cmd_postnow(msg, SimpleNamespace(args="promo_official"))
        self.bot.send_message.assert_not_awaited()                      # nothing published before the confirm
        previews = [c.args[0] for c in msg.answer.await_args_list]
        self.assertTrue(any("<code>MINT50</code>" in p for p in previews))
        kb = msg.answer.await_args.kwargs["reply_markup"]
        go = kb.inline_keyboard[0][0].callback_data
        self.assertTrue(go.startswith("cpn:go:"))
        stranger = SimpleNamespace(from_user=SimpleNamespace(id=1), data=go, answer=AsyncMock(),
                                   message=SimpleNamespace(edit_text=AsyncMock()), bot=self.bot)
        await cp.cb_postnow(stranger)
        self.bot.send_message.assert_not_awaited()                      # only an owner can confirm
        cq = SimpleNamespace(from_user=SimpleNamespace(id=4242), data=go, answer=AsyncMock(),
                             message=SimpleNamespace(edit_text=AsyncMock()), bot=self.bot)
        await cp.cb_postnow(cq)
        sent = {c.args[0]: c.args[1] for c in self.bot.send_message.await_args_list}
        self.assertEqual(set(sent), {-1003000000001, "@our_channel_en"})
        self.assertIn("Новый бонус", sent[-1003000000001])
        self.assertIn("New bonus", sent["@our_channel_en"])
        await cp.cb_postnow(cq)                                          # a second press does nothing
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_postnow_choose_where_to_publish(self):
        settings.admin_tg_ids = "4242"
        settings.channel_posts_targets = "-1003000000001:ru,@our_channel_en:en"
        settings.channel_promo_code = "MINT50"; settings.channel_promo_percent = 50
        settings.channel_promo_terms = "Min deposit $20."
        msg = SimpleNamespace(from_user=SimpleNamespace(id=4242), answer=AsyncMock(), answer_photo=AsyncMock(),
                              bot=self.bot)
        # «себе»: only the owner's own chat with the bot
        await cp.cmd_postnow(msg, SimpleNamespace(args="promo_official ru себе"))
        token = next(iter(cp._pending))
        self.assertEqual([c for c, _t, _p in cp._pending[token]["items"]], [4242])
        cp._pending.clear()
        # buttons under the preview: one chat only, or only to the owner
        await cp.cmd_postnow(msg, SimpleNamespace(args="promo_official"))
        kb = msg.answer.await_args.kwargs["reply_markup"]
        datas = [b.callback_data for row in kb.inline_keyboard for b in row]
        one = next(d for d in datas if d.startswith("cpn:one:") and d.endswith(":1"))
        me = next(d for d in datas if d.startswith("cpn:me:"))
        self.assertEqual(one.split(":")[2], me.split(":")[2])
        cq = SimpleNamespace(from_user=SimpleNamespace(id=4242), data=one, answer=AsyncMock(),
                             message=SimpleNamespace(edit_text=AsyncMock()), bot=self.bot)
        await cp.cb_postnow(cq)
        self.assertEqual([c.args[0] for c in self.bot.send_message.await_args_list], ["@our_channel_en"])
        await cp.cmd_postnow(msg, SimpleNamespace(args="promo_official"))
        kb = msg.answer.await_args.kwargs["reply_markup"]
        me = next(b.callback_data for row in kb.inline_keyboard for b in row if b.callback_data.startswith("cpn:me:"))
        cq.data = me
        await cp.cb_postnow(cq)
        self.assertEqual(self.bot.send_message.await_args_list[-1].args[0], 4242)
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_postnow_text_edit_before_and_after_publishing(self):
        settings.admin_tg_ids = "4242"
        settings.channel_results_buids = "555"
        settings.channel_posts_targets = "@test_chan:ru"
        await add(21, 555, 300, 270, int(time.time() - 600), demo=1)
        self.bot.edit_message_caption = AsyncMock()
        self.bot.edit_message_text = AsyncMock()
        msg = SimpleNamespace(from_user=SimpleNamespace(id=4242), chat=SimpleNamespace(type="private"),
                              answer=AsyncMock(), answer_photo=AsyncMock(), bot=self.bot)
        await cp.cmd_postnow(msg, SimpleNamespace(args="series demo"))
        kb = msg.answer.await_args.kwargs["reply_markup"]
        edit = kb.inline_keyboard[1][0].callback_data
        self.assertTrue(edit.startswith("cpe:p:"))
        cq = SimpleNamespace(from_user=SimpleNamespace(id=4242), data=edit, answer=AsyncMock(),
                             message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock()), bot=self.bot)
        await cp.cb_edit(cq)
        new = SimpleNamespace(from_user=SimpleNamespace(id=4242), chat=SimpleNamespace(type="private"),
                              text="Мой текст", html_text="<b>Мой текст</b>", answer=AsyncMock(),
                              answer_photo=AsyncMock(), bot=self.bot)
        self.assertTrue(cp._awaiting_edit(new))
        await cp.on_edit_text(new)
        cap = new.answer_photo.await_args.kwargs["caption"]
        self.assertIn("<b>Мой текст</b>", cap)
        self.assertNotIn("Демо-счёт", cap)              # the card's big badge marks the demo, not the text
        go = new.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        cq.data = go
        await cp.cb_postnow(cq)
        sent_cap = self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("Мой текст", sent_cap)
        after = cq.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        self.assertTrue(after.startswith("cpe:c:"))
        cq.data = after
        await cp.cb_edit(cq)
        fix = SimpleNamespace(from_user=SimpleNamespace(id=4242), chat=SimpleNamespace(type="private"),
                              text="Исправил", html_text="Исправил, демо", answer=AsyncMock(), bot=self.bot)
        await cp.on_edit_text(fix)
        kw = self.bot.edit_message_caption.await_args.kwargs
        self.assertEqual((kw["chat_id"], kw["message_id"]), ("@test_chan", 6))
        self.assertIn("Исправил, демо", kw["caption"])
        self.assertIsNotNone(kw["reply_markup"])        # the post keeps its buttons
        stranger = SimpleNamespace(from_user=SimpleNamespace(id=1), chat=SimpleNamespace(type="private"),
                                   text="x", html_text="x")
        self.assertFalse(cp._awaiting_edit(stranger))
        cp._pending.clear(); cp._published.clear(); cp._editing.clear()

    async def test_postnow_one_chat_and_language_and_cancel(self):
        settings.admin_tg_ids = "4242"
        settings.channel_results_buids = "555"
        await add(1, 555, 100, 92, time.time() - 600)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=4242), answer=AsyncMock(), answer_photo=AsyncMock(),
                              bot=self.bot)
        await cp.cmd_postnow(msg, SimpleNamespace(args="series ru @test_chan"))
        cap = msg.answer_photo.await_args.kwargs["caption"]
        self.assertIn("сделк", cap)
        kb = msg.answer.await_args.kwargs["reply_markup"]
        cancel = kb.inline_keyboard[0][1].callback_data
        cq = SimpleNamespace(from_user=SimpleNamespace(id=4242), data=cancel, answer=AsyncMock(),
                             message=SimpleNamespace(edit_text=AsyncMock()), bot=self.bot)
        await cp.cb_postnow(cq)
        self.bot.send_photo.assert_not_awaited()
        await cp.cmd_postnow(msg, SimpleNamespace(args="series ru @test_chan"))
        go = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        cq.data = go
        await cp.cb_postnow(cq)
        self.assertEqual(self.bot.send_photo.await_args.args[0], "@test_chan")
        await cp.cmd_postnow(msg, SimpleNamespace(args="series ru @test_chan"))   # same series again: refused
        self.assertIn("Публиковать нечего", msg.answer.await_args.args[0])

unittest.main(argv=["x"], exit=True)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'cp.db'), 'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    for k in ('CHANNEL_POSTS_ENABLED', 'CHANNEL_ID', 'COMMUNITY_URL'):
        env.pop(k, None)
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
