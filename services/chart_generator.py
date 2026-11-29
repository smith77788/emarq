"""PNG generation: session PROFIT card, level / live-session banners, signal charts, QR.

Restrained tier-1 system: precise typography, a strict spacing grid, hairline
separators and a near-black surface. No neon, grain or metallic effects — the
weight comes from type and layout, not glow. Cards are drawn on a supersampled
canvas (services.render) and downscaled with LANCZOS. The signal chart stays on
mplfinance (true candles) on the same dark theme.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import mplfinance as mpf  # noqa: E402
import pandas as pd  # noqa: E402
import qrcode  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from qrcode.image.styledpil import StyledPilImage  # noqa: E402
from qrcode.image.styles.moduledrawers.pil import RoundedModuleDrawer  # noqa: E402

import config  # noqa: E402
from services import render as R  # noqa: E402

SS = R.SS

# restrained palette ---------------------------------------------------------
BG, CARD = "#0d0e10", "#16181c"
HAIR, GRID = "#23262c", "#191b1f"
TEXT, MUTED, FAINT = "#eceef1", "#8d929b", "#565a62"
UP, RED, ACCENT, GOLD = R.UP, R.RED, R.ACCENT, R.GOLD
BLUE = R.BLUE
MINT = UP  # back-compat alias

BRAND = getattr(config, "BRAND", "BLACKBOX")
SLOGAN = getattr(config, "SLOGAN", "")


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}{abs(v):,.2f}$"


# ------------------------------------------------------------- draw primitives
def _rrect(img: Image.Image, x: float, y: float, w: float, h: float, r: float, *,
           fill: str | None = None, border: str | None = None, width: int = 1) -> None:
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x * SS, y * SS, (x + w) * SS, (y + h) * SS], radius=r * SS,
                        fill=R.hex2rgb(fill) if fill else None,
                        outline=R.hex2rgb(border) if border else None,
                        width=width * SS if border else 1)


def _card(img: Image.Image, x: float, y: float, w: float, h: float, r: int = 20,
          fill: str = CARD, border: str = HAIR) -> None:
    _rrect(img, x, y, w, h, r, fill=fill, border=border, width=1)


def _hline(img: Image.Image, x0: float, x1: float, y: float, color: str = HAIR) -> None:
    ImageDraw.Draw(img).line([(x0 * SS, y * SS), (x1 * SS, y * SS)], fill=R.hex2rgb(color), width=SS)


def _vline(img: Image.Image, x: float, y0: float, y1: float, color: str = HAIR) -> None:
    ImageDraw.Draw(img).line([(x * SS, y0 * SS), (x * SS, y1 * SS)], fill=R.hex2rgb(color), width=SS)


def _mark(img: Image.Image, x: float, y: float, s: float) -> None:
    """BLACKBOX recorder mark: an accent rounded square with two cut tape stripes."""
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x * SS, y * SS, (x + s) * SS, (y + s) * SS], radius=int(s * 0.3) * SS,
                        fill=R.hex2rgb(ACCENT))
    for f in (0.36, 0.62):
        yy = (y + int(s * f)) * SS
        d.rectangle([(x + s * 0.16) * SS, yy, (x + s * 0.84) * SS, yy + int(s * 0.12) * SS],
                    fill=R.hex2rgb(BG))


def _logo(img: Image.Image, x: float, y: float, size: int = 14) -> None:
    s = int(size * 2.1)
    _mark(img, x, y + 1, s)
    R.tracked(img, (x + s + 14, y + s // 2 + 1), BRAND, R.mono(size, "Bold"), TEXT,
              tracking=3, anchor="lm")


def _mode_chip(img: Image.Image, right: int, y: int, label: str) -> None:
    chip = label.upper()
    f = R.mono(11, "Bold")
    cw = R.text_width(chip, f, 2) // SS + 32
    _rrect(img, right - cw, y, cw, 28, 14, border=HAIR, width=1)
    R.tracked(img, (right - cw // 2, y + 14), chip, f, MUTED, tracking=2, anchor="mm")


def _footer(img: Image.Image, W: int, M: int, H: int, when: datetime) -> None:
    _hline(img, M, W - M, H - 58)
    tag = BRAND + (f" · {SLOGAN}" if SLOGAN else "")
    R.tracked(img, (M, H - 42), tag, R.mono(11, "Medium"), FAINT, tracking=1)
    R.tracked(img, (W - M, H - 42 + 6), when.strftime("%d.%m.%Y · %H:%M UTC"),
              R.mono(11, "Medium"), FAINT, anchor="rm")


def _stat_strip(img: Image.Image, x: int, y: int, w: int, h: int,
                stats: list[tuple[str, str]]) -> None:
    _card(img, x, y, w, h)
    colw = w / len(stats)
    for i, (lab, v) in enumerate(stats):
        cx = x + colw * i
        if i:
            _vline(img, cx, y + 22, y + h - 22)
        R.tracked(img, (cx + 26, y + 30), lab.upper(), R.mono(11, "Medium"), FAINT, tracking=2)
        R.tracked(img, (cx + 26, y + 54), v, R.font(21, "SemiBold"), TEXT)


# --------------------------------------------------------------- PROFIT card
def profit_card(*, pnl: float, pair: str, direction: str, cycles: list[dict], level_name: str,
                start_balance: float, mode_label: str, when: datetime | None = None) -> bytes:
    when = when or datetime.now(timezone.utc)
    W, H, M = 1080, 1120, 64
    pos = pnl >= 0
    val = UP if pos else RED
    img = R.canvas(W, H, BG)

    # header
    _logo(img, M, 58, size=14)
    _mode_chip(img, W - M, 62, mode_label)
    _hline(img, M, W - M, 120)

    # hero
    R.tracked(img, (M, 150), "РЕЗУЛЬТАТ СЕССИИ", R.mono(12, "Medium"), MUTED, tracking=6)
    R.tracked(img, (M - 2, 176), f"{'+' if pos else '-'}{abs(pnl):,.2f}$",
              R.font(74, "SemiBold"), val)
    R.tracked(img, (M, 268), f"{pair}   ·   {'Long' if direction == 'buy' else 'Short'}   ·   {level_name}",
              R.mono(14, "Medium"), MUTED, tracking=1)

    # stat strip
    n_trades = sum(len(c["trades"]) for c in cycles)
    wins = sum(1 for c in cycles for t in c["trades"] if (t.get("pnl") or 0) >= 0)
    acc = f"{round(100 * wins / max(1, n_trades))}%"
    end_bal = start_balance + pnl
    _stat_strip(img, M, 312, W - 2 * M, 96, [
        ("Точность", f"{acc} ({wins}/{n_trades})"),
        ("Циклов", str(len(cycles))),
        ("Баланс", f"${end_bal:,.2f}"),
    ])

    # chart card
    px, py, pw, ph = M, 440, W - 2 * M, 420
    _card(img, px, py, pw, ph)
    R.tracked(img, (px + 26, py + 24), "ДИНАМИКА СЕССИИ", R.mono(12, "Medium"), MUTED, tracking=4)
    R.tracked(img, (px + pw - 26, py + 24 + 7), f"{len(cycles)} циклов · {n_trades} сделок",
              R.mono(12, "Medium"), FAINT, anchor="rm")

    ax0, ay0 = (px + 26) * SS, (py + 92) * SS
    ax1, ay1 = (px + pw - 84) * SS, (py + ph - 40) * SS
    bal = start_balance
    series, kinds, starts = [bal], ["start"], [0]
    for c in cycles:
        for t in c["trades"]:
            bal += float(t.get("pnl") or 0)
            series.append(bal)
            kinds.append("plus" if (t.get("pnl") or 0) >= 0 else "minus")
        starts.append(len(series) - 1)
    lo, hi = min(series), max(series)
    span = (hi - lo) or max(1.0, abs(series[0]) * 0.002)
    lo -= span * 0.3
    hi += span * 0.3
    n = max(1, len(series) - 1)

    def X(i: int) -> float:
        return ax0 + (ax1 - ax0) * (i / n)

    def Y(v: float) -> float:
        return ay1 - (ay1 - ay0) * ((v - lo) / (hi - lo))

    d = ImageDraw.Draw(img)
    for g in range(5):
        v = lo + (hi - lo) * g / 4
        yy = Y(v)
        d.line([(ax0, yy), (ax1, yy)], fill=R.hex2rgb(GRID), width=SS)
        R.tracked(img, ((ax1 + 12) // SS, yy // SS), f"{v:,.1f}", R.mono(10, "Medium"), FAINT,
                  anchor="lm")
    for idx, c in enumerate(cycles):
        if idx:
            _vline(img, X(starts[idx]) // SS, ay0 // SS, ay1 // SS, GRID)
        mid = (X(starts[idx]) + X(starts[idx + 1])) / 2
        R.tracked(img, (mid // SS, (ay0 - 26 * SS) // SS), f"Цикл {c['cycle']}",
                  R.mono(11, "Medium"), MUTED, anchor="mm")

    raw = [(X(i), Y(v)) for i, v in enumerate(series)]
    curve = R.smooth_line(raw, segments=18)
    fill = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(fill).polygon(curve + [(curve[-1][0], ay1), (curve[0][0], ay1)],
                                 fill=(*R.hex2rgb(val), 28))
    img.paste(fill, (0, 0), fill)
    d.line(curve, fill=R.hex2rgb(val), width=2 * SS, joint="curve")
    for i, v in enumerate(series):
        r = 4 * SS
        col = TEXT if kinds[i] == "start" else (UP if kinds[i] == "plus" else RED)
        d.ellipse([X(i) - r, Y(v) - r, X(i) + r, Y(v) + r], fill=R.hex2rgb(BG),
                  outline=R.hex2rgb(col), width=2 * SS)

    # per-cycle table
    ty = 892
    k = max(1, len(cycles))
    _card(img, M, ty, W - 2 * M, 96)
    colw = (W - 2 * M) / k
    for i, c in enumerate(cycles):
        cp = sum(float(t.get("pnl") or 0) for t in c["trades"])
        cx = M + colw * i
        if i:
            _vline(img, cx, ty + 22, ty + 74)
        R.tracked(img, (cx + 24, ty + 30), f"ЦИКЛ {c['cycle']}", R.mono(10, "Medium"), FAINT,
                  tracking=2)
        R.tracked(img, (cx + 24, ty + 54), _money(cp), R.font(19, "SemiBold"),
                  UP if cp >= 0 else RED)

    _footer(img, W, M, H, when)
    return R.export(img)


# ------------------------------------------------------------- level banner
def level_banner(level: config.Level, stake: float, expiration: str, mode_label: str) -> bytes:
    W, H, M = 1080, 600, 64
    img = R.canvas(W, H, BG)

    _logo(img, M, 58, size=14)
    _mode_chip(img, W - M, 62, mode_label)
    _hline(img, M, W - M, 120)

    R.tracked(img, (M, 152), "РАЗМИНКА ПЕРЕД СЕССИЕЙ", R.mono(12, "Medium"), ACCENT, tracking=5)
    R.tracked(img, (M - 2, 178), f"Уровень {level.id}", R.font(64, "SemiBold"), TEXT)
    R.tracked(img, (M, 262), f"{level.name}   ·   ставка ${stake:,.0f}   ·   {expiration}",
              R.mono(14, "Medium"), MUTED, tracking=1)

    _stat_strip(img, M, 308, W - 2 * M, 96, [
        ("Риск", f"{level.risk_pct:g}%"),
        ("Плечо", f"×{level.leverage}"),
        ("Тир", str(level.tier)),
    ])

    # level track — filled cells up to the current level, hairline for the rest
    ty = 436
    _card(img, M, ty, W - 2 * M, 80)
    total = len(config.LEVELS)
    inner = W - 2 * M - 52
    gap = 12
    cw = (inner - gap * (total - 1)) / total
    for i in range(total):
        cx = M + 26 + i * (cw + gap)
        active = i < level.id
        _rrect(img, cx, ty + 24, cw, 32, 8,
               fill=ACCENT if active else None,
               border=None if active else HAIR, width=1)
        R.tracked(img, (cx + cw / 2, ty + 40), str(i + 1), R.mono(12, "Bold"),
                  BG if active else FAINT, anchor="mm")

    _footer(img, W, M, H, datetime.now(timezone.utc))
    return R.export(img)


# --------------------------------------------------------- live-session banner
def session_banner(pair: str, stake: float, expiration: str, level: config.Level) -> bytes:
    W, H, M = 1080, 560, 64
    img = R.canvas(W, H, BG)

    _logo(img, M, 58, size=14)
    # live indicator chip
    d = ImageDraw.Draw(img)
    r = 5
    d.ellipse([(W - M - 112) * SS, (62 + 9) * SS, (W - M - 112 + 2 * r) * SS, (62 + 9 + 2 * r) * SS],
              fill=R.hex2rgb(UP))
    R.tracked(img, (W - M - 112 + 2 * r + 10, 62 + 14), "LIVE", R.mono(11, "Bold"), MUTED,
              tracking=2, anchor="lm")
    _hline(img, M, W - M, 120)

    R.tracked(img, (M, 158), "СЕССИЯ ЗАПУЩЕНА", R.mono(12, "Medium"), ACCENT, tracking=6)
    R.tracked(img, (M - 2, 186), pair, R.font(66, "SemiBold"), TEXT)
    R.tracked(img, (M, 278), f"{level.name}   ·   циклы по {expiration}", R.mono(14, "Medium"),
              MUTED, tracking=1)

    _stat_strip(img, M, 326, W - 2 * M, 96, [
        ("Пара", pair),
        ("Экспирация", expiration),
        ("Ставка", f"${stake:,.0f}"),
    ])

    _footer(img, W, M, H, datetime.now(timezone.utc))
    return R.export(img)


# -------------------------------------------------------------- signal chart
def signal_chart(df: pd.DataFrame, pair: str, direction: str, entry: float, tp: float, sl: float) -> bytes:
    data = df.tail(80)[["open", "high", "low", "close", "volume"]].copy()
    data.index = data.index.tz_convert(None) if data.index.tz is not None else data.index
    mc = mpf.make_marketcolors(up=UP, down=RED, edge="inherit", wick="inherit", volume="inherit")
    style = mpf.make_mpf_style(marketcolors=mc, facecolor=CARD, figcolor=BG,
                               edgecolor=HAIR, gridcolor=GRID, gridstyle="-",
                               rc={"axes.labelcolor": MUTED, "xtick.color": FAINT,
                                   "ytick.color": FAINT, "font.family": "DejaVu Sans"})
    adds = [mpf.make_addplot(df.tail(80)["ma50"].values, color=ACCENT, width=1.1),
            mpf.make_addplot(df.tail(80)["ma200"].values, color=BLUE, width=1.1)]
    fig, axes = mpf.plot(data, type="candle", style=style, addplot=adds, returnfig=True,
                         figsize=(8, 4.4), hlines=dict(hlines=[entry, tp, sl],
                         colors=[TEXT, UP, RED], linestyle=["-", "--", "--"],
                         linewidths=[0.9, 1.0, 1.0]), tight_layout=False, ylabel="",
                         datetime_format="%d.%m", xrotation=0)
    arrow = "Long" if direction == "buy" else "Short"
    fig.subplots_adjust(top=0.88)
    fig.text(0.02, 0.95, f"{pair}  ·  {arrow}", color=TEXT, fontsize=13, fontweight="bold", va="center")
    fig.text(0.02, 0.905, BRAND, color=ACCENT, fontsize=8.5, va="center", family="monospace")
    fig.text(0.98, 0.95, "MA50", color=ACCENT, fontsize=9, ha="right", va="center", fontweight="bold")
    fig.text(0.885, 0.95, "MA200", color=BLUE, fontsize=9, ha="right", va="center", fontweight="bold")
    fig.text(0.75, 0.95, "TP ┅  SL ┅", color=MUTED, fontsize=9, ha="right", va="center")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    base = Image.open(buf).convert("RGB")
    mask = R._rounded_mask(base.size, 20)
    out = Image.new("RGB", base.size, R.hex2rgb(BG))
    out.paste(base, (0, 0), mask)
    o = io.BytesIO()
    out.save(o, format="PNG")
    return o.getvalue()


# ---------------------------------------------------------------------- QR
def qr_png(text: str, label: str = "СКАНИРУЙ ДЛЯ ДЕПОЗИТА") -> bytes:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=11, border=3)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(image_factory=StyledPilImage, module_drawer=RoundedModuleDrawer(),
                        fill_color="#0d0e10", back_color="white").convert("RGB")
    pad, strip = 44, 84
    W = img.width + pad * 2
    H = W + strip
    canvas = Image.new("RGB", (W, H), R.hex2rgb(CARD))
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle([14, 14, W - 14, H - 14], radius=26, outline=R.hex2rgb(HAIR), width=2)
    white = Image.new("RGB", (img.width + 24, img.height + 24), (255, 255, 255))
    white.paste(img, (12, 12))
    canvas.paste(white, (pad - 12, pad - 12))
    f = ImageFont.truetype(R._MONO.format("Bold"), int(strip * 0.22))
    tw = sum(f.getlength(ch) + 2 for ch in label)
    cx = (W - tw) / 2
    ly = img.height + pad + (strip - int(strip * 0.22)) / 2 - 4
    for ch in label:
        d.text((cx, ly), ch, font=f, fill=R.hex2rgb(ACCENT))
        cx += f.getlength(ch) + 2
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()
