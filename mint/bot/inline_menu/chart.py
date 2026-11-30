"""Candlestick pictures for chat cards (Pillow, fonts from assets/fonts).

Prices are drawn exactly as the broker sent them (strings); the change is Decimal.
Float is used only for pixel geometry.
"""
from __future__ import annotations

import io
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

FONTS = Path(__file__).resolve().parents[3] / "assets" / "fonts"
W, H = 1200, 675                 # 16:9, what Telegram shows full-width
THUMB = (320, 180)
BG, GRID, TEXT, MUTED = (11, 15, 20), (28, 34, 43), (236, 241, 247), (128, 140, 156)
UP, DOWN, ACCENT, GOLD = (34, 197, 94), (239, 68, 68), (52, 211, 153), (250, 204, 21)
KYIV = ZoneInfo("Europe/Kyiv")


@lru_cache(maxsize=16)
def font(weight: str, size: int):
    from PIL import ImageFont
    name = {"bold": "Onest-800.ttf", "semi": "Onest-600.ttf", "reg": "Onest-500.ttf",
            "mono": "JetBrainsMono-Bold.ttf"}[weight]
    try:
        return ImageFont.truetype(str(FONTS / name), size)
    except OSError:
        return ImageFont.load_default(size)


def rows_of(data: Any, keep: int = 60) -> list[list[Any]]:
    rows = data if isinstance(data, list) else (data or {}).get("candles", [])
    out = []
    for c in rows:
        if isinstance(c, (list, tuple)) and len(c) >= 5:
            try:
                [float(v) for v in c[1:5]]
            except (TypeError, ValueError):
                continue
            out.append(list(c))
    return out[-keep:]


def change_pct(first: Any, last: Any) -> Decimal | None:
    try:
        a, b = Decimal(str(first)), Decimal(str(last))
    except InvalidOperation:
        return None
    if a == 0:
        return None
    return ((b - a) / a * 100).quantize(Decimal("0.01"))


def render(title: str, data: Any, *, chip: str = "", badge: str = "", badge_color=GOLD,
           entry: str | None = None, entry_label: str = "", footer: str = "",
           change_label: str = "", thumb: bool = False, now: float | None = None) -> bytes:
    """JPEG: title + chip, last price and change, candles, optional entry line and badge."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    rows = rows_of(data)
    left, right, top, bottom = 56, W - 210, 170, H - 86

    d.text((left, 44), title, font=font("bold", 64), fill=TEXT)
    x = left + d.textlength(title, font=font("bold", 64)) + 28
    for text, fg, bg in ((chip, ACCENT, (18, 52, 40)), (badge, BG, badge_color)):
        if not text:
            continue
        w = d.textlength(text, font=font("semi", 30)) + 36
        d.rounded_rectangle((x, 58, x + w, 108), radius=25, fill=bg)
        d.text((x + 18, 66), text, font=font("semi", 30), fill=fg)
        x += w + 14

    if rows:
        last = str(rows[-1][4])
        ch = change_pct(rows[0][1], last)
        color = UP if (ch or 0) >= 0 else DOWN
        d.text((W - 56, 48), last, font=font("mono", 52), fill=TEXT, anchor="ra")
        if ch is not None:
            d.text((W - 56, 112), f"{'+' if ch >= 0 else ''}{ch}% {change_label}".strip(),
                   font=font("semi", 30), fill=color, anchor="ra")
        lows = [float(c[3]) for c in rows]
        highs = [float(c[2]) for c in rows]
        if entry is not None:
            try:
                lows.append(float(entry))
                highs.append(float(entry))
            except ValueError:
                entry = None
        lo, hi = min(lows), max(highs)
        pad = (hi - lo) * 0.08 or abs(hi) * 0.0005 or 1.0
        lo, hi = lo - pad, hi + pad

        def y(v: float) -> float:
            return bottom - (v - lo) / (hi - lo) * (bottom - top)

        for i in range(5):
            gy = top + i * (bottom - top) / 4
            d.line((left, gy, right, gy), fill=GRID, width=1)
        step = (right - left) / max(len(rows), 1)
        body = max(2.0, step * 0.62)
        for i, c in enumerate(rows):
            o, h, lw, cl = (float(v) for v in c[1:5])
            col = UP if cl >= o else DOWN
            cx = left + step * (i + 0.5)
            d.line((cx, y(h), cx, y(lw)), fill=col, width=2)
            y0, y1 = sorted((y(o), y(cl)))
            d.rectangle((cx - body / 2, y0, cx + body / 2, max(y1, y0 + 2)), fill=col)
        if entry is not None:
            ey = y(float(entry))
            d.line((left, ey, right, ey), fill=GOLD, width=3)
            if entry_label:
                d.text((left + 8, ey - 8), entry_label, font=font("semi", 24), fill=GOLD, anchor="ls")
        ly = y(float(last))
        for lx in range(int(left), int(right), 14):
            d.line((lx, ly, lx + 7, ly), fill=color, width=2)
        pw = d.textlength(last, font=font("mono", 26)) + 28
        d.rounded_rectangle((right + 12, ly - 22, right + 12 + pw, ly + 22), radius=10, fill=color)
        d.text((right + 26, ly), last, font=font("mono", 26), fill=BG, anchor="lm")

    stamp = datetime.fromtimestamp(time.time() if now is None else now, KYIV).strftime("%H:%M:%S")
    d.text((left, H - 52), f"{footer} · {stamp}" if footer else stamp, font=font("reg", 26), fill=MUTED)
    d.text((W - 56, H - 52), "MINT AUTOBOT", font=font("bold", 28), fill=ACCENT, anchor="ra")
    if thumb:
        img = img.resize(THUMB, Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=86, optimize=True)
    return buf.getvalue()
