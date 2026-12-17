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


def test_user_not_found_reason_is_foreign(oauth, monkeypatch):
    # Spec: /stats/trader/{id} → 404 reason=USER_NOT_FOUND for a trader that is not ours,
    # whatever the free-text message says.
    exc = oauth.PartnerApiError("/partner-api/stats/trader/7: User not found (USER_NOT_FOUND)",
                                status=404, reason="USER_NOT_FOUND")
    _partner_raises(monkeypatch, oauth, exc)
    assert asyncio.run(oauth._is_our_trader(7)) is False
    exc = oauth.PartnerApiError("/partner-api/stats/trader/7: Not Found", status=404, reason="USER_NOT_FOUND")
    _partner_raises(monkeypatch, oauth, exc)
    assert asyncio.run(oauth._is_our_trader(7)) is False


def _trader_stats(monkeypatch, mod, tmp_path, *payloads):
    seq = list(payloads)

    async def fetch(_uid):
        return seq.pop(0) if len(seq) > 1 else seq[0]
    monkeypatch.setattr(mod, "_fetch_trader", fetch)
    monkeypatch.setattr(mod, "_PAY_SNAP", tmp_path / "pay_counts.json")

    async def no_sleep(_s):
        return None
    monkeypatch.setattr(mod.asyncio, "sleep", no_sleep)


def test_ru_card_redeposit_is_reported_as_card(oauth, monkeypatch, tmp_path):
    # depositsCardRuCount counts as a card (spec: not crypto → card); it is omitted when 0.
    first = {"firstDeposit": {"type": "crypto", "at": "x"}, "depositsCount": 1, "depositsCryptoCount": 1,
             "depositsCardCount": 0}
    _trader_stats(monkeypatch, oauth, tmp_path, first)
    line = asyncio.run(oauth._pay_method_line("ftd", {"a": "53192"}, None))
    assert "крипта" in line
    second = {"firstDeposit": {"type": "crypto", "at": "x"}, "lastDeposit": {"type": "card_ru", "at": "y"},
              "depositsCount": 2, "depositsCryptoCount": 1, "depositsCardCount": 0, "depositsCardRuCount": 1}
    _trader_stats(monkeypatch, oauth, tmp_path, second)
    line = asyncio.run(oauth._pay_method_line("redeposit", {"a": "53192"}, None))
    assert "карта РФ" in line and "крипта" not in line


def test_legacy_snapshot_without_ru_does_not_fake_card(oauth, monkeypatch, tmp_path):
    # v1 snapshots stored card without RU cards: a crypto redeposit must not show «карта».
    snap = tmp_path / "pay_counts.json"
    snap.write_text('{"53192": [0, 1]}')
    st = {"lastDeposit": {"type": "crypto", "at": "y"}, "depositsCount": 5, "depositsCryptoCount": 2,
          "depositsCardCount": 0, "depositsCardRuCount": 3}
    _trader_stats(monkeypatch, oauth, tmp_path, st)
    line = asyncio.run(oauth._pay_method_line("redeposit", {"a": "53192"}, None))
    assert "крипта" in line and "карта" not in line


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


def test_platform_page_preserves_existing_menu_links(oauth):
    page = oauth._PLAT_PAGE
    assert 'name="referrer" content="no-referrer"' in page
    assert '/reg-app?entry=platform' in page
    assert "openLink" not in page


@pytest.mark.parametrize("code,link,expected", [
    ("campaign", "https://bdclick.app/smart/fallback", "campaign"),
    ("", "https://bdclick.app/smart/fallback", "fallback"),
    ("", "", None),
])
async def test_platform_email_login_attribution(oauth, monkeypatch, code, link, expected):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(oauth.settings, "partner_code", code)
    monkeypatch.setattr(oauth.settings, "partner_ref_url", link)
    monkeypatch.setattr(oauth, "verify_webapp_init_data", lambda *args, **kwargs: {"user": '{"id":42}'})
    monkeypatch.setattr(oauth, "_track", AsyncMock())
    request = AsyncMock()
    request.headers = {}
    request.json.return_value = {
        "entry": "platform", "tgdata": "fixture", "email": "a@example.org", "code": "123456",
        "partner_code": "untrusted",
    }
    # Stop at the broker boundary, before any account or token is stored.
    send = AsyncMock(side_effect=oauth.BrokerError("fixture", status=400))
    monkeypatch.setattr(oauth.BrokerApi, "_request", send)
    response = await oauth.reg_login(request)
    assert response.status == 400
    send.assert_awaited_once()
    assert send.await_args.args == ("POST", "/broker/user-auth/email/login")
    payload = send.await_args.kwargs["json"]
    if expected is None:
        assert "partner_code" not in payload
    else:
        assert payload["partner_code"] == expected


def test_platform_opens_terminal_after_login(oauth):
    page = oauth._reg_app_render("ru", True)
    # «Платформа» (entry=platform) loads the terminal straight in the mini-app window,
    # like the original MINT bot. The fallback entry (entry=sections) shows one tap that
    # opens it in Telegram's browser plus the direct section links.
    assert "location.replace(result.terminal)" in page
    assert "if (sectionsEntry && _inTelegram())" in page
    assert '_showResume({terminal: result.terminal, regional: ""})' in page
    assert "if(sectionsEntry)_showResume(j.resume);else location.replace(j.resume.terminal);" in page
    assert "tg.openLink(u,{try_instant_view:false})" in page
    assert "result.sections" not in page


def _reg_open(oauth, monkeypatch, lead, **extra):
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
            return {"tgdata": "x", **extra}

    async def run():
        r = await oauth.reg_open(Req())
        await asyncio.sleep(0)
        return __import__("json").loads(r.text)
    return asyncio.run(run())


def test_login_button_sends_registered_lead_to_platform(oauth, monkeypatch):
    # «Войти в приложение» (global menu / main app) for an already registered lead → platform, not the form.
    body = _reg_open(oauth, monkeypatch, {"access_token_enc": "tok"})
    assert body["plat"].startswith("https://bot.example/out/plat?u=42&h=")


def test_platform_menu_keeps_email_form_without_valid_saved_session(oauth, monkeypatch):
    body = _reg_open(oauth, monkeypatch, {"access_token_enc": "tok"}, entry="platform")
    assert body == {"ok": True}


def test_login_button_keeps_form_for_new_lead(oauth, monkeypatch):
    body = _reg_open(oauth, monkeypatch, {})
    assert "plat" not in body and body["ok"] is True


def test_reg_form_says_account_must_be_made_through_mint(oauth):
    # Leads didn't know a Binodex account made elsewhere won't be let in: the form says so up front.
    for lang in ("ru", "en"):
        page = oauth._reg_app_render(lang, False)
        assert 'id="mint-only"' in page and "MINT" in page[page.index('id="mint-only"'):][:400]
        assert "@@MINT_ONLY@@" not in page


def test_reg_gate_never_closes_the_form_for_bot_owners(oauth, monkeypatch):
    # Owner's account (ADMIN_IDS), not registered, no warm-up level done: the menu button
    # «Войти в приложение» opened the form and the gate closed it at once. Owners pass the gate;
    # an ordinary lead in the same state is still gated.
    from bot import warmup
    import bot.db.database as database

    async def lead(_tg):
        return {}

    async def no_levels(_tg):
        return {"level_done": 0}
    monkeypatch.setattr(warmup, "LIVE", True)
    monkeypatch.setattr(oauth, "get_lead", lead)
    monkeypatch.setattr(database, "warmup_get", no_levels)
    monkeypatch.setattr(oauth.settings, "admin_tg_ids", "100")
    assert asyncio.run(oauth._reg_gated(100)) is False
    assert asyncio.run(oauth._reg_gated(42)) is True


def _regular_lead(monkeypatch, oauth):
    async def lead(_tg):
        return {"binodex_user_id": None}

    async def role(_uid):
        return None
    monkeypatch.setattr(oauth, "get_lead", lead)
    import bot.admin_access as aa
    monkeypatch.setattr(aa, "role", role)


def test_login_flag_decides_without_partner_api(oauth, monkeypatch):
    _regular_lead(monkeypatch, oauth)
    _no_partner_call(monkeypatch, oauth)
    assert asyncio.run(oauth._account_admitted(123456, 999, {"is_partner_client": True})) is True
    assert asyncio.run(oauth._account_admitted(123456, 999, {"is_partner_client": False})) is False


def test_login_without_flag_falls_back_to_partner_api(oauth, monkeypatch):
    _regular_lead(monkeypatch, oauth)
    seen = []

    async def ours(uid):
        seen.append(uid)
        return True
    monkeypatch.setattr(oauth, "_is_our_trader", ours)
    assert asyncio.run(oauth._account_admitted(123456, 999, {"id": 999})) is True
    assert seen == [999]


def test_legacy_binodex_launch_does_not_force_immersive_fullscreen(oauth):
    for page in (oauth._REG_WRAP, oauth._OAUTH_APP):
        assert "w.expand()" in page
        assert "requestFullscreen" not in page


def test_platform_screen_lists_direct_section_links(oauth, monkeypatch):
    # The section pages that opened when loaded directly in the Telegram window (PR #159).
    monkeypatch.setattr(oauth.settings, "broker_platform_url", "https://binodex.app")
    monkeypatch.setattr(oauth.settings, "partner_code", "fixture-ref")
    monkeypatch.setattr(oauth.settings, "partner_ref_url", "")
    monkeypatch.setattr(oauth.settings, "platform_app_url", "")
    sections = oauth._platform_sections("ru")
    base, alt = "https://binodex.app/trade", "https://binrus.org/trade"
    q, qa = "?r=fixture-ref", "?r=fixture-ref&noredirect=1"
    assert [href for _label, href, _alt in sections] == [
        base + q, base + "/forex" + q, base + "/features" + q, base + "/predictions" + q,
        base + "/profile" + q, "/pay-app?mode=withdraw&lang=ru", base + "/payments/support" + q,
    ]
    assert [a for _label, _href, a in sections] == [
        alt + qa, alt + "/forex" + qa, alt + "/features" + qa, alt + "/predictions" + qa,
        alt + "/profile" + qa, "", alt + "/payments/support" + qa,
    ]
    labels = [label for label, _href, _alt in sections]
    assert labels[:4] == ["Options", "Forex", "Futures", "Predictions"]
    page = oauth._reg_app_render("ru", False)
    assert '<nav id="sections"><a href="https://binodex.app/trade?r=fixture-ref"' in page
    assert 'href="/pay-app?mode=withdraw&amp;lang=ru"' in page
    assert "@@SECTIONS@@" not in page
    # No terminal configured: no section links at all.
    monkeypatch.setattr(oauth.settings, "broker_platform_url", "http://insecure.invalid")
    assert oauth._platform_sections("ru") == []
