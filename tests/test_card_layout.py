"""Regression guards for profit card layout — overlapping elements ("наезжающие элементы").

The right-aligned session sum shares the top band with the big PROFIT/LOSS wordmark. On wide
(5-figure and up) sums the fixed-size number used to collide with the wordmark; the card must
shrink the sum so it always clears the headline with a gutter, and must render for any magnitude.
"""
from services import chart_generator as cg
from services.chart_generator import S, mono, onest, tw

W, M = 1280, 52  # DESIGN-SPEC §5.3 profit card
TITLE_RIGHT = (M - 4) + tw("PROFIT", onest(182, 800)) / S
GUTTER = 28


def _sum_left(pnl: float) -> float:
    amt = cg._money(pnl)
    font = cg._fit_mono(amt, max_px=(W - M) - (TITLE_RIGHT + GUTTER), hi=84, lo=46, weight=800)
    return (W - M) - tw(amt, font) / S


def test_session_sum_never_overlaps_the_wordmark():
    # from a single-digit gain up to eight figures, the sum stays right of the PROFIT/LOSS mark
    for pnl in (0.0, 12.5, 999.99, 9999.99, 24_680.0, 123_456.78, -987_654.32, 9_999_999.99):
        assert _sum_left(pnl) >= TITLE_RIGHT, (pnl, _sum_left(pnl), TITLE_RIGHT)


def test_fit_mono_shrinks_only_when_needed():
    wide = (W - M) - (TITLE_RIGHT + GUTTER)
    assert cg._fit_mono(cg._money(12.5), max_px=wide, hi=84, lo=46).size == 84 * S
    assert cg._fit_mono(cg._money(9_999_999.99), max_px=wide, hi=84, lo=46).size < 84 * S
    assert cg._fit_mono("x" * 200, max_px=wide, hi=84, lo=46).size == 46 * S  # clamps at lo


def test_profit_card_renders_for_extreme_values():
    cyc = [{"cycle": 1, "trades": [{"pnl": 10.0}]}]
    for pnl in (3.14, 12_345_678.90, -8_765_432.10):
        png = cg.profit_card(pnl=pnl, pair="BTCUSDT", direction="buy", cycles=cyc,
                             level_name="Уровень 1", start_balance=10_000.0, mode_label="demo")
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000
