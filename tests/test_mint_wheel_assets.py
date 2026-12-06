"""Every /wheel-assets/ file the wheel pages reference must ship in the repo (else broken images)."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "mint" / "web"


def test_all_referenced_wheel_assets_exist():
    refs = set()
    for page in ("wheel_app.py", "wheel3d.py"):
        refs |= set(re.findall(r"/wheel-assets/([A-Za-z0-9_./-]+)", (WEB / page).read_text(encoding="utf-8")))
    missing = sorted(r for r in refs if not (WEB / "wheel_assets" / r).is_file())
    assert refs and not missing, missing
