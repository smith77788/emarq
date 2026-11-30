"""BLACKBOX deployment entrypoint; the owner-uploaded MINT is the default runtime."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def command(environ: dict[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    runtime = env.get("BLACKBOX_RUNTIME", "mint").strip().lower()
    root = Path(__file__).resolve().parent
    if runtime == "legacy":
        return [sys.executable, str(root / "run.py")]
    if runtime == "mint":
        return [sys.executable, str(root / "mint" / "serve.py")]
    raise ValueError("BLACKBOX_RUNTIME must be mint or legacy")


if __name__ == "__main__":
    os.execv(sys.executable, command())
