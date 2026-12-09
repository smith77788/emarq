"""Pillow cards for real results: «Trade History» series and «Profit dynamics» day.

Same dark/mint palette as the platform screens, drawn locally with Pillow (no
headless browser on Railway). Ported from the unmerged real-results branch (PR 96). Every number comes from ``results.Summary``; a loss
is drawn red with its real minus, a refund grey. The footer names the account kind
and says these are real trades.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from bot.services.channel_results import KYIV, Summary, Trade, money

FONTS = Path(__file__).resolve().parents[3] / "assets" / "fonts"
S = 3                                   # draw at 3x of a 393-pt phone width
W = 393 * S
PAGE = (35, 42, 59)
CARD = (30, 37, 53)
TILE = (39, 45, 69)
BORDER = (58, 64, 80)
LABEL = (148, 171, 206)
WHITE = (255, 255, 255)
GREEN = (128, 246, 188)
RED = (244, 114, 114)
GREY = (148, 171, 206)
MAX_ROWS = 5


def _f(weight: int, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Onest-{weight}.ttf"), int(size * S))


def _hm(ts: int) -> str:
    return datetime.fromtimestamp(ts, KYIV).strftime("%H:%M:%S")


def _deals(n: int, lang: str) -> str:
    if lang != "ru":
        return f"{n} trade{'s' if n != 1 else ''}"
    word = "сделка" if n % 10 == 1 and n % 100 != 11 else \
        "сделки" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "сделок"
    return f"{n} {word}"


def _color(t: Trade) -> tuple[int, int, int]:
    return GREEN if t.win else RED if t.loss else GREY


def _pill(d: ImageDraw.ImageDraw, x: float, y: float, text: str, fg, bg, size: float = 12) -> float:
    f = _f(500, size)
    w = d.textlength(text, font=f) + 16 * S
    d.rounded_rectangle((x, y, x + w, y + 24 * S), radius=12 * S, fill=bg)
    d.text((x + 8 * S, y + 12 * S), text, font=f, fill=fg, anchor="lm")
    return w


def _footer(d: ImageDraw.ImageDraw, y: float, s: Summary, lang: str) -> None:
    if lang == "ru":
        acc = "ДЕМО-СЧЁТ" if s.demo else "РЕАЛЬНЫЙ СЧЁТ"
        top, low = f"MINT · {acc} · реальные сделки, включая минусы", "Прошлые результаты не гарантируют будущих. Высокий риск."
    else:
        acc = "DEMO ACCOUNT" if s.demo else "REAL ACCOUNT"
        top, low = f"MINT · {acc} · real trades, losses included", "Past results do not guarantee future ones. High risk."
    d.text((20 * S, y), top, font=_f(500, 11), fill=LABEL)
    d.text((20 * S, y + 16 * S), low, font=_f(400, 11), fill=LABEL)


def _trade_card(d: ImageDraw.ImageDraw, y: float, t: Trade, asset: str) -> float:
    x0, x1 = 20 * S, W - 20 * S
    h = 150 * S
    d.rounded_rectangle((x0, y, x1, y + h), radius=6 * S, fill=CARD, outline=BORDER, width=S)
    name, otc = (asset[:-4], True) if asset.endswith(" OTC") else (asset, False)
    d.text((x0 + 12 * S, y + 26 * S), name, font=_f(600, 17), fill=WHITE, anchor="lm")
    if otc:
        _pill(d, x0 + 20 * S + d.textlength(name, font=_f(600, 17)), y + 14 * S, "OTC", LABEL, (44, 51, 68))
    up = t.action != "down"
    d.text((x1 - 12 * S, y + 26 * S), ("↗ UP" if up else "↘ DOWN"), font=_f(600, 13),
           fill=GREEN if up else RED, anchor="rm")
    d.text((x0 + 12 * S, y + 52 * S), "Sum", font=_f(400, 12), fill=LABEL)
    d.text((x0 + 12 * S, y + 70 * S), money(t.amount), font=_f(600, 19), fill=WHITE)
    col = _color(t)
    px = x0 + 130 * S
    d.line((px - 14 * S, y + 52 * S, px - 14 * S, y + 94 * S), fill=BORDER, width=S)
    d.text((px, y + 52 * S), "Profit", font=_f(400, 12), fill=LABEL)
    ptxt = money(t.profit, sign=True) if t.profit else "$0"
    d.text((px, y + 70 * S), ptxt, font=_f(600, 19), fill=col)
    pw = d.textlength(ptxt, font=_f(600, 19))
    tag = f"{'+' if t.pct > 0 else ''}{t.pct}%"
    _pill(d, px + pw + 8 * S, y + 72 * S, tag, col, (36, 56, 52) if t.win else (64, 40, 48) if t.loss else (44, 51, 68))
    fy = y + 106 * S
    d.line((x0, fy, x1, fy), fill=BORDER, width=S)
    cols = (("Opening:", _hm(t.open_ts)), ("Closing:", _hm(t.close_ts)), ("Duration:", f"{t.close_ts - t.open_ts} sec"))
    cw = (x1 - x0) / 3
    for i, (lab, val) in enumerate(cols):
        cx = x0 + 12 * S + i * cw
        d.text((cx, fy + 8 * S), lab, font=_f(400, 12), fill=LABEL)
        d.text((cx, fy + 24 * S), val, font=_f(500, 13), fill=WHITE)
    return y + h + 12 * S


def render_series(s: Summary, out: str | Path, lang: str = "en") -> Path:
    rows = s.trades[-MAX_ROWS:][::-1]                # newest first, like the platform
    h = (110 + 162 * len(rows) + (24 if len(s.trades) > MAX_ROWS else 0) + 56) * S
    im = Image.new("RGB", (W, int(h)), PAGE)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((24 * S, 28 * S, 56 * S, 60 * S), radius=8 * S, fill=(62, 110, 86))
    d.ellipse((31 * S, 35 * S, 49 * S, 53 * S), outline=GREEN, width=2 * S)
    d.line((40 * S, 39 * S, 40 * S, 44 * S, 44 * S, 47 * S), fill=GREEN, width=2 * S)
    d.text((72 * S, 30 * S), "Trade History", font=_f(600, 20), fill=WHITE)
    sub = (f"Серия: {s.wins} из {s.n} в плюс · итог {money(s.net, sign=True)}" if lang == "ru"
           else f"Series: {s.wins} of {s.n} in profit · total {money(s.net, sign=True)}")
    d.text((72 * S, 58 * S), sub,
           font=_f(500, 12), fill=GREEN if s.net > 0 else RED if s.net < 0 else LABEL)
    y = 92 * S
    for t in rows:
        y = _trade_card(d, y, t, s.asset)
    if len(s.trades) > MAX_ROWS:
        more = _deals(len(s.trades) - MAX_ROWS, lang)
        d.text((W / 2, y + 4 * S), (f"… и ещё {more} этой серии (в итоге учтены)" if lang == "ru"
                                    else f"… and {more} more in this series (counted in the total)"),
               font=_f(400, 12), fill=LABEL, anchor="mt")
        y += 24 * S
    _footer(d, y + 8 * S, s, lang)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, "PNG", optimize=True)
    return out


def _tile(d: ImageDraw.ImageDraw, box, value: str, label: str, color=WHITE) -> None:
    d.rounded_rectangle(box, radius=10 * S, fill=TILE, outline=BORDER, width=S)
    x, y = box[0] + 16 * S, box[1] + 14 * S
    d.text((x, y), value, font=_f(700, 18), fill=color)
    d.text((x, y + 26 * S), label, font=_f(400, 12), fill=LABEL)


def render_day(s: Summary, out: str | Path, lang: str = "en") -> Path:
    h = 640 * S
    im = Image.new("RGB", (W, h), PAGE)
    d = ImageDraw.Draw(im)
    d.text((24 * S, 28 * S), "Profit dynamics", font=_f(500, 14), fill=LABEL)
    day = datetime.strptime(s.day, "%Y-%m-%d").strftime("%d.%m.%Y")
    d.text((W - 24 * S, 28 * S), day, font=_f(500, 14), fill=LABEL, anchor="ra")
    net_col = GREEN if s.net > 0 else RED if s.net < 0 else WHITE
    d.text((24 * S, 50 * S), money(s.net, sign=True), font=_f(700, 28), fill=net_col)
    # chart: cumulative net by close time across the Kyiv day
    cx0, cx1, cy0, cy1 = 56 * S, W - 24 * S, 110 * S, 300 * S
    vals = [Decimal(0)] + [v for _, v in s.curve]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or Decimal(1)
    start = datetime.strptime(s.day, "%Y-%m-%d").replace(tzinfo=KYIV).timestamp()
    for i in range(5):
        gy = cy0 + (cy1 - cy0) * i / 4
        d.line((cx0, gy, cx1, gy), fill=BORDER, width=S)
    for i, lab in enumerate(("00:00", "06:00", "12:00", "18:00")):
        d.text((cx0 + (cx1 - cx0) * i / 4, cy1 + 10 * S), lab, font=_f(400, 11), fill=LABEL, anchor="mt")
    d.text((cx0 - 6 * S, cy0), money(hi), font=_f(400, 10), fill=LABEL, anchor="rm")
    d.text((cx0 - 6 * S, cy1), money(lo), font=_f(400, 10), fill=LABEL, anchor="rm")

    def pt(ts: float, v: Decimal) -> tuple[float, float]:
        fx = min(max((ts - start) / 86400, 0), 1)
        fy = float((v - lo) / span)                  # pixel position only, not money
        return cx0 + (cx1 - cx0) * fx, cy1 - (cy1 - cy0) * fy

    pts = [pt(start, Decimal(0))]
    for ts, v in s.curve:
        pts.append((pt(ts, v)[0], pts[-1][1]))       # step: flat until the close
        pts.append(pt(ts, v))
    end = min(start + 86400, max(ts for ts, _ in s.curve))
    pts.append((pt(end, s.net)[0], pts[-1][1]))
    d.line(pts, fill=net_col, width=3 * S, joint="curve")
    ex, ey = pts[-1]
    d.ellipse((ex - 6 * S, ey - 6 * S, ex + 6 * S, ey + 6 * S), fill=PAGE, outline=net_col, width=2 * S)
    # tiles
    tw = (W - 48 * S - 12 * S) / 2
    y = 340 * S
    tiles = [(str(s.n), "Trades", WHITE), (f"{s.win_rate}%", "Winning trades", WHITE),
             (f"{s.wins} / {s.losses}", "Плюс / минус" if lang == "ru" else "Wins / losses", WHITE), (money(s.volume), "Trading volume", WHITE),
             (money(s.net, sign=True), "Net profit", net_col), (money(s.best, sign=True), "Best trade", WHITE)]
    for i, (v, lab, colr) in enumerate(tiles):
        x = 24 * S + (i % 2) * (tw + 12 * S)
        yy = y + (i // 2) * 76 * S
        _tile(d, (x, yy, x + tw, yy + 64 * S), v, lab, colr)
    _footer(d, h - 52 * S, s, lang)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, "PNG", optimize=True)
    return out
