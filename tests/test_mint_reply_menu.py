"""The shipped MINT runtime uses its own bot namespace; test its serialized keyboard offline."""
import os
import subprocess
import sys
from pathlib import Path


def test_native_mint_reply_menu(tmp_path):
    script = r'''
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from bot import admin_console, registration as r
from bot.i18n import all_variants, available_langs, set_current_lang
from bot.premium_emoji import ALLOWED, CARD, GIFT, GLOBE, HOUSE, MINT, PERSON, QUESTION, ROCKET, SLOT, TROPHY
from bot.services.lead_msg_alert import _is_menu_tap


class MenuTests(unittest.TestCase):
    def setUp(self):
        set_current_lang("ru")
        r._kb_hints.clear()
        r.settings.mint_extras_enabled = False

    def test_unified_rows_and_native_styles(self):
        dump = r.main_reply_kb().model_dump(exclude_none=True)
        self.assertEqual([len(row) for row in dump["keyboard"]], [1, 2, 2, 2, 1, 1])
        self.assertTrue(dump["resize_keyboard"])
        self.assertTrue(dump["is_persistent"])
        self.assertEqual(dump["keyboard"][0][0],
                         {"text": "Автотрейд · демо", "icon_custom_emoji_id": ROCKET, "style": "success"})
        self.assertEqual([[button["icon_custom_emoji_id"] for button in row] for row in dump["keyboard"]],
                         [[ROCKET], [CARD, PERSON], [SLOT, MINT], [TROPHY, GIFT], [QUESTION], [HOUSE]])
        with patch.object(r.settings, "mint_extras_enabled", True):
            row = r.main_reply_kb().keyboard[4]
            self.assertEqual([b.icon_custom_emoji_id for b in row], [GLOBE, QUESTION])
        live = r.main_reply_kb(False).keyboard[0][0]
        self.assertEqual((live.text, live.style), ("Автотрейд · реал", "primary"))
        owner = r.main_reply_kb(administrator=True)
        self.assertEqual(owner.keyboard[-1][0].text, admin_console.TITLE)

    def test_every_locale_routes_enhanced_and_plain_text_without_collisions(self):
        groups = (("launch_demo", r._LAUNCH_TEXTS), ("topup", r._TOPUP_TEXTS),
                  ("account", r._ACCOUNT_TEXTS), *((key, r.reply_texts(key)) for key in ("wheel", "mints", "levels", "invite")),
                  ("faq", r._FAQ_TEXTS), ("home", r._HOME_TEXTS))
        for locale in available_langs():
            set_current_lang(locale)
            with self.subTest(locale=locale):
                for demo in (False, True):
                    for decorated in (False, True):
                        btns = [b for row in r.main_reply_kb(demo, decorated=decorated).keyboard for b in row]
                        for b, (_, candidates) in zip(btns, groups, strict=True):
                            self.assertIn(b.text, candidates)
                            self.assertTrue(_is_menu_tap(b.text))
                            self.assertEqual(sum(b.text in labels for _, labels in groups), 1)
                            if decorated:
                                self.assertIn(b.icon_custom_emoji_id, ALLOWED)
                            else:
                                self.assertIsNone(b.icon_custom_emoji_id)
                                self.assertIsNone(b.style)
        for name, matches in (*groups, ("launch_real", r._LAUNCH_TEXTS)):
            self.assertTrue(all_variants("rbtn_" + name) <= matches)

    def test_old_tap_refreshes_keyboard_once_and_keeps_admin_row(self):
        async def scenario():
            bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=87)))
            msg = SimpleNamespace(bot=bot, chat=SimpleNamespace(id=42), from_user=SimpleNamespace(id=42),
                                  delete=AsyncMock(), text="Меню")
            with (patch.object(r, "get_lead", AsyncMock(return_value={"access_token_enc": "fixture"})),
                  patch.object(r, "set_platform_menu", AsyncMock()),
                  patch.object(admin_console.access, "allowed", AsyncMock(return_value=True))):
                await r._eat_kb_tap(msg)
                bot.send_message.assert_awaited_once()
                for msg.text in ("🏠 Главное меню", "💳 Пополнить", "❓ FAQ"):
                    await r._eat_kb_tap(msg)
                bot.send_message.assert_awaited_once()
                rows = bot.send_message.await_args.kwargs["reply_markup"].keyboard
                self.assertEqual(rows[0][0].icon_custom_emoji_id, ROCKET)
                self.assertEqual(rows[0][0].style, "success")
                self.assertEqual(rows[-1][0].text, admin_console.TITLE)
        asyncio.run(scenario())

    def test_content_and_navigation(self):
        async def scenario():
            lead = {"status": "connected", "access_token_enc": "fixture", "tokens": 12}
            msg = SimpleNamespace(bot=object(), chat=SimpleNamespace(type="private", id=42),
                                  from_user=SimpleNamespace(id=42), delete=AsyncMock())
            hook = next(h for h in r.router.message.handlers if h.callback == r.kb_more)
            with (patch.object(r, "get_lead", AsyncMock(return_value=lead)),
                  patch.object(r, "_home_text", AsyncMock(return_value="Balance")),
                  patch.object(r, "show_screen", AsyncMock()) as screen,
                  patch.object(r, "_live_balance", AsyncMock(return_value=0)),
                  patch.object(r, "_invite_link", return_value="https://t.me/test"),
                  patch.object(r, "referral_stats", AsyncMock(return_value=(2, 1)))):
                await r.deliver_entry(msg.bot, 42, 42, "test")
                screen.assert_awaited_once_with(msg.bot, 42, 42, "Balance", source_message_id=None, photo="home")
                for msg.text in ("Колесо", "Минты", "Уровни", "Пригласить"):
                    self.assertTrue((await hook.check(msg))[0])
                    screen.reset_mock()
                    await r.kb_more(msg, AsyncMock())
                    screen.assert_awaited_once()
                    if msg.text == "Колесо":
                        self.assertIn("/wheel-app?", screen.await_args.args[4].inline_keyboard[0][0].web_app.url)
                msg.text = "Мировой раунд"
                with (patch.object(r.settings, "mint_extras_enabled", True),
                      patch("bot.league.handlers.cmd_league", new_callable=AsyncMock) as play):
                    await r.kb_more(msg, AsyncMock())
                    play.assert_awaited_once_with(msg)
        asyncio.run(scenario())

    def test_retry_only_a_confirmed_keyboard_rejection(self):
        async def scenario(reason, retry):
            bot = SimpleNamespace(send_message=AsyncMock())
            bot.send_message.side_effect = [reason, SimpleNamespace(message_id=81)]
            with patch.object(r, "get_lead", AsyncMock(return_value={"access_token_enc": "synthetic", "mode": "demo"})),                  patch.object(r, "set_platform_menu", AsyncMock()),                  patch.object(admin_console.access, "allowed", AsyncMock(return_value=False)):
                await r._attach_reply_kb(bot, 41, 42)
            self.assertEqual(bot.send_message.await_count, 2 if retry else 1)
            if retry:
                plain = bot.send_message.await_args.kwargs["reply_markup"]
                self.assertEqual(plain.keyboard[0][0].text, "🚀 Автотрейд · демо")
                self.assertNotIn("icon_custom_emoji_id", plain.model_dump(exclude_none=True)["keyboard"][0][0])
                self.assertEqual(r._kb_hints[(41, 42)], 81)
        def bad(text):
            return TelegramBadRequest(method=SendMessage(chat_id=41, text="test"), message=text)
        for error, retry in ((TimeoutError(), False),
                             (bad("chat not found"), False),
                             (bad("Bad Request: BUTTON_STYLE_INVALID"), True),
                             (bad("Bad Request: custom emoji is not allowed"), True)):
            asyncio.run(scenario(error, retry))

    def test_native_menu_messages_do_not_dispatch_in_groups(self):
        async def route_filters():
            hooks = {h.callback.__name__: h for h in r.router.message.handlers}
            for handler, text in (("kb_launch", "Автотрейд · демо"), ("kb_home", "Меню"),
                                  ("kb_topup", "Пополнить"), ("kb_account", "Аккаунт"), ("kb_faq", "FAQ")):
                for kind in ("private", "supergroup"):
                    ok, _ = await hooks[handler].check(SimpleNamespace(text=text, chat=SimpleNamespace(type=kind)))
                    self.assertEqual(ok, kind == "private", (handler, kind))
        asyncio.run(route_filters())

    def test_unregistered_non_admin_gets_no_persistent_menu(self):
        async def scenario():
            bot = SimpleNamespace(send_message=AsyncMock())
            with patch.object(r, "get_lead", AsyncMock(return_value={})),                  patch.object(r, "set_platform_menu", AsyncMock()) as platform,                  patch.object(admin_console.access, "allowed", AsyncMock(return_value=False)):
                await r._attach_reply_kb(bot, 71, 72)
            bot.send_message.assert_not_awaited()
            platform.assert_not_awaited()
        asyncio.run(scenario())

    def test_account_menu_keeps_platform_like_original_and_offers_sections(self):
        with patch.object(r.settings, "webapp_base", "https://mint.example/"):
            self.assertTrue(r.login_app_url("ru").endswith("/reg-app?lang=ru&m=1&entry=platform"))
            self.assertEqual(r.sections_app_url("ru"), "https://mint.example/reg-app?lang=ru&m=1&entry=sections")
            rows = r._account_kb().inline_keyboard
            self.assertEqual(rows[1][0].text, "🧭 Разделы Binodex")
            self.assertEqual(rows[1][0].web_app.url, "https://mint.example/reg-app?lang=ru&m=1&entry=sections")


unittest.main()
'''
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "mint"),
           "DB_PATH": str(tmp_path / "mint.db"), "TELEGRAM_BOT_TOKEN": "123:test",
           "TOKEN_ENCRYPTION_SECRET": os.environ["ENCRYPTION_KEY"]}
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                            text=True, capture_output=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
