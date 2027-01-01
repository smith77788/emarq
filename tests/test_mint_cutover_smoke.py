"""Run the real uploaded dispatcher and web app against a local fake Telegram API."""
import asyncio
import hashlib
import hmac
import json
import sqlite3
import os
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from aiohttp import web


@pytest.mark.asyncio
@pytest.mark.parametrize("with_legacy", [False, True])
async def test_new_entrypoint_handles_start_premium_ui_and_web(tmp_path, database, with_legacy):
    root = Path(__file__).resolve().parents[1]
    sent = []
    queued = []
    menus = []
    requested_emoji_sets = []
    first_polls = []
    retry_after = 2
    bot_user = {"id": 123456789, "is_bot": True, "first_name": "BinoDex App Test", "username": "binodex_test_bot"}
    bot_info = {**bot_user, **dict.fromkeys((
        "can_join_groups", "can_read_all_group_messages", "supports_guest_queries", "supports_inline_queries",
        "needs_inline_query_location", "can_connect_to_business", "has_main_web_app", "has_topics_enabled",
        "allows_users_to_create_topics", "has_topic_sidebar", "can_manage_bots", "supports_join_request_queries"), False)}
    user = {"id": 50123, "is_bot": False, "first_name": "Test", "language_code": "ru"}

    async def telegram(request):
        method = request.match_info["method"].lower()
        if request.content_type == "application/json":
            data = await request.json()
        else:
            form = await request.post()
            data = {k: str(v) for k, v in form.items()}
        if method == "getme":
            result = bot_info
        elif method == "getstickerset":
            requested_emoji_sets.append(data.get("name"))
            result = {"name": "binodex", "title": "Offline brand set", "sticker_type": "custom_emoji",
                      "stickers": [{"file_id": "fixture-emoji", "file_unique_id": "fixture-emoji-id",
                                    "type": "custom_emoji", "width": 100, "height": 100,
                                    "is_animated": False, "is_video": False, "emoji": "⚠️",
                                    "custom_emoji_id": "12345678901"}]}
        elif method == "getupdates":
            if len(first_polls) < 2:
                first_polls.append(time.monotonic())
                if len(first_polls) == 1:
                    return web.json_response({
                        "ok": False, "error_code": 429, "description": "Too Many Requests",
                        "parameters": {"retry_after": retry_after},
                    }, status=429)
            await asyncio.sleep(0.05)
            result = list(queued)
            queued.clear()
        elif method == "setchatmenubutton":
            menus.append(data)
            result = True
        elif method == "sendrichmessage":
            return web.json_response({"ok": False, "error_code": 404, "description": "method not available"})
        elif method in {"sendmessage", "sendphoto", "editmessagetext", "editmessagereplymarkup"}:
            sent.append((method, data))
            result = {"message_id": len(sent) + 10, "date": int(time.time()), "chat": {"id": 50123, "type": "private"},
                      "from": bot_user, "text": data.get("text", "")}
            if method == "sendphoto":
                result["photo"] = [{"file_id": "local-test-photo", "file_unique_id": "local-unique", "width": 100, "height": 100}]
        else:
            result = True
        return web.json_response({"ok": True, "result": result})

    api = web.Application()
    api.router.add_post("/bot{token}/{method}", telegram)
    runner = web.AppRunner(api, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    api_port = site._server.sockets[0].getsockname()[1]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not any(
        k.startswith(prefix) for prefix in ("RAILWAY_", "BROKER_", "PARTNER_", "POSTBACK_"))}
    for key in ("TELEGRAM_BOT_TOKEN", "TOKEN_ENCRYPTION_SECRET", "MINT_DATABASE_PATH", "DB_PATH",
                "WEBAPP_URL", "OAUTH_REDIRECT_URI", "ADMIN_TG_IDS", "ADMIN_IDS", "BOT_PUBLIC_URL",
                "MANAGER_USERNAME", "SUPPORT_URL",
                "ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "http_proxy", "https_proxy"):
        env.pop(key, None)
    env.update({"BOT_TOKEN": "123456789:local-test-token-not-valid-for-telegram", "BINODEX_RUNTIME": "mint",
                "TG_API_BASE": f"http://127.0.0.1:{api_port}", "MINT_DATA_DIR": str(tmp_path / "mint-data"),
                "DATABASE_PATH": str(tmp_path / "legacy-does-not-exist.db"), "PORT": str(port),
                "WEBAPP_BASE": f"http://localhost:{port}", "LIVE_TRADING_ENABLED": "false", "ADMIN_TG_IDS": str(user["id"]),
                "ADMIN_SETUP_HASH": hashlib.sha256(b"isolated-smoke-owner-enrollment-code").hexdigest(),
                "ADMIN_SETUP_EXPIRES_AT": str(int(time.time())+600)})
    if with_legacy:
        import config
        await database.create_user(989898, "legacy", "Legacy")
        await database.create_trade(user_id=989898, mode="demo", pair="BTC/USDT:USDT", side="buy",
                                    stake=10, qty=0.001, entry=10000, expires_at=time.time() + 3600)
        env["DATABASE_PATH"] = config.DATABASE_PATH
    var = root / "mint" / "var"
    assert not var.exists() and not var.is_symlink()
    process = await asyncio.create_subprocess_exec(sys.executable, str(root / "start.py"), cwd=root, env=env,
                                                  stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=2, trust_env=False) as client:
            deadline = time.monotonic() + 25
            while True:
                if process.returncode is not None:
                    _out, err = await process.communicate()
                    pytest.fail("MINT exited before readiness: " + err.decode(errors="replace")[-5000:])
                try:
                    response = await client.get("/api/health")
                    if response.status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                assert time.monotonic() < deadline, "MINT did not become ready"
                await asyncio.sleep(0.1)
            health = response.json()
            assert health["runtime"] == "mint" and health["bot_ready"]
            assert health["legacy_monitor"] == ("running" if with_legacy else "not_needed")
            assert not health["live_trading_enabled"] and not health["broker_configured"]
            queued.append({"update_id": 1, "message": {"message_id": 1, "date": int(time.time()),
                           "from": user, "chat": {"id": user["id"], "type": "private"}, "text": "/start",
                           "entities": [{"type": "bot_command", "offset": 0, "length": 6}]}})
            deadline = time.monotonic() + 10
            while not any("wu:go:1" in json.dumps(data) for _, data in sent):
                assert time.monotonic() < deadline, "New bot did not handle /start"
                await asyncio.sleep(0.1)
            assert first_polls[1] - first_polls[0] >= retry_after
            payload = json.dumps(sent, ensure_ascii=False)
            assert "icon_custom_emoji_id" in payload
            assert "<tg-emoji" in payload
            assert "<pre>" not in payload
            assert "mintstyle_bot" not in payload and "mint.nfsspace.com" not in payload
            queued.append({"update_id": 2, "message": {"message_id": 2, "date": int(time.time()),
                           "from": user, "chat": {"id": user["id"], "type": "private"}, "text": "/channel",
                           "entities": [{"type": "bot_command", "offset": 0, "length": 8}]}})
            # MINT_EXTRAS_ENABLED off (default): the BinoDex App editor is not part of the uploaded bot,
            # so /channel must not open the channel picker or schedule our own channel posts.
            await asyncio.sleep(1.5)
            assert not any("request_chat" in json.dumps(data) for _, data in sent)
            assert "lg:home" not in json.dumps(sent)  # no «World Round» extra in the menus
            queued.append({"update_id": 4, "message": {"message_id": 4, "date": int(time.time()),
                           "from": user, "chat": {"id": user["id"], "type": "private"}, "text": "/admin",
                           "entities": [{"type": "bot_command", "offset": 0, "length": 6}]}})
            deadline = time.monotonic() + 8
            while not any("ad:system" in str(data.get("reply_markup", "")) for _, data in sent):
                assert time.monotonic() < deadline, "Admin home was not visible"
                await asyncio.sleep(0.1)
            assert requested_emoji_sets == ["binodex"]
            admin_messages = [data.get("text", "") for _, data in sent if "BinoDex App · Администрирование" in data.get("text", "")]
            assert any('<tg-emoji emoji-id="12345678901">⚠️</tg-emoji> Менеджер не задан' in text for text in admin_messages)
            queued.append({"update_id": 5, "callback_query": {"id": "admin-roles", "from": user,
                           "chat_instance": "local-test", "data": "ad:roles", "message": {"message_id": 23,
                           "date": int(time.time()), "from": bot_user, "chat": {"id": user["id"], "type": "private"}, "text": "Admin"}}})
            deadline = time.monotonic() + 8
            while not any("Владельцы из настроек" in data.get("text", "") for _, data in sent):
                assert time.monotonic() < deadline, "Admin callback was blocked before registration"
                await asyncio.sleep(0.1)
            newcomer={**user,"id":50124}
            queued.append({"update_id":6,"message":{"message_id":6,"date":int(time.time()),
                           "from":newcomer,"chat":{"id":50124,"type":"private"},
                           "text":"/admin_setup isolated-smoke-owner-enrollment-code",
                           "entities":[{"type":"bot_command","offset":0,"length":12}]}})
            deadline=time.monotonic()+8
            while not any("Владелец подключён" in data.get("text", "") for _,data in sent):
                assert time.monotonic()<deadline,"Owner enrollment blocked in real dispatcher"
                await asyncio.sleep(0.1)
            with sqlite3.connect(tmp_path / "mint-data/mint.db") as admin_db:
                assert admin_db.execute('SELECT role FROM admin_role WHERE tg_id=50124').fetchone()[0]=='owner'
            queued.append({"update_id":7,"callback_query":{"id":"enrolled-owner","from":newcomer,
                           "chat_instance":"local-test","data":"ad:roles","message":{"message_id":24,
                           "date":int(time.time()),"from":bot_user,"chat":{"id":50124,"type":"private"},"text":"Admin"}}})
            deadline=time.monotonic()+8
            while not any("50124: owner" in data.get("text","") for _,data in sent):
                assert time.monotonic()<deadline,"Enrolled owner callback blocked before registration"
                await asyncio.sleep(0.1)
            page = await client.get("/reg-app?lang=ru&m=1")
            assert page.status_code == 200 and "@@" not in page.text
            asset = await client.get("/wheel-assets/minti3d.js")
            assert asset.status_code == 200
            def signed_data(stamp):
                pairs = {"auth_date": str(stamp), "user": json.dumps(user)}
                secret = hmac.new(b"WebAppData", env["BOT_TOKEN"].encode(), hashlib.sha256).digest()
                check = "\n".join(f"{key}={pairs[key]}" for key in sorted(pairs))
                pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
                return urlencode(pairs)

            now = int(time.time())
            valid = signed_data(now)
            accepted = await client.post("/api/dep-auth", json={"tgdata": valid})
            # No BROKER_CLIENT_ID/SECRET → never hand the lead a dead Binodex authorize link.
            oauth = await client.post("/api/oauth-start", json={"tgdata": valid})
            assert oauth.status_code == 503 and "url" not in oauth.json() and oauth.json().get("msg")
            assert accepted.status_code == 200 and accepted.json().get("need") == "login"
            for rejected in (signed_data(now + 3600), signed_data(now - 90000), valid + f"&auth_date={now}"):
                assert (await client.post("/api/dep-auth", json={"tgdata": rejected})).status_code == 403
            assert (await client.get("/postback")).status_code in {401, 403}
            # Existing Telegram menu links enter the sign-in flow.
            plat = await client.get("/out/plat")
            assert plat.status_code == 200 and 'binodex.app/trade' in plat.text
            assert "/reg-app?entry=platform" in plat.text and "openLink" not in plat.text
            assert plat.headers["Referrer-Policy"] == "no-referrer"
    finally:
        if process.returncode is None:
            process.terminate()
        try:
            _out, err = await asyncio.wait_for(process.communicate(), timeout=10)
        except asyncio.TimeoutError:
            process.kill()
            _out, err = await process.communicate()
            pytest.fail("MINT failed to shut down cleanly")
        finally:
            await runner.cleanup()
            if var.is_symlink() and var.resolve() == (tmp_path / "mint-data").resolve():
                var.unlink()
    assert process.returncode == 0, err.decode(errors="replace")[-4000:]
    # Menu button = «Войти в приложение» (registration mini-app), not the command list:
    # globally and, after /start, per chat in the lead's language.
    menu_dump = [json.loads(m["menu_button"]) if isinstance(m.get("menu_button"), str)
                 else m.get("menu_button") for m in menus]
    assert menu_dump and all(b["type"] == "web_app" and "/reg-app" in b["web_app"]["url"]
                             for b in menu_dump), (menus, err.decode(errors="replace")[-3000:])
    assert any(str(m.get("chat_id")) == str(user["id"]) and
               "Войти в приложение" in json.loads(m["menu_button"])["text"] for m in menus), (menus, err.decode(errors="replace")[-3000:])
