"""Fresh BinoDex App banners for channel and bot posts: every seed gives a new composition.

Modelled on the owner's reference banner (BinoDex «Forex copy trading is here», 27.12): the BinoDex
logo top left, one large headline with the last words in italic brand green, and dark glass cards
in perspective, each lit from behind by its own coloured light. Drawn at twice the size and scaled
down, so edges stay smooth.

Everything that can vary comes from ``random.Random(seed)``: base tone, light colours and beams,
layout, card tilt and size, avatars (the app's own 3D avatars, webapp/static/img), names, pairs and
chart lines. A slot's seed comes from its time, so every post in years of daily posting gets its own
banner while the preview and the published post (same seed) are the same picture.

The cards are illustrations of the app's sections. They carry no balances, profits, win rates or
trade counts: nothing on a banner reads as a result.
"""
from __future__ import annotations

from functools import lru_cache
from io import BytesIO
import math
from pathlib import Path
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from bot.editor.campaign_posts import _font, headline_font

S = 2                      # cards are drawn at twice the size and scaled down onto the banner
W, H = 1280, 720
MINT = (128, 246, 188)
WHITE = (244, 247, 250)
MUTED = (158, 166, 182)
BASES = ((13, 16, 23), (12, 14, 22), (15, 15, 24), (11, 16, 21), (14, 16, 26))
LIGHTS = {"purple": (150, 70, 255), "mint": (60, 220, 160), "blue": (60, 120, 255), "cyan": (40, 200, 230),
          "pink": (230, 80, 190), "violet": (110, 90, 255)}
UP, DOWN = (52, 211, 153), (244, 96, 110)
AVATARS = Path(__file__).resolve().parents[3] / "webapp" / "static" / "img"
AVATAR_BG = ((150, 70, 255), (250, 204, 21), (96, 165, 250), (52, 211, 153), (244, 114, 182), (251, 146, 60))
NAMES = ("Nova", "Atlas", "Orion", "Vega", "Lynx", "Echo", "Kai", "Zen", "Rhea", "Milo", "Axel", "Iris",
         "Leo", "Luna", "Max", "Sky", "Rex", "Ada", "Finn", "Mia")
TIERS = ("Diamond", "Pro", "Expert", "Master", "Elite", "Gold")
PAIRS = {"forex": ("EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD", "EUR/GBP", "USD/CHF"),
         "futures": ("BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT"),
         "options": ("EUR/USD", "BTC/USD", "GBP/JPY", "ETH/USD"),
         "predict": ("Event market",), None: ("EUR/USD", "BTC/USD", "GBP/JPY", "ETH/USD", "USD/JPY")}
SIDES = {"forex": ("Buy", "Sell"), "futures": ("Long", "Short"), "options": ("Up", "Down"), "predict": ("Yes", "No"),
         None: ("Up", "Down")}
MODE_NAMES = {"forex": "Forex", "futures": "Futures", "options": "Options", "predict": "Predictions"}


def s(value):
    return int(round(value * S))


def _font_s(size, weight="Medium"):
    return _font(s(size), weight)


def _over(image, layer, pos=(0, 0)):
    image.paste(layer, tuple(map(int, pos)), layer)


def _soft(size, draw_fn, blur, scale=4):
    """A blurred light mask drawn at a quarter size (cheap, and soft anyway)."""
    small = Image.new("L", (size[0] // scale, size[1] // scale), 0)
    draw_fn(ImageDraw.Draw(small), scale)
    return small.filter(ImageFilter.GaussianBlur(blur / scale)).resize(size, Image.Resampling.BICUBIC)


# ── background ────────────────────────────────────────────────────────────────

def _background(rng, lights):
    base = rng.choice(BASES)
    image = Image.new("RGB", (W, H), base)
    # Slightly lighter centre, darker corners.
    vignette = _soft((W, H), lambda d, q: d.ellipse((W * .1 / q, -H * .3 / q, W * .9 / q, H * 1.1 / q), fill=255), 260)
    image.paste(tuple(min(255, c + 9) for c in base), (0, 0, W, H), vignette.point(lambda v: int(v * .6)))
    # Diagonal light beams behind the cards, in the cards' colours.
    for color, cx in lights:
        for _ in range(rng.randint(1, 2)):
            angle = rng.uniform(18, 42) * rng.choice((-1, 1))
            length, width = rng.uniform(.9, 1.4) * H, rng.uniform(.08, .16) * W
            x, y = cx + rng.uniform(-.06, .06) * W, H * rng.uniform(.55, .8)

            def beam(d, q, x=x, y=y, length=length, width=width, angle=angle):
                rad = math.radians(angle)
                dx, dy = math.sin(rad) * length / 2, math.cos(rad) * length / 2
                px, py = math.cos(rad) * width / 2, -math.sin(rad) * width / 2
                d.polygon([((x - dx - px) / q, (y - dy - py) / q), ((x - dx + px) / q, (y - dy + py) / q),
                           ((x + dx + px) / q, (y + dy + py) / q), ((x + dx - px) / q, (y + dy - py) / q)], fill=255)
            strength = rng.uniform(.22, .38)
            mask = _soft((W, H), beam, rng.uniform(70, 110)).point(lambda v, k=strength: int(v * k))
            image.paste(color, (0, 0, W, H), mask)
    # Fine grain keeps large dark areas from banding. It comes from the seed too (effect_noise does not),
    # so the published post is the exact picture the owner previewed.
    small = Image.frombytes("L", (W // 2, H // 2), rng.randbytes(W // 2 * H // 2))
    grain = small.resize((W, H), Image.Resampling.NEAREST).point(lambda v: 128 + (v - 128) // 22)
    return ImageChops.add(image, Image.merge("RGB", (grain,) * 3), 1, -128)


def _logo(image, x, y, size=30):
    """BinoDex mark (two capsules, assets/binui/logo.svg) and the wordmark."""
    unit = size / 36
    mark = Image.new("RGBA", (int(unit * 60), int(unit * 60)), (0, 0, 0, 0))
    for dx, dy, length in ((0, 0, 27), (unit * 11, unit * 8, 20)):
        bar = Image.new("RGBA", (int(unit * 9), int(unit * length)), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar)
        for row in range(bar.height):
            bd.line((0, row, bar.width, row), fill=(*MINT, int(255 * (1 - row / bar.height) ** .9)))
        clip = Image.new("L", bar.size, 0)
        ImageDraw.Draw(clip).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), radius=int(unit * 4.5), fill=255)
        bar.putalpha(ImageChops.multiply(bar.getchannel("A"), clip))
        bar = bar.rotate(28, expand=True, resample=Image.Resampling.BICUBIC)
        mark.alpha_composite(bar, (int(unit * 8 + dx), int(unit * 6 + dy)))
    _over(image, mark, (x - int(unit * 10), y - int(unit * 12)))
    ImageDraw.Draw(image).text((x + int(unit * 36), y + int(unit * 18)), "BinoDex",
                               font=_font(int(size * .78), "SemiBold"), fill=WHITE, anchor="lm")


def _headline(image, campaign, box, align):
    x0, y0, x1 = box
    draw = ImageDraw.Draw(image)
    main = (campaign.headline or "").strip()
    accent = (campaign.highlight or "").strip()
    if accent == main or campaign.expires:
        accent = ""
    width = x1 - x0
    size = 76
    while True:
        regular = headline_font(size, "Medium", campaign.language)
        italic = headline_font(size, "BoldItalic", campaign.language)
        if accent and draw.textlength(main + " ", font=regular) + draw.textlength(accent, font=italic) <= width:
            lines = [[(main + " ", regular, WHITE), (accent, italic, MINT)]]
        else:
            lines = [[(main, regular, WHITE)]] + ([[(accent, italic, MINT)]] if accent else [])
        widest = max(sum(draw.textlength(t, font=f) for t, f, _ in line) for line in lines)
        if widest <= width or size <= 40:
            break
        size -= 4
    y = y0
    for line in lines:
        total = sum(draw.textlength(t, font=f) for t, f, _ in line)
        x = x0 + (width - total) / 2 if align == "center" else x0
        for text, font, color in line:
            draw.text((x, y), text, font=font, fill=color, anchor="lt")
            x += draw.textlength(text, font=font)
        y += int(size * 1.06)
    return y


# ── cards ─────────────────────────────────────────────────────────────────────

def _card(w, h, light, *, radius=26):
    """A dark glass card on its own layer, with room around it for the shadow."""
    pad = s(60)
    layer = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    r = s(radius)
    shadow = Image.new("L", layer.size, 0)
    ImageDraw.Draw(shadow).rounded_rectangle((pad, pad + s(18), pad + w, pad + h + s(18)), radius=r, fill=170)
    black = Image.new("RGBA", layer.size, (0, 0, 0, 255))
    black.putalpha(shadow.filter(ImageFilter.GaussianBlur(s(22))))
    layer.alpha_composite(black)
    top = tuple(min(255, int(c * .10 + b)) for c, b in zip(light, (30, 33, 44)))
    bottom = tuple(min(255, int(c * .05 + b)) for c, b in zip(light, (19, 21, 30)))
    gradient = Image.linear_gradient("L").resize((w, h))
    body = Image.composite(Image.new("RGBA", (w, h), (*bottom, 242)), Image.new("RGBA", (w, h), (*top, 242)), gradient)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=255)
    body.putalpha(ImageChops.multiply(body.getchannel("A"), mask))
    layer.alpha_composite(body, (pad, pad))
    edge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, outline=(255, 255, 255, 60), width=s(1.5))
    fade = Image.linear_gradient("L").resize((w, h)).point(lambda v: 255 - int(v * .7))
    edge.putalpha(ImageChops.multiply(edge.getchannel("A"), fade))
    layer.alpha_composite(edge, (pad, pad))
    return layer, pad


def _solve(matrix, vector):
    n = len(vector)
    rows = [list(map(float, row)) + [float(v)] for row, v in zip(matrix, vector)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(n):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[col])]
    return [rows[i][n] / rows[i][i] for i in range(n)]


def _perspective(layer, yaw):
    """Turn a card around its vertical axis: ``yaw`` > 0 pushes the right edge back."""
    if abs(yaw) < .5:
        return layer
    w, h = layer.size
    shrink = h * math.sin(math.radians(abs(yaw))) * .35
    narrow = w * (1 - math.cos(math.radians(abs(yaw)))) * 1.6
    if yaw > 0:
        dest = [(0, 0), (w - narrow, shrink), (w - narrow, h - shrink), (0, h)]
    else:
        dest = [(narrow, shrink), (w, 0), (w, h), (narrow, h - shrink)]
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    matrix, vector = [], []
    for (x, y), (u, v) in zip(dest, src):
        matrix.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        vector.append(u)
        matrix.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        vector.append(v)
    return layer.transform((w, h), Image.Transform.PERSPECTIVE, _solve(matrix, vector), Image.Resampling.BICUBIC)


def _glow(image, center, size, light, strength):
    cx, cy = center
    w, h = size
    mask = _soft((W, H), lambda d, q: d.rounded_rectangle(((cx - w * .55) / q, (cy - h * .5) / q, (cx + w * .55) / q,
                                                           (cy + h * .62) / q), radius=40 / q, fill=255), 70)
    image.paste(light, (0, 0, W, H), mask.point(lambda v: int(v * strength)))


@lru_cache(maxsize=32)
def _avatar_picture(index, size):
    path = AVATARS / f"avatar-{index:02d}.webp"
    if not path.exists():
        return None
    with Image.open(path) as source:
        picture = source.convert("RGBA")
    return picture.resize((size, size), Image.Resampling.LANCZOS)


def _avatar(layer, center, radius, rng):
    cx, cy = center
    d = radius * 2
    disc = Image.new("RGBA", (d, d), (*rng.choice(AVATAR_BG), 255))
    shade = Image.new("RGBA", (d, d), (0, 0, 0, 255))
    shade.putalpha(Image.linear_gradient("L").resize((d, d)).point(lambda v: int(v * .35)))
    disc.alpha_composite(shade)
    picture = _avatar_picture(rng.randint(1, 24), int(d * 1.15))
    if picture is not None:
        disc.alpha_composite(picture, (-(picture.width - d) // 2, -(picture.height - d) // 2 + int(d * .04)))
    clip = Image.new("L", (d, d), 0)
    ImageDraw.Draw(clip).ellipse((0, 0, d - 1, d - 1), fill=255)
    disc.putalpha(clip)
    layer.alpha_composite(disc, (int(cx - radius), int(cy - radius)))


def _pill(draw, box, text, fill, color=(8, 20, 16), size=18, weight="SemiBold"):
    draw.rounded_rectangle(box, radius=(box[3] - box[1]) // 2, fill=fill)
    draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + s(1)), text, font=_font_s(size, weight), fill=color,
              anchor="mm")


def _line_chart(layer, box, rng, color, *, fill=True, points=40, width=3):
    x0, y0, x1, y1 = box
    value, values, trend = .5, [], rng.uniform(-.004, .012)
    for _ in range(points):
        value = min(.95, max(.05, value + trend + rng.gauss(0, .045)))
        values.append(value)
    lo, hi = min(values), max(values)
    pts = [(x0 + (x1 - x0) * i / (points - 1), y1 - (y1 - y0) * ((v - lo) / ((hi - lo) or 1) * .85 + .05))
           for i, v in enumerate(values)]
    if fill:
        area = Image.new("L", layer.size, 0)
        ImageDraw.Draw(area).polygon(pts + [(x1, y1), (x0, y1)], fill=110)
        fade = Image.new("L", layer.size, 0)
        span = max(1, int(y1 - y0))
        fade.paste(Image.linear_gradient("L").resize((int(x1 - x0) + 1, span)).point(lambda v: 255 - v), (int(x0), int(y0)))
        tint = Image.new("RGBA", layer.size, (*color, 255))
        tint.putalpha(ImageChops.multiply(area, fade))
        layer.alpha_composite(tint)
    ImageDraw.Draw(layer).line(pts, fill=color, width=s(width), joint="curve")


def _trader(layer, pad, w, h, rng, accent, highlighted, used):
    draw = ImageDraw.Draw(layer)
    cx = pad + w / 2
    _avatar(layer, (cx, pad + h * .26), int(h * .165), rng)
    first = rng.choice([n for n in NAMES if n not in used])
    used.add(first)
    name = f"{first} {rng.choice('ABCDEFGHKLMNPRST')}."
    tier = rng.choice(TIERS)
    name_font, tier_font = _font_s(24, "SemiBold"), _font_s(14, "Medium")
    tw = draw.textlength(tier, font=tier_font) + s(18)
    total = draw.textlength(name, font=name_font) + s(8) + tw
    left = cx - total / 2
    ny = pad + h * .53
    draw.text((left, ny), name, font=name_font, fill=WHITE, anchor="lm")
    tl = left + draw.textlength(name, font=name_font) + s(8)
    _pill(draw, (tl, ny - s(13), tl + tw, ny + s(13)), tier, (255, 255, 255, 34), color=MUTED, size=14, weight="Medium")
    markets = " · ".join(rng.sample(("Forex", "Options", "Futures"), 2))
    draw.text((cx, pad + h * .655), markets, font=_font_s(17, "Medium"), fill=MUTED, anchor="mm")
    fill = accent if highlighted else (246, 248, 250)
    _pill(draw, (pad + w * .12, pad + h * .75, pad + w * .88, pad + h * .9), "Copy", fill, size=22)


def _pair_card(layer, pad, w, h, rng, mode):
    draw = ImageDraw.Draw(layer)
    pair = rng.choice(PAIRS.get(mode, PAIRS[None]))
    draw.text((pad + s(22), pad + s(32)), pair, font=_font_s(20, "SemiBold"), fill=WHITE, anchor="lm")
    color = UP if rng.random() < .65 else DOWN
    _line_chart(layer, (pad + s(18), pad + h * .3, pad + w - s(18), pad + h * .68), rng, color, points=24)
    buy, sell = SIDES.get(mode, SIDES[None])
    half = (w - s(18) * 2 - s(10)) / 2
    top, bottom = pad + h * .76, pad + h * .9
    _pill(draw, (pad + s(18), top, pad + s(18) + half, bottom), buy, (246, 248, 250), size=17)
    _pill(draw, (pad + w - s(18) - half, top, pad + w - s(18), bottom), sell, (255, 255, 255, 34), color=WHITE, size=17)


def _chart_card(layer, pad, w, h, rng, accent, mode):
    draw = ImageDraw.Draw(layer)
    pair = rng.choice(PAIRS.get(mode, PAIRS[None]))
    draw.text((pad + s(26), pad + s(36)), pair, font=_font_s(24, "SemiBold"), fill=WHITE, anchor="lm")
    label = MODE_NAMES.get(mode, rng.choice(("Forex", "Options", "Futures")))
    lw = draw.textlength(label, font=_font_s(14, "Medium")) + s(24)
    _pill(draw, (pad + w - s(24) - lw, pad + s(22), pad + w - s(24), pad + s(50)), label, (255, 255, 255, 30),
          color=MUTED, size=14, weight="Medium")
    for i in range(1, 4):  # faint grid
        y = pad + h * (.2 + .15 * i)
        draw.line((pad + s(24), y, pad + w - s(24), y), fill=(255, 255, 255, 14), width=s(1))
    _line_chart(layer, (pad + s(20), pad + h * .22, pad + w - s(20), pad + h * .72), rng, accent, points=48, width=3.5)
    buy, sell = SIDES.get(mode, SIDES[None])
    half = (w - s(26) * 2 - s(12)) / 2
    top, bottom = pad + h * .78, pad + h * .91
    _pill(draw, (pad + s(26), top, pad + s(26) + half, bottom), buy, UP, size=19)
    _pill(draw, (pad + w - s(26) - half, top, pad + w - s(26), bottom), sell, DOWN, color=WHITE, size=19)


def _autotrade_card(layer, pad, w, h, rng, accent):
    draw = ImageDraw.Draw(layer)
    draw.text((pad + s(26), pad + s(38)), "Autotrade", font=_font_s(24, "SemiBold"), fill=WHITE, anchor="lm")
    tx = pad + w - s(26) - s(64)
    draw.rounded_rectangle((tx, pad + s(22), tx + s(64), pad + s(54)), radius=s(16), fill=accent)
    draw.ellipse((tx + s(34), pad + s(25), tx + s(60), pad + s(51)), fill=(255, 255, 255))
    pairs = rng.sample(PAIRS[None], 3)
    rows = (h - s(80) - s(20)) / 3
    for i, pair in enumerate(pairs):
        top = pad + s(76) + i * rows
        draw.rounded_rectangle((pad + s(18), top, pad + w - s(18), top + rows - s(10)), radius=s(14), fill=(255, 255, 255, 14))
        up = rng.random() < .6
        mid = top + (rows - s(10)) / 2
        color = UP if up else DOWN
        sign = 1 if up else -1
        tri = ((pad + s(38), mid + s(7) * sign), (pad + s(48), mid - s(7) * sign), (pad + s(58), mid + s(7) * sign))
        draw.polygon(tri, fill=color)
        draw.text((pad + s(72), mid), pair, font=_font_s(18, "SemiBold"), fill=WHITE, anchor="lm")
        _line_chart(layer, (pad + w - s(150), mid - s(14), pad + w - s(34), mid + s(14)), rng, color, fill=False,
                    points=12, width=2.5)


def _wallet_card(layer, pad, w, h, rng, accent, withdraw=False):
    draw = ImageDraw.Draw(layer)
    title = "Withdraw" if withdraw else "Deposit"
    draw.text((pad + s(26), pad + s(38)), title, font=_font_s(26, "SemiBold"), fill=WHITE, anchor="lm")
    field = (pad + s(22), pad + h * .26, pad + w - s(22), pad + h * .46)
    draw.rounded_rectangle(field, radius=s(14), fill=(255, 255, 255, 16), outline=(255, 255, 255, 30), width=s(1))
    mid = (field[1] + field[3]) / 2
    draw.text((field[0] + s(20), mid), "USD", font=_font_s(16, "Medium"), fill=MUTED, anchor="lm")
    draw.rounded_rectangle((field[0] + s(72), mid - s(4), field[0] + s(72) + s(rng.randint(70, 150)), mid + s(4)),
                           radius=s(4), fill=(255, 255, 255, 50))
    chips = ("Request", "Review", "Done") if withdraw else tuple(rng.sample(("Card", "Wallet", "Transfer"), 3))
    cw = (w - s(22) * 2 - s(16)) / 3
    for i, chip in enumerate(chips):
        left = pad + s(22) + i * (cw + s(8))
        active = i == (2 if withdraw else 0)
        _pill(draw, (left, pad + h * .53, left + cw, pad + h * .65), chip,
              (*accent, 60) if active else (255, 255, 255, 22), color=WHITE if active else MUTED, size=14, weight="Medium")
    _pill(draw, (pad + s(22), pad + h * .76, pad + w - s(22), pad + h * .9), title, accent, size=20)


def _invite_card(layer, pad, w, h, accent):
    draw = ImageDraw.Draw(layer)
    cx = pad + w / 2
    gift_top = pad + h * .1
    size = h * .3
    draw.rounded_rectangle((cx - size / 2, gift_top + size * .3, cx + size / 2, gift_top + size), radius=s(10), fill=accent)
    draw.rounded_rectangle((cx - size * .58, gift_top + size * .12, cx + size * .58, gift_top + size * .36), radius=s(8),
                           fill=tuple(max(0, c - 40) for c in accent))
    draw.rectangle((cx - size * .08, gift_top + size * .12, cx + size * .08, gift_top + size), fill=(255, 255, 255))
    draw.text((cx, pad + h * .56), "+ Mints", font=_font_s(28, "Bold"), fill=WHITE, anchor="mm")
    draw.text((cx, pad + h * .67), "for every friend", font=_font_s(15, "Medium"), fill=MUTED, anchor="mm")
    _pill(draw, (pad + w * .12, pad + h * .76, pad + w * .88, pad + h * .9), "Invite", accent, size=19)


def _friend_card(layer, pad, w, h, rng, used):
    draw = ImageDraw.Draw(layer)
    cx = pad + w / 2
    _avatar(layer, (cx, pad + h * .3), int(h * .16), rng)
    name = rng.choice([n for n in NAMES if n not in used])
    used.add(name)
    draw.text((cx, pad + h * .58), name, font=_font_s(22, "SemiBold"), fill=WHITE, anchor="mm")
    _pill(draw, (pad + w * .18, pad + h * .74, pad + w * .82, pad + h * .88), "Joined", (255, 255, 255, 30),
          color=WHITE, size=16, weight="Medium")


def _offer_card(layer, pad, w, h, accent, campaign):
    draw = ImageDraw.Draw(layer)
    big = campaign.highlight or ""
    size = 120
    while size > 40 and draw.textlength(big, font=_font_s(size, "Black")) > w - s(60):
        size -= 4
    draw.text((pad + w / 2, pad + h * .36), big, font=_font_s(size, "Black"), fill=accent, anchor="mm")
    if campaign.badge:
        code_font = _font_s(30, "Bold")
        cw = draw.textlength(campaign.badge, font=code_font) + s(60)
        _pill(draw, (pad + (w - cw) / 2, pad + h * .7, pad + (w + cw) / 2, pad + h * .88), campaign.badge,
              (246, 248, 250), size=30, weight="Bold")


# ── composition ───────────────────────────────────────────────────────────────

def _content(visual, hero, layer, pad, w, h, rng, campaign, mode, used):
    if visual == "traders":
        return _trader(layer, pad, w, h, rng, MINT, hero, used)
    if visual == "invite":
        return _invite_card(layer, pad, w, h, MINT) if hero else _friend_card(layer, pad, w, h, rng, used)
    if not hero:
        return _pair_card(layer, pad, w, h, rng, mode)
    if visual == "bot":
        return _autotrade_card(layer, pad, w, h, rng, MINT)
    if visual in {"wallet", "withdraw"}:
        return _wallet_card(layer, pad, w, h, rng, MINT, withdraw=visual == "withdraw")
    if visual == "offer":
        return _offer_card(layer, pad, w, h, MINT, campaign)
    return _chart_card(layer, pad, w, h, rng, MINT, mode)


def _composition(layout, rng):
    """Return the headline area, alignment and (x, y, width, height, yaw, hero) panels."""
    if layout == "panorama":
        return (70, 96, 1210), "center", [(640, 470, 790, 365, 0, True)]
    if layout == "duet":
        return (80, 100, 1200), "center", [
            (330, 450, 385, 300, -12, False), (820, 490, 465, 350, 6, True),
        ]
    if layout == "cascade":
        return (78, 164, 570), "left", [
            (798, 210, 320, 255, -8, False), (1040, 365, 315, 260, 9, False),
            (820, 505, 445, 323, -4, True),
        ]
    if layout == "split":
        left = rng.choice((True, False))
        headline = (70, 248, 620) if left else (685, 248, 1210)
        centre = 935 if left else 345
        return headline, "left", [(centre, 382, 520, 430, 12 if left else -12, True)]
    return (70, 96, 1210), "center", [
        (276, 496, 320, 290, -15, False), (1004, 496, 320, 290, 15, False),
        (640, 452, 420, 345, 0, True),
    ]


_SYMBOLS = {
    "wallet": ((-1, -.3), (-.3, -.3), (-.3, -1), (.3, -1), (.3, -.3), (1, -.3),
               (1, .3), (.3, .3), (.3, 1), (-.3, 1), (-.3, .3), (-1, .3)),
    "withdraw": ((-.22, -1), (.22, -1), (.22, .1), (.76, .1), (0, .92), (-.76, .1), (-.22, .1)),
    "bot": ((.02, -1), (.68, -1), (.28, -.2), (.83, -.2), (-.33, 1), (-.15, .16), (-.78, .16)),
    "traders": ((0, -1), (1, 0), (0, 1), (-1, 0)),
    "invite": ((0, -1), (.36, -.37), (1, -.2), (.52, .29), (.62, 1), (0, .64), (-.62, 1), (-.52, .29), (-1, -.2), (-.36, -.37)),
    "chart": ((-1, .67), (-.46, -.02), (-.08, .24), (.55, -.55), (.2, -.55), (.86, -.9), (.93, -.16),
              (.76, -.43), (-.04, .59), (-.44, .33), (-.81, .89)),
}


def _emblem(image, visual, cx, cy, rng, light):
    """Project a deep glass symbol with a mint rim and reflected coloured edges."""
    vertices = _SYMBOLS.get(visual, _SYMBOLS["chart"])
    scale = rng.uniform(142, 163)
    angle = math.radians(rng.uniform(-15, 15))
    dx, dy = rng.uniform(25, 42), rng.uniform(30, 46)
    face = [(cx + scale * (x * math.cos(angle) - y * math.sin(angle)),
             cy + .87 * scale * (x * math.sin(angle) + y * math.cos(angle))) for x, y in vertices]
    back = [(x + dx, y + dy) for x, y in face]
    _glow(image, (cx, cy), (440, 360), light, .65)
    reflection = _soft((W, H), lambda d, q: d.ellipse(
        ((cx - 145) / q, (cy + 152) / q, (cx + 235) / q, (cy + 214) / q), fill=255), 33)
    image.paste(MINT, (0, 0, W, H), reflection.point(lambda a: a // 4))
    draw = ImageDraw.Draw(image)
    draw.polygon(back, fill=(9, 34, 29), outline=(94, 160, 145), width=2)
    for i, (a, b) in enumerate(zip(face, back, strict=True)):
        j = (i + 1) % len(face)
        color = (25 + i % 4 * 9, 77 + i % 4 * 12, 70 + i % 4 * 10)
        draw.polygon((a, face[j], back[j], b), fill=color)
        draw.line((a, b), fill=(96, 163, 151), width=2)
    mask = Image.new("L", (W, H))
    ImageDraw.Draw(mask).polygon(face, fill=255)
    glaze = Image.linear_gradient("L").resize((W, H)).rotate(rng.uniform(-24, -12))
    glass = Image.composite(Image.new("RGB", (W, H), (123, 233, 189)),
                            Image.new("RGB", (W, H), (15, 57, 51)), glaze)
    image.paste(glass, (0, 0, W, H), mask)
    draw.line(face + [face[0]], fill=(151, 247, 212), width=3, joint="curve")
    draw.line((face[-1], face[0], face[1]), fill=(223, 255, 244), width=3, joint="curve")


def render(campaign, seed=None) -> bytes:
    rich = campaign.rich or {}
    seed = rich.get("seed", 0) if seed is None else seed
    rng = random.Random(seed)
    visual = rich.get("visual") or "chart"
    mode = rich.get("mode")
    layout = rich.get("composition") or rng.choice(("panorama", "duet", "cascade", "split", "fan"))
    if layout == "emblem":
        left = rng.choice((True, False))
        cx = 940 if left else 330
        color = rng.choice(tuple(LIGHTS.values()))
        image = _background(rng, [(color, cx)])
        _logo(image, 54, 40, size=36)
        _emblem(image, visual, cx, rng.uniform(325, 365), rng, color)
        _headline(image, campaign, (70, 248, 620) if left else (682, 248, 1210), "left")
    else:
        headline, align, panels = _composition(layout, rng)
        colors = rng.sample(tuple(LIGHTS.values()), len(panels))
        image = _background(rng, [(light, card[0]) for light, card in zip(colors, panels, strict=True)])
        _logo(image, 54, 40, size=36)
        _headline(image, campaign, headline, align)
        used: set[str] = set()
        for (cx, cy, width, height, yaw, hero), light in zip(panels, colors, strict=True):
            cx += rng.uniform(-20, 20)
            cy += rng.uniform(-15, 15)
            w, h = s(width * rng.uniform(.94, 1.04)), s(height * rng.uniform(.94, 1.04))
            _glow(image, (cx, cy), (w / S, h / S), light, rng.uniform(.42, .58) if hero else rng.uniform(.3, .45))
            layer, pad = _card(w, h, light)
            # Render on a transparent layer so translucent accents preserve the body of the card.
            content = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            _content(visual, hero, content, pad, w, h, rng, campaign, mode, used)
            layer.alpha_composite(content)
            layer = layer.resize((layer.width // S, layer.height // S), Image.Resampling.LANCZOS)
            layer = _perspective(layer, yaw + rng.uniform(-1.5, 1.5))
            layer = layer.rotate(rng.uniform(-3, 3), resample=Image.Resampling.BICUBIC)
            _over(image, layer, (cx - layer.width / 2, cy - layer.height / 2))
    output = BytesIO()
    image.save(output, "PNG", compress_level=1)
    return output.getvalue()
