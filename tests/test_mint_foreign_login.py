"""ШЕФ 07.12: аккаунт Binodex не по нашей партнёрке больше не блокирует вход — только учёт."""
import asyncio
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

MINT = Path(__file__).resolve().parents[1] / "mint"


@pytest.fixture
def oa(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("TOKEN_ENCRYPTION_SECRET", Fernet.generate_key().decode())
    monkeypatch.setenv("BOT_TOKEN", "123456789:isolated-test-not-a-real-token")
    monkeypatch.setenv("MINT_DATA_DIR", str(tmp_path))
    monkeypatch.syspath_prepend(str(MINT))
    saved = {k: v for k, v in sys.modules.items() if k.split(".")[0] in ("bot", "web")}
    for k in saved:
        del sys.modules[k]
    try:
        yield importlib.import_module("web.oauth_app")
    finally:
        for k in [k for k in sys.modules if k.split(".")[0] in ("bot", "web")]:
            del sys.modules[k]
        sys.modules.update(saved)


def test_oauth_callback_connects_foreign_account(oa, monkeypatch):
    saved, tracked = {}, []

    class FakeBroker:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def exchange_code(self, code):
            return SimpleNamespace(access_token="at", refresh_token="rt", user={"id": 777})

    async def take_state(state, kind):
        return 42

    async def not_ours(uid):
        return False

    async def save_tokens(**kw):
        saved.update(kw)

    async def track(tg, ev):
        tracked.append(ev)

    async def noop(*a, **k):
        return "ru"

    monkeypatch.setattr(oa, "take_oauth_state", take_state)
    monkeypatch.setattr(oa, "BrokerApi", FakeBroker)
    monkeypatch.setattr(oa, "_is_our_trader", not_ours)
    monkeypatch.setattr(oa, "save_tokens", save_tokens)
    monkeypatch.setattr(oa, "_track", track)
    monkeypatch.setattr(oa, "_lead_lang", noop)
    monkeypatch.setattr(oa, "_capture_geo", noop)
    monkeypatch.setattr(oa.crypto, "encrypt", lambda s: "enc:" + s)

    req = SimpleNamespace(query={"code": "c", "state": "s"}, headers={}, remote=None)
    monkeypatch.setattr(oa, "_client_ip", lambda r: "1.2.3.4")
    monkeypatch.setattr(oa, "_lang_from_request", lambda r: "ru")

    async def run():
        resp = await oa.oauth_callback(req)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return resp

    resp = asyncio.run(run())
    assert saved.get("binodex_user_id") == 777          # токены сохранены → лид подключён
    assert "reg:foreign" in tracked                     # но помечен как чужой для статистики
    assert "не через MINT" not in resp.text
