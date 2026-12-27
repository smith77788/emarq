"""TEMPORARY (#208 CI hang hunt): render banners in a child process and report what happens."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_banner_probe(tmp_path):
    script = r'''
import faulthandler, sys, threading, time
faulthandler.dump_traceback_later(40, exit=True)
from bot.editor import banner_art, channel_funnel, rich_posts
for topic in ("copy", "markets", "deposit"):
    post = rich_posts.fresh(channel_funnel.quick_campaign(topic, "ru", 0), 1)
    t = time.time(); banner_art.render(post); print("main", topic, round(time.time() - t, 2), flush=True)
done = []
th = threading.Thread(target=lambda: done.append(banner_art.render(post))); th.start(); th.join(30)
print("thread", bool(done), flush=True)
'''
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "mint"),
           "DB_PATH": str(tmp_path / "mint.db"), "TELEGRAM_BOT_TOKEN": "123:test",
           "TOKEN_ENCRYPTION_SECRET": os.environ.get("ENCRYPTION_KEY", "x" * 44)}
    try:
        result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                                text=True, capture_output=True, timeout=90)
        report = f"rc={result.returncode}\n{result.stdout}\n{result.stderr[-2500:]}"
    except subprocess.TimeoutExpired as exc:
        report = f"timeout\n{exc.stdout}\n{exc.stderr}"
    pytest.exit("PROBE " + report.replace("\n", " | ")[-3000:], returncode=3)
