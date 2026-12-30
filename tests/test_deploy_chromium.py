"""The Railway image must ship the browser that result cards are rendered with.

Regression: nixpacks installed the playwright package but no Chromium, so every "итоги дня" card and
channel result post failed with "Executable doesn't exist" and push_dispatch kept pausing result pushes.
"""
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _build_cmds() -> list[str]:
    cfg = tomllib.loads((ROOT / "nixpacks.toml").read_text(encoding="utf-8"))
    return cfg.get("phases", {}).get("build", {}).get("cmds", [])


def test_railway_builds_with_nixpacks():
    # nixpacks.toml is only read when Railway builds with Nixpacks.
    assert json.loads((ROOT / "railway.json").read_text())["build"]["builder"] == "NIXPACKS"


def test_nixpacks_installs_headless_chromium_with_its_libraries():
    cmds = _build_cmds()
    install = [c for c in cmds if "playwright install" in c]
    assert install, f"no playwright browser install in nixpacks build phase: {cmds}"
    cmd = install[0]
    assert "chromium" in cmd.split()
    assert "--with-deps" in cmd  # shared libraries (libnss3, libgbm1, ...) are not in the base image
    # The renderers launch headless (p.chromium.launch()), which uses chromium_headless_shell.
    assert "--no-shell" not in cmd


def test_playwright_is_pinned_so_the_browser_matches_the_driver():
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^playwright==\d+\.\d+\.\d+\s*$", reqs, re.M)
