"""Conservative visual confirmation of the owner's BinoDex emoji artwork.

The reference silhouettes are derived only from the individual green pack
icons in the owner's 30 Dec 2026 screenshot, not the conversation or other
pixels. They are shape signatures, not image assets or Telegram ids.
"""
from __future__ import annotations

from io import BytesIO

from PIL import Image

_SIZE = 24
_MAX_BYTES = 256 * 1024

# Aspect ratio × 100; each hex row is one 24-pixel binary silhouette.
REFERENCE = {
    "check": (128, "1800003c00003e0000670000c38000c1c000e0c00070600838301c1c383c0c1c66060cc607078303838301c30600e00c006018003038003870001c60000cc00007c0000380000300"),
    "chart": (140, "700000f8e000fdf000ffb800ff1800ff9c007f8c007fc6003fe7003fe3001f33800e39c00018c0001ce0000c6400067f00073f0003130003830001c30000c70000ee00007c000038"),
    "speaker": (117, "0000e00000f0000198000798000e8c0018ac0070bc00e0f40180d60700d60e005a38005af0007b80006b80002f80002fc00031c00011c000197ffffb39ffff00d306007e00003c00"),
    "star": (104, "003c00003c00006c0000660000660000c30000c3003f83fcff81ffc00003c0000360380e383ffc1c3ff80e1f000607c00600e00400600c00300c3c300c7e300de7b00f81f00e00f0"),
    "dollar": (72, "007e00006e0007c7c03f83f070003c60000e30000630fc031ffc031ffc031f0007780006e0001cc001f8c03ff8c07ffcc03f06e000067000033c00070fc3fe03c7f0006e00007e00"),
    "link": (96, "1fc0003fe000707000e23800cf9c00cfce00dce600cee600c7e60067ffc073bff039de781fce1c0fe78e03f3e7007ff3007f7300773b0033f30039f3001c67000e0e0007fc0001f8"),
    "bell": (95, "003e00003f0000ff8003e3e00700700e00300c001818001818000c18000c18000c18000c30000c30000c37000c6787fec0007fc00003c00003ff00037fffff07fffc03f80001f000"),
    "exclamation": (45, "07fffc07ffff0f000f0f000f0e001f0e001e0e003c1e003c1e00781e00f01e00f01c01e01c01e01c03c01c03c01fff8007fe001ffc007e7e00f00f00e00700f00f007ffe001ff800"),
    "question": (69, "07ff001fffe07c00f8f0001ce0000ec03c07c07f0fc07fffe073fc707be0383800181c001c1c001c1c001ffc000ffc0003f8000ff0001c38003818003818003838001ff8000fe000"),
    "rocket": (105, "0e000007fc0003f800003000700000f00000f80000fe0000ff0000ff80003fe0001ff8000ffc0007fc0003e80000c0000000700000780001bc0001fc0001fe00007e00000f000003"),
    "check_badge": (100, "001f000733000fe1801800f818007c180006180006300006e1800481c00c80e006c07083e03981601f81300e0320040760000c6000182000183e00180303180187f000cc4000f800"),
    "shield": (103, "ffffff800001800001800001800001803801803c03807803807803c03003c00002c00002400e02401e02401e02603c06201c063000041c000407c00c0060180030f0001b80000e00"),
}


def _shape(data: bytes) -> tuple[int, frozenset[tuple[int, int]]] | None:
    if not data or len(data) > _MAX_BYTES:
        return None
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in {"PNG", "WEBP", "JPEG"} or max(image.size) > 512:
                return None
            rgba = image.convert("RGBA")
        mask = Image.new("L", rgba.size)
        mask.putdata([255 if a >= 64 and g >= 110 and g - r >= 22 and g - b >= 8 else 0
                      for r, g, b, a in rgba.get_flattened_data()])
        bounds = mask.getbbox()
        if bounds is None:
            return None
        cropped = mask.crop(bounds)
        if min(cropped.size) < 8:
            return None
        aspect = round(cropped.width * 100 / cropped.height)
        scaled = list(cropped.resize((_SIZE, _SIZE), Image.Resampling.BILINEAR).get_flattened_data())
        pixels = frozenset((i % _SIZE, i // _SIZE) for i, value in enumerate(scaled) if value > 55)
        return (aspect, pixels) if len(pixels) >= 30 else None
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _reference_points(rows: str) -> frozenset[tuple[int, int]]:
    return frozenset((x, y) for y in range(_SIZE) for x in range(_SIZE)
                     if int(rows[y * 6:y * 6 + 6], 16) & (1 << x))


def _overlap(left, right) -> int:
    # Pixels were already tight-cropped. A one-pixel tolerance accommodates
    # screenshot resampling and anti-aliasing, not unrelated icon shapes.
    best = 0
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            shifted = {(x + dx, y + dy) for x, y in left}
            score = 1000 * len(shifted & right) // len(shifted | right)
            best = max(best, score)
    return best


def confirmed_visual(data: bytes, expected: str) -> bool:
    """A thumbnail must look like the requested icon, distinctly from other refs."""
    shape = _shape(data)
    if shape is None or expected not in REFERENCE:
        return False
    aspect, pixels = shape
    scores = {}
    for name, (ratio, rows) in REFERENCE.items():
        if not 80 * ratio <= 100 * aspect <= 125 * ratio:
            continue
        scores[name] = _overlap(pixels, _reference_points(rows))
    score = scores.get(expected, 0)
    second = max((v for name, v in scores.items() if name != expected), default=0)
    return score >= 660 and score - second >= 100
