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
    assert mod.tracked("plat") == "https://bot.example/out/plat"          # tracked 302 → terminal inside the Mini App
    assert mod.tracked("plat", 42).startswith("https://bot.example/out/plat?u=42&h=")
    monkeypatch.setattr(settings, "platform_app_url", "https://binodex.app/trade?mode=futures")
    assert mod.target("plat") == "https://binodex.app/trade?mode=futures"
