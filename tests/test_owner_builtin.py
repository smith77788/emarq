"""The project owner's Telegram ID is a built-in owner: no env, code or DB enrollment needed."""
import os
import subprocess
import sys
from pathlib import Path

OWNER = 8025267710


def _run(code: str, tmp_path, admin_env: str) -> str:
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "mint"),
           "DB_PATH": str(tmp_path / "o.db"), "ADMIN_TG_IDS": admin_env}
    r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_builtin_owner_is_always_admin(tmp_path):
    assert _run("from bot.config import settings; print(settings.admin_ids)", tmp_path, "") == f"[{OWNER}]"
    assert _run("from bot.config import settings; print(settings.admin_ids)", tmp_path, f"5,{OWNER}") == f"[5, {OWNER}]"
    code = ("import asyncio\nfrom bot.db.database import init_db\nfrom bot import admin_access\n"
            "from bot.autopilot import core\n"
            "async def main():\n    await init_db(); await admin_access.init()\n"
            f"    print(await admin_access.role({OWNER}), await admin_access.allowed({OWNER}, 'owner'),"
            f" await core.is_owner({OWNER}), await core.is_owner(42))\n"
            "asyncio.run(main())")
    assert _run(code, tmp_path, "") == "owner True True False"
