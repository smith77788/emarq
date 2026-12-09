"""The uploaded MINT bot runs with OUR links/buyers only; upstream hard-coded ones are gone."""
import importlib
import sys
from pathlib import Path

import pytest

MINT = Path(__file__).resolve().parents[1] / "mint"


@pytest.fixture
def mint(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("TOKEN_ENCRYPTION_SECRET", Fernet.generate_key().decode())
    monkeypatch.syspath_prepend(str(MINT))
    saved = {k: v for k, v in sys.modules.items() if k in ("bot", "web") or k.startswith(("bot.", "web."))}
    for k in saved:
        del sys.modules[k]
    try:
        yield importlib.import_module
    finally:
        for k in [k for k in sys.modules if k in ("bot", "web") or k.startswith(("bot.", "web."))]:
            del sys.modules[k]
        sys.modules.update(saved)


def test_extras_are_off_by_default(mint):
    settings = mint("bot.config").settings
    assert settings.mint_extras_enabled is False


def test_antispam_trusts_our_links_not_upstream(mint, monkeypatch):
    settings = mint("bot.config").settings
    antispam = mint("bot.services.antispam")
    monkeypatch.setattr(settings, "bot_public_url", "https://t.me/our_bot")
    monkeypatch.setattr(settings, "community_url", "https://t.me/+OurChannel")
    monkeypatch.setattr(settings, "webapp_base", "https://app.example")
    own = antispam._own()
    assert "our_bot" in own and "t.me/+ourchannel" in own and "app.example" in own
    assert not any("mintstyle" in x or "nfsspace" in x or "4niwue1fx8g3ogqy" in x for x in own)


def test_tgads_buyers_come_from_settings(mint, monkeypatch):
    settings = mint("bot.config").settings
    oauth = mint("web.oauth_app")
    monkeypatch.setattr(settings, "tgads_buyers", "")
    monkeypatch.setattr(settings, "tgads_default_buyer", "")
    assert oauth._parse_buyer_tag("tgads_kol_ru_test") == (None, "kol_ru_test")
    monkeypatch.setattr(settings, "tgads_buyers", "spring:@ours")
    monkeypatch.setattr(settings, "tgads_default_buyer", "team")
    assert oauth._parse_buyer_tag("tgads_Spring") == ("@ours", "Spring")
    assert oauth._parse_buyer_tag("tgads_other") == ("team", "other")
    assert oauth._parse_buyer_tag("buyer-label") == ("buyer", "label")


def test_wheel_auth_error_names_our_bot(mint, monkeypatch):
    settings = mint("bot.config").settings
    wheel_app = mint("web.wheel_app")
    monkeypatch.setattr(settings, "bot_public_url", "https://t.me/our_bot")
    for lang in ("ru", "en", "de"):
        text = wheel_app._texts(lang)["err_auth"]
        assert "mintstyle_bot" not in text
