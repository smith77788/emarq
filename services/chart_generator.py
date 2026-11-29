"""PNG generation: session PROFIT card, level / live-session banners, signal charts, QR.

Cards are rendered with the Pillow toolkit in services.render — real gradients, neon
glow halos, glossy panels and layered typography — to match the reference renders.
The signal chart stays on mplfinance (true candles) but sits on the same dark theme.
"""
from __future__ import annotations

import io
import math
from datetime import datetime, timezone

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

BG, CARD, RED = R.BG, R.CARD, R.RED
ACCENT, UP, ON_ACCENT = R.ACCENT, R.UP, R.ON_ACCENT
MINT = UP  # profit green (back-compat alias)
TEXT, MUTED, GOLD, BLUE, VIOLET = R.TEXT, R.MUTED, R.GOLD, R.BLUE, R.VIOLET
SS = R.SS
BRAND = getattr(config, "BRAND", "BLACKBOX")
SLOGAN = getattr(config, "SLOGAN", "")
LEVEL_PALETTE = ["#2ee59d", "#36c2ff", "#a46bff", "#f5c451", "#ff4d6d"]


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}{abs(v):,.2f}$"


def _brand_mark(img: Image.Image, x: int, y: int, s: int) -> None:
    """BLACKBOX recorder mark: an accent-orange rounded box with two dark tape stripes."""
    rad = int(s * 0.28)
    gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(gl).rounded_rectangle([x * SS, y * SS, (x + s) * SS, (y + s) * SS],
                                         radius=rad * SS, fill=(*R.hex2rgb(ACCENT), 130))
    gl = gl.filter(ImageFilter.GaussianBlur(7 * SS))
    img.paste(gl, (0, 0), gl)
    grad = R.vertical_gradient(s, s, ACCENT, R._darken(ACCENT, 0.8))
    img.paste(grad, (x * SS, y * SS), R._rounded_mask((s * SS, s * SS), rad * SS))
    d = ImageDraw.Draw(img)
    for f in (0.34, 0.6):
        yy = (y + int(s * f)) * SS
        d.rectangle([(x + int(s * 0.12)) * SS, yy, (x + s - int(s * 0.12)) * SS,
                     yy + int(s * 0.13) * SS], fill=R.hex2rgb(BG))


def _logo(img: Image.Image, x: int, y: int, label: str | None = None, size: int = 11) -> None:
    """Brand mark + wordmark used in every card header."""
    label = label or BRAND
    s = int(size * 3.4)
    _brand_mark(img, x, y, s)
    R.tracked(img, (x + s + 14, y + s // 2), label, R.mono(size, "Bold"), TEXT,
              tracking=3, anchor="lm")


# --------------------------------------------------------------- PROFIT card
def profit_card(*, pnl: float, pair: str, direction: str, cycles: list[dict], level_name: str,
                start_balance: float, mode_label: str, when: datetime | None = None) -> bytes:
    when = when or datetime.now(timezone.utc)
    W, H = 1080, 1180
    accent = MINT if pnl >= 0 else RED
    img = R.vertical_gradient(W, H, "#0b1119", "#0e1420")
    R.radial_glow(img, 0.86, 0.10, 0.42, accent, intensity=0.42 if pnl >= 0 else 0.34)
    R.radial_glow(img, 0.10, 0.02, 0.30, "#13351f" if pnl >= 0 else "#2a1416", intensity=0.5)
    R.bokeh(img, (0.6, 0.0, 1.0, 0.24), accent, n=22, seed=11)

    _logo(img, 48, 46, size=12)
    R.tracked(img, (W - 48, 46 + 20), mode_label.upper(), R.mono(12, "Medium"), MUTED,
              tracking=2, anchor="rm")

    R.tracked(img, (52, 150), "РЕЗУЛЬТАТ СЕССИИ", R.mono(15, "Bold"), ACCENT,
              tracking=8)
    title = "PROFIT" if pnl >= 0 else "LOSS"
    R.tracked(img, (46, 182), title, R.font(104, "Black", display=True), "#eafff6" if pnl >= 0 else
              "#ffecec", glow=accent, glow_r=22)
    R.tracked(img, (W - 50, 205), _money(pnl), R.font(58, "ExtraBold"), accent,
              anchor="rm", glow=accent, glow_r=14)
    arrow = "▲ LONG" if direction == "buy" else "▼ SHORT"
    R.tracked(img, (W - 50, 262), f"{pair}   {arrow}", R.mono(16, "Medium"), MUTED, tracking=1,
              anchor="rm")

    # ---- session chart panel
    px, py, pw, ph = 44, 330, W - 88, 470
    R.glass_panel(img, px, py, pw, ph, radius=22, top="#121a28", bottom="#0d1420",
                  border="#223049", glow=accent if pnl >= 0 else None)
    n_trades = sum(len(c["trades"]) for c in cycles)
    R.tracked(img, (px + 28, py + 26), "ГРАФИК СЕССИИ", R.mono(13, "Bold"), MUTED, tracking=6)
    R.tracked(img, (px + pw - 28, py + 26 + 9), f"{len(cycles)} циклов · {n_trades} сделок",
              R.mono(13, "Medium"), MUTED, tracking=1, anchor="rm")

    # plot area inside the panel (canvas px, *SS) — pushed down to clear the header row
    ax0, ay0 = (px + 30) * SS, (py + 116) * SS
    ax1, ay1 = (px + pw - 96) * SS, (py + ph - 56) * SS
    bal = start_balance
    series: list[float] = [bal]
    kinds = ["start"]
    starts = [0]
    for c in cycles:
        for t in c["trades"]:
            bal += float(t.get("pnl") or 0)
            series.append(bal)
            kinds.append("plus" if (t.get("pnl") or 0) >= 0 else "minus")
        starts.append(len(series) - 1)
    lo, hi = min(series), max(series)
    span = (hi - lo) or max(1.0, abs(series[0]) * 0.002)
    lo -= span * 0.28
    hi += span * 0.28
    n = max(1, len(series) - 1)

    def X(i: int) -> float:
        return ax0 + (ax1 - ax0) * (i / n)

    def Y(v: float) -> float:
        return ay1 - (ay1 - ay0) * ((v - lo) / (hi - lo))

    d = ImageDraw.Draw(img)
    # horizontal grid + right axis labels
    for g in range(5):
        v = lo + (hi - lo) * g / 4
        yy = Y(v)
        d.line([(ax0, yy), (ax1, yy)], fill=R.hex2rgb("#1b2638"), width=1)
        R.tracked(img, ((ax1 + 14) // SS, yy // SS), f"{v:,.2f}", R.mono(11, "Medium"), MUTED,
                  anchor="lm")
    # cycle dividers + labels
    for idx, c in enumerate(cycles):
        if idx:
            xx = X(starts[idx])
            d.line([(xx, ay0 - 20 * SS), (xx, ay1)], fill=R.hex2rgb("#1b2638"), width=1)
        mid = (X(starts[idx]) + X(starts[idx + 1])) / 2
        R.tracked(img, (mid // SS, (ay0 - 48 * SS) // SS), f"Цикл {c['cycle']}",
                  R.mono(12, "Bold"), TEXT, anchor="mm")
        steps = len(c["trades"])
        word = "шаг" if steps == 1 else ("шага" if 2 <= steps <= 4 else "шагов")
        R.tracked(img, (mid // SS, (ay0 - 30 * SS) // SS), f"{steps} {word}",
                  R.mono(10, "Medium"), MUTED, anchor="mm")

    raw = [(X(i), Y(v)) for i, v in enumerate(series)]
    curve = R.smooth_line(raw, segments=18)
    # gradient fill under the curve
    fill = Image.new("RGBA", img.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fill)
    fd.polygon(curve + [(curve[-1][0], ay1), (curve[0][0], ay1)], fill=(*R.hex2rgb(accent), 46))
    fill = fill.filter(ImageFilter.GaussianBlur(2 * SS))
    img.paste(fill, (0, 0), fill)
    R.glow_polyline(img, curve, accent, width=3, glow_r=10, glow_w=8)
    for i, v in enumerate(series):
        col = BLUE if kinds[i] == "start" else (MINT if kinds[i] == "plus" else RED)
        R.dot(img, X(i), Y(v), 7 * SS, col)

    # ---- per-cycle result chips
    k = max(1, len(cycles))
    gap = 14
    cw = (pw - gap * (k - 1)) / k
    cy = py + ph + 22
    for i, c in enumerate(cycles):
        cp = sum(float(t.get("pnl") or 0) for t in c["trades"])
        cx = int(px + i * (cw + gap))
        R.glass_panel(img, cx, cy, int(cw), 92, radius=14, top="#141d2c", bottom="#0f1623",
                      border="#243148", shadow=False)
        R.tracked(img, (cx + 18, cy + 22), f"Цикл {c['cycle']}", R.mono(11, "Bold"), MUTED,
                  tracking=2)
        R.tracked(img, (cx + 18, cy + 46), _money(cp), R.font(21, "ExtraBold"),
                  MINT if cp >= 0 else RED, glow=(MINT if cp >= 0 else RED), glow_r=7)

    # ---- legend + footer
    ly = cy + 118
    R.dot(img, 56 * SS, ly * SS, 7 * SS, BLUE, glow=False)
    R.tracked(img, (72, ly), "старт цикла", R.mono(12, "Medium"), MUTED, anchor="lm")
    R.dot(img, 232 * SS, ly * SS, 7 * SS, MINT, glow=False)
    R.tracked(img, (248, ly), "плюс", R.mono(12, "Medium"), MUTED, anchor="lm")
    R.dot(img, 336 * SS, ly * SS, 7 * SS, RED, glow=False)
    R.tracked(img, (352, ly), "минус", R.mono(12, "Medium"), MUTED, anchor="lm")
    R.tracked(img, (W - 48, ly), f"Стратегия: {level_name}", R.mono(12, "Medium"), MUTED,
              anchor="rm")

    fy = ly + 34
    ImageDraw.Draw(img).line([(48 * SS, fy * SS), ((W - 48) * SS, fy * SS)],
                             fill=R.hex2rgb("#1b2638"), width=1)
    R.tracked(img, (48, fy + 20), f"◼ {BRAND}" + (f" · {SLOGAN}" if SLOGAN else ""),
              R.mono(12, "Medium"), MUTED, tracking=2)
    R.tracked(img, (W - 48, fy + 20 + 8), when.strftime("%d.%m.%Y · %H:%M UTC"),
              R.mono(12, "Medium"), MUTED, anchor="rm")
    return R.export(img)


# ------------------------------------------------------------- level banner
def level_banner(level: config.Level, stake: float, expiration: str, mode_label: str) -> bytes:
    W, H = 1080, 560
    accent = LEVEL_PALETTE[level.id - 1]
    img = R.vertical_gradient(W, H, "#0b1119", "#0d1420")
    R.radial_glow(img, 0.74, 0.5, 0.5, accent, intensity=0.4)
    R.radial_glow(img, 0.9, 0.3, 0.25, GOLD if level.id >= 4 else accent, intensity=0.3)
    R.bokeh(img, (0.5, 0.05, 1.0, 0.95), accent, n=46, seed=level.id * 3 + 1)
    R.bokeh(img, (0.55, 0.1, 1.0, 0.9), GOLD, n=16, seed=level.id * 5)

    _logo(img, 48, 44, size=12)
    R.tracked(img, (52, 150), f"{mode_label.upper()} · WARM-UP", R.mono(15, "Bold"), accent,
              tracking=6)
    big_col = "#fff4cf" if level.id >= 4 else "#eafff6"
    R.tracked(img, (48, 188), f"LEVEL {level.id}", R.font(96, "Black", display=True), big_col,
              glow=accent, glow_r=22)
    R.tracked(img, (52, 320), f"{level.name} · ${stake:,.0f} · {expiration}",
              R.mono(17, "Medium"), MUTED, tracking=1)

    pill_w = 210
    R.pill(img, 52, 372, pill_w, 58, accent)
    R.tracked(img, (52 + pill_w // 2, 372 + 29), f"RISK {level.risk_pct:g}%",
              R.mono(16, "Bold"), BG, anchor="mm", tracking=2)
    R.pill(img, 52 + pill_w + 18, 372, 170, 58, "#1b2432", glow=False)
    R.tracked(img, (52 + pill_w + 18 + 85, 372 + 29), f"×{level.leverage} LEV",
              R.mono(15, "Bold"), TEXT, anchor="mm", tracking=2)

    # glowing level bars (right)
    base_x, base_y = 620, 470
    for i in range(len(config.LEVELS)):
        h = 80 + i * 70
        x = base_x + i * 78
        col = LEVEL_PALETTE[i]
        active = i < level.id
        if active:
            gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(gl).rounded_rectangle(
                [x * SS, (base_y - h) * SS, (x + 54) * SS, base_y * SS], radius=10 * SS,
                fill=(*R.hex2rgb(col), 150))
            gl = gl.filter(ImageFilter.GaussianBlur(10 * SS))
            img.paste(gl, (0, 0), gl)
        grad = R.vertical_gradient(54, h, col if active else "#1a2330", R._darken(col, 0.6)
                                   if active else "#141b27")
        img.paste(grad, (x * SS, (base_y - h) * SS), R._rounded_mask((54 * SS, h * SS), 10 * SS))
        ImageDraw.Draw(img).rounded_rectangle(
            [x * SS, (base_y - h) * SS, (x + 54) * SS, base_y * SS], radius=10 * SS,
            outline=R.hex2rgb(col), width=(2 if active else 1) * SS)
    # star over the current level (drawn — a font crown would be tofu in Inter)
    cx = base_x + (level.id - 1) * 78 + 27
    cy = base_y - (80 + (level.id - 1) * 70) - 40
    R.star(img, cx * SS, cy * SS, 20 * SS, GOLD)

    R.pill(img, 52, H - 86, 180, 54, GOLD if level.id == 5 else "#1b2432",
           glow=level.id == 5)
    R.tracked(img, (52 + 90, H - 86 + 27),
              "NO SIGN-UP" if level.id == 5 else f"TIER {level.tier}",
              R.mono(14, "Bold"), BG if level.id == 5 else TEXT, anchor="mm", tracking=2)
    return R.export(img)


# --------------------------------------------------------- live-session banner
def session_banner(pair: str, stake: float, expiration: str, level: config.Level) -> bytes:
    W, H = 1080, 560
    img = R.vertical_gradient(W, H, "#0a1016", "#0c131c")
    R.radial_glow(img, 0.72, 0.5, 0.55, ACCENT, intensity=0.42)
    R.bokeh(img, (0.45, 0.05, 1.0, 0.95), ACCENT, n=40, seed=23)

    # candlestick silhouette behind the stopwatch
    import random as _rnd
    rnd = _rnd.Random(5)
    cx0 = int(W * 0.46)
    yb = int(H * 0.62)
    for i in range(26):
        x = cx0 + i * 24
        o = yb + rnd.randint(-70, 70)
        c = o + rnd.randint(-60, 60)
        hi = min(o, c) - rnd.randint(10, 50)
        lo = max(o, c) + rnd.randint(10, 50)
        col = (*R.hex2rgb(MINT), 60) if c < o else (*R.hex2rgb("#1d6b4a"), 60)
        lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(lay)
        ld.line([(x * SS, hi * SS), (x * SS, lo * SS)], fill=col, width=2 * SS)
        ld.rectangle([(x - 7) * SS, min(o, c) * SS, (x + 7) * SS, max(o, c) * SS], fill=col)
        img.paste(lay, (0, 0), lay)

    # neon stopwatch (drawn as a ring with glow)
    scx, scy, sr = int(W * 0.74), int(H * 0.52), 150
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.ellipse([(scx - sr) * SS, (scy - sr) * SS, (scx + sr) * SS, (scy + sr) * SS],
               outline=(*R.hex2rgb(ACCENT), 255), width=12 * SS)
    layer = layer.filter(ImageFilter.GaussianBlur(10 * SS))
    img.paste(layer, (0, 0), layer)
    d = ImageDraw.Draw(img)
    d.ellipse([(scx - sr) * SS, (scy - sr) * SS, (scx + sr) * SS, (scy + sr) * SS],
              outline=R.hex2rgb(ACCENT), width=7 * SS)
    d.ellipse([(scx - sr - 18) * SS, (scy - sr - 18) * SS, (scx + sr + 18) * SS,
               (scy + sr + 18) * SS], outline=R.hex2rgb("#5a2e0a"), width=2 * SS)
    for kk in range(60):
        a = kk / 60 * 2 * math.pi - math.pi / 2
        r0 = sr - (26 if kk % 5 == 0 else 16)
        x1, y1 = scx + r0 * math.cos(a), scy + r0 * math.sin(a)
        x2, y2 = scx + (sr - 6) * math.cos(a), scy + (sr - 6) * math.sin(a)
        d.line([(x1 * SS, y1 * SS), (x2 * SS, y2 * SS)], fill=R.hex2rgb(ACCENT),
               width=(3 if kk % 5 == 0 else 1) * SS)
    # crown button + hands
    d.rounded_rectangle([(scx - 24) * SS, (scy - sr - 44) * SS, (scx + 24) * SS, (scy - sr - 6) * SS],
                        radius=10 * SS, fill=R.hex2rgb("#4a2608"), outline=R.hex2rgb(ACCENT), width=2 * SS)
    ha = -math.pi / 4
    d.line([(scx * SS, scy * SS), ((scx + 78 * math.cos(ha)) * SS, (scy + 78 * math.sin(ha)) * SS)],
           fill=R.hex2rgb(TEXT), width=5 * SS)
    R.dot(img, scx * SS, scy * SS, 9 * SS, TEXT, glow=False)

    _logo(img, 48, 44, size=12)
    R.tracked(img, (52, 158), "LIVE SESSION", R.mono(16, "Bold"), ACCENT, tracking=8)
    R.tracked(img, (48, 196), "IN THE", R.font(72, "Black", display=True), "#ffece0",
              glow=ACCENT, glow_r=18)
    R.tracked(img, (48, 288), "MARKET", R.font(72, "Black", display=True), "#ffece0",
              glow=ACCENT, glow_r=18)
    R.tracked(img, (52, 392), f"{pair} · {expiration} CYCLES · {level.name}",
              R.mono(16, "Medium"), MUTED, tracking=2)
    R.pill(img, 52, H - 88, 150, 56, ACCENT)
    R.tracked(img, (52 + 75, H - 88 + 28), "■ STOP", R.mono(16, "Bold"), BG, anchor="mm",
              tracking=2)
    return R.export(img)


# -------------------------------------------------------------- signal chart
def signal_chart(df: pd.DataFrame, pair: str, direction: str, entry: float, tp: float, sl: float) -> bytes:
    data = df.tail(80)[["open", "high", "low", "close", "volume"]].copy()
    data.index = data.index.tz_convert(None) if data.index.tz is not None else data.index
    mc = mpf.make_marketcolors(up=MINT, down=RED, edge="inherit", wick="inherit", volume="inherit")
    style = mpf.make_mpf_style(marketcolors=mc, facecolor="#0e1420", figcolor="#0b1119",
                               edgecolor="#223049", gridcolor="#18202f", gridstyle="-",
                               rc={"axes.labelcolor": MUTED, "xtick.color": MUTED,
                                   "ytick.color": MUTED, "font.family": "DejaVu Sans"})
    adds = [mpf.make_addplot(df.tail(80)["ma50"].values, color=GOLD, width=1.2),
            mpf.make_addplot(df.tail(80)["ma200"].values, color=BLUE, width=1.2)]
    fig, axes = mpf.plot(data, type="candle", style=style, addplot=adds, returnfig=True,
                         figsize=(8, 4.4), hlines=dict(hlines=[entry, tp, sl],
                         colors=[TEXT, MINT, RED], linestyle=["-", "--", "--"],
                         linewidths=[0.9, 1.0, 1.0]), tight_layout=False, ylabel="",
                         datetime_format="%d.%m", xrotation=0)
    arrow = "▲ BUY" if direction == "buy" else "▼ SELL"
    fig.subplots_adjust(top=0.88)
    fig.text(0.02, 0.95, f"{pair}  {arrow}", color=TEXT, fontsize=13, fontweight="bold", va="center")
    fig.text(0.02, 0.905, BRAND, color=ACCENT, fontsize=8.5, va="center", family="monospace")
    fig.text(0.98, 0.95, "MA50", color=GOLD, fontsize=9, ha="right", va="center", fontweight="bold")
    fig.text(0.885, 0.95, "MA200", color=BLUE, fontsize=9, ha="right", va="center", fontweight="bold")
    fig.text(0.75, 0.95, "TP ┅  SL ┅", color=MUTED, fontsize=9, ha="right", va="center")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    # round the corners for a card look
    base = Image.open(buf).convert("RGB")
    mask = R._rounded_mask(base.size, 26)
    out = Image.new("RGB", base.size, R.hex2rgb("#0b1119"))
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
                        fill_color="#0e1420", back_color="white").convert("RGB")
    pad, strip = 46, 86
    W = img.width + pad * 2
    H = W + strip
    canvas = R.vertical_gradient(W // SS, H // SS, "#121a28", "#0d1420").resize((W, H))
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle([16, 16, W - 16, H - 16], radius=30, outline=R.hex2rgb(ACCENT), width=3)
    white = Image.new("RGB", (img.width + 24, img.height + 24), (255, 255, 255))
    white.paste(img, (12, 12))
    canvas.paste(white, (pad - 12, pad - 12))
    # mono label in the bottom strip (canvas already full-res, so draw directly)
    f = ImageFont.truetype(R._MONO.format("Bold"), int(strip * 0.26))
    tw = sum(f.getlength(ch) + 2 for ch in label)
    cx = (W - tw) / 2
    ly = img.height + pad + (strip - int(strip * 0.26)) / 2 - 6
    for ch in label:
        d.text((cx, ly), ch, font=f, fill=R.hex2rgb(ACCENT))
        cx += f.getlength(ch) + 2
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()
