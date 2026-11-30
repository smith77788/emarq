"""Post-process onboarding renders (DESIGN-SPEC 12.8): dissolve the left text zone and the close-button corner
into #0B0E13, then save WebP q82 for the Mini App.

usage: python onb_post.py <render_dir> <out_dir>   (expects full1.png … full11.png)
"""
import sys
from pathlib import Path

from PIL import Image

BG = (11, 14, 19)


def fade(img: Image.Image) -> Image.Image:
    w, h = img.size
    bg = Image.new("RGB", (w, h), BG)
    mask = Image.new("L", (w, h), 0)
    px = mask.load()
    x_full, x_zero = int(w * 0.30), int(w * 0.50)    # text zone opaque to 30%, clear by 50%
    for x in range(w):
        a = 255 if x <= x_full else max(0, int(255 * (x_zero - x) / (x_zero - x_full))) if x < x_zero else 0
        for y in range(h):
            px[x, y] = a
    # close button corner: x 0.88..1, y 0..0.16, soft edge
    cx0, cy1 = int(w * 0.86), int(h * 0.18)
    for x in range(cx0, w):
        ax = min(1.0, (x - cx0) / (w * 0.04))
        for y in range(0, cy1):
            ay = min(1.0, (cy1 - y) / (h * 0.06))
            px[x, y] = max(px[x, y], int(200 * ax * ay))
    return Image.composite(bg, img.convert("RGB"), mask)


def main() -> None:
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for k in range(1, 12):
        img = fade(Image.open(src / f"full{k}.png"))
        img.save(out / f"onboarding-{k:02d}.webp", "WEBP", quality=82, method=6)
        print("wrote", out / f"onboarding-{k:02d}.webp")


if __name__ == "__main__":
    main()
