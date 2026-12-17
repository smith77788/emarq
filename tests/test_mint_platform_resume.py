"""A fresh Telegram WebView uses the existing owned MINT registration."""
import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest

from test_mint_oauth_admit import oauth as oauth


def signed(oauth, uid=42, age=0):
    fields = {
        "auth_date": str(int(oauth.time.time()) - age),
        "user": json.dumps({"id": uid}),
    }
    check = "\n".join(f"{name}={fields[name]}" for name in sorted(fields))
    key = hmac.digest(b"WebAppData", oauth.settings.telegram_bot_token.encode(), "sha256")
    return urlencode({**fields, "hash": hmac.new(key, check.encode(), hashlib.sha256).hexdigest()})


@pytest.fixture
def platform(oauth, monkeypatch):
    from bot.services import antispam

    monkeypatch.setattr(antispam, "is_banned_sync", lambda uid: uid == 99)
    for key, val in {"broker_platform_url": "https://binodex.app", "partner_code": "fixture-ref",
                     "platform_app_url": ""}.items():
        monkeypatch.setattr(oauth.settings, key, val)
    row = {
        "tg_id": 42,
        "binodex_user_id": 17,
        "access_token_enc": oauth.crypto.encrypt("synthetic-access"),
        "refresh_token_enc": oauth.crypto.encrypt("synthetic-refresh"),
        "token_expires_at": int(oauth.time.time()) + 3600,
    }
    rows = {42: row}
    reads = AsyncMock(side_effect=rows.get)
    monkeypatch.setattr(oauth, "get_lead", reads)
    for name in ("save_tokens", "ensure_fresh_token", "BrokerApi"):
        monkeypatch.setattr(oauth, name, AsyncMock(side_effect=AssertionError(name)))
    for name in ("_track", "_reg_gated", "set_funnel_step", "minti_met"):
        monkeypatch.setattr(oauth, name, AsyncMock(return_value=False))
    return row, reads


async def reopen(oauth, tgdata):
    async def body():
        return {"tgdata": tgdata, "entry": "platform"}
    return await oauth.reg_open(SimpleNamespace(json=body))


@pytest.mark.asyncio
async def test_existing_session_reopens_without_code(oauth, platform):
    response = await reopen(oauth, signed(oauth))
    assert response.headers["Cache-Control"] == "no-store"
    assert json.loads(response.text) == {
        "ok": True, "resume": {
            "terminal": "https://binodex.app/trade?r=fixture-ref",
            "regional": "https://binrus.org/trade?r=fixture-ref&noredirect=1",
        },
    }
    platform[1].assert_awaited_once_with(42)


@pytest.mark.parametrize("case", ["other", "tampered", "stale", "no_proof", "banned", "no_access",
                                  "corrupt", "expired", "missing_exp", "bad_exp", "missing_binding",
                                  "bogus_binding", "mismatched_row"])
@pytest.mark.asyncio
async def test_cannot_resume_without_current_owned_session(oauth, platform, case):
    row, reads = platform
    proof = signed(oauth)
    if case == "other":
        proof = signed(oauth, 43)
    elif case == "tampered":
        proof = proof.replace("42", "43", 1)
    elif case == "stale":
        proof = signed(oauth, age=oauth._REG_INITDATA_MAX_AGE_S + 60)
    elif case == "no_proof":
        proof = ""
    elif case == "banned":
        proof = signed(oauth, 99)
    elif case in ("no_access", "corrupt"):
        row["access_token_enc"] = "" if case == "no_access" else "broken"
    elif case in ("expired", "missing_exp", "bad_exp"):
        row["token_expires_at"] = {"expired": int(oauth.time.time()), "missing_exp": None,
                                   "bad_exp": "Infinity"}[case]
    elif case == "mismatched_row":
        row["tg_id"] = 43
    else:
        row["binodex_user_id"] = None if case == "missing_binding" else -7
    response = await reopen(oauth, proof)
    assert json.loads(response.text) == {"ok": True}
    if case in {"tampered", "stale", "no_proof", "banned"}:
        reads.assert_not_awaited()
    elif case == "other":
        reads.assert_awaited_once_with(43)


@pytest.mark.parametrize("width,region", [(320, False), (390, True)])
@pytest.mark.asyncio
async def test_android_fresh_webview_resumes_without_sending_code(oauth, platform, width, region):
    import os
    import shutil
    from urllib.parse import urlsplit

    from playwright.async_api import async_playwright, expect

    chrome = os.environ.get("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        pytest.skip("Set CHROME_BIN for the mobile Platform checks")
    url = "https://mint.fixture.invalid/reg-app?entry=sections&m=0&lang=ru"
    terminal = ("https://binrus.org/trade?r=fixture-ref&noredirect=1" if region
                else "https://binodex.app/trade?r=fixture-ref")
    entry = oauth._reg_app_render("ru", False)
    proof = signed(oauth)
    seen, unexpected, broker_requests = [], [], []
    pending = asyncio.Event()
    finish_open = asyncio.Event()

    async def route(r):
        req = r.request
        path = urlsplit(req.url).path
        if req.url == url:
            return await r.fulfill(body=entry, content_type="text/html")
        if req.url.startswith("https://telegram.org/"):
            return await r.fulfill(body="", content_type="text/javascript")
        if req.url == "https://mint.fixture.invalid/api/reg/open":
            payload = req.post_data_json
            seen.append(payload)
            pending.set()
            await asyncio.wait_for(finish_open.wait(), timeout=3)

            async def body():
                return payload
            response = await oauth.reg_open(SimpleNamespace(json=body))
            return await r.fulfill(status=response.status, body=response.text, headers=dict(response.headers))
        if req.url == terminal:
            broker_requests.append(req)
            return await r.fulfill(body="<h1>Separate broker session</h1>", content_type="text/html")
        if req.method != "GET":
            unexpected.append(path)
        return await r.abort()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=chrome)
        try:
            # A new context has no browser storage or cookie from prior registration.
            context = await browser.new_context(viewport={"width": width, "height": 760},
                                                is_mobile=True, has_touch=True, service_workers="block")
            page = await context.new_page()
            await page.add_init_script("""window.__opened=[];window.Telegram={WebApp:{
                platform:"android",initData:PROOF,ready(){},
                openLink(u,o){ window.__opened.push([u,o]); },
                expand(){ sessionStorage.setItem("mint-expanded", "yes"); },
                requestFullscreen(){ sessionStorage.setItem("mint-fullscreen", "yes"); }}};""".replace("PROOF", json.dumps(proof)))
            await page.route("**/*", route)
            await page.goto(url)
            await asyncio.wait_for(pending.wait(), timeout=2)
            await expect(page.locator("#b1")).to_be_disabled()
            await expect(page.locator("#b2")).to_be_disabled()
            finish_open.set()
            await expect(page.locator("#s-resume")).to_be_visible(timeout=3500)
            assert await page.evaluate('sessionStorage.getItem("mint-expanded")') == "yes"
            assert await page.evaluate('sessionStorage.getItem("mint-fullscreen")') is None
            await expect(page.locator("#s-email")).to_be_hidden()
            await expect(page.locator("#s-code")).to_be_hidden()
            if region:
                await page.locator("#use-region").check()
            await page.locator("#b-resume").tap()
            # Telegram's browser gets the bare terminal URL; the Mini App stays on our origin.
            assert await page.evaluate("window.__opened") == [[terminal, {"try_instant_view": False}]]
            assert proof not in terminal
            assert seen == [{"tgdata": proof, "entry": "platform"}]
            assert unexpected == []
            assert broker_requests == []
            assert "fixture" not in json.dumps(await context.cookies())
        finally:
            await browser.close()


@pytest.mark.parametrize("admission", ["new", "existing", "foreign"])
@pytest.mark.asyncio
async def test_platform_login_persists_for_fresh_telegram_open(oauth, monkeypatch, tmp_path, admission):
    from bot import admin_access, warmup
    from bot.services import antispam

    monkeypatch.setattr(admin_access, "allowed", AsyncMock(return_value=False))
    monkeypatch.setattr(antispam, "is_banned_sync", lambda _uid: False)
    monkeypatch.setattr(oauth.settings, "db_path", str(tmp_path / "mint.db"))
    monkeypatch.setattr(oauth.settings, "broker_platform_url", "https://binodex.app")
    monkeypatch.setattr(oauth.settings, "platform_app_url", "")
    monkeypatch.setattr(oauth, "_tg_send_registered", AsyncMock())
    monkeypatch.setattr(oauth, "_send_warmup", AsyncMock())
    monkeypatch.setattr(oauth, "_capture_geo", AsyncMock())
    monkeypatch.setattr(warmup, "reg_success_text", AsyncMock(return_value="fixture"))
    monkeypatch.setattr(oauth.BrokerApi, "email_login", AsyncMock(return_value=SimpleNamespace(
        access_token="synthetic-access", refresh_token="synthetic-refresh", expires_in=3600,
        user={"id": 17, "is_partner_client": admission != "foreign"},
    )))
    await oauth.init_db()
    assert await oauth.get_lead(42) is None
    if admission == "existing":
        from bot.db.database import ensure_lead

        await ensure_lead(42, "ru")

    request = SimpleNamespace(headers={}, remote=None, json=AsyncMock(return_value={
        "entry": "platform", "tgdata": signed(oauth), "email": "demo@example.invalid", "code": "123456",
    }))
    result = await oauth.reg_login(request)
    if admission == "foreign":
        assert result.status == 409
        assert await oauth.get_lead(42) is None
        return
    assert result.status == 200
    assert set(json.loads(result.text)) == {"ok", "terminal"}
    stored = await oauth.get_lead(42)
    assert stored is not None and stored["binodex_user_id"] == 17
    assert stored["access_token_enc"] != "synthetic-access"
    assert stored["lang"] == ("ru" if admission == "existing" else "en")
    assert "resume" in json.loads((await reopen(oauth, signed(oauth))).text)
    assert "resume" not in json.loads((await reopen(oauth, signed(oauth, 43))).text)


@pytest.mark.asyncio
async def test_token_write_failure_rolls_back_first_platform_lead(oauth, monkeypatch, tmp_path):
    import sqlite3

    db_file = tmp_path / "mint.db"
    monkeypatch.setattr(oauth.settings, "db_path", str(db_file))
    await oauth.init_db()
    with sqlite3.connect(db_file) as conn:
        conn.execute("""CREATE TRIGGER fail_fixture_token_update BEFORE UPDATE OF access_token_enc ON leads
                     BEGIN SELECT RAISE(ABORT, 'fixture failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="fixture failure"):
        await oauth.save_tokens(42, oauth.crypto.encrypt("synthetic-access"), "",
                                int(oauth.time.time()) + 3600, 17, create_if_missing_lang="en")
    assert await oauth.get_lead(42) is None
