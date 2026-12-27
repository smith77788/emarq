"""Exercise the real admin Mini App with a synthetic owner and no Telegram sends."""
import base64
from pathlib import Path
import os
import shutil
from urllib.parse import urlsplit

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_UI = _ROOT / "mint/web/admin_ui"
_FONT_DIR = _ROOT / "mint/bot/assets/admin_preview_fonts"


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
    fonts = {}
    if _FONT_DIR.is_dir():
        fonts = {w: base64.b64encode((_FONT_DIR / f"Gilroy-{n}.woff2").read_bytes()).decode("ascii")
                 for w, n in (("400", "Regular"), ("500", "Medium"), ("600", "SemiBold"), ("700", "Bold"))}
    # The owner uploaded the live campaign fonts to binfonts on 17.12; the preview must leave them as they are.
    live_fonts = _ROOT / "mint/bot/assets/binfonts"

    def _snapshot():
        return sorted((f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in live_fonts.iterdir()) \
            if live_fonts.is_dir() else None

    live_before = _snapshot()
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
                            "playwright_installed": True, "missing_fonts": ["Gilroy-Regular.woff2"], "preview_fonts": fonts,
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
            if fonts:
                await expect(preview).to_have_css("font-family", "MintOwnerPreviewGilroy, system-ui")
                assert await page.evaluate(
                    'Array.from(document.fonts).filter(f => f.family === "MintOwnerPreviewGilroy").length'
                ) == 4
            assert actions[-1] == ("notify_result_preview", {"tgdata": "synthetic-owner", "slot": "evening"})
            assert not any("send" in action or "flag_set" == action for action, _ in actions)
            assert not errors
            assert _snapshot() == live_before, "preview must not repair a live campaign"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_phone_campaign_form_opens_generated_draft_with_cta():
    from playwright.async_api import async_playwright, expect

    chrome = os.environ.get("CHROME_BIN") or shutil.which("chromium")
    if not chrome:
        pytest.skip("Chromium is required for the campaign editor check")
    markup = (_UI / "index.html").read_text().replace("/*__CSS__*/", (_UI / "admin.css").read_text())
    markup = markup.replace("/*__JS__*/", (_UI / "admin.js").read_text())
    url = "https://binodex.app/trade/deposit?r=fixture"
    actions, errors = [], []
    canned = {
        "me": {"role": "owner", "uid": 42},
        "overview": {"macro": {"total": 0}, "new_24h": 0},
        "attention": {"items": [], "counts": {}, "complete": True},
        "content_config": {
            "campaigns": [{"id": "promo_bonus", "title": "Бонус к депозиту", "offer": True, "url": url}],
            "topics": [], "deliveries": [], "themes": [{"id": "premium", "title": "Premium"}],
            "policy": {"enabled": 0, "hours": "10:00", "theme": "premium", "results_mode": "off",
                       "language": "ru", "button_text": "", "button_url": ""},
        },
        "content_create": {"id": "campaign-fixture"},
        "profit_config": {"formats": [], "manual_formats": [], "pairs": [], "targets": [], "templates": [],
                          "themes": [{"id": "premium", "title": "Premium"}]},
        "profit_history": {"items": [{"id": "campaign-fixture", "mode": "editorial_campaign",
                                      "status": "draft", "created": 1, "preview": "Бонус к депозиту"}]},
        "profit_open": {"id": "campaign-fixture", "mode": "editorial_campaign", "status": "draft",
                        "text": "Бонус к депозиту", "captions": ["Бонус к депозиту"],
                        "button_text": "Пополнить с TEST50", "button_url": url, "image": ""},
    }

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=chrome)
        try:
            page = await browser.new_page(viewport={"width": 390, "height": 760}, is_mobile=True)
            await page.add_init_script('window.Telegram={WebApp:{initData:"synthetic-owner"}}')
            page.on("pageerror", lambda err: errors.append(str(err)))

            async def route_request(route):
                parsed = urlsplit(route.request.url)
                if parsed.hostname == "mint.fixture.invalid":
                    if parsed.path == "/admin-app":
                        return await route.fulfill(body=markup, content_type="text/html")
                    action = parsed.path.rsplit("/", 1)[-1]
                    if parsed.path.startswith("/api/admin/") and action in canned:
                        actions.append((action, route.request.post_data_json))
                        return await route.fulfill(json=canned[action])
                await route.abort()

            await page.route("**/*", route_request)
            await page.goto("https://mint.fixture.invalid/admin-app")
            await page.locator("#sec").click()
            await page.get_by_role("button", name="Content Studio").click()
            await expect(page.locator("#ctCTA")).to_have_value(url)
            await page.locator("#ctCode").fill("TEST50")
            await page.locator("#ctPercent").fill("50")
            await page.locator("#ctTerms").fill("Условия тестового бонуса")
            await page.locator("#ctSource").fill("https://example.org/terms")
            await page.locator("#ctExpires").fill("2030-01-20T12:00")
            await page.locator("#ctMake").click()
            await expect(page.locator("#psbutton")).to_have_text("Пополнить с TEST50")
            await expect(page.locator("#psmode")).to_have_value("editorial")
            requests = [payload for action, payload in actions if action == "content_create"]
            assert len(requests) == 1 and requests[0]["percent"] == "50" and requests[0]["button_url"] == url
            assert not any("send" in action for action, _ in actions)
            assert not errors
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_manual_next_requires_owner_confirmation_on_mobile():
    from io import BytesIO

    from PIL import Image
    from playwright.async_api import async_playwright, expect

    chrome = shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        pytest.skip("Chromium required for channel controls")
    markup = (_UI / "index.html").read_text().replace("/*__CSS__*/", (_UI / "admin.css").read_text())
    markup = markup.replace("/*__JS__*/", (_UI / "admin.js").read_text())
    requested, quick = [], []
    full_caption = "Бонус к депозиту. " + "Проверка полного текста. " * 9 + "Последнее предложение."
    buffer = BytesIO()
    Image.new("RGB", (8, 4), "#195842").save(buffer, "JPEG")
    picture = base64.b64encode(buffer.getvalue()).decode("ascii")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=chrome)
        try:
            page = await browser.new_page(viewport={"width": 390, "height": 760}, is_mobile=True)
            await page.add_init_script("""window.confirmSend=false;
                window.Telegram={WebApp:{initData:"owner-fixture",
                showConfirm(text, done){window.confirmText=text;done(window.confirmSend)}}};""")

            async def route_action(route):
                u = urlsplit(route.request.url)
                if u.hostname != "mint.fixture.invalid":
                    return await route.abort()
                if u.path == "/admin-app":
                    return await route.fulfill(body=markup, content_type="text/html")
                action = u.path.rsplit("/", 1)[-1]
                fixed = {
                    "me": {"role": "owner", "uid": 42},
                    "overview": {"macro": {"total": 0}, "new_24h": 0},
                    "attention": {"items": [], "counts": {}, "complete": True},
                    "channel": {"connected": True, "enabled": True, "title": "Fixture channel",
                                "hours": "10:00,18:00", "timezone": "UTC", "posts": [],
                                "delivery": {"mode": "manual", "next": "15.01.2027 10:00", "last": None},
                                "funnel": {"enabled": False, "language": "ru",
                                           "topics": {"deposit": "Пополнение"}}},
                    "channel_metrics": {"items": []},
                }
                if action in fixed:
                    return await route.fulfill(json=fixed[action])
                if action == "channel_quick":
                    body = route.request.post_data_json
                    quick.append(body)
                    return await route.fulfill(json=(
                        {"request_id": "a"*32, "revision": "c"*64, "channel": "Fixture channel", "audience": "channel",
                         "post": {"images": [picture], "caption": body.get("caption", "Пополнение счёта"),
                                  "buttons": ["💰 Внести депозит"]}}
                        if body["op"] == "preview" else {"ok": True, "id": 91}
                    ))
                if action == "channel_funnel_next":
                    body = route.request.post_data_json
                    requested.append(body)
                    return await route.fulfill(json=(
                        {"slot": 1800000000, "channel": "Fixture channel", "when": "15.01.2027 10:00",
                         "zone": "UTC", "revision": "a" * 64,
                         "post": {"format": "copy_guide", "title": "Копитрейдинг", "intro": full_caption,
                                  "footer": "Торговля связана с риском.", "images": [picture, picture, picture],
                                  "sections": [["Открой меню", "Выбери копитрейдинг."], ["Проверь трейдера", "Открой историю."]],
                                  "buttons": ["Открыть MINT"]}}
                        if body.get("preview") else {"ok": True, "id": 77}
                    ))
                await route.abort()

            await page.route("**/*", route_action)
            await page.goto("https://mint.fixture.invalid/admin-app")
            await page.locator("#sec").click()
            await page.get_by_role("button", name="Канал Расписание, публикации и доставка в канал и бот.").click()
            await expect(page.locator(".ch-console-state")).to_contain_text("Ручной режим")
            await page.get_by_role("button", name="Внести депозит Пополнение счёта").click()
            await expect(page.locator("#chQuickPreview")).to_contain_text("Внести депозит")
            assert [body["op"] for body in quick] == ["preview"]
            await page.get_by_text("Изменить текст", exact=True).click()
            await page.locator("#chQuickCaption").fill("Новый заголовок")
            await expect(page.locator("#chQuickSend")).to_be_disabled()
            await page.locator("#chQuickApprove").click()
            await expect(page.locator("#chQuickPreview")).to_contain_text("Новый заголовок")
            await page.locator("#chQuickSend").click()
            assert "Fixture channel" in await page.evaluate("window.confirmText")
            assert [body["op"] for body in quick] == ["preview", "preview"]
            await page.evaluate("window.confirmSend=true")
            await page.locator("#chQuickSend").click()
            await expect(page.locator("#toast")).to_have_text("Публикация отправлена")
            assert quick[-1]["op"] == "send" and quick[-1]["caption"] == "Новый заголовок"
            await page.evaluate("window.confirmSend=false;window.confirmText=null")
            await page.get_by_text("Следующий пост по расписанию", exact=True).click()
            button = page.locator("#chPublishNext")
            await expect(button).to_be_hidden()
            await page.locator("#chPreviewNext").click()
            await expect(button).to_be_visible()
            assert not await page.evaluate("Boolean(window.confirmText)")
            assert len(requested) == 1 and requested[0]["preview"] is True
            preview = page.locator("#chNextPreview .ch-rich-preview")
            await expect(preview.locator("img")).to_have_count(3)
            await expect(preview.locator("section h4")).to_have_text(["01. Открой меню", "02. Проверь трейдера"])
            assert await preview.locator("section img").evaluate_all(
                "images => images[1].getBoundingClientRect().top > images[0].getBoundingClientRect().bottom"
            )
            await expect(preview.locator("p").first).to_have_text(full_caption)
            await expect(page.locator("#chNextPreview .ch-preview-actions")).to_have_text("Открыть MINT")
            await button.click()
            assert "Fixture channel" in await page.evaluate("window.confirmText")
            assert len(requested) == 1
            await page.evaluate("window.confirmSend=true")
            await button.click()
            await expect(page.locator("#toast")).to_have_text("Публикация отправлена")
            assert [(body["slot"], body["revision"]) for body in requested if "slot" in body] == [(1800000000, "a" * 64)]
        finally:
            await browser.close()
