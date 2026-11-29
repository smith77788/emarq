"""Pillow rendering toolkit: gradients, neon glow, glossy panels, tracked typography.

Everything is drawn on a supersampled canvas and downscaled with LANCZOS at export,
so edges and glow halos stay smooth. Colours come from config.COLORS.
"""
from __future__ import annotations

import io
import math
import random
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import config

SS = 2  # supersample factor

BG = config.COLORS["bg"]
CARD = config.COLORS["card"]
ACCENT = config.COLORS["accent"]      # brand accent (mint)
UP = config.COLORS["up"]              # profit / positive (green)
ON_ACCENT = config.COLORS.get("on_accent", BG)
MINT = UP                            # back-compat alias
RED = config.COLORS["red"]
TEXT = config.COLORS["text"]
MUTED = config.COLORS["muted"]
GOLD = config.COLORS["gold"]
BLUE = "#4c8dff"
VIOLET = "#a46bff"

# Fonts ship inside the repo (assets/fonts) because the Railway/Nixpacks image has no
# Inter/JetBrains Mono packages: a hard-coded /usr/share path raised OSError on every
# render, which surfaced as "Ошибка 500" on the deposit QR and as the "internal error"
# when launching autotrade (the level banner). System paths stay as a second choice.
_FONT_DIRS = (
    Path(__file__).resolve().parent.parent / "assets" / "fonts",
    Path("/usr/share/fonts/opentype/inter"),
    Path("/usr/share/fonts/truetype/jetbrains-mono"),
)
_INTER = "Inter-{}.otf"
_DISPLAY = "InterDisplay-{}.otf"
_MONO = "JetBrainsMono-{}.ttf"
_WEIGHT_FALLBACK = ("Bold", "SemiBold", "Medium", "ExtraBold", "Black", "Regular")


def _mpl_font(mono: bool) -> str | None:
    """DejaVu that ships inside matplotlib — present wherever the bot runs."""
    try:
        import matplotlib
        name = "DejaVuSansMono-Bold.ttf" if mono else "DejaVuSans-Bold.ttf"
        path = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name
        return str(path) if path.exists() else None
    except Exception:  # noqa: BLE001
        return None


def find_font(template: str, weight: str = "Bold") -> str | None:
    """Absolute path of the best available face for ``template`` (e.g. "Inter-{}.otf")."""
    for w in (weight, *_WEIGHT_FALLBACK):
        for d in _FONT_DIRS:
            path = d / template.format(w)
            if path.exists():
                return str(path)
    return None


def load_font(template: str, weight: str, px: int) -> ImageFont.FreeTypeFont:
    """Never raises: bundled font → system font → matplotlib DejaVu → Pillow default."""
    for path in (find_font(template, weight), _mpl_font(template == _MONO)):
        if path:
            try:
                return ImageFont.truetype(path, px)
            except OSError:
                continue
    return ImageFont.load_default(px)


def hex2rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def mix(a: str, b: str, t: float) -> tuple[int, int, int]:
    ca, cb = hex2rgb(a), hex2rgb(b)
    return tuple(round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))  # type: ignore[return-value]


@lru_cache(maxsize=128)
def font(size: int, weight: str = "Bold", display: bool = False) -> ImageFont.FreeTypeFont:
    return load_font(_DISPLAY if display else _INTER, weight, size * SS)


@lru_cache(maxsize=64)
def mono(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    return load_font(_MONO, weight, size * SS)


# --------------------------------------------------------------- canvas helpers
def canvas(w: int, h: int, color: str = BG) -> Image.Image:
    return Image.new("RGB", (w * SS, h * SS), hex2rgb(color))


def vertical_gradient(w: int, h: int, top: str, bottom: str) -> Image.Image:
    """A smooth top→bottom gradient at supersampled resolution."""
    base = Image.new("RGB", (1, h * SS))
    ct, cb = hex2rgb(top), hex2rgb(bottom)
    px = base.load()
    for y in range(h * SS):
        t = y / max(1, h * SS - 1)
        px[0, y] = tuple(round(ct[i] + (cb[i] - ct[i]) * t) for i in range(3))
    return base.resize((w * SS, h * SS))


def radial_glow(img: Image.Image, cx: float, cy: float, radius: float, color: str,
                intensity: float = 0.55) -> None:
    """Additively blends a soft circular glow centred at (cx, cy) in canvas (0..1) coords."""
    W, H = img.size
    r = int(radius * W)
    cxp, cyp = int(cx * W), int(cy * H)
    layer = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(layer)
    col = hex2rgb(color)
    steps = 26
    for i in range(steps, 0, -1):
        t = i / steps
        rr = int(r * t)
        a = (1 - t) ** 2 * intensity
        c = tuple(round(col[j] * a) for j in range(3))
        d.ellipse([cxp - rr, cyp - rr, cxp + rr, cyp + rr], fill=c)
    layer = layer.filter(ImageFilter.GaussianBlur(r * 0.18))
    img.paste(ImageChops.add(img, layer), (0, 0))


def bokeh(img: Image.Image, box: tuple[float, float, float, float], color: str,
          n: int = 26, seed: int = 7) -> None:
    """Scatters soft out-of-focus particles (0..1 box) — adds depth like the renders."""
    W, H = img.size
    rnd = random.Random(seed)
    x0, y0, x1, y1 = box
    layer = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(layer)
    col = hex2rgb(color)
    for _ in range(n):
        x = rnd.uniform(x0, x1) * W
        y = rnd.uniform(y0, y1) * H
        rr = rnd.uniform(0.006, 0.03) * W
        a = rnd.uniform(0.12, 0.5)
        c = tuple(round(col[j] * a) for j in range(3))
        d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=c)
    layer = layer.filter(ImageFilter.GaussianBlur(W * 0.004))
    img.paste(ImageChops.add(img, layer), (0, 0))


def _rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return m


def glass_panel(img: Image.Image, x: int, y: int, w: int, h: int, *, radius: int = 18,
                top: str = "#1a2230", bottom: str = "#121926", border: str = "#283347",
                border_w: int = 1, shadow: bool = True, glow: str | None = None) -> None:
    """A rounded glassy panel with vertical gradient fill, 1px border and a drop shadow."""
    x, y, w, h = x * SS, y * SS, w * SS, h * SS
    radius *= SS
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([x, y + 6 * SS, x + w, y + h + 6 * SS],
                                             radius=radius, fill=(0, 0, 0, 150))
        sh = sh.filter(ImageFilter.GaussianBlur(10 * SS))
        img.paste(Image.new("RGB", img.size, (0, 0, 0)), (0, 0), sh)
    if glow:
        gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(gl).rounded_rectangle([x, y, x + w, y + h], radius=radius,
                                             outline=(*hex2rgb(glow), 180), width=3 * SS)
        gl = gl.filter(ImageFilter.GaussianBlur(7 * SS))
        img.paste(gl, (0, 0), gl)
    grad = vertical_gradient(w // SS, h // SS, top, bottom)
    img.paste(grad, (x, y), _rounded_mask((w, h), radius))
    # subtle top sheen
    sheen = Image.new("RGBA", (w, max(1, h // 3)), (255, 255, 255, 14))
    img.paste(Image.new("RGB", (w, max(1, h // 3)), (255, 255, 255)), (x, y),
              Image.composite(_rounded_mask((w, h), radius).crop((0, 0, w, max(1, h // 3))),
                              Image.new("L", (w, max(1, h // 3)), 0),
                              Image.new("L", (w, max(1, h // 3)), 14)))
    if border_w:
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius=radius,
                            outline=hex2rgb(border), width=border_w * SS)


def pill(img: Image.Image, x: int, y: int, w: int, h: int, color: str, *, glow: bool = True) -> None:
    x, y, w, h = x * SS, y * SS, w * SS, h * SS
    r = h // 2
    if glow:
        gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(gl).rounded_rectangle([x, y, x + w, y + h], radius=r,
                                             fill=(*hex2rgb(color), 120))
        gl = gl.filter(ImageFilter.GaussianBlur(8 * SS))
        img.paste(gl, (0, 0), gl)
    grad = vertical_gradient(w // SS, h // SS, color, _darken(color, 0.78))
    img.paste(grad, (x, y), _rounded_mask((w, h), r))


def _darken(h: str, f: float) -> str:
    r, g, b = hex2rgb(h)
    return "#%02x%02x%02x" % (round(r * f), round(g * f), round(b * f))


# ------------------------------------------------------------------ typography
def text_width(s: str, f: ImageFont.FreeTypeFont, tracking: int = 0) -> int:
    base = sum(f.getlength(ch) for ch in s)
    return int(base + tracking * SS * max(0, len(s) - 1))


def tracked(img: Image.Image, xy: tuple[int, int], s: str, f: ImageFont.FreeTypeFont,
            color: str, *, tracking: int = 0, anchor: str = "la", glow: str | None = None,
            glow_r: int = 10) -> None:
    """Draws letter-spaced text (optionally with a neon halo). anchor: l/m/r + a/m."""
    x, y = xy[0] * SS, xy[1] * SS
    total = text_width(s, f, tracking)
    if anchor[0] == "m":
        x -= total // 2
    elif anchor[0] == "r":
        x -= total
    asc, desc = f.getmetrics()
    if len(anchor) > 1 and anchor[1] == "m":
        y -= (asc + desc) // 2

    def _draw(dctx, col):
        cx = x
        for ch in s:
            dctx.text((cx, y), ch, font=f, fill=col)
            cx += f.getlength(ch) + tracking * SS

    if glow:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        _draw(ImageDraw.Draw(layer), (*hex2rgb(glow), 255))
        layer = layer.filter(ImageFilter.GaussianBlur(glow_r * SS))
        img.paste(layer, (0, 0), layer)
        img.paste(layer, (0, 0), layer)  # double for intensity
    _draw(ImageDraw.Draw(img), hex2rgb(color))


def export(img: Image.Image) -> bytes:
    out = img.resize((img.width // SS, img.height // SS), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def smooth_line(points: list[tuple[float, float]], segments: int = 16) -> list[tuple[float, float]]:
    """Catmull-Rom spline through points for a flowing equity curve."""
    if len(points) < 3:
        return points
    pts = [points[0]] + points + [points[-1]]
    out: list[tuple[float, float]] = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for s in range(segments):
            t = s / segments
            t2, t3 = t * t, t * t * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t +
                       (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 +
                       (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t +
                       (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 +
                       (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append((x, y))
    out.append(points[-1])
    return out


def glow_polyline(img: Image.Image, pts: list[tuple[float, float]], color: str, *,
                  width: int = 3, glow_r: int = 9, glow_w: int = 7) -> None:
    """A crisp line with a soft neon halo underneath (pts already in canvas px)."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).line(pts, fill=(*hex2rgb(color), 255), width=glow_w * SS, joint="curve")
    layer = layer.filter(ImageFilter.GaussianBlur(glow_r * SS))
    img.paste(layer, (0, 0), layer)
    ImageDraw.Draw(img).line(pts, fill=hex2rgb(color), width=width * SS, joint="curve")


def star(img: Image.Image, cx: float, cy: float, r: float, color: str, *, points: int = 5,
         glow: bool = True) -> None:
    """A filled star in canvas px (used where a font glyph would be tofu)."""
    pts = []
    for i in range(points * 2):
        a = math.pi / points * i - math.pi / 2
        rr = r if i % 2 == 0 else r * 0.44
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    if glow:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).polygon(pts, fill=(*hex2rgb(color), 200))
        layer = layer.filter(ImageFilter.GaussianBlur(int(r * 0.6)))
        img.paste(layer, (0, 0), layer)
    ImageDraw.Draw(img).polygon(pts, fill=hex2rgb(color))


def dot(img: Image.Image, x: float, y: float, r: int, color: str, *, glow: bool = True,
        ring: str = "#0e1420") -> None:
    if glow:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).ellipse([x - r * 2, y - r * 2, x + r * 2, y + r * 2],
                                      fill=(*hex2rgb(color), 160))
        layer = layer.filter(ImageFilter.GaussianBlur(r))
        img.paste(layer, (0, 0), layer)
    d = ImageDraw.Draw(img)
    d.ellipse([x - r, y - r, x + r, y + r], fill=hex2rgb(color), outline=hex2rgb(ring),
              width=max(1, SS))
