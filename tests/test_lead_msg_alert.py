"""Лид пишет боту → админы видят алерт, могут ответить кнопкой и открыть чат (ШЕФ 09.12)."""
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

MINT = Path(__file__).resolve().parents[1] / "mint"


@pytest.fixture
def mint(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("TOKEN_ENCRYPTION_SECRET", Fernet.generate_key().decode())
    monkeypatch.syspath_prepend(str(MINT))
    saved = {k: v for k, v in sys.modules.items() if k in ("bot", "web") or k.startswith(("bot.", "web."))}
    for k in saved:
        del sys.modules[k]
    try:
        yield importlib.import_module
    finally:
        for k in [k for k in sys.modules if k in ("bot", "web") or k.startswith(("bot.", "web."))]:
            del sys.modules[k]
        sys.modules.update(saved)


class FakeBot:
    def __init__(self):
        self.sent: list[tuple] = []
        self._mid = 100

    async def send_message(self, chat_id, text, **kw):
        self._mid += 1
        self.sent.append((chat_id, text, kw))
        return SimpleNamespace(message_id=self._mid, chat=SimpleNamespace(id=chat_id))

    async def copy_message(self, chat_id, from_chat_id, message_id, **kw):
        self._mid += 1
        self.sent.append((chat_id, "<copy>", kw))
        return SimpleNamespace(message_id=self._mid)


def _lead_message(bot, text="Помогите, не могу пополнить", username="lead_nick"):
    user = SimpleNamespace(id=555000111, first_name="Иван", last_name=None, username=username, is_bot=False)
    return SimpleNamespace(from_user=user, text=text, caption=None, bot=bot,
                           chat=SimpleNamespace(id=555000111, type="private"), message_id=7,
                           **{a: None for a in ("photo", "voice", "video", "video_note", "sticker",
                                                "document", "audio", "animation", "contact", "location")})


@pytest.fixture
def alert(mint, monkeypatch):
    settings = mint("bot.config").settings
    monkeypatch.setattr(settings, "admin_tg_ids", "111,222")
    mod = mint("bot.services.lead_msg_alert")
    inbox = mint("bot.services.inbox")

    async def no_lead(uid):
        return {"country": "DE", "lang": "ru", "funnel_step": "start"}

    async def no_ctx(uid):
        return ""
    monkeypatch.setattr(mod, "get_lead", no_lead)
    monkeypatch.setattr(mod, "_recent_context", no_ctx)
    monkeypatch.setattr(inbox, "_state", {})
    return mod, inbox


def test_every_admin_gets_alert_not_only_first(alert):
    mod, _ = alert
    targets = mod.alert_targets()
    assert targets[:2] == [111, 222]
    assert len(targets) == len(set(targets))




async def test_alert_reaches_all_admins_with_reply_buttons(alert):
    mod, _ = alert
    bot = FakeBot()
    await mod._send(_lead_message(bot))
    chats = [c for c, _, _ in bot.sent]
    assert 111 in chats and 222 in chats
    _, body, kw = bot.sent[0]
    assert "Помогите, не могу пополнить" in body
    buttons = [b for row in kw["reply_markup"].inline_keyboard for b in row]
    assert buttons[0].callback_data == "lmr:reply:555000111"
    assert buttons[1].url == "https://t.me/lead_nick"


async def test_no_chat_button_without_username(alert):
    mod, _ = alert
    kb = mod.reply_kb(5, None)
    assert [b.text for b in kb.inline_keyboard[0]] == ["✍️ Ответить"]


async def test_inbox_failure_falls_back_to_dm(alert, monkeypatch):
    mod, inbox = alert
    monkeypatch.setattr(inbox, "_state", {"chat_id": -100123})

    async def broken(*a, **kw):
        return False
    monkeypatch.setattr(inbox, "deliver", broken)
    bot = FakeBot()
    await mod._send(_lead_message(bot))
    assert {c for c, _, _ in bot.sent} >= {111, 222}


async def test_inbox_success_does_not_duplicate_in_dm(alert, monkeypatch):
    mod, inbox = alert
    monkeypatch.setattr(inbox, "_state", {"chat_id": -100123})

    async def fine(*a, **kw):
        return True
    monkeypatch.setattr(inbox, "deliver", fine)
    bot = FakeBot()
    await mod._send(_lead_message(bot))
    assert bot.sent == []


async def test_reply_button_opens_force_reply_bound_to_lead(alert):
    mod, _ = alert
    bot = FakeBot()
    answered = []

    async def answer(*a, **kw):
        answered.append(a)
    cb = SimpleNamespace(from_user=SimpleNamespace(id=111), data="lmr:reply:555000111", bot=bot,
                         message=SimpleNamespace(chat=SimpleNamespace(id=111)), answer=answer)
    await mod.ask_reply(cb)
    chat, text, kw = bot.sent[-1]
    assert chat == 111 and "555000111" in text
    assert kw["reply_markup"].force_reply is True
    prompt = SimpleNamespace(chat=SimpleNamespace(id=111), message_id=bot._mid, entities=None, text=text)
    assert mod._target_uid(prompt) == 555000111


async def test_reply_button_ignored_for_non_staff(alert):
    mod, _ = alert
    bot = FakeBot()

    async def answer(*a, **kw):
        pass
    cb = SimpleNamespace(from_user=SimpleNamespace(id=999), data="lmr:reply:1", bot=bot,
                         message=SimpleNamespace(chat=SimpleNamespace(id=999)), answer=answer)
    await mod.ask_reply(cb)
    assert bot.sent == []


def test_free_form_text_mid_step_is_alerted(mint):
    log = mint("bot.middleware.action_log")
    msg = lambda text, **kw: SimpleNamespace(text=text, **{a: kw.get(a) for a in (  # noqa: E731
        "photo", "voice", "video", "video_note", "document", "audio")})
    assert log._is_free_form(msg("а где мой бонус?"))
    assert log._is_free_form(msg("where is my code"))
    assert not log._is_free_form(msg("150"))
    assert not log._is_free_form(msg("123456"))
    assert log._is_free_form(msg(None, photo=[1]))
