"""Post-process a raw Cycles render into a finished card background.

Only operations a photographer would do on the render itself: bloom from the
render's own highlights, a fade of the text zone into the card background, a
vignette into the same colour so there is no seam with the UI, and resizing.
Nothing is drawn here.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter


def _hex(h: str) -> np.ndarray:
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32) / 255.0


def bloom(img: Image.Image, threshold: float = 0.72, radius: float = 0.018, amount: float = 0.55) -> Image.Image:
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    lum = a.max(axis=2, keepdims=True)
    hi = np.clip((lum - threshold) / (1 - threshold), 0, 1) * a
    hi_img = Image.fromarray((hi * 255).astype(np.uint8))
    r = max(2, int(img.width * radius))
    b1 = np.asarray(hi_img.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32) / 255.0
    b2 = np.asarray(hi_img.filter(ImageFilter.GaussianBlur(r * 4)), dtype=np.float32) / 255.0
    out = 1 - (1 - a) * (1 - np.clip((b1 * 0.6 + b2 * 0.6) * amount, 0, 1))  # screen
    return Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8))


def fade(img: Image.Image, bg: str, *, left: tuple[float, float] | None = None,
         bottom: tuple[float, float] | None = None, top: tuple[float, float] | None = None,
         right: tuple[float, float] | None = None, vignette: float = 0.0) -> Image.Image:
    """Blend edges into ``bg``. Each side is (start, end) as a fraction of the
    size: fully ``bg`` at ``start``, untouched from ``end`` inwards."""
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    h, w, _ = a.shape
    x = np.linspace(0, 1, w)[None, :]
    y = np.linspace(0, 1, h)[:, None]
    keep = np.ones((h, w), dtype=np.float32)

    def ramp(t, s, e):
        return np.clip((t - s) / max(e - s, 1e-6), 0, 1) ** 1.6

    if left:
        keep *= ramp(x, *left)
    if right:
        keep *= ramp(1 - x, *right)
    if top:
        keep *= ramp(y, *top)
    if bottom:
        keep *= ramp(1 - y, *bottom)
    if vignette:
        d = np.sqrt(((x - 0.62) / 0.75) ** 2 + ((y - 0.5) / 0.75) ** 2)
        keep *= np.clip(1 - vignette * np.clip(d - 0.45, 0, 1) * 2.2, 0, 1)
    c = _hex(bg)[None, None, :]
    out = a * keep[..., None] + c * (1 - keep[..., None])
    return Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8))


def grain(img: Image.Image, amount: float = 0.012, seed: int = 7) -> Image.Image:
    """Very fine luminance noise so the dark gradients do not band in JPEG."""
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    n = np.random.default_rng(seed).normal(0, amount, a.shape[:2])[..., None]
    return Image.fromarray((np.clip(a + n, 0, 1) * 255).astype(np.uint8))


def over(img: Image.Image, bg: str) -> Image.Image:
    """Composite a transparent-film render over the solid card background."""
    if img.mode != "RGBA":
        return img.convert("RGB")
    base = Image.new("RGBA", img.size, tuple(int(v * 255) for v in _hex(bg)) + (255,))
    return Image.alpha_composite(base, img).convert("RGB")


def card(img: Image.Image, bg: str = "#0B0E13", *, left=(0.0, 0.55), top=(0.0, 0.08),
         bottom=(0.0, 0.08), right=None, bloom_amount: float = 0.5, size=None) -> Image.Image:
    """Standard finish for bot banners (DESIGN-SPEC 12.3/12.4)."""
    out = over(img, bg)
    out = bloom(out, amount=bloom_amount)
    out = fade(out, bg, left=left, top=top, bottom=bottom, right=right)
    if size and out.size != tuple(size):
        out = out.resize(size, Image.LANCZOS)
    return grain(out)
