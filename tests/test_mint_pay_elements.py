"""Deposit page: the Pay SDK Elements form is on for every lead, with the iframe window as fallback."""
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


def test_elements_rollout_covers_everyone(oauth):
    assert oauth._ELEM_ONLY_FOR == frozenset()


def test_elements_failure_falls_back_to_iframe_mount(oauth):
    page = oauth._PAY_PAGE
    elem = page.index("mountDeposit(")
    fallback = page.index('evt("el_fallback"')
    gate = page.index("if (elemOk)")
    iframe = page.index('mount(document.getElementById("pay")', gate)
    # the Elements attempt is caught, logged, and only a success skips the iframe mount()
    assert elem < fallback < gate < iframe
    assert "elemOk = true;" in page[elem:fallback]


def test_fallback_event_is_accepted_and_labelled(oauth):
    from bot.services.lead_tracker import _EXACT
    assert "el_fallback" in oauth._PAY_EVT
    assert "app:pay:el_fallback" in _EXACT
