"""BinoDex App deployment entrypoint; the owner-uploaded MINT is the default runtime."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_OLD_RUNTIME_VAR = "BLACKBOX_RUNTIME"  # old name, read only as a fallback


def command(environ: dict[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    # The variable used to have the project's old working name; a server that still sets it keeps working.
    runtime = (env.get("BINODEX_RUNTIME") or env.get(_OLD_RUNTIME_VAR) or "mint").strip().lower()
    root = Path(__file__).resolve().parent
    if runtime == "legacy":
        return [sys.executable, str(root / "run.py")]
    if runtime == "mint":
        return [sys.executable, str(root / "mint" / "serve.py")]
    raise ValueError("BINODEX_RUNTIME must be mint or legacy")


if __name__ == "__main__":
    os.execv(sys.executable, command())
