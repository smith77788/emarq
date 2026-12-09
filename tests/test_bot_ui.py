"""Bot UI kit: premium emoji, reply keyboard matching, next-step routing, in-place navigation."""
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

import config
from bot import keyboards as kb
from bot import ui

ALLOWED = {"b", "i", "code", "pre", "blockquote", "tg-emoji", "a", "u", "s"}


class _Tags(HTMLParser):
    """Telegram HTML: only known tags, every one closed."""

    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        assert tag in ALLOWED, tag
        self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag, tag


def assert_tg_html(text: str) -> None:
    p = _Tags()
    p.feed(text)
    p.close()
    assert not p.stack, p.stack


@pytest.fixture
def premium(monkeypatch):
    monkeypatch.setattr(config, "PREMIUM_EMOJI", {"rocket": "111", "home": "222", "card": "333"})


def test_pe_falls_back_to_regular_emoji():
    assert ui.pe("rocket") == "🚀"
    assert ui.pe("unknown") == ""


def test_pe_premium_keeps_fallback_inside(premium):
    assert ui.pe("rocket") == '<tg-emoji emoji-id="111">🚀</tg-emoji>'
    assert_tg_html(ui.pe("rocket"))
    assert ui.pe("wallet") == "👛"  # not configured -> regular fallback glyph


def test_bar():
    assert ui.bar(0, 5) == "▱▱▱▱▱"
    assert ui.bar(2, 5) == "▰▰▱▱▱"
    assert ui.bar(9, 5) == "▰▰▰▰▰"


def test_reply_keyboard_plain_and_premium(premium):
    texts = [b.text for row in kb.reply_menu(config.MODE_DEMO).keyboard for b in row]
    # premium icons: emoji is drawn by Telegram, not part of the text
    assert "Запустить АВТОТРЕЙД DEMO" in texts and "Главное меню" in texts
    rocket = kb.reply_menu(config.MODE_DEMO).keyboard[0][0]
    assert rocket.icon_custom_emoji_id == "111"
    # both spellings route to the same handler (old keyboards stay valid)
    assert kb.is_autotrade_text("Запустить АВТОТРЕЙД DEMO")
    assert kb.is_autotrade_text("🚀 Запустить АВТОТРЕЙД MAINNET")
    assert not kb.is_autotrade_text("запусти")
    assert {"🏠 Главное меню", "Главное меню"} == kb.reply_texts("menu")


def test_reply_keyboard_without_premium_has_emoji():
    texts = [b.text for row in kb.reply_menu(config.MODE_DEMO).keyboard for b in row]
    assert "🚀 Запустить АВТОТРЕЙД DEMO" in texts
    assert set(texts) >= {kb.REPLY_MENU, kb.REPLY_DEPOSIT, kb.REPLY_ACCOUNT, kb.REPLY_FAQ}


def _step(**kw):
    base = dict(demo_progress=0, mints=25, has_real_api=False, real_balance=0.0, mode=config.MODE_DEMO)
    base.update(kw)
    return ui.next_step(**base)


def test_next_step_follows_the_path_to_live_trading():
    first = config.LEVELS[0].min_deposit
    assert _step(mints=0).callback == "wheel"
    assert _step().callback == "auto:start"
    assert "уровень 3" in _step(demo_progress=2).text
    assert _step(demo_progress=len(config.LEVELS)).webapp == "deposit"
    assert _step(demo_progress=5, has_real_api=True, real_balance=first - 1).callback == "deposit:addr"
    assert _step(demo_progress=5, has_real_api=True, real_balance=first).callback == "mode:mainnet"
    assert _step(has_real_api=True, real_balance=first, mode=config.MODE_MAINNET).callback == "auto:start"


def test_main_menu_leads_with_next_step_but_not_twice():
    rows = kb.main_menu(config.MODE_DEMO, _step(mints=0)).inline_keyboard
    assert rows[0][0].callback_data == "wheel" and rows[1][0].callback_data == "auto:start"
    rows = kb.main_menu(config.MODE_DEMO, _step()).inline_keyboard
    assert rows[0][0].callback_data == "auto:start"
    assert sum(b.callback_data == "auto:start" for r in rows for b in r) == 1


async def test_main_menu_view_renders_valid_html(database, premium):
    from bot import handlers
    user, _ = await database.create_user(777001, "tester", "Tester")
    text, markup = await handlers.main_menu_view(user)
    assert_tg_html(text)
    assert "Следующий шаг" in text and "DEMO: ▱" in text
    assert markup.inline_keyboard[0][0].callback_data == "auto:start"


class _Msg:
    def __init__(self, photo=None):
        self.photo, self.animation, self.document = photo, None, None
        self.edited, self.sent = [], []

    async def edit_text(self, text, **kw):
        self.edited.append(text)
        return self

    async def answer(self, text, **kw):
        self.sent.append(text)
        return self


async def test_show_edits_text_but_keeps_photo_cards():
    from bot import handlers
    text_msg = _Msg()
    await handlers.show(SimpleNamespace(message=text_msg), "screen")
    assert text_msg.edited == ["screen"] and not text_msg.sent
    photo_msg = _Msg(photo=[object()])
    await handlers.show(SimpleNamespace(message=photo_msg), "screen")
    assert photo_msg.sent == ["screen"] and not photo_msg.edited


@pytest.mark.parametrize("step", ["start_demo", "start_demo_24h", "next_level", "go_real",
                                  "demo_complete", "deposit_step", "first_real_trade"])
def test_funnel_texts_are_valid_html_with_premium(step, premium):
    from bot import funnel as bf
    from services import funnel
    user = {"first_name": "A", "mints": 10, "demo_balance": 10_100.0}
    f = funnel.Facts(age_s=0, demo_sessions=1, real_sessions=0, demo_progress=2, has_real_api=False,
                     api_age_s=0, real_balance=50.0, idle_s=0, running=False)
    text, _ = bf.render(step, user, f)
    assert_tg_html(text)


def test_static_bot_texts_are_valid_telegram_html():
    """Every static screen text must be well-formed Telegram HTML (allowed tags, all closed),
    or the screen renders broken. Guards the welcome and FAQ the same way the funnel is guarded."""
    from bot import handlers as h
    assert_tg_html(h.WELCOME)
    for q, a in h.FAQ:
        assert_tg_html(q)
        assert_tg_html(a)


async def test_dynamic_screen_texts_are_valid_telegram_html(database):
    """Render the main dynamic bot screens for a real user and assert each is well-formed
    Telegram HTML — a malformed tag in one of these would break that screen silently."""
    from bot import funnel as bf
    from bot import handlers
    from services import funnel as sf
    from database import db
    user, _ = await db.create_user(90100, "neo", "Нео")
    assert_tg_html(await handlers.account_text(user))
    assert_tg_html(await handlers.levels_text(user))
    menu_text, _ = await handlers.main_menu_view(user)
    assert_tg_html(menu_text)
    f = sf.Facts(age_s=0, demo_sessions=0, real_sessions=0, demo_progress=2, has_real_api=False,
                 api_age_s=0, real_balance=250.0, idle_s=0, running=False)
    for step in ("start_demo", "start_demo_24h", "next_level", "go_real", "demo_complete",
                 "deposit_step", "first_real_trade"):
        txt, _ = bf.render(step, user, f)
        assert_tg_html(txt)
    assert_tg_html(bf.first_deposit_text(500.0)[0])
