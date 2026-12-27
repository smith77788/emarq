"""TEMPORARY (#208 CI hang hunt): run the channel tests in a child pytest and report where it stalls."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_banner_probe():
    root = Path(__file__).resolve().parents[1]
    cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-o", "faulthandler_timeout=45",
           "--durations=8", "tests/test_mint_channel_funnel.py", "tests/test_mint_rich_posts.py"]
    try:
        result = subprocess.run(cmd, cwd=root, env=dict(os.environ), text=True, capture_output=True, timeout=420)
        out = result.stdout + result.stderr
        report = f"rc={result.returncode} "
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        out += (exc.stderr or b"").decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        report = "timeout "
    start = out.find("Timeout (")
    body = out[start:start + 2600] if start >= 0 else out[-2600:]
    pytest.exit("PROBE " + report + body.replace("\n", " | "), returncode=3)
