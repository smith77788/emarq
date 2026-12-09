"""Rendering must not depend on system font packages (absent on Railway/Nixpacks).

Regression: a hard-coded /usr/share/fonts path raised OSError, which broke the deposit
QR ("Ошибка 500") and the autotrade level banner ("внутренняя ошибка").
"""
from pathlib import Path

import pytest

import config
from services import chart_generator as charts
from services import render as R


@pytest.fixture
def only_bundled(monkeypatch):
    bundled = Path(R.__file__).resolve().parent.parent / "assets" / "fonts"
    monkeypatch.setattr(R, "_FONT_DIRS", (bundled,))
    R.font.cache_clear()
    R.mono.cache_clear()
    yield
    R.font.cache_clear()
    R.mono.cache_clear()


@pytest.fixture
def no_fonts(monkeypatch):
    monkeypatch.setattr(R, "_FONT_DIRS", (Path("/nonexistent"),))
    R.font.cache_clear()
    R.mono.cache_clear()
    yield
    R.font.cache_clear()
    R.mono.cache_clear()


def test_bundled_fonts_cover_every_weight(only_bundled):
    for w in ("Medium", "SemiBold", "Bold", "ExtraBold", "Black"):
        assert R.find_font(R._INTER, w).endswith(f"Inter-{w}.otf")
    for w in ("Medium", "SemiBold", "Bold", "ExtraBold"):
        assert R.find_font(R._MONO, w).endswith(f"JetBrainsMono-{w}.ttf")
    assert R.find_font(R._DISPLAY, "Black").endswith("InterDisplay-Black.otf")


@pytest.mark.parametrize("fixture", ["only_bundled", "no_fonts"])
def test_qr_and_level_banner_render(fixture, request):
    request.getfixturevalue(fixture)
    assert charts.qr_png("TXYZabc123")[:4] == b"\x89PNG"
    level = config.LEVELS[0]
    assert charts.level_banner(level, 12.5, "1h", "DEMO")[:4] == b"\x89PNG"
