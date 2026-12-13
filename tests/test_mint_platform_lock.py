"""A signed Platform launch must not wait on optional click telemetry."""
from pathlib import Path
import subprocess
import sys
import textwrap
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]


def test_platform_opens_while_click_log_is_locked(tmp_path):
    # MINT and the older simulator have separate packages named "bot".
    # Exercise only the MINT app in its production import layout.
    scenario = textwrap.dedent("""
        import asyncio
        import sqlite3
        import tempfile
        from pathlib import Path

        from aiohttp.test_utils import TestClient, TestServer
        from bot.config import settings
        from bot.services.track_url import sign
        from web.oauth_app import build_app

        async def main():
            with tempfile.TemporaryDirectory() as tmp:
                settings.db_path = str(Path(tmp) / "mint.sqlite3")
                settings.platform_app_url = "https://terminal.example/trade"
                async with TestClient(TestServer(build_app())) as client:
                    click = f"/out/plat?u=42&h={sign(42, 'plat')}"
                    with sqlite3.connect(settings.db_path) as locker:
                        locker.execute("BEGIN IMMEDIATE")
                        try:
                            # Real file-backed writer lock; only release it after the response.
                            response = await asyncio.wait_for(client.get(click), timeout=1)
                            assert response.status == 200
                            assert response.headers["Cache-Control"] == "no-store"
                            assert "https://terminal.example/trade" in await response.text()
                            assert locker.execute("SELECT count(*) FROM lead_actions").fetchone() == (0,)
                        finally:
                            locker.rollback()

                        # A lock-free valid click still records attribution. Bad signatures do not.
                        assert (await client.get(click)).status == 200
                        assert (await client.get("/out/plat?u=43&h=wrong")).status == 200
                        assert locker.execute(
                            "SELECT tg_id, action FROM lead_actions"
                        ).fetchall() == [(42, "out:plat")]

        asyncio.run(main())
        """)
    env = {
        "PYTHONPATH": str(ROOT / "mint"), "ALLOW_OFFLINE_FEED": "1",
        "TOKEN_ENCRYPTION_SECRET": Fernet.generate_key().decode(),
    }
    result = subprocess.run([sys.executable, "-c", scenario], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
