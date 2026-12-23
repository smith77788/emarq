"""PNG cards for the bot: LEVEL / IN THE MARKET banners, session PROFIT/LOSS card, signal chart, QR.

DESIGN-SPEC section 5: left side is typography on a near-black #0B0E13 field, right side is a
pre-rendered 3D illustration from ``assets/cards`` (Blender sources in ``assets/src``). Pillow only
lays out text, plates and the chart on a fixed grid; no procedural bokeh or fake 3D. Everything is
drawn at 2x and downsampled with LANCZOS. Fonts are bundled in ``assets/fonts`` (OFL).
"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import pandas as pd
import qrcode
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers.pil import RoundedModuleDrawer

import config

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "assets" / "cards"
FONTS = ROOT / "assets" / "fonts"
S = 2  # supersample

BG = "#0b0e13"
EDGE = "#0c1210"
TEXT = "#e6e8eb"
SUB = "#c9cdd3"
LABEL = "#8be1b2"
MINT = "#7ef3af"
PILL = "#8ef0b4"
ON_PILL = "#0e3b24"
UP, DOWN = "#7ef3af", "#ff6b7a"
PANEL, TILE = "#141615", "#111513"
AXIS, MUTED = "#738378", "#8a918e"
HAIR = (255, 255, 255, 15)  # rgba(255,255,255,.06)

BRAND = getattr(config, "BRAND", "BinoDex App")
SLOGAN = getattr(config, "SLOGAN", "Записывает всё. Не врёт никогда.")


# ------------------------------------------------------------------ primitives
def rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def rgba(h: str, a: float) -> tuple[int, int, int, int]:
    return (*rgb(h), int(round(a * 255)))


@lru_cache(maxsize=64)
def onest(size: int, weight: int = 800) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Onest-{weight}.ttf"), size * S)


@lru_cache(maxsize=64)
def mono(size: int, weight: int = 700) -> ImageFont.FreeTypeFont:
    name = {500: "Medium", 600: "SemiBold", 700: "Bold", 800: "ExtraBold"}[weight]
    return ImageFont.truetype(str(FONTS / f"JetBrainsMono-{name}.ttf"), size * S)


def tw(text: str, f: ImageFont.FreeTypeFont, track: float = 0.0) -> float:
    """Width in supersampled px with tracking given in em."""
    em = f.size
    return sum(f.getlength(c) for c in text) + max(0, len(text) - 1) * track * em


def text(img: Image.Image, xy: tuple[float, float], s: str, f: ImageFont.FreeTypeFont, fill,
         track: float = 0.0, anchor: str = "ls") -> None:
    """Draws ``s`` at design-px ``xy`` (1x grid). Anchor: l/m/r + s (baseline) / m (middle) / t."""
    d = ImageDraw.Draw(img)
    x, y = xy[0] * S, xy[1] * S
    w = tw(s, f, track)
    if anchor[0] == "m":
        x -= w / 2
    elif anchor[0] == "r":
        x -= w
    v = "s" if anchor[1] == "s" else ("m" if anchor[1] == "m" else "a")
    if not track:
        d.text((x, y), s, font=f, fill=fill, anchor="l" + v)
        return
    for c in s:
        d.text((x, y), c, font=f, fill=fill, anchor="l" + v)
        x += f.getlength(c) + track * f.size


def glow(img: Image.Image, draw_fn, color: str, radius: float, alpha: float) -> None:
    """Soft glow behind whatever ``draw_fn(mask_img)`` paints white on an L mask."""
    mask = Image.new("L", img.size, 0)
    draw_fn(mask)
    mask = mask.filter(ImageFilter.GaussianBlur(radius * S / 2))
    layer = Image.new("RGBA", img.size, rgba(color, 1))
    layer.putalpha(mask.point(lambda v: int(v * alpha)))
    img.alpha_composite(layer)


def gradient_text(img: Image.Image, xy: tuple[float, float], s: str, f: ImageFont.FreeTypeFont,
                  top: str, bottom: str, track: float = -0.02, glow_color: str | None = MINT) -> None:
    mask = Image.new("L", img.size, 0)
    text(mask, xy, s, f, 255, track=track)
    if glow_color:
        g = mask.filter(ImageFilter.GaussianBlur(12 * S))
        layer = Image.new("RGBA", img.size, rgba(glow_color, 1))
        layer.putalpha(g.point(lambda v: int(v * 0.25)))
        img.alpha_composite(layer)
    bbox = mask.getbbox()
    if not bbox:
        return
    y0, y1 = bbox[1], bbox[3]
    grad = Image.new("RGBA", (1, img.height))
    ct, cb = rgb(top), rgb(bottom)
    for y in range(img.height):
        t = min(1.0, max(0.0, (y - y0) / max(1, y1 - y0)))
        grad.putpixel((0, y), tuple(round(ct[i] + (cb[i] - ct[i]) * t) for i in range(3)) + (255,))
    grad = grad.resize(img.size)
    grad.putalpha(mask)
    img.alpha_composite(grad)


def rrect(img: Image.Image, box: tuple[float, float, float, float], r: float, fill=None, outline=None,
          width: float = 1) -> None:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle([v * S for v in box], radius=r * S, fill=fill, outline=outline,
                                            width=max(1, int(width * S)))
    img.alpha_composite(layer)


def art(name: str, size: tuple[int, int]) -> Image.Image | None:
    """Load a card background from assets/cards/ by the DESIGN-SPEC §5.1.1 stem
    (level-1…5, in-market, profit-hero, loss-hero). Per the fixed naming convention,
    prefer <stem>.png (Blender ships lossless PNG) and fall back to <stem>.jpg while
    the render is not in yet (B1). The caller may pass any extension; the stem decides."""
    stem = Path(name).stem
    p = next((q for ext in (".png", ".jpg", ".jpeg") if (q := ART / f"{stem}{ext}").exists()), None)
    if p is None:
        return None
    im = Image.open(p).convert("RGBA")
    w, h = size
    scale = max(w / im.width, h / im.height)
    im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    left, top = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((left, top, left + w, top + h))


def fade_left(img: Image.Image, start: float, end: float, color: str = BG) -> None:
    """Covers the left part with ``color``: 100% up to ``start`` (fraction of width), 0% at ``end``."""
    w, h = img.size
    ramp = Image.new("L", (w, 1))
    for x in range(w):
        t = x / w
        a = 1.0 if t <= start else max(0.0, 1 - (t - start) / max(1e-6, end - start))
        ramp.putpixel((x, 0), int(255 * a * a * (3 - 2 * a)))
    layer = Image.new("RGBA", (w, h), rgba(color, 1))
    layer.putalpha(ramp.resize((w, h)))
    img.alpha_composite(layer)


def fade_bottom(img: Image.Image, start: float, color: str = BG) -> None:
    w, h = img.size
    ramp = Image.new("L", (1, h))
    for y in range(h):
        t = y / h
        a = 0.0 if t <= start else (t - start) / (1 - start)
        ramp.putpixel((0, y), int(255 * a))
    layer = Image.new("RGBA", (w, h), rgba(color, 1))
    layer.putalpha(ramp.resize((w, h)))
    img.alpha_composite(layer)


def finish(img: Image.Image, radius: int = 24) -> bytes:
    """Rounded card + inner 1px frame inset 12, downsample, PNG."""
    w, h = img.size
    rrect(img, (12, 12, w / S - 12, h / S - 12), radius - 10, outline=HAIR, width=1)
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius * S, fill=255)
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    out = out.resize((w // S, h // S), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def logo(img: Image.Image, x: float = 52, y: float = 44) -> None:
    """Mint tile 36x36 r8 with the dark recorder symbol + tracked wordmark."""
    rrect(img, (x, y, x + 36, y + 36), 8, fill=rgba(PILL, 1))
    d = ImageDraw.Draw(img)
    for fy in (0.36, 0.58):
        yy = y + 36 * fy
        d.rounded_rectangle([(x + 8) * S, yy * S, (x + 28) * S, (yy + 4.5) * S], radius=2 * S, fill=rgb(ON_PILL))
    text(img, (x + 50, y + 18), BRAND, mono(16, 700), rgb(TEXT), track=0.24, anchor="lm")


def pill(img: Image.Image, x: float, y: float, w: float, h: float, label: str) -> None:
    glow(img, lambda m: ImageDraw.Draw(m).rounded_rectangle([x * S, y * S, (x + w) * S, (y + h) * S],
                                                            radius=h / 2 * S, fill=255), PILL, 16, 0.3)
    rrect(img, (x, y, x + w, y + h), h / 2, fill=rgba(PILL, 1))
    text(img, (x + w / 2, y + h / 2 + 1), label, mono(16, 800), rgb(ON_PILL), track=0.18, anchor="mm")


def watermark(img: Image.Image) -> None:
    # DESIGN-SPEC B5: the footer used to sit over the base of the art. Lay it on a bottom
    # scrim — BG from 0 at the top of a 64px band to 80% at the very bottom — so the line
    # reads whatever the render shows beneath it.
    band = 64 * S
    ramp = Image.new("L", (1, band))
    for i in range(band):
        ramp.putpixel((0, i), int(204 * i / band))
    scrim = Image.new("RGBA", (img.width, band), rgba(BG, 1))
    scrim.putalpha(ramp.resize((img.width, band)))
    img.alpha_composite(scrim, (0, img.height - band))
    w, h = img.size[0] / S, img.size[1] / S
    text(img, (w - 28, h - 28), f"{BRAND} · {SLOGAN.upper()}" if len(SLOGAN) < 40 else BRAND,
         mono(12, 500), (255, 255, 255, 89), track=0.18, anchor="rs")


def _canvas(w: int, h: int) -> Image.Image:
    return Image.new("RGBA", (w * S, h * S), rgba(BG, 1))


def _banner(art_name: str, label: str, title: list[str], sub: str, button: str) -> bytes:
    W, H = 1280, 640
    img = _canvas(W, H)
    a = art(art_name, (W * S, H * S))
    if a:
        img.alpha_composite(a)
    fade_left(img, 0.30, 0.62)
    logo(img)
    text(img, (52, 200), label.upper(), mono(16, 700), rgb(LABEL), track=0.2)
    if len(title) == 1:
        gradient_text(img, (48, 330), title[0], onest(150, 800), "#f9fffd", "#bdf5d8")
        sub_y = 380
    else:
        gradient_text(img, (48, 300), title[0], onest(110, 800), "#f9fffd", "#bdf5d8")
        gradient_text(img, (48, 300 + 104), title[1], onest(110, 800), "#f9fffd", PILL)
        sub_y = 450
    text(img, (52, sub_y), sub.upper(), mono(18, 600), rgb(SUB), track=0.12)
    pill(img, 52, 520, max(230, tw(button, mono(16, 800), 0.18) / S + 64), 58, button)
    watermark(img)
    return finish(img)


# ------------------------------------------------------------------ banners
def level_banner(level: config.Level, stake: float, expiration: str, mode_label: str) -> bytes:
    total = len(config.LEVELS)
    demo = "demo" in mode_label.lower() or "демо" in mode_label.lower()
    return _banner(
        f"level-{min(level.id, 5)}.png",
        f"{'WARM-UP' if demo else 'SESSION'} · {level.id} / {total}",
        [f"LEVEL {level.id}"],
        f"{level.name} · ${stake:,.0f} · {expiration}",
        "NO SIGN-UP" if demo else mode_label.upper(),
    )


def session_banner(pair: str, stake: float, expiration: str, level: config.Level) -> bytes:
    return _banner("in-market.png", "LIVE SESSION", ["IN THE", "MARKET"],
                   f"{pair} · ${stake:,.0f} · {expiration} · {level.name}", "■ STOP")


# ------------------------------------------------------------------ PROFIT card
def _fit_mono(s: str, *, max_px: float, hi: int, lo: int, weight: int = 800) -> ImageFont.FreeTypeFont:
    """Largest mono font in [lo, hi] (step 2) whose ``s`` fits ``max_px`` design-px; never below lo."""
    size = hi
    while size > lo and tw(s, mono(size, weight)) / S > max_px:
        size -= 2
    return mono(size, weight)


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '−'}${abs(v):,.2f}"


def profit_card(*, pnl: float, pair: str, direction: str, cycles: list[dict], level_name: str,
                start_balance: float, mode_label: str, when: datetime | None = None) -> bytes:
    when = when or datetime.now(timezone.utc)
    W, H, M = 1280, 1240, 52  # DESIGN-SPEC §5.3
    pos = pnl >= 0
    val = UP if pos else DOWN
    img = _canvas(W, H)

    # hero art: right 55% of the top 520px, dissolving left and down into the field
    a = art("profit-hero.png" if pos else "loss-hero.png", (int(W * 0.55) * S, 520 * S))
    if a:
        hero = Image.new("RGBA", (W * S, 520 * S), rgba(BG, 1))
        hero.paste(a, (W * S - a.width, 0))
        fade_left(hero, 0.40, 0.62)
        fade_bottom(hero, 0.55)
        img.alpha_composite(hero)
        # DESIGN-SPEC B3: the sum and pair line sit top-right, over the hero (the gold cup).
        # Lay a dark scrim there — strongest at the top-right corner, fading left past x≈0.45W
        # and down past y≈460 — so the numbers keep L* ≤ 6 beneath them whatever the render.
        sw, sh = W * S, 460 * S
        hramp = Image.new("L", (sw, 1))
        for x in range(sw):
            hramp.putpixel((x, 0), int(255 * max(0.0, (x / sw - 0.45) / 0.55)))
        vramp = Image.new("L", (1, sh))
        for y in range(sh):
            vramp.putpixel((0, y), int(255 * (1 - y / sh)))
        alpha = ImageChops.multiply(hramp.resize((sw, sh)), vramp.resize((sw, sh))).point(
            lambda v: int(v * 235 / 255))
        scrim = Image.new("RGBA", (sw, sh), rgba(BG, 1))
        scrim.putalpha(alpha)
        img.alpha_composite(scrim, (0, 0))

    logo(img)
    chip = mode_label.upper()
    cw = tw(chip, mono(13, 700), 0.16) / S + 32
    rrect(img, (W - M - cw, 46, W - M, 78), 16, outline=(255, 255, 255, 40), width=1)
    text(img, (W - M - cw / 2, 63), chip, mono(13, 700), rgb(SUB), track=0.16, anchor="mm")

    text(img, (M, 300), "РЕЗУЛЬТАТ СЕССИИ", mono(22, 700), rgb(LABEL), track=0.24)
    title = "PROFIT" if pos else "LOSS"
    gradient_text(img, (M - 4, 470), title, onest(182, 800), "#ffffff",
                  "#e8fbf1" if pos else "#ffe3e5", glow_color=None)
    amt = _money(pnl)
    # Keep the right-aligned sum from colliding with the PROFIT/LOSS wordmark on wide (5-figure+)
    # values: shrink it until it clears the headline's right edge with a small gutter.
    title_right = (M - 4) + tw(title, onest(182, 800)) / S
    amt_font = _fit_mono(amt, max_px=(W - M) - (title_right + 28), hi=84, lo=46, weight=800)
    glow(img, lambda m: text(m, (W - M, 380), amt, amt_font, 255, anchor="rs"), val, 20, 0.35)
    text(img, (W - M, 380), amt, amt_font, rgb(val), anchor="rs")
    arrow = "▲ LONG" if direction == "buy" else "▼ SHORT"
    text(img, (W - M, 424), f"{pair} · {arrow}", mono(22, 600), rgb("#b4bdba"), track=0.16, anchor="rs")

    # chart panel
    px0, py0, px1, py1 = M, 540, W - M, 960
    rrect(img, (px0, py0, px1, py1), 24, fill=rgba(PANEL, 1), outline=HAIR)
    n_trades = sum(len(c["trades"]) for c in cycles)
    text(img, (px0 + 28, py0 + 44), "ГРАФИК СЕССИИ", mono(16, 600), rgb("#9ca2a0"), track=0.2)
    text(img, (px1 - 28, py0 + 44), f"{len(cycles)} циклов · {n_trades} сделок", mono(16, 600), rgb("#9ca2a0"),
         anchor="rs")

    bal = start_balance
    series, kinds, starts = [bal], ["start"], [0]
    for c in cycles:
        for t in c["trades"]:
            bal += float(t.get("pnl") or 0)
            series.append(bal)
            kinds.append("plus" if (t.get("pnl") or 0) >= 0 else "minus")
        starts.append(len(series) - 1)
    ax0, ay0, ax1, ay1 = px0 + 28, py0 + 120, px1 - 110, py1 - 70
    lo, hi = min(series), max(series)
    span = (hi - lo) or max(1.0, abs(series[0]) * 0.002)
    lo, hi = lo - span * 0.25, hi + span * 0.25
    n = max(1, len(series) - 1)

    def X(i: float) -> float:
        return ax0 + (ax1 - ax0) * (i / n)

    def Y(v: float) -> float:
        return ay1 - (ay1 - ay0) * ((v - lo) / (hi - lo))

    d = ImageDraw.Draw(img)
    k = max(1, len(cycles))
    for idx, c in enumerate(cycles):
        x0, x1 = X(starts[idx]), X(starts[idx + 1])
        if idx % 2:
            rrect(img, (x0, py0 + 70, x1, py1 - 50), 0, fill=(255, 255, 255, 5))
        if idx:
            for yy in range(int(py0 + 70), int(py1 - 50), 10):
                d.line([(x0 * S, yy * S), (x0 * S, (yy + 5) * S)], fill=(255, 255, 255, 20), width=S)
        mid = (x0 + x1) / 2
        text(img, (mid, py0 + 92), f"Цикл {c['cycle']}", mono(16, 700), rgb("#ffffff"), anchor="ms")
        steps = len(c["trades"])
        text(img, (mid, py0 + 110), f"{steps} шаг" + ("" if steps == 1 else ("а" if steps < 5 else "ов")),
             mono(12, 500), rgb(MUTED), anchor="ms")
    for g in range(5):
        v = lo + (hi - lo) * (g + 0.5) / 5
        text(img, (px1 - 28, Y(v) + 5), f"{v:,.2f}", mono(14, 600), rgb(AXIS), anchor="rs")

    pts = [(X(i) * S, Y(v) * S) for i, v in enumerate(series)]
    line_col = "#84deab" if pos else "#f08a94"
    under = Image.new("L", img.size, 0)
    ImageDraw.Draw(under).polygon(pts + [(pts[-1][0], ay1 * S), (pts[0][0], ay1 * S)], fill=255)
    grad = Image.new("L", (1, img.height), 0)
    top_y = min(p[1] for p in pts)
    for y in range(img.height):
        if top_y <= y <= ay1 * S:
            grad.putpixel((0, y), int(56 * (1 - (y - top_y) / max(1, ay1 * S - top_y))))
    alpha = Image.composite(grad.resize(img.size), Image.new("L", img.size, 0), under)
    fill_layer = Image.new("RGBA", img.size, rgba(line_col, 1))
    fill_layer.putalpha(alpha)
    img.alpha_composite(fill_layer)
    glow(img, lambda m: ImageDraw.Draw(m).line(pts, fill=255, width=4 * S, joint="curve"), line_col, 8, 0.4)
    ImageDraw.Draw(img).line(pts, fill=rgb(line_col), width=4 * S, joint="curve")
    d = ImageDraw.Draw(img)
    for i, (x, y) in enumerate(pts):
        col = {"start": "#99a9ca", "plus": "#78f0a9", "minus": "#eb4e5f"}[kinds[i]]
        r = 7 * S
        d.ellipse([x - r, y - r, x + r, y + r], fill=rgb(col), outline=rgb(BG), width=3 * S)
    lx = px0 + 28
    for lab, col in (("старт цикла", "#99a9ca"), ("плюс", "#78f0a9"), ("минус", "#eb4e5f")):
        d.ellipse([lx * S, (py1 - 34) * S, (lx + 8) * S, (py1 - 26) * S], fill=rgb(col))
        text(img, (lx + 16, py1 - 25), lab, mono(14, 500), rgb(MUTED))
        lx += 16 + tw(lab, mono(14, 500)) / S + 28

    # cycle tiles
    gap, ty = 16, 984
    tw_ = (W - 2 * M - gap * (k - 1)) / k
    for i, c in enumerate(cycles):
        cp = sum(float(t.get("pnl") or 0) for t in c["trades"])
        x = M + i * (tw_ + gap)
        rrect(img, (x, ty, x + tw_, ty + 84), 12, fill=rgba(TILE, 1), outline=HAIR)
        text(img, (x + 18, ty + 30), f"Цикл {c['cycle']}", mono(12, 500), rgb(MUTED))
        size = 26 if tw_ > 200 else 20
        text(img, (x + 18, ty + 66), _money(cp), mono(size, 800), rgb(UP if cp >= 0 else DOWN))

    # footer
    end_bal = start_balance + pnl
    text(img, (M, 1106), f"{level_name} · баланс ${start_balance:,.2f} → ${end_bal:,.2f}", mono(16, 600), rgb(SUB),
         track=0.06)
    d.line([(M * S, 1140 * S), ((W - M) * S, 1140 * S)], fill=HAIR, width=S)
    text(img, (M, 1190), f"■ {BRAND} · {SLOGAN}", mono(14, 500), (255, 255, 255, 128), track=0.16)
    text(img, (W - M, 1190), when.strftime("%d.%m.%Y · %H:%M UTC"), mono(14, 500), (255, 255, 255, 128),
         anchor="rs")
    return finish(img)


# ------------------------------------------------------------------ signal chart (5.4)
def signal_chart(df: pd.DataFrame, pair: str, direction: str, entry: float, tp: float, sl: float) -> bytes:
    W, H, M = 1280, 720, 52
    img = _canvas(W, H)
    logo(img)
    arrow = "▲ LONG" if direction == "buy" else "▼ SHORT"
    text(img, (W - M, 70), f"{pair} · {arrow}", mono(18, 700), rgb(UP if direction == "buy" else DOWN),
         track=0.12, anchor="rs")
    data = df.tail(90)
    x0, y0, x1, y1 = M, 120, W - 150, H - 70
    lo = min(float(data["low"].min()), sl, tp, entry)
    hi = max(float(data["high"].max()), sl, tp, entry)
    pad = (hi - lo) * 0.06 or 1
    lo, hi = lo - pad, hi + pad

    def Y(v: float) -> float:
        return (y1 - (y1 - y0) * (v - lo) / (hi - lo)) * S

    d = ImageDraw.Draw(img)
    for g in range(6):
        v = lo + (hi - lo) * g / 5
        d.line([(x0 * S, Y(v)), (x1 * S, Y(v))], fill=(255, 255, 255, 10), width=S)
        text(img, (W - M, Y(v) / S + 5), f"{v:,.4g}" if v < 100 else f"{v:,.2f}", mono(14, 600), rgb(AXIS),
             anchor="rs")
    n = len(data)
    step = (x1 - x0) / max(1, n)
    for i, (_, r) in enumerate(data.iterrows()):
        cx = (x0 + step * (i + 0.5)) * S
        up = r["close"] >= r["open"]
        col = rgb("#8fd9b4" if up else "#e8737c")
        d.line([(cx, Y(r["high"])), (cx, Y(r["low"]))], fill=col, width=max(1, S))
        top, bot = Y(max(r["open"], r["close"])), Y(min(r["open"], r["close"]))
        d.rectangle([cx - step * 0.32 * S, top, cx + step * 0.32 * S, max(bot, top + S)], fill=col)
    for v, col, lab, dash in ((entry, "#ffffff", "ВХОД", False), (tp, UP, "TP", True), (sl, DOWN, "SL", True)):
        y = Y(v)
        if dash:
            for xx in range(int(x0 * S), int(x1 * S), 14 * S):
                d.line([(xx, y), (xx + 7 * S, y)], fill=rgb(col), width=S + 1)
        else:
            d.line([(x0 * S, y), (x1 * S, y)], fill=(255, 255, 255, 140), width=S)
        text(img, (x1 - 6, y / S - 8), lab, mono(13, 700), rgb(col), anchor="rs")
    text(img, (M, H - 30), "RSI · MACD · MA50 · MA200 — сигнал на закрытой свече", mono(13, 500), rgb(MUTED),
         track=0.06)
    return finish(img)


# ------------------------------------------------------------------ QR (5.5)
def qr_png(text_: str, label: str = "USDT · ДЕПОЗИТ") -> bytes:
    W, H = 640, 760
    img = _canvas(W, H)
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=12, border=0)
    qr.add_data(text_)
    qr.make(fit=True)
    q = qr.make_image(image_factory=StyledPilImage, module_drawer=RoundedModuleDrawer(),
                      fill_color="#0b0e13", back_color="white").convert("RGBA")
    inner = (320 - 48) * S
    q = q.resize((inner, inner), Image.LANCZOS)
    bx, by = (W - 320) / 2, 72
    rrect(img, (bx, by, bx + 320, by + 320), 16, fill=(255, 255, 255, 255))
    img.alpha_composite(q, (int((bx + 24) * S), int((by + 24) * S)))
    cx, cy = (bx + 160) * S, (by + 160) * S
    d = ImageDraw.Draw(img)
    d.ellipse([cx - 40 * S, cy - 40 * S, cx + 40 * S, cy + 40 * S], fill=(255, 255, 255))
    d.ellipse([cx - 32 * S, cy - 32 * S, cx + 32 * S, cy + 32 * S], fill=rgb("#26a17b"))
    text(img, (bx + 160, by + 162), "T", onest(40, 800), (255, 255, 255), anchor="mm")
    text(img, (W / 2, 460), label.upper(), mono(16, 700), rgb(LABEL), track=0.2, anchor="ms")
    addr = text_
    lines = [addr[i:i + 26] for i in range(0, len(addr), 26)][:3]
    for i, ln in enumerate(lines):
        text(img, (W / 2, 520 + i * 30), ln, mono(16, 500), rgb(TEXT), track=0.04, anchor="ms")
    text(img, (W / 2, H - 48), "Отправляйте только USDT в выбранной сети", mono(13, 500), rgb(MUTED), anchor="ms")
    return finish(img)
