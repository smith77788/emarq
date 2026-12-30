"""A scheduler whose one-time setup fails at startup (for example a locked SQLite file) retries the setup
instead of ending for good, and never ticks before the setup has succeeded."""
import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def test_schedulers_retry_failed_startup(tmp_path):
    script = r'''
import asyncio, sqlite3
from unittest.mock import AsyncMock, patch
from bot.services import channel_posts as cp, channel_alerts, runtime_flags
from bot.editor import content_automation as ca


class Stop(Exception):
    pass


def sleeps(n):
    calls = {"n": 0}
    async def fake_sleep(_s):
        calls["n"] += 1
        if calls["n"] >= n:
            raise Stop
    return fake_sleep


async def channel_posts_case():
    order = []
    async def init():
        order.append("init")
        if order.count("init") == 1:
            raise sqlite3.OperationalError("database is locked")
    async def guarded(fn, bot):
        order.append("tick")
    with patch.object(cp, "init", init), patch.object(runtime_flags, "guarded", guarded), \
            patch.object(channel_alerts, "check", AsyncMock()), patch.object(cp.asyncio, "sleep", sleeps(3)):
        try:
            await cp.scheduler_loop(object())
        except Stop:
            pass
    assert order == ["init", "init", "tick", "tick"], order


async def content_case():
    order = []
    async def recover():
        order.append("recover")
        if order.count("recover") == 1:
            raise sqlite3.OperationalError("database is locked")
    async def tick():
        order.append("tick")
    with patch.object(ca, "recover", recover), patch.object(ca, "tick", tick), \
            patch.object(ca.asyncio, "sleep", sleeps(3)):
        try:
            await ca.scheduler()
        except Stop:
            pass
    assert order == ["recover", "recover", "tick", "tick"], order


asyncio.run(channel_posts_case())
asyncio.run(content_case())
print("OK")
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint'),
           'DB_PATH': str(tmp_path / 'sched.db'), 'ALLOW_OFFLINE_FEED': '1',
           'TOKEN_ENCRYPTION_SECRET': Fernet.generate_key().decode()}
    r = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, text=True,
                       capture_output=True, timeout=120)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
