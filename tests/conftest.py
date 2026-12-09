"""Test fixtures: an isolated SQLite DB and a generated Fernet key per test session."""
import os
import tempfile

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet

# Configure the app for an isolated, offline test environment before config is imported.
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("BOT_TOKEN", "123:test")
os.environ.setdefault("ALLOW_OFFLINE_FEED", "1")
_DB_FD, _DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_DB_FD)
os.environ["DATABASE_PATH"] = _DB_PATH


@pytest_asyncio.fixture
async def database():
    from database import db
    if os.path.exists(_DB_PATH):
        os.remove(_DB_PATH)
    await db.init_db()
    yield db
    await db.close_db()


@pytest.fixture
def levels():
    import config
    return config.LEVELS
