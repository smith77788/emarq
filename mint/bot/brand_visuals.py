"""Conservative visual confirmation of the owner's BinoDex emoji artwork.

Reference silhouettes are derived from individual green pack icons in the
owner's screenshot or from the corresponding verified Telegram thumbnail.
They are shape signatures, not image assets or Telegram ids.
"""
from __future__ import annotations

from io import BytesIO

from PIL import Image

_SIZE = 24
_MAX_BYTES = 256 * 1024

# Aspect ratio × 100; each hex row is one 24-pixel binary silhouette.
REFERENCE = {
    "check": (128, "1800003c00003e0000670000c38000c1c000e0c00070600838301c1c383c0c1c66060cc607078303838301c30600e00c006018003038003870001c60000cc00007c0000380000300"),
    "chart": (114, "f00000f80000d80000dc0000ec00006600003600003300001b00001d81000dc7c006cfc0067c600379600327b0018f9801dcd800f0ec00606e00003700003300001b00000f00000f"),
    "speaker": (119, "0000f00000f80001880007ac000fb40039b60071b601c1be0381ba0e01bb3c00bbf000bbc000bf8000fd8000dd80005dc0005dc0006d7f006d7fff3301fff301963e00fc04007800"),
    "star": (104, "003c00003c00006c0000660000660000c30000c3003f83fcff81ffc00003c0000360380e383ffc1c3ff80e1f000607c00600e00400600c00300c3c300c7e300de7b00f81f00e00f0"),
    "dollar": (72, "007e00006e0007c7c03f83f070003c60000e30000630fc031ffc031ffc031f0007780006e0001cc001f8c03ff8c07ffcc03f06e000067000033c00070fc3fe03c7f0006e00007e00"),
    "link": (96, "1fc0003fe000707000e23800cf9c00cfce00dce600cee600c7e60067ffc073bff039de781fce1c0fe78e03f3e7007ff3007f7300773b0033f30039f3001c67000e0e0007fc0001f8"),
    "bell": (92, "003c00007e0001ff800781e00e00700c003018001818001818001810000830000c30000c30000c30000c778ffee707ffc00003c00003ffffffffffff01c38000c30000ff00007e00"),
    "exclamation": (35, "fffffffffffff0000ff0000ff0000ff8001f78001e78001e7c001e3c003e3c003c3c003c3c003c3e007c1ffff80ffff001ff800ffff03f01fc7c003c7c003c3e007c1ffff807ffe0"),
    "question": (69, "03ffc01ffff07c007c70001ee00007c01e0fc07f3ec063f8e071c0703800381c001c0e000e070007070003ff0003ff0000fc0001fe0003870007030007038003030003ff0001fe00"),
    "rocket": (100, "0040000040000800000ffc0007f80003f000300000780000f80000fe0000ff0000ffe0003fe0001ff8000ffe0007f40001e8000060700000780000bc0000fc0000fe00007f000007"),
    "check_badge": (100, "001f000733000fe1801800f818007c180006180006300006e1800481c00c80e006c07083e03981601f81300e0320040760000c6000182000183e00180303180187f000cc4000f800"),
    "shield": (97, "ffffff800001800001800001800001801801803c01807c01807801807001800001800001800001800e01801e01803c01c01c03c0000340000630000c1c00180700e001c780007c00"),
    "medal": (73, "04d5a002dba0026b400167400176c000b68000ff0007ffe03f1c78780006e00003e03c01c03c01c07801c03801c00001c00001c00e01c01f01e01e01e01c03f0000238000c1ffff8"),
    "compass": (91, "0003e00001e0007fe001fbe00381b806031c4c030e780f06f81e03ff1e03f7fe03307c01300c01300703100f03180e031c0e060c060e07061c03837801ffe0003f800007c00007c0"),
    "globe": (102, "03e0000e60001860003867807cc7e04e8798cec7cc876bc483f9e283e8f3f3e4f91e06790c067d0f3fdf1f679f1fc78f0b87c70983e30dc17206c37603e63c01f61800f670003fc0"),
    "key": (112, "0007f0000c3800180c0031840021c20063830043830040030040030040c30041c30061c700f1cf01981e037ffc06fff80cf3f01be00037c000478000ce00009e0000fc0000f80000"),
    "window": (111, "3ffffc7ffffedcc003dde003dde003dcc003ffffffffffffc00003c00003c7ffe3c7ffe3c00003c00003c7ffe3c7ffe3c00003c00003c7ffe3c00003c00003c000037ffffe3ffffc"),
    "bolt": (84, "7ffe003ffe001c07000e03800701c00380c001c06000e07000f038fff81cfff00c38000e1c0fff0f1fff038e0001e60000f700003b80001f800007c00003e00001e00000f0000030"),
    "unlocked": (77, "1ff800300c00c7c6008c6300883100881100881f80cc0f00c403e0447f307fc018603808c07808c0780c7870047800063803862807823807831007bf101fe71bf01e0e07f00ffe00"),
    "fire": (92, "0003e0000fe00038c00070c000c0c000c0c00180c00f0c601f3c30327e1862fe0c61ff86c1ffc6c3ffc383e7e383e3e183c3e18181e1c181c3c003c360030670000c3c3ef80fffe0"),
    "flag": (98, "0000fc0001fe000387000703000e03001c03c03803f1f003ffe003ff00036000037000033800031c01f30e07ff07ff1f03fc0f00200f00000f00000f00000f00000f00000f000007"),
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
