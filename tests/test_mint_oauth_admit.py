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


def test_platform_page_opens_only_on_tap(oauth):
    page = oauth._PLAT_PAGE
    script = page[page.index("<script>\n"):]
    # openLink needs a user gesture in Telegram: it may only run inside the click handler,
    # and the Mini App must not close itself on load (it flashed and vanished).
    handler = script[script.index('getElementById("go").addEventListener'):]
    before = script[:script.index('getElementById("go").addEventListener')]
    assert "openLink" not in before and "close()" not in before
    assert "openLink" in handler
