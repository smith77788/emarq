"""«Платформа» opens the trading terminal directly, not the ref landing page."""
import importlib
import sys
from pathlib import Path

import pytest

MINT = Path(__file__).resolve().parents[1] / "mint"


@pytest.fixture
def track_url(monkeypatch):
    monkeypatch.syspath_prepend(str(MINT))
    saved = {k: v for k, v in sys.modules.items() if k == "bot" or k.startswith("bot.")}
    for k in saved:
        del sys.modules[k]
    try:
        yield importlib.import_module("bot.services.track_url"), importlib.import_module("bot.config").settings
    finally:
        for k in [k for k in sys.modules if k == "bot" or k.startswith("bot.")]:
            del sys.modules[k]
        sys.modules.update(saved)


def test_platform_goes_to_terminal_not_ref_landing(track_url, monkeypatch):
    mod, settings = track_url
    monkeypatch.setattr(settings, "partner_ref_url", "https://bdclick.example/landing?r=abc")
    monkeypatch.setattr(settings, "broker_platform_url", "https://binodex.app/")
    monkeypatch.setattr(settings, "platform_app_url", "")
    assert mod.target("plat") == "https://binodex.app/trade"
    monkeypatch.setattr(settings, "webapp_base", "https://bot.example")
    assert mod.tracked("plat") == "https://bot.example/out/plat"          # preserve existing menu URLs
    assert mod.tracked("plat", 42).startswith("https://bot.example/out/plat?u=42&h=")
    monkeypatch.setattr(settings, "platform_app_url", "https://binodex.app/trade?mode=futures")
    assert mod.target("plat") == "https://binodex.app/trade?mode=futures"


@pytest.mark.parametrize("override, expected", [
    ("https://binodex.app/?mode=demo", "https://binodex.app/trade?mode=demo"),
    ("https://binodex.app/trade?mode=futures", "https://binodex.app/trade?mode=futures"),
    ("javascript:alert(1)", ""),
    ("https://alice@binodex.app/trade", ""),
    ("https://binodex.app/trade#tgWebAppData=value", ""),
    ("https://binodex.app:bad/trade", ""),
])
def test_platform_override_never_uses_landing_or_untrusted_url_forms(track_url, monkeypatch, override, expected):
    mod, settings = track_url
    monkeypatch.setattr(settings, "platform_app_url", override)
    assert mod.target("plat") == expected


@pytest.mark.asyncio
async def test_platform_click_stays_available_during_sqlite_writer_contention(
    track_url, monkeypatch, tmp_path,
):
    import sqlite3
    import time
    import runpy

    from aiohttp.test_utils import make_mocked_request

    tracker, settings = track_url
    from cryptography.fernet import Fernet

    monkeypatch.setattr(settings, "token_encryption_secret", Fernet.generate_key().decode())
    out_generic = runpy.run_path(str(MINT / "web" / "oauth_app.py"))["out_generic"]
    path = tmp_path / "isolated-mint.sqlite"
    monkeypatch.setattr(settings, "db_path", str(path))
    monkeypatch.setattr(settings, "platform_app_url", "https://broker.fixture.invalid/trade?mode=demo")
    lead = 4242
    with sqlite3.connect(path) as setup:
        setup.executescript(
            "CREATE TABLE lead_actions(tg_id, kind, action, ts, detail); "
            "CREATE TABLE leads(tg_id, relaunch_at); "
            "INSERT INTO leads VALUES(4242,-1);"
        )

    def request(sig):
        return make_mocked_request("GET", f"/out/plat?u={lead}&h={sig}", match_info={"kind": "plat"})

    sig = tracker.sign(lead, "plat")
    with sqlite3.connect(path) as hold:
        hold.execute("BEGIN IMMEDIATE")
        start = time.monotonic()
        response = await out_generic(request(sig))
        elapsed = time.monotonic() - start
        hold.rollback()
    assert response.status == 200 and response.headers["Referrer-Policy"] == "no-referrer"
    assert 'href="https://broker.fixture.invalid/trade?mode=demo"' in response.text
    print(f"synthetic file-backed writer lock: {elapsed:.3f}s")
    assert elapsed < 1.2, f"optional click logging blocked navigation for {elapsed:.3f}s"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM lead_actions").fetchone()[0] == 0
        assert db.execute("SELECT relaunch_at FROM leads").fetchone()[0] == -1
    assert (await out_generic(request("wrong"))).status == 200
    assert (await out_generic(request(sig))).status == 200
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT tg_id, action FROM lead_actions").fetchall() == [(lead, "out:plat")]
        assert db.execute("SELECT relaunch_at FROM leads").fetchone()[0] == 1
