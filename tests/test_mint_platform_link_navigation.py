"""Offline browser acceptance for the deployed Platform menu and signed pay navigation."""
import json
import os
import shutil
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from test_mint_oauth_admit import oauth as oauth


@pytest.mark.asyncio
async def test_platform_opens_terminal_in_telegram_browser(oauth, monkeypatch):
    chrome = os.environ.get("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        pytest.skip("Set CHROME_BIN for the mobile Platform checks")
    from playwright.async_api import async_playwright, expect

    origin = "https://mint.fixture.invalid"
    broker = "https://binodex.app"
    proof = "synthetic-telegram-proof"
    monkeypatch.setattr(oauth.settings, "broker_platform_url", broker)
    monkeypatch.setattr(oauth.settings, "partner_code", "fixture-ref")
    monkeypatch.setattr(oauth.settings, "platform_app_url", "")
    from bot.services.track_url import target
    terminal = target("plat")
    regional = oauth._regional_terminal(terminal)
    assert regional == "https://binrus.org/trade?r=fixture-ref&noredirect=1"
    assert not oauth._regional_terminal("https://other.invalid/trade")
    assert not oauth._regional_terminal(terminal + "&state=private")

    async def value(*_args, **_kwargs):
        return "ru"

    async def nothing(*_args, **_kwargs):
        return None

    async def owner(*_args, **_kwargs):
        return 42

    monkeypatch.setattr(oauth, "peek_oauth_state", owner)
    monkeypatch.setattr(oauth, "_capture_geo", nothing)
    monkeypatch.setattr(oauth, "_client_ip", lambda _r: None)
    monkeypatch.setattr(oauth, "log_action", nothing)
    monkeypatch.setattr(oauth, "_lead_lang", value)
    monkeypatch.setattr(oauth, "get_lead", nothing)
    monkeypatch.setattr(oauth, "minti_met", nothing)
    monkeypatch.setattr(oauth, "_pay_minti_html", lambda *_a: "")
    monkeypatch.setattr(oauth, "_manager_url", lambda: "")

    pay_boot = (await oauth.pay_app_page(SimpleNamespace(query={"lang": "ru"}))).text
    pay_page = (await oauth.pay_page(SimpleNamespace(query={"mode": "withdraw", "state": "fixture-state"}))).text
    entry = oauth._reg_app_render("ru", False)

    async def check_link(browser, width, destination):
        context = await browser.new_context(viewport={"width": width, "height": 760}, is_mobile=True,
                                            has_touch=True, service_workers="block")
        page = await context.new_page()
        page.set_default_timeout(5000)
        seen = []
        unexpected = []
        popups = []
        page.on("popup", lambda popup: popups.append(popup))
        await page.add_init_script("""(() => {
          const proof = FIXTURE_PROOF;
          if (location.pathname !== '/reg-app') return;
          // Telegram stored valid context on the entry page. The
          // simulated SDK does not load on either payment document.
          sessionStorage.setItem('__telegram__initParams', JSON.stringify({tgWebAppData: proof}));
          window.__opened=[];
          window.Telegram={WebApp:{platform:"android",initData:proof,ready(){},
            openLink(u,o){ window.__opened.push([u,o]); },
            expand(){ sessionStorage.setItem("mint-expanded", "yes"); },
            requestFullscreen(){ sessionStorage.setItem("mint-fullscreen", "yes"); }
          }};
        })();""".replace("FIXTURE_PROOF", json.dumps(proof)))

        async def route(r):
            req = r.request
            u = urlsplit(req.url)
            if u.hostname == "telegram.org":
                return await r.fulfill(body="", content_type="text/javascript")
            if u.hostname == "mint.fixture.invalid":
                if u.path == "/reg-app":
                    return await r.fulfill(body=entry, content_type="text/html")
                if u.path == "/pay-app":
                    return await r.fulfill(body=pay_boot, content_type="text/html")
                if u.path == "/pay":
                    return await r.fulfill(body=pay_page, content_type="text/html")
                if u.path in {"/api/reg/open", "/api/reg/send-code", "/api/reg/login",
                              "/api/dep-auth", "/api/wd-auth"}:
                    seen.append((u.path, req.post_data_json))
                    if u.path == "/api/reg/login":
                        url = regional if req.post_data_json["regional"] else terminal
                        return await r.fulfill(json={"ok": True, "terminal": url})
                    if u.path == "/api/dep-auth":
                        return await r.fulfill(json={"state": "fixture-state"})
                    if u.path == "/api/wd-auth":
                        # Stop before any widget or financial call.
                        return await r.fulfill(status=403, json={"error": "fixture denied"})
                    return await r.fulfill(json={"ok": True})
                if u.path == "/api/pay-evt":
                    return await r.fulfill(json={"ok": True})
            if u.hostname in {"binodex.app", "binrus.org"} and req.is_navigation_request():
                assert not u.fragment and parse_qs(u.query)["r"] == ["fixture-ref"]
                assert proof not in req.url and proof not in json.dumps(req.headers)
                return await r.fulfill(body="<h1>Broker destination fixture</h1>", content_type="text/html")
            if req.method != "GET":
                unexpected.append(u.path)
            return await r.abort()

        try:
            await page.route("**/*", route)
            await page.goto(origin + "/reg-app?entry=sections&m=0&lang=ru")
            await expect(page.locator("#email")).to_be_visible()
            assert await page.evaluate('sessionStorage.getItem("mint-expanded")') == "yes"
            assert await page.evaluate('sessionStorage.getItem("mint-fullscreen")') is None
            if destination.startswith("/pay-app"):
                await page.goto(origin + destination)
                await page.wait_for_url(origin + "/pay?mode=withdraw&state=fixture-state", timeout=3000)
                await expect(page.locator("#exit")).to_be_visible(timeout=3000)
                assert ("/api/dep-auth", {"mode": "withdraw", "tgdata": proof}) in seen
                assert ("/api/wd-auth", {"state": "fixture-state", "tgdata": proof}) in seen
                assert proof not in page.url
            else:
                await page.locator("#email").fill("fixture@example.invalid")
                await page.locator("#b1").click()
                await page.locator("#code").fill("123456")
                if destination == regional:
                    await page.locator("#use-region").check()
                await page.locator("#b2").click()
                # binodex.app's Profile / Withdraw / product switch fail in the Mini App
                # webview, so the terminal opens in Telegram's browser on one tap.
                await expect(page.locator("#s-resume")).to_be_visible(timeout=3000)
                assert await page.evaluate("window.__opened") == []
                await page.locator("#b-resume").tap()
                assert await page.evaluate("window.__opened") == [[destination, {"try_instant_view": False}]]
                assert urlsplit(page.url).path == "/reg-app"
                assert not any(path in {"/api/dep-auth", "/api/wd-auth"} for path, _body in seen)
            assert not unexpected and not popups
        finally:
            await context.close()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=chrome)
        try:
            for width in (320, 390):
                for destination in (terminal, regional, "/pay-app?mode=withdraw&lang=ru"):
                    await check_link(browser, width, destination)
            # A plain browser visit with no signed context cannot bootstrap pay.
            page = await browser.new_page()
            blocked = []

            async def without_proof(r):
                u = urlsplit(r.request.url)
                if u.hostname == "mint.fixture.invalid" and u.path == "/pay-app":
                    return await r.fulfill(body=pay_boot, content_type="text/html")
                if r.request.method != "GET":
                    blocked.append(u.path)
                return await r.abort()

            await page.route("**/*", without_proof)
            await page.goto(origin + "/pay-app?mode=withdraw&lang=ru")
            await expect(page.locator("#m a")).to_be_visible()
            assert blocked == []
        finally:
            await browser.close()
