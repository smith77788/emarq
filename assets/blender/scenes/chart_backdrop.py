"""Terminal chart backdrop (DESIGN-SPEC 12.2 №1, 12.5): bull (left) and bear (right) facing
the centre, monochrome blue-graphite low-poly sculptures lit only by a cold rim light.

The middle 40–60 % stays empty for the candles. Brightness is clamped to ≤ #4A5060 and the
top 120 px / bottom 80 px dissolve into --bg #242A3A.
"""
import math

import numpy as np
from PIL import Image

import common as C
import post
import props as P

W, H = 1152, 1230
BG = "#242A3A"


def _finish(im):
    """Map the sculptures' own shading onto a narrow blue-graphite range: background stays
    exactly --bg, the brightest rim reaches #4A5060 at most."""
    a = np.asarray(im.convert("RGBA"), dtype=np.float32) / 255.0
    alpha = a[..., 3:4]
    lum = (0.3 * a[..., 0] + 0.59 * a[..., 1] + 0.11 * a[..., 2])[..., None]
    lo, hi = post._hex(BG), post._hex("#4A5060")
    body = post._hex("#1E2331")  # unlit sculpture sits a touch darker than --bg
    t = np.clip(lum / 0.45, 0, 1) ** 0.8
    shaded = body + (hi - body) * t
    out = lo * (1 - alpha) + shaded * alpha
    img = Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8))
    img = post.fade(img, BG, top=(0.0, 120 / H), bottom=(0.0, 80 / H))
    img = post.grain(img, 0.006)
    cap = (hi * 255).astype(np.uint8)
    return Image.fromarray(np.minimum(np.asarray(img), cap))


OUTPUTS = {"webapp/static/img/chart-backdrop.webp": _finish}


def build(preview: bool) -> None:
    s = 2 if preview else 1
    C.reset(W // s, H // s, samples=48 if preview else 192, transparent=True)
    mat = C.dark_plastic("Sculpt")
    bull = P.bull_head(mat)
    bull.location = (-1.25, 0, 1.15)
    bull.rotation_euler = (0, 0, math.radians(-28))
    bear = P.bear_head(mat)
    bear.location = (1.3, 0, 1.05)
    bear.rotation_euler = (0, 0, math.radians(28))
    C.camera((0, -6.2, 1.5), (0, 0, 1.45), 50.0)
    # cold rim light from behind only, plus a whisper of front fill so facets read
    C.area_light("RimL", (-3.0, 3.5, 2.6), (-1.5, 0, 1.0), "#9DB7FF", 500, 1.5, 3.0)
    C.area_light("RimR", (3.0, 3.5, 2.6), (1.5, 0, 1.0), "#9DB7FF", 500, 1.5, 3.0)
    C.area_light("Fill", (0, -6.0, 3.0), (0, 0, 1.0), "#9DB7FF", 60, 4.0)
