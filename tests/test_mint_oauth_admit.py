"""Binodex sign-in: who may connect an account, and the «Платформа» hand-off page."""
import asyncio
import importlib
import sys
from pathlib import Path

import pytest

MINT = Path(__file__).resolve().parents[1] / "mint"


@pytest.fixture
def oauth(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("TOKEN_ENCRYPTION_SECRET", Fernet.generate_key().decode())
    monkeypatch.syspath_prepend(str(MINT))
    names = lambda: [k for k in sys.modules if k in ("bot", "web") or k.startswith(("bot.", "web."))]
    saved = {k: sys.modules[k] for k in names()}
    for k in saved:
        del sys.modules[k]
    try:
        yield importlib.import_module("web.oauth_app")
    finally:
        for k in names():
            del sys.modules[k]
        sys.modules.update(saved)


def _partner_raises(monkeypatch, mod, exc):
    class Api:
        def __init__(self, *_a):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def stats_trader(self, _uid):
            raise exc

    monkeypatch.setattr(mod, "PartnerApi", Api)

    async def no_sleep(_s):
        return None
    monkeypatch.setattr(mod.asyncio, "sleep", no_sleep)


def test_trader_not_found_is_foreign(oauth, monkeypatch):
    _partner_raises(monkeypatch, oauth, oauth.PartnerApiError("/partner-api/stats/trader/7: Trader not found"))
    assert asyncio.run(oauth._is_our_trader(7)) is False


def test_wrong_partner_endpoint_is_not_called_foreign(oauth, monkeypatch):
    # A 404 from a wrong PARTNER_API_URL used to reject every lead as «аккаунт не подходит».
    for msg in ("Not Found", "HTTP 404", "Cannot GET route: not found"):
        _partner_raises(monkeypatch, oauth, oauth.PartnerApiError(f"/partner-api/stats/trader/7: {msg}"))
        assert asyncio.run(oauth._is_our_trader(7)) is None


def _no_partner_call(monkeypatch, mod):
    async def boom(_uid):
        raise AssertionError("partner API must not be asked")
    monkeypatch.setattr(mod, "_is_our_trader", boom)


def test_same_lead_same_account_reconnects(oauth, monkeypatch):
    async def lead(_tg):
        return {"binodex_user_id": 555}
    monkeypatch.setattr(oauth, "get_lead", lead)
    _no_partner_call(monkeypatch, oauth)
    assert asyncio.run(oauth._account_admitted(1, "555")) is True


def test_owner_can_connect_own_account(oauth, monkeypatch):
    async def lead(_tg):
        return None
    monkeypatch.setattr(oauth, "get_lead", lead)
    _no_partner_call(monkeypatch, oauth)
    owner = oauth.settings.admin_ids[0]
    assert asyncio.run(oauth._account_admitted(owner, 999)) is True


def test_regular_lead_still_checked(oauth, monkeypatch):
    async def lead(_tg):
        return {"binodex_user_id": None}

    async def foreign(_uid):
        return False

    async def role(_uid):
        return None
    monkeypatch.setattr(oauth, "get_lead", lead)
    monkeypatch.setattr(oauth, "_is_our_trader", foreign)
    import bot.admin_access as aa
    monkeypatch.setattr(aa, "role", role)
    assert asyncio.run(oauth._account_admitted(123456, 999)) is False


def test_platform_page_replaces_only_the_loaded_document(oauth):
    page = oauth._PLAT_PAGE
    assert 'location.replace(document.getElementById("terminal").href)' in page
    assert 'name="referrer" content="no-referrer"' in page
    assert "openLink" not in page and "close()" not in page and "initData" not in page


def _reg_open(oauth, monkeypatch, lead):
    calls = []

    async def get_lead(_tg):
        return lead

    async def noop(*_a, **_k):
        calls.append(_a)

    async def not_gated(_tg):
        return False
    monkeypatch.setattr(oauth, "verify_webapp_init_data", lambda *_a, **_k: {"user": '{"id": 42}'})
    monkeypatch.setattr(oauth, "_init_data_user_id", lambda _p: 42)
    monkeypatch.setattr(oauth, "get_lead", get_lead)
    monkeypatch.setattr(oauth, "_track", noop)
    monkeypatch.setattr(oauth, "_fix_platform_menu", noop)
    monkeypatch.setattr(oauth, "_reg_gated", not_gated)
    monkeypatch.setattr(oauth, "set_funnel_step", noop)
    monkeypatch.setattr(oauth, "minti_met", noop)
    monkeypatch.setattr(oauth.settings, "webapp_base", "https://bot.example")

    class Req:
        async def json(self):
            return {"tgdata": "x"}

    async def run():
        r = await oauth.reg_open(Req())
        await asyncio.sleep(0)
        return __import__("json").loads(r.text)
    return asyncio.run(run())


def test_login_button_sends_registered_lead_to_platform(oauth, monkeypatch):
    # «Войти в приложение» (global menu / main app) for an already registered lead → platform, not the form.
    body = _reg_open(oauth, monkeypatch, {"access_token_enc": "tok"})
    assert body["plat"].startswith("https://bot.example/out/plat?u=42&h=")


def test_login_button_keeps_form_for_new_lead(oauth, monkeypatch):
    body = _reg_open(oauth, monkeypatch, {})
    assert "plat" not in body and body["ok"] is True


def test_reg_form_says_account_must_be_made_through_mint(oauth):
    # Leads didn't know a Binodex account made elsewhere won't be let in: the form says so up front.
    for lang in ("ru", "en"):
        page = oauth._reg_app_render(lang, False)
        assert 'id="mint-only"' in page and "MINT" in page[page.index('id="mint-only"'):][:400]
        assert "@@MINT_ONLY@@" not in page
