"""The owner upload must replace only the intended bot and never mix broker ledgers."""
import os
import sqlite3
from pathlib import Path

import pytest

from mint import runtime
from start import command


@pytest.fixture
def runtime_env(tmp_path, monkeypatch):
    for key in ("BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "TOKEN_ENCRYPTION_SECRET", "MINT_DATA_DIR",
                "MINT_DATABASE_PATH", "DB_PATH", "DATABASE_PATH", "RAILWAY_VOLUME_MOUNT_PATH",
                "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PROJECT_ID",
                "WEBAPP_BASE", "WEBAPP_URL", "RAILWAY_PUBLIC_DOMAIN", "OAUTH_REDIRECT_URI",
                "ADMIN_TG_IDS", "ADMIN_IDS", "MANAGER_USERNAME", "SUPPORT_USERNAME", "BOT_NAME"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "project" / "mint"
    root.mkdir(parents=True)
    monkeypatch.setenv("BOT_TOKEN", "123456789:isolated-test-not-a-real-token")
    return root


def test_runtime_selection():
    assert command({})[-1].endswith("mint/serve.py")
    assert command({"BINODEX_RUNTIME": "legacy"})[-1].endswith("run.py")
    assert command({"BLACKBOX_RUNTIME": "legacy"})[-1].endswith("run.py")  # old variable name still honoured
    assert command({"BINODEX_RUNTIME": "mint", "BLACKBOX_RUNTIME": "legacy"})[-1].endswith("serve.py")
    with pytest.raises(ValueError):
        command({"BINODEX_RUNTIME": "unknown"})


def test_aliases_and_stable_private_key(runtime_env, monkeypatch):
    monkeypatch.setenv("ADMIN_IDS", "12,34")
    monkeypatch.setenv("SUPPORT_USERNAME", "our_support")
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "binodex.example")
    data = runtime.prepare(root=runtime_env)
    key = os.environ["TOKEN_ENCRYPTION_SECRET"]
    assert runtime_env.joinpath("var").resolve() == data
    assert os.environ["TELEGRAM_BOT_TOKEN"] == os.environ["BOT_TOKEN"]
    assert os.environ["ADMIN_TG_IDS"] == "12,34"
    assert os.environ["MANAGER_USERNAME"] == "our_support"
    assert os.environ["WEBAPP_BASE"] == "https://binodex.example"
    assert os.environ["OAUTH_REDIRECT_URI"] == "https://binodex.example/oauth/callback"
    assert data.joinpath("oauth.key").stat().st_mode & 0o777 == 0o600
    monkeypatch.delenv("TOKEN_ENCRYPTION_SECRET")
    assert runtime.prepare(root=runtime_env) == data
    assert os.environ["TOKEN_ENCRYPTION_SECRET"] == key


def test_two_bot_tokens_are_rejected(runtime_env, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:other")
    with pytest.raises(RuntimeError, match="different bots"):
        runtime.prepare(root=runtime_env)


def test_missing_token_is_rejected(runtime_env, monkeypatch):
    monkeypatch.delenv("BOT_TOKEN")
    with pytest.raises(RuntimeError, match="existing BinoDex App"):
        runtime.prepare(root=runtime_env)


def test_railway_requires_volume(runtime_env, monkeypatch):
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "test-project")
    with pytest.raises(RuntimeError, match="persistent Railway volume"):
        runtime.prepare(root=runtime_env)


@pytest.mark.parametrize("key", ["MINT_DATA_DIR", "MINT_DATABASE_PATH"])
def test_railway_rejects_ephemeral_storage(runtime_env, monkeypatch, tmp_path, key):
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path / "volume"))
    monkeypatch.setenv(key, str(tmp_path / "ephemeral"))
    with pytest.raises(RuntimeError, match="volume"):
        runtime.prepare(root=runtime_env)


def test_cannot_reuse_bybit_database(runtime_env, monkeypatch, tmp_path):
    path = str(tmp_path / "same.db")
    monkeypatch.setenv("DATABASE_PATH", path)
    monkeypatch.setenv("MINT_DATABASE_PATH", path)
    with pytest.raises(RuntimeError, match="separate databases"):
        runtime.prepare(root=runtime_env)


@pytest.mark.parametrize("table,definition,values", [
    ("trades", "mode TEXT, status TEXT", "'mainnet', 'open'"),
    ("trades", "mode TEXT, status TEXT", "'demo', 'open'"),
    ("sessions", "status TEXT", "'running'"),
])
def test_open_positions_and_sessions_block_cutover(runtime_env, monkeypatch, tmp_path, table, definition, values):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE trades (mode TEXT, status TEXT)")
        if table == "sessions":
            conn.execute("CREATE TABLE sessions (status TEXT)")
        conn.execute(f"INSERT INTO {table} VALUES ({values})")
    before = path.read_bytes()
    monkeypatch.setenv("DATABASE_PATH", str(path))
    with pytest.raises(RuntimeError, match="cutover blocked"):
        runtime.prepare(root=runtime_env)
    assert path.read_bytes() == before


def test_existing_encrypted_accounts_need_original_key(runtime_env, monkeypatch, tmp_path):
    path = tmp_path / "existing-mint.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE leads (access_token_enc TEXT)")
        conn.execute("INSERT INTO leads VALUES ('encrypted-previously')")
    monkeypatch.setenv("MINT_DATABASE_PATH", str(path))
    with pytest.raises(RuntimeError, match="original TOKEN_ENCRYPTION_SECRET"):
        runtime.prepare(root=runtime_env)


def test_backup_before_migration(runtime_env, monkeypatch, tmp_path):
    path = tmp_path / "existing-mint.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE marker (value TEXT)")
        conn.execute("INSERT INTO marker VALUES ('preserve-me')")
    monkeypatch.setenv("MINT_DATABASE_PATH", str(path))
    data = runtime.prepare(root=runtime_env)
    backup = data / "backups" / "mint-before-upload-v1.db"
    assert backup.stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(backup) as conn:
        assert conn.execute("SELECT value FROM marker").fetchone()[0] == "preserve-me"


def test_different_saved_key_is_rejected(runtime_env, monkeypatch):
    data = runtime.prepare(root=runtime_env)
    from cryptography.fernet import Fernet
    monkeypatch.setenv("TOKEN_ENCRYPTION_SECRET", Fernet.generate_key().decode())
    with pytest.raises(RuntimeError, match="differs from the saved"):
        runtime.prepare(root=runtime_env)
    assert data.joinpath("oauth.key").exists()


def test_no_old_bot_or_domain_default():
    source = Path(__file__).resolve().parents[1] / "mint" / "bot" / "config.py"
    assert 'default="https://t.me/mintstyle_bot"' not in source.read_text()
    assert 'default="https://mint.nfsspace.com"' not in source.read_text()


def test_training_and_engine_never_send_code_blocks():
    root = Path(__file__).resolve().parents[1] / "mint" / "bot"
    for path in (root / "warmup.py", root / "services/trading_engine.py", root / "i18n/warmup_locales.json"):
        assert "<pre>" not in path.read_text()
