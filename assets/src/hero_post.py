"""Finish a hero3d.py render: soft bloom, fades into the UI background, resize and export.

usage: python hero_post.py <in.png> <out.(jpg|webp|png)> <W> <H> <bg-hex>
           [--top F] [--bottom F] [--left A,B] [--right F] [--bloom K] [--quality Q] [--alpha]

--top/--bottom/--right F: that share of the frame dissolves into bg (smoothstep).
--left A,B: fully bg up to A, clear from B (text safe zone, DESIGN-SPEC §12.3).
"""
import argparse

import numpy as np
from PIL import Image, ImageFilter

ap = argparse.ArgumentParser()
ap.add_argument("src")
ap.add_argument("out")
ap.add_argument("w", type=int)
ap.add_argument("h", type=int)
ap.add_argument("bg")
ap.add_argument("--top", type=float, default=0.0)
ap.add_argument("--bottom", type=float, default=0.0)
ap.add_argument("--right", type=float, default=0.0)
ap.add_argument("--left", default="")
ap.add_argument("--bloom", type=float, default=0.35)
ap.add_argument("--quality", type=int, default=90)
ap.add_argument("--mono", default="", help="LO,HI hex: map luminance onto this ramp (backdrop)")
ap.add_argument("--edge-bg", action="store_true", help="snap outer 2%% rows to the exact bg colour")
a = ap.parse_args()

im = Image.open(a.src).convert("RGB")
if im.size != (a.w, a.h):
    im = im.resize((a.w, a.h), Image.LANCZOS)
x = np.asarray(im).astype(np.float32) / 255.0

if a.bloom > 0:
    lum = x @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    hi = np.clip((lum - 0.55) / 0.45, 0, 1)[..., None] * x
    hi_im = Image.fromarray((hi * 255).astype(np.uint8))
    r = max(2, int(a.w * 0.012))
    b1 = np.asarray(hi_im.filter(ImageFilter.GaussianBlur(r))).astype(np.float32) / 255
    b2 = np.asarray(hi_im.filter(ImageFilter.GaussianBlur(r * 4))).astype(np.float32) / 255
    glow = (b1 * 0.6 + b2 * 0.4) * a.bloom
    x = 1 - (1 - x) * (1 - glow)  # screen

if a.mono:
    lo, hi = ([int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)] for h in a.mono.split(","))
    lum = x @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    lum = lum / max(1e-6, float(np.percentile(lum, 99.7)))
    lum = np.clip(lum, 0, 1)[..., None]
    x = np.array(lo, np.float32) + (np.array(hi, np.float32) - np.array(lo, np.float32)) * lum

bg = np.array([int(a.bg.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)], np.float32)


def smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


H, W = x.shape[:2]
keep = np.ones((H, W), np.float32)
ys = (np.arange(H) + 0.5) / H
xs = (np.arange(W) + 0.5) / W
if a.top:
    keep *= smooth(ys / a.top)[:, None]
if a.bottom:
    keep *= smooth((1 - ys) / a.bottom)[:, None]
if a.right:
    keep *= smooth((1 - xs) / a.right)[None, :]
if a.left:
    l0, l1 = (float(v) for v in a.left.split(","))
    keep *= smooth((xs - l0) / (l1 - l0))[None, :]
x = x * keep[..., None] + bg * (1 - keep[..., None])
if a.edge_bg:
    n = max(1, int(H * 0.02))
    x[:n] = bg
    x[-n:] = bg

out = Image.fromarray((np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8))
ext = a.out.rsplit(".", 1)[-1].lower()
if ext in ("jpg", "jpeg"):
    out.save(a.out, quality=a.quality, subsampling=0, optimize=True)
elif ext == "webp":
    out.save(a.out, quality=a.quality, method=6)
else:
    out.save(a.out, optimize=True)
print("wrote", a.out, out.size)
