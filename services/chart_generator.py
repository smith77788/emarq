"""PNG generation: session PROFIT card, level / live-session banners, signal chart, QR.

Mint theme per docs/DESIGN-SPEC.md §5. The reference cards are left-aligned
typography over a photoreal 3D render that fades into a near-black green-tinted
background. Pillow cannot draw that render, and faking it with bokeh/procedural
shapes is exactly what reads cheap — so the illustration is an **asset**, not code:

* background scenes live in assets/cards/<name>.png (2560×1280); when present they
  are composited in, when absent the card falls back to a clean navy gradient.
* the left 45% is always a dark scrim so the text stays legible either way.
* Pillow only lays type, plates and the chart over that background.

Public signatures are unchanged.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import mplfinance as mpf  # noqa: E402
import pandas as pd  # noqa: E402
import qrcode  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402
from qrcode.image.styledpil import StyledPilImage  # noqa: E402
from qrcode.image.styles.moduledrawers.pil import RoundedModuleDrawer  # noqa: E402

import config  # noqa: E402
from services import render as R  # noqa: E402

SS = R.SS
_ROOT = Path(__file__).resolve().parent.parent
# background scenes may live in either directory; the illustration pipeline renders into
# assets/illustrations/, the hand-placed slots live in assets/cards/.
ASSET_DIRS = (_ROOT / "assets" / "cards", _ROOT / "assets" / "illustrations")

# mint palette (DESIGN-SPEC §5) -------------------------------------------------
BG, BG_EDGE, CARD = "#0b0e13", "#0c1210", "#141615"
PANEL = "#141615"
HAIR = "#2a2d2c"             # ≈ rgba(255,255,255,.06) over the dark bg
TEXT, MUTED, FAINT = "#e6e8eb", "#b4bdba", "#738378"
LABEL = "#8be1b2"            # mono section labels
MINT = "#7ef3af"            # key accent
PROFIT, LOSS = "#78f0a9", "#ff6b7a"
LINE = "#84deab"
PILL_FILL, PILL_TEXT = "#8ef0b4", "#0e3b24"
HEAD_TOP, HEAD_BOT = "#f9fffd", "#bdf5d8"     # headline gradient
BLUE = "#648ef4"
GOLD = R.GOLD
UP, RED, ACCENT = PROFIT, LOSS, MINT         # back-compat aliases

BRAND = getattr(config, "BRAND", "BLACKBOX")
SLOGAN = getattr(config, "SLOGAN", "")


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}{abs(v):,.2f}$"


# ---------------------------------------------------------- background / scenes
def _scene(name: str, W: int, H: int) -> Image.Image:
    """Background raster for a card, or a clean navy gradient when the asset is absent."""
    for d in ASSET_DIRS:
        path = d / f"{name}.png"
        if path.exists():
            try:
                return Image.open(path).convert("RGB").resize((W * SS, H * SS), Image.LANCZOS)
            except Exception:  # noqa: BLE001 - never let a bad asset break card generation
                pass
    # fallback: deep navy with a slight green-tinted vignette toward the edges
    img = R.vertical_gradient(W, H, BG, BG_EDGE)
    return img


def _left_scrim(img: Image.Image, frac: float = 0.55) -> None:
    """Darken the left `frac` of the card to BG so left-aligned text stays legible
    whatever the scene behind it (matches the reference's left text zone)."""
    W, H = img.size
    stop = int(W * frac)
    grad = Image.new("L", (W, 1), 0)
    px = grad.load()
    for x in range(W):
        px[x, 0] = int(255 * max(0.0, 1 - x / stop)) if x < stop else 0
    mask = grad.resize((W, H))
    img.paste(Image.new("RGB", (W, H), R.hex2rgb(BG)), (0, 0), mask)


def _rrect(img, x, y, w, h, r, *, fill=None, border=None, width=1):
    ImageDraw.Draw(img).rounded_rectangle(
        [x * SS, y * SS, (x + w) * SS, (y + h) * SS], radius=r * SS,
        fill=R.hex2rgb(fill) if fill else None,
        outline=R.hex2rgb(border) if border else None, width=width * SS if border else 1)


def _inner_frame(img, W, H, inset=12, r=24):
    """1px inner frame at rgba(255,255,255,.06), inset 12 — as in the reference."""
    ImageDraw.Draw(img).rounded_rectangle(
        [inset * SS, inset * SS, (W - inset) * SS, (H - inset) * SS],
        radius=r * SS, outline=R.hex2rgb(HAIR), width=SS)


def _hline(img, x0, x1, y, color=HAIR):
    ImageDraw.Draw(img).line([(x0 * SS, y * SS), (x1 * SS, y * SS)], fill=R.hex2rgb(color), width=SS)


def _vline(img, x, y0, y1, color=HAIR):
    ImageDraw.Draw(img).line([(x * SS, y0 * SS), (x * SS, y1 * SS)], fill=R.hex2rgb(color), width=SS)


def _mark(img, x, y, s):
    """BLACKBOX recorder mark: a mint tile with two dark tape stripes."""
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x * SS, y * SS, (x + s) * SS, (y + s) * SS], radius=int(s * 0.22) * SS,
                        fill=R.hex2rgb(MINT))
    for f in (0.36, 0.62):
        yy = (y + int(s * f)) * SS
        d.rectangle([(x + s * 0.16) * SS, yy, (x + s * 0.84) * SS, yy + int(s * 0.12) * SS],
                    fill=R.hex2rgb(BG))


def _logo(img, x=52, y=44, size=16):
    _mark(img, x, y, 36)
    R.tracked(img, (x + 36 + 14, y + 18), BRAND, R.mono(size, "Bold"), TEXT, tracking=4, anchor="lm")


def _pill(img, x, y, w, h, text):
    _rrect(img, x, y, w, h, h // 2, fill=PILL_FILL)
    # soft mint glow
    gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(gl).rounded_rectangle([x * SS, y * SS, (x + w) * SS, (y + h) * SS],
                                         radius=(h // 2) * SS, fill=(*R.hex2rgb(MINT), 70))
    gl = gl.filter(ImageFilter.GaussianBlur(8 * SS))
    img.paste(gl, (0, 0), gl)
    _rrect(img, x, y, w, h, h // 2, fill=PILL_FILL)
    R.tracked(img, (x + w // 2, y + h // 2), text, R.mono(16, "ExtraBold"), PILL_TEXT,
              tracking=3, anchor="mm")


def _grad_text(img, xy, s, f, top, bottom, *, tracking=0, anchor="la", glow=None, glow_r=24):
    """Left-aligned headline with a vertical colour gradient and optional soft glow."""
    x, y = xy[0] * SS, xy[1] * SS
    total = R.text_width(s, f, tracking)
    if anchor[0] == "m":
        x -= total // 2
    elif anchor[0] == "r":
        x -= total
    asc, desc = f.getmetrics()
    h = asc + desc
    mask = Image.new("L", img.size, 0)
    md = ImageDraw.Draw(mask)
    cx = x
    for ch in s:
        md.text((cx, y), ch, font=f, fill=255)
        cx += f.getlength(ch) + tracking * SS
    if glow:
        gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gl.paste(Image.new("RGB", img.size, R.hex2rgb(glow)), (0, 0), mask)
        gl = gl.filter(ImageFilter.GaussianBlur(glow_r * SS))
        img.paste(gl, (0, 0), gl)
    grad = R.vertical_gradient(max(1, img.width // SS), max(1, h // SS), top, bottom)
    gh = grad.height
    region = mask.crop((0, y, img.width, y + gh))
    img.paste(grad, (0, y), region)


def _watermark(img, W, H):
    R.tracked(img, (W - 28, H - 28), f"@{BRAND.lower()}_bot", R.mono(12, "Medium"), TEXT,
              tracking=3, anchor="rm")  # drawn at ~35% via faint colour below


def _footer(img, W, M, H, when):
    _hline(img, M, W - M, H - 58)
    tag = BRAND + (f" · {SLOGAN}" if SLOGAN else "")
    R.tracked(img, (M, H - 42), tag, R.mono(14, "Medium"), FAINT, tracking=2)
    R.tracked(img, (W - M, H - 36), when.strftime("%d.%m.%Y · %H:%M UTC"),
              R.mono(14, "Medium"), FAINT, anchor="rm")


# ------------------------------------------------------------- banner (shared)
def _banner(scene: str, label: str, title: str, subline: str, pill: str,
            title2: str | None = None) -> bytes:
    W, H, M = 1280, 640, 52
    img = _scene(scene, W, H)
    _left_scrim(img, 0.55)
    _inner_frame(img, W, H)
    _logo(img, M, 44)
    R.tracked(img, (M, 176), label, R.mono(16, "Bold"), LABEL, tracking=3)
    if title2:
        big = R.font(104, "Black", display=True)
        _grad_text(img, (M, 196), title, big, HEAD_TOP, HEAD_BOT, tracking=-2, glow=MINT, glow_r=18)
        _grad_text(img, (M, 196 + 96), title2, big, HEAD_BOT, PILL_FILL, tracking=-2,
                   glow=MINT, glow_r=18)
        sub_y = 430
    else:
        _grad_text(img, (M, 210), title, R.font(150, "Black", display=True), HEAD_TOP, HEAD_BOT,
                   tracking=-2, glow=MINT, glow_r=22)
        sub_y = 404
    R.tracked(img, (M, sub_y), subline, R.mono(18, "SemiBold"), "#c9cdd3", tracking=2)
    pw = R.text_width(pill, R.mono(16, "ExtraBold"), 3) // SS + 48
    _pill(img, M, 524, max(230, pw), 58, pill)
    _watermark(img, W, H)
    return R.export(img)


# ------------------------------------------------------------- level banner
_LEVEL_SCENE = {1: "level_1", 2: "level_2", 3: "level_3", 4: "level_4", 5: "level_5"}


def level_banner(level: config.Level, stake: float, expiration: str, mode_label: str) -> bytes:
    final = level.id == len(config.LEVELS)
    label = f"WARM-UP · {level.id} / {len(config.LEVELS)}"
    sub = f"{level.name.upper()} · ${stake:,.0f} · {expiration}"
    pill = "NO SIGN-UP" if final else f"TIER {level.tier}"
    return _banner(_LEVEL_SCENE.get(level.id, "level_1"), label, f"LEVEL {level.id}", sub, pill)


# --------------------------------------------------------- live-session banner
def session_banner(pair: str, stake: float, expiration: str, level: config.Level) -> bytes:
    sub = f"{pair} · {expiration} · {level.name.upper()}"
    return _banner("in_market", "LIVE SESSION", "IN THE", sub, "■ STOP", title2="MARKET")


# --------------------------------------------------------------- PROFIT card
def profit_card(*, pnl: float, pair: str, direction: str, cycles: list[dict], level_name: str,
                start_balance: float, mode_label: str, when: datetime | None = None) -> bytes:
    when = when or datetime.now(timezone.utc)
    W, H, TM, PM = 1280, 1240, 52, 39     # DESIGN-SPEC §5.3 (text margin 52, panel/tiles margin 39)
    pos = pnl >= 0
    val = PROFIT if pos else LOSS
    img = _scene("profit", W, H)
    _left_scrim(img, 0.62)
    _inner_frame(img, W, H)

    _logo(img, TM, 35)
    R.tracked(img, (W - TM, 53), mode_label.upper(), R.mono(14, "Medium"), MUTED, tracking=2, anchor="rm")

    R.tracked(img, (TM, 159), "РЕЗУЛЬТАТ СЕССИИ", R.mono(24, "Bold"), LABEL, tracking=5)
    title = "PROFIT" if pos else "LOSS"
    _grad_text(img, (TM - 2, 190), title, R.font(178, "Black", display=True), HEAD_TOP,
               HEAD_BOT if pos else "#ffe3e5", tracking=-3, glow=val, glow_r=22)
    R.tracked(img, (W - 52, 254), _money(pnl), R.font(80, "ExtraBold"), val, anchor="rm",
              glow=val, glow_r=16)
    arrow = "▲ LONG" if direction == "buy" else "▼ SHORT"
    R.tracked(img, (W - 52, 304), f"{pair} · {arrow}", R.mono(22, "SemiBold"), "#b4bdba",
              tracking=2, anchor="ra")

    # ---- chart panel (x 39…1221, y 409…898)
    px, py, pw, ph = PM, 409, 1221 - PM, 898 - 409
    _rrect(img, px, py, pw, ph, 24, fill=PANEL, border=HAIR, width=1)
    n_trades = sum(len(c["trades"]) for c in cycles)
    R.tracked(img, (px + 24, py + 24), "ГРАФИК СЕССИИ", R.mono(16, "Bold"), "#9ca2a0", tracking=3)
    R.tracked(img, (px + pw - 24, py + 24 + 9), f"{len(cycles)} циклов · {n_trades} сделок",
              R.mono(14, "Medium"), FAINT, anchor="rm")

    ax0, ay0 = (px + 28) * SS, (py + 96) * SS
    ax1, ay1 = (px + pw - 108) * SS, (py + ph - 40) * SS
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
    X = lambda i: ax0 + (ax1 - ax0) * (i / n)                       # noqa: E731
    Y = lambda v: ay1 - (ay1 - ay0) * ((v - lo) / (hi - lo))        # noqa: E731
    d = ImageDraw.Draw(img)
    for g in range(5):
        v = lo + (hi - lo) * g / 4
        yy = Y(v)
        d.line([(ax0, yy), (ax1, yy)], fill=R.hex2rgb("#1b1f1d"), width=SS)
        R.tracked(img, ((ax1 + 14) // SS, yy // SS), f"{v:,.1f}", R.mono(14, "SemiBold"), FAINT, anchor="lm")
    for idx, c in enumerate(cycles):
        if idx:
            _vline(img, X(starts[idx]) // SS, ay0 // SS, ay1 // SS, "#232826")
        mid = (X(starts[idx]) + X(starts[idx + 1])) / 2
        R.tracked(img, (mid // SS, (ay0 - 30 * SS) // SS), f"Цикл {c['cycle']}", R.mono(16, "Bold"),
                  TEXT, anchor="mm")
        steps = len(c["trades"])
        word = "шаг" if steps == 1 else ("шага" if 2 <= steps <= 4 else "шагов")
        R.tracked(img, (mid // SS, (ay0 - 14 * SS) // SS), f"{steps} {word}", R.mono(12, "Medium"),
                  "#8a918e", anchor="mm")

    raw = [(X(i), Y(v)) for i, v in enumerate(series)]
    curve = R.smooth_line(raw, segments=18)
    fill = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(fill).polygon(curve + [(curve[-1][0], ay1), (curve[0][0], ay1)],
                                 fill=(*R.hex2rgb(LINE), 56))
    img.paste(fill, (0, 0), fill)
    R.glow_polyline(img, curve, LINE, width=4, glow_r=8, glow_w=6)
    for i, v in enumerate(series):
        col = BLUE if kinds[i] == "start" else (PROFIT if kinds[i] == "plus" else "#eb4e5f")
        r = 7 * SS
        d.ellipse([X(i) - r, Y(v) - r, X(i) + r, Y(v) + r], fill=R.hex2rgb(BG),
                  outline=R.hex2rgb(col), width=3 * SS)

    # ---- per-cycle tiles (y 1046…1137, 5 × 224, gap 15, from x 39)
    ty, th = 1046, 1137 - 1046
    k = max(1, len(cycles))
    gap = 15
    cw = (W - 2 * PM - gap * (k - 1)) / k
    for i, c in enumerate(cycles):
        cp = sum(float(t.get("pnl") or 0) for t in c["trades"])
        cx = int(PM + i * (cw + gap))
        _rrect(img, cx, ty, int(cw), th, 12, fill="#111513", border=HAIR, width=1)
        R.tracked(img, (cx + 18, ty + 22), f"ЦИКЛ {c['cycle']}", R.mono(12, "Medium"), "#8a918e", tracking=2)
        R.tracked(img, (cx + 18, ty + 44), _money(cp), R.font(26, "ExtraBold"),
                  PROFIT if cp >= 0 else "#eb4e5f")

    # ---- legend (x 52, top 1180) + footer (divider top 1216)
    ly = 1180
    for lx, col, lab in ((TM, BLUE, "старт цикла"), (TM + 150, PROFIT, "плюс"),
                         (TM + 250, "#eb4e5f", "минус")):
        d.ellipse([lx * SS, (ly + 2) * SS, (lx + 8) * SS, (ly + 10) * SS], fill=R.hex2rgb(col))
        R.tracked(img, (lx + 14, ly + 1), lab, R.mono(14, "Medium"), MUTED)
    _hline(img, PM, W - PM, 1214)
    d.rectangle([TM * SS, 1225 * SS, (TM + 9) * SS, 1234 * SS], fill=R.hex2rgb(MINT))
    tag = BRAND + (f" · {SLOGAN}" if SLOGAN else "")
    R.tracked(img, (TM + 18, 1222), tag, R.mono(14, "Medium"), FAINT, tracking=2)
    R.tracked(img, (W - PM, 1229), when.strftime("%d.%m.%Y · %H:%M UTC"),
              R.mono(14, "Medium"), FAINT, anchor="rm")
    return R.export(img)


# -------------------------------------------------------------- signal chart
def signal_chart(df: pd.DataFrame, pair: str, direction: str, entry: float, tp: float, sl: float) -> bytes:
    data = df.tail(80)[["open", "high", "low", "close", "volume"]].copy()
    data.index = data.index.tz_convert(None) if data.index.tz is not None else data.index
    mc = mpf.make_marketcolors(up="#8fd9b4", down="#e8737c", edge="inherit", wick="inherit",
                               volume="inherit")
    style = mpf.make_mpf_style(marketcolors=mc, facecolor=PANEL, figcolor=BG,
                               edgecolor=HAIR, gridcolor="#1b1f1d", gridstyle="-",
                               rc={"axes.labelcolor": MUTED, "xtick.color": FAINT,
                                   "ytick.color": FAINT, "font.family": "DejaVu Sans"})
    adds = [mpf.make_addplot(df.tail(80)["ma50"].values, color=MINT, width=1.1),
            mpf.make_addplot(df.tail(80)["ma200"].values, color=BLUE, width=1.1)]
    fig, axes = mpf.plot(data, type="candle", style=style, addplot=adds, returnfig=True,
                         figsize=(8, 4.4), hlines=dict(hlines=[entry, tp, sl],
                         colors=[TEXT, PROFIT, LOSS], linestyle=["-", "--", "--"],
                         linewidths=[0.9, 1.0, 1.0]), tight_layout=False, ylabel="",
                         datetime_format="%d.%m", xrotation=0)
    arrow = "Long" if direction == "buy" else "Short"
    fig.subplots_adjust(top=0.88)
    fig.text(0.02, 0.95, f"{pair}  ·  {arrow}", color=TEXT, fontsize=13, fontweight="bold", va="center")
    fig.text(0.02, 0.905, BRAND, color=MINT, fontsize=8.5, va="center", family="monospace")
    fig.text(0.98, 0.95, "MA50", color=MINT, fontsize=9, ha="right", va="center", fontweight="bold")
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
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=11, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(image_factory=StyledPilImage, module_drawer=RoundedModuleDrawer(),
                        fill_color="#0b0e13", back_color="white").convert("RGB")
    pad, strip = 24, 84
    inner = img.width
    W = inner + pad * 2
    H = W + strip
    canvas = Image.new("RGB", (W, H), R.hex2rgb(BG))
    d = ImageDraw.Draw(canvas)
    # white rounded plate for the QR (reference: white 320 plate, radius 16)
    plate = Image.new("RGB", (inner + pad, inner + pad), (255, 255, 255))
    pm = R._rounded_mask(plate.size, 16)
    white = Image.new("RGB", (W, H), R.hex2rgb(BG))
    white.paste(plate, (pad // 2, pad // 2), pm)
    canvas.paste(plate, (pad // 2, pad // 2), pm)
    canvas.paste(img, (pad, pad))
    f = R.load_font(R._MONO, "Bold", int(strip * 0.22))
    tw = sum(f.getlength(ch) + 2 for ch in label)
    cx = (W - tw) / 2
    ly = inner + pad + (strip - int(strip * 0.22)) / 2 - 4
    for ch in label:
        d.text((cx, ly), ch, font=f, fill=R.hex2rgb(MINT))
        cx += f.getlength(ch) + 2
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()
