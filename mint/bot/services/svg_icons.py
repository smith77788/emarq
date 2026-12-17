"""The platform's own icons and logo, drawn from their SVG source with Pillow.

``assets/binsprites.json`` holds the Trade History icons exactly as binodex.app ships them
(``trade-ui-*`` symbols: clock tile, arrow, share, clock, flag, stopwatch, close) and
``assets/binui/leaf.svg`` the Binodex mark. This module rasterizes that small SVG subset
(paths with M/L/H/V/C/S/Q/Z, rounded rects, transforms, opacity, a linear gradient) so the
cards draw the same shapes as the app instead of hand-made look-alikes, with no native
dependency. Output is an RGBA image tinted with the caller's colour (``currentColor``).
"""
from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET  # nosec B405 — parses the repo's own icon files only
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SS = 4                                      # supersampling of the rasterizer itself

# The platform's «protected trade» shield (outline with a check), 24×24, as the app draws it.
SHIELD_SVG = ('<svg viewBox="0 0 24 24"><path d="M12 2.5 4.5 5.6v5.2c0 4.6 3.2 8.9 7.5 10.2 '
              '4.3-1.3 7.5-5.6 7.5-10.2V5.6L12 2.5Z" fill="none" stroke="currentColor" stroke-width="1.6" '
              'stroke-linejoin="round"/><path d="m8.7 12 2.2 2.2 4.4-4.6" fill="none" stroke="currentColor" '
              'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>')

Matrix = tuple[float, float, float, float, float, float]   # a b c d e f, like SVG matrix()
IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)


def _mul(m: Matrix, n: Matrix) -> Matrix:
    """m · n (apply n first, then m)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2,
            a * e2 + c * f2 + e, b * e2 + d * f2 + f)


def _apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def parse_transform(s: str | None) -> Matrix:
    m = IDENTITY
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", s or ""):
        v = [float(x) for x in re.findall(r"-?[\d.]+(?:e-?\d+)?", args)]
        if name == "matrix":
            t = tuple(v[:6])
        elif name == "translate":
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate":
            r = math.radians(v[0])
            t = (math.cos(r), math.sin(r), -math.sin(r), math.cos(r), 0, 0)
            if len(v) == 3:
                t = _mul((1, 0, 0, 1, v[1], v[2]), _mul(t, (1, 0, 0, 1, -v[1], -v[2])))
        else:
            raise ValueError(f"svg transform {name} not supported")
        m = _mul(m, t)
    return m


_TOKEN = re.compile(r"[MmLlHhVvCcSsQqZz]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def path_points(d: str, steps: int = 20) -> list[tuple[list[tuple[float, float]], bool]]:
    """Subpaths of ``d`` flattened to polylines: [(points, closed), ...]."""
    toks = _TOKEN.findall(d)
    out: list[tuple[list[tuple[float, float]], bool]] = []
    pts: list[tuple[float, float]] = []
    x = y = sx = sy = 0.0
    cmd = ""
    last_ctrl: tuple[float, float] | None = None
    i = 0

    def num() -> float:
        nonlocal i
        i += 1
        return float(toks[i - 1])

    def cubic(p0, p1, p2, p3):
        for k in range(1, steps + 1):
            t = k / steps
            u = 1 - t
            pts.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                        u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))

    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in "Zz":
                if pts:
                    out.append((pts, True))
                pts = []
                x, y = sx, sy
                last_ctrl = None
                continue
        rel = cmd.islower()
        c = cmd.upper()
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if c == "M":
            if pts:
                out.append((pts, False))
            x, y = ox + num(), oy + num()
            sx, sy = x, y
            pts = [(x, y)]
            cmd = "l" if rel else "L"             # further pairs are line-tos
            last_ctrl = None
        elif c == "L":
            x, y = ox + num(), oy + num()
            pts.append((x, y))
            last_ctrl = None
        elif c == "H":
            x = ox + num()
            pts.append((x, y))
            last_ctrl = None
        elif c == "V":
            y = (y if rel else 0.0) + num()
            pts.append((x, y))
            last_ctrl = None
        elif c == "C":
            p1 = (ox + num(), oy + num())
            p2 = (ox + num(), oy + num())
            p3 = (ox + num(), oy + num())
            cubic((x, y), p1, p2, p3)
            last_ctrl = p2
            x, y = p3
        elif c == "S":
            p1 = (2 * x - last_ctrl[0], 2 * y - last_ctrl[1]) if last_ctrl else (x, y)
            p2 = (ox + num(), oy + num())
            p3 = (ox + num(), oy + num())
            cubic((x, y), p1, p2, p3)
            last_ctrl = p2
            x, y = p3
        elif c == "Q":
            q = (ox + num(), oy + num())
            p3 = (ox + num(), oy + num())
            cubic((x, y), (x + 2 / 3 * (q[0] - x), y + 2 / 3 * (q[1] - y)),
                  (p3[0] + 2 / 3 * (q[0] - p3[0]), p3[1] + 2 / 3 * (q[1] - p3[1])), p3)
            last_ctrl = None
            x, y = p3
        else:
            raise ValueError(f"svg path command {cmd} not supported")
    if pts:
        out.append((pts, False))
    return out


def _rect_path(x: float, y: float, w: float, h: float, rx: float) -> str:
    rx = min(rx, w / 2, h / 2)
    k = 0.5523 * rx                                         # cubic approximation of a quarter circle
    return (f"M{x + rx} {y}H{x + w - rx}C{x + w - rx + k} {y} {x + w} {y + rx - k} {x + w} {y + rx}"
            f"V{y + h - rx}C{x + w} {y + h - rx + k} {x + w - rx + k} {y + h} {x + w - rx} {y + h}"
            f"H{x + rx}C{x + rx - k} {y + h} {x} {y + h - rx + k} {x} {y + h - rx}"
            f"V{y + rx}C{x} {y + rx - k} {x + rx - k} {y} {x + rx} {y}Z")


def _strip_ns(root: ET.Element) -> None:
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]


class _Raster:
    """One SVG drawn as a coverage mask (L, 0–255) at ``size`` px, plus per-shape colours."""

    def __init__(self, svg: str, w: int, h: int, color: tuple[int, int, int]) -> None:
        root = ET.fromstring(svg)  # nosec B314 — repo-owned SVG
        _strip_ns(root)
        vb = [float(v) for v in (root.get("viewBox") or f"0 0 {w} {h}").replace(",", " ").split()]
        self.W, self.H = w * SS, h * SS
        self.base = (self.W / vb[2], 0, 0, self.H / vb[3], -vb[0] * self.W / vb[2], -vb[1] * self.H / vb[3])
        self.color = color
        self.grads = {g.get("id"): g for g in root.iter("linearGradient")}
        self.rgb = Image.new("RGB", (self.W, self.H), color)
        self.alpha = Image.new("L", (self.W, self.H), 0)
        self._walk(root, self.base, 1.0)

    def _walk(self, el: ET.Element, m: Matrix, op: float) -> None:
        for ch in el:
            if ch.tag in ("defs", "clipPath", "linearGradient", "symbol", "title"):
                continue
            cm = _mul(m, parse_transform(ch.get("transform")))
            cop = op * float(ch.get("opacity", 1))
            if ch.tag == "g":
                self._walk(ch, cm, cop)
            elif ch.tag in ("path", "rect"):
                self._shape(ch, cm, cop)

    def _paint(self, value: str | None) -> tuple[tuple[int, int, int], str | None] | None:
        if value in (None, "none"):
            return None
        if value == "currentColor":
            return self.color, None
        if value.startswith("url(#"):
            g = self.grads[value[5:-1]]
            stop = g.find("stop")
            return _hex(stop.get("stop-color", "#000")) if stop is not None else self.color, value[5:-1]
        return _hex(value), None

    def _shape(self, el: ET.Element, m: Matrix, op: float) -> None:
        if el.tag == "rect":
            d = _rect_path(float(el.get("x", 0)), float(el.get("y", 0)), float(el.get("width")),
                           float(el.get("height")), float(el.get("rx", el.get("ry", 0))))
        else:
            d = el.get("d", "")
        subs = [([_apply(m, px, py) for px, py in pts], closed) for pts, closed in path_points(d)]
        sc = math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
        fill = self._paint(el.get("fill", "black" if el.tag == "rect" or el.get("stroke") is None else "none"))
        if fill:
            mask = Image.new("L", (self.W, self.H), 0)
            for pts, _closed in subs:
                if len(pts) > 2:
                    one = Image.new("L", mask.size, 0)
                    ImageDraw.Draw(one).polygon(pts, fill=255)
                    mask = ImageChops.difference(mask, one)          # even-odd: holes cut out
            if fill[1]:
                mask = ImageChops.multiply(mask, self._gradient(fill[1], m))
            self._add(mask, fill[0], op * float(el.get("fill-opacity", 1)))
        stroke = self._paint(el.get("stroke"))
        if stroke:
            w = float(el.get("stroke-width", 1)) * sc
            mask = Image.new("L", (self.W, self.H), 0)
            dr = ImageDraw.Draw(mask)
            round_cap = el.get("stroke-linecap") == "round"
            for pts, closed in subs:
                line = pts + [pts[0]] if closed else pts
                dr.line(line, fill=255, width=max(1, round(w)), joint="curve")
                if round_cap and not closed:
                    for px, py in (line[0], line[-1]):
                        dr.ellipse((px - w / 2, py - w / 2, px + w / 2, py + w / 2), fill=255)
            self._add(mask, stroke[0], op * float(el.get("stroke-opacity", 1)))

    def _gradient(self, gid: str, m: Matrix) -> Image.Image:
        """Opacity of a userSpaceOnUse linear gradient at every pixel (stops' stop-opacity)."""
        g = self.grads[gid]
        gm = _mul(m, parse_transform(g.get("gradientTransform")))
        x1, y1, x2, y2 = (float(g.get(k, 0)) for k in ("x1", "y1", "x2", "y2"))
        a, b, c, d, e, f = gm
        det = a * d - b * c
        ys, xs = np.mgrid[0:self.H, 0:self.W].astype(np.float64)
        lx = (d * (xs - e) - c * (ys - f)) / det
        ly = (-b * (xs - e) + a * (ys - f)) / det
        vx, vy = x2 - x1, y2 - y1
        t = np.clip(((lx - x1) * vx + (ly - y1) * vy) / (vx * vx + vy * vy), 0, 1)
        stops = [(float(s.get("offset", 0)), float(s.get("stop-opacity", 1))) for s in g.findall("stop")]
        offs, ops = zip(*stops) if stops else ((0.0, 1.0), (1.0, 1.0))
        return Image.fromarray(np.round(np.interp(t, offs, ops) * 255).astype(np.uint8), "L")

    def _add(self, mask: Image.Image, color: tuple[int, int, int], op: float) -> None:
        if op < 1:
            mask = mask.point(lambda v: round(v * op))
        if color != self.color:                       # colour where the shape is; coverage stays in alpha
            self.rgb.paste(Image.new("RGB", mask.size, color), (0, 0), mask.point(lambda v: 255 if v else 0))
        # coverage of «this over what is there»: a + b·(1 − a)
        inv = ImageChops.invert(mask)
        self.alpha = ImageChops.add(mask, ImageChops.multiply(self.alpha, inv))

    def image(self, w: int, h: int) -> Image.Image:
        im = self.rgb.copy()
        im.putalpha(self.alpha)
        return im.resize((w, h), Image.LANCZOS)


_NAMED = {"white": "ffffff", "black": "000000"}


def _hex(v: str) -> tuple[int, int, int]:
    v = v.strip().lower()
    v = _NAMED.get(v, v).lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


@lru_cache(maxsize=1)
def _sprites() -> dict[str, dict]:
    return json.loads((ASSETS / "binsprites.json").read_text())


def sprite_svg(name: str) -> str:
    d = _sprites()[f"trade-ui-{name}"]
    return f'<svg viewBox="{d["vb"]}">{d["html"]}</svg>'


@lru_cache(maxsize=256)
def render(svg: str, w: int, h: int, color: tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    """``svg`` at w×h px as RGBA; ``currentColor`` becomes ``color``."""
    return _Raster(svg, w, h, color).image(w, h)


def sprite(name: str, px: int, color: tuple[int, int, int]) -> Image.Image:
    return render(sprite_svg(name), px, px, color)


def leaf(w: int, h: int) -> Image.Image:
    """The Binodex mark (two mint capsules), at w×h px."""
    return render((ASSETS / "binui" / "leaf.svg").read_text(), w, h)
