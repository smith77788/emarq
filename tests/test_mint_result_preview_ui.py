"""Exercise the real admin Mini App with a synthetic owner and no Telegram sends."""
from pathlib import Path
import os
import shutil
from urllib.parse import urlsplit

import pytest

_UI = Path(__file__).resolve().parents[1] / "mint/web/admin_ui"


@pytest.mark.parametrize("width", [320, 390])
@pytest.mark.asyncio
async def test_owner_checks_result_preview_without_test_recipient_or_delivery(width):
    from playwright.async_api import async_playwright, expect

    chrome = os.environ.get("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        pytest.skip("Chromium is required for the admin Mini App mobile check")
    markup = (_UI / "index.html").read_text().replace("/*__CSS__*/", (_UI / "admin.css").read_text())
    markup = markup.replace("/*__JS__*/", (_UI / "admin.js").read_text())
    actions = []
    errors = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=chrome)
        try:
            page = await browser.new_page(viewport={"width": width, "height": 720}, is_mobile=True)
            await page.add_init_script('window.Telegram={WebApp:{initData:"synthetic-owner"}}')
            page.on("pageerror", lambda err: errors.append(str(err)))

            async def fixture(route):
                u = urlsplit(route.request.url)
                if u.hostname != "mint.fixture.invalid":
                    return await route.abort()
                if u.path == "/admin-app":
                    return await route.fulfill(body=markup, content_type="text/html")
                if u.path.startswith("/api/admin/"):
                    action = u.path.rsplit("/", 1)[-1]
                    actions.append((action, route.request.post_data_json))
                    canned = {
                        "me": {"role": "owner"},
                        "overview": {"macro": {"total": 0}, "new_24h": 0},
                        "attention": {"items": [], "counts": {}, "complete": True},
                        "flags": {"items": [], "halted": False},
                        "notify_test": {"target": None, "kinds": [], "channel_kinds": []},
                        "notify_result_preview": {
                            "label": "Синтетический пример · не история сделок", "route": "dispatcher",
                            "playwright_installed": True, "missing_fonts": ["Gilroy-Regular.woff2"],
                            "example": {"pair": "GBP/AUD", "cycles": 5, "simulated_total_cents": 7500},
                        },
                    }
                    if action in canned:
                        return await route.fulfill(json=canned[action])
                return await route.abort()

            await page.route("**/*", fixture)
            await page.goto("https://mint.fixture.invalid/admin-app")
            await page.locator("#sec").click()
            await page.get_by_role("button", name="Тумблеры").click()
            await expect(page.get_by_text("Итоги дня · личный пуш")).to_be_visible()
            await page.get_by_role("combobox", name="Вариант итогов дня").select_option("evening")
            await page.get_by_role("button", name="Проверить", exact=True).click()
            preview = page.locator("#ntresultstatus")
            await expect(preview).to_contain_text("Синтетический пример")
            await expect(preview).to_contain_text("Gilroy-Regular.woff2")
            await expect(preview).to_contain_text("доставка в Telegram не проверялись")
            assert actions[-1] == ("notify_result_preview", {"tgdata": "synthetic-owner", "slot": "evening"})
            assert not any("send" in action or "flag_set" == action for action, _ in actions)
            assert not errors
        finally:
            await browser.close()
