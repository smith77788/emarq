"""Prepare an isolated, durable MINT runtime without opening Telegram or the broker."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent


def check_legacy_positions(path: Path) -> None:
    """Never replace the expiry/position monitor while it still manages positions."""
    if not path.exists():
        return
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "trades" not in tables:
            return
        columns = {row[1] for row in conn.execute("PRAGMA table_info(trades)")}
        if {"mode", "status"} <= columns:
            count = conn.execute("SELECT COUNT(*) FROM trades WHERE status='open'").fetchone()[0]
            if count:
                raise RuntimeError("MINT cutover blocked: legacy positions are open. Keep BINODEX_RUNTIME=legacy "
                                   "until they close; no positions have been changed.")
        if "sessions" in tables:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
            if "status" in columns and conn.execute(
                    "SELECT COUNT(*) FROM sessions WHERE status='running'").fetchone()[0]:
                raise RuntimeError("MINT cutover blocked: stop legacy auto-trading sessions first. "
                                   "Keep BINODEX_RUNTIME=legacy until then.")


def encryption_key(data: Path, supplied: str) -> str:
    """Persist a dedicated key once; never substitute a fresh key for existing tokens."""
    path = data / "oauth.key"
    if supplied:
        Fernet(supplied.encode())
        if path.exists() and path.read_text().strip() != supplied:
            raise RuntimeError("TOKEN_ENCRYPTION_SECRET differs from the saved MINT key")
        key = supplied
    elif path.exists():
        key = path.read_text().strip()
        Fernet(key.encode())
    else:
        db = Path(os.environ.get("DB_PATH", str(data / "mint.db")))
        if db.exists():
            with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "leads" in tables:
                    columns = {r[1] for r in conn.execute("PRAGMA table_info(leads)")}
                    if "access_token_enc" in columns and conn.execute(
                            "SELECT 1 FROM leads WHERE access_token_enc IS NOT NULL "
                            "AND access_token_enc != '' LIMIT 1").fetchone():
                        raise RuntimeError("Existing MINT tokens require the original TOKEN_ENCRYPTION_SECRET")
        key = Fernet.generate_key().decode()
    if not path.exists():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if path.read_text().strip() != key:
                raise RuntimeError("Concurrent MINT key creation; restart with the persisted key") from None
        else:
            with os.fdopen(fd, "w") as f:
                f.write(key + "\n")
    return key


def backup_database(db: Path, data: Path) -> None:
    """A consistent pre-migration backup; no schema or token rewrite on the original."""
    if not db.exists():
        return
    backups = data / "backups"
    backups.mkdir(exist_ok=True, mode=0o700)
    target = backups / "mint-before-upload-v1.db"
    if target.exists():
        return
    temporary = target.with_suffix(".tmp")
    with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as source:
        with sqlite3.connect(temporary) as dest:
            source.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("MINT pre-migration backup failed integrity check")
    temporary.chmod(0o600)
    temporary.replace(target)


def prepare(*, root: Path = ROOT, legacy_supervised: bool = False) -> Path:
    from dotenv import load_dotenv
    load_dotenv(root.parent / ".env", override=False)
    token = os.environ.get("BOT_TOKEN", "").strip()
    explicit = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if explicit and token and explicit != token:
        raise RuntimeError("BOT_TOKEN and TELEGRAM_BOT_TOKEN identify different bots; resolve the conflict")
    if not (explicit or token):
        raise RuntimeError("Set BOT_TOKEN or TELEGRAM_BOT_TOKEN for the existing BinoDex App bot")
    os.environ["TELEGRAM_BOT_TOKEN"] = explicit or token
    volume = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "")
    if any(os.environ.get(k) for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PROJECT_ID")) and not volume:
        raise RuntimeError("MINT requires a persistent Railway volume")
    data = Path(os.environ.get("MINT_DATA_DIR") or (str(Path(volume) / "mint-runtime") if volume
                                                 else str(root.parent / "data" / "mint-runtime"))).resolve()
    if volume and not data.is_relative_to(Path(volume).resolve()):
        raise RuntimeError("MINT_DATA_DIR must be on the Railway volume")
    legacy = Path(os.environ.get("DATABASE_PATH") or (str(Path(volume) / "mint.db") if volume
                                                     else str(root.parent / "data" / "mint.db"))).resolve()
    db = Path(os.environ.get("MINT_DATABASE_PATH") or os.environ.get("DB_PATH") or str(data / "mint.db")).resolve()
    if db == legacy:
        raise RuntimeError("MINT and legacy BinoDex App must use separate databases")
    if volume and not db.is_relative_to(Path(volume).resolve()):
        raise RuntimeError("MINT database must be on the Railway volume")
    if not legacy_supervised:
        check_legacy_positions(legacy)
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.environ["DB_PATH"] = str(db)
    os.environ["TOKEN_ENCRYPTION_SECRET"] = encryption_key(data, os.environ.get("TOKEN_ENCRYPTION_SECRET", ""))
    backup_database(db, data)
    var = root / "var"
    if var.is_symlink():
        if var.resolve() != data:
            raise RuntimeError("MINT var link points to a different data directory")
    elif var.exists():
        raise RuntimeError("Move existing mint/var data to MINT_DATA_DIR before switching")
    else:
        var.symlink_to(data, target_is_directory=True)
    base = (os.environ.get("WEBAPP_BASE") or os.environ.get("WEBAPP_URL") or
            ("https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"] if os.environ.get("RAILWAY_PUBLIC_DOMAIN")
             else "http://localhost:8080")).rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in {"https", "http"} or not parts.netloc or parts.query or parts.fragment or parts.username:
        raise RuntimeError("WEBAPP_BASE must be an absolute HTTP(S) origin")
    if volume and parts.scheme != "https":
        raise RuntimeError("WEBAPP_BASE must use HTTPS on Railway")
    os.environ["WEBAPP_BASE"] = base
    os.environ.setdefault("OAUTH_REDIRECT_URI", base + "/oauth/callback")
    os.environ.setdefault("ADMIN_TG_IDS", os.environ.get("ADMIN_IDS", ""))
    os.environ.setdefault("MANAGER_USERNAME", os.environ.get("SUPPORT_USERNAME", ""))
    os.environ.setdefault("BOT_NAME", "BinoDex App")
    return data
