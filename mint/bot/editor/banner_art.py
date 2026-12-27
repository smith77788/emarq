"""Fresh BinoDex App banners for channel posts: every seed gives a new composition.

The banner follows the owner's reference (BinoDex «Forex copy trading is here»): the BinoDex logo
top left, a large headline with the last words in italic brand green, and glass interface cards
under it on a dark background with soft colour glows. Palette, glows, layout, card positions,
charts and avatars all come from ``random.Random(seed)``, so two posts never share a banner while
the preview and the published post (same seed) are identical.

The cards are drawn illustrations of the app's sections. They carry no balances, profits, win rates
or trade counts: nothing on a banner reads as a result.
"""
from __future__ import annotations

from io import BytesIO
import math
import random

from PIL import Image, ImageDraw, ImageFilter

from bot.editor.campaign_posts import ART_DIR, _font
from bot.editor.content_formats import wrap

W, H = 1280, 720
MINT = (128, 246, 188)
WHITE = (242, 255, 249)
MUTED = (186, 204, 214)
GLOWS = ((128, 246, 188), (52, 211, 153), (139, 92, 246), (59, 130, 246), (34, 211, 238), (168, 85, 247),
         (16, 185, 129), (99, 102, 241))
BASES = ((11, 14, 28), (8, 18, 24), (16, 12, 30), (7, 22, 18), (10, 16, 34), (14, 14, 18))
ACCENTS = ((128, 246, 188), (110, 231, 183), (94, 234, 212), (134, 239, 172))
UP, DOWN = (52, 211, 153), (244, 91, 105)
SCENES = {"traders": ("copy-leader", "copy_guide"), "chart": ("market-cover", "feature"), "phone": ("platform",),
          "bot": ("autotrade",), "wallet": ("bonus", "deposit-aurora"), "withdraw": ("withdraw",),
          "invite": ("referral",), "offer": ("bonus", "reminder", "contest")}
PAIRS = {"forex": ("EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD", "EUR/GBP"),
         "futures": ("BTC/USDT", "ETH/USDT", "SOL/USDT"), "options": ("EUR/USD", "BTC/USD", "GOLD"),
         "predict": ("YES / NO",), None: ("EUR/USD", "BTC/USD", "GBP/JPY", "ETH/USD")}
MODE_NAMES = {"forex": "Forex", "futures": "Futures", "options": "Options", "predict": "Predictions",
              "copy": "Copy trading"}
TIERS = ("Diamond", "Pro", "Expert", "Master", "Elite", "Gold")


def _rgba(color, alpha):
    return (*color[:3], int(alpha))


def _over(image, layer, pos=(0, 0)):
    """Blend an RGBA layer: the banner canvas is RGB so that ImageDraw blends translucent fills."""
    if image.mode == "RGBA":
        image.alpha_composite(layer, tuple(map(int, pos)))
    else:
        image.paste(layer, tuple(map(int, pos)), layer)


def _background(rng, layer_scene=None):
    base = rng.choice(BASES)
    image = Image.new("RGB", (W, H), base)
    # Vertical light falloff plus a few large blurred glows.
    shade = Image.linear_gradient("L").resize((W, H))
    dark = Image.new("RGB", (W, H), tuple(max(0, c - 8) for c in base))
    image = Image.composite(dark, image, shade)
    # Glows are blurred at quarter size: the same soft light at a fraction of the cost.
    q = 4
    glow = Image.new("RGBA", (W // q, H // q), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow, "RGBA")
    for _ in range(rng.randint(3, 5)):
        color = rng.choice(GLOWS)
        r = rng.randint(160, 360) / q
        x, y = rng.randint(-100, W + 100) / q, rng.randint(120, H + 120) / q
        draw.ellipse((x - r, y - r * 0.8, x + r, y + r * 0.8), fill=_rgba(color, rng.randint(70, 140)))
    glow = glow.filter(ImageFilter.GaussianBlur(rng.randint(90, 130) / q)).resize((W, H), Image.Resampling.BICUBIC)
    image.paste(glow, (0, 0), glow)
    if layer_scene:
        with Image.open(ART_DIR / f"{layer_scene}.jpg") as source:
            photo = source.convert("RGB").resize((W, H))
        if rng.random() < .5:
            photo = photo.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        zoom = rng.uniform(1.0, 1.25)
        cw, ch = int(W / zoom), int(H / zoom)
        x0, y0 = rng.randint(0, W - cw), rng.randint(0, H - ch)
        photo = photo.crop((x0, y0, x0 + cw, y0 + ch)).resize((W, H), Image.Resampling.LANCZOS)
        mask = Image.linear_gradient("L").rotate(rng.choice((90, -90)), expand=False).resize((W, H))
        mask = mask.point(lambda v: int(v * rng.uniform(.55, .8)))
        image.paste(photo, (0, 0), mask)
    if rng.random() < .6:  # faint dot grid
        dots = ImageDraw.Draw(image, "RGBA")
        step = rng.choice((36, 44, 52))
        for gx in range(step // 2, W, step):
            for gy in range(step // 2, H, step):
                dots.point((gx, gy), fill=(255, 255, 255, 26))
    return image


def _logo(image, x, y, size=34):
    """BinoDex mark (two rounded capsules, as in assets/binui/logo.svg) and the wordmark."""
    mark = Image.new("RGBA", (size * 3, size * 3), (0, 0, 0, 0))
    draw = ImageDraw.Draw(mark)
    unit = size / 36
    for dx, dy in ((0, 0), (unit * 12, unit * 7)):
        bar = Image.new("RGBA", (int(unit * 9) + 1, int(unit * 27) + 1), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar)
        for row in range(bar.height):
            alpha = int(255 * (1 - row / bar.height) ** 1.2)
            bd.line((0, row, bar.width, row), fill=(*MINT, alpha))
        rounded = Image.new("L", bar.size, 0)
        ImageDraw.Draw(rounded).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), radius=int(unit * 4.5), fill=255)
        bar.putalpha(Image.composite(bar.getchannel("A"), Image.new("L", bar.size, 0), rounded))
        bar = bar.rotate(30, expand=True, resample=Image.Resampling.BICUBIC)
        mark.alpha_composite(bar, (int(size * .9 + dx), int(size * .4 + dy)))
    del draw
    _over(image, mark, (x - int(size * .9), y - int(size * .6)))
    ImageDraw.Draw(image, "RGBA").text((x + int(size * 1.15), y + size // 2), "BinoDex", font=_font(int(size * .82), "SemiBold"),
                               fill=WHITE, anchor="lm")


def _glass(image, box, rng, radius=26, tint=(255, 255, 255), alpha=26):
    x0, y0, x1, y1 = map(int, box)
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((x0 + 6, y0 + 18, x1 + 6, y1 + 22), radius=radius, fill=(0, 0, 0, 120))
    _over(image, shadow.filter(ImageFilter.GaussianBlur(18)))
    region = image.crop((x0, y0, x1, y1)).filter(ImageFilter.GaussianBlur(14))
    mask = Image.new("L", region.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, region.width - 1, region.height - 1), radius=radius, fill=255)
    image.paste(region, (x0, y0), mask)
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer, "RGBA")
    d.rounded_rectangle(box, radius=radius, fill=_rgba(tint, alpha), outline=(255, 255, 255, 46), width=2)
    _over(image, layer)
    return ImageDraw.Draw(image, "RGBA")


def _pill(draw, box, text, fill, color=(6, 24, 18), size=20, weight="SemiBold"):
    draw.rounded_rectangle(box, radius=(box[3] - box[1]) // 2, fill=fill)
    draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), text, font=_font(size, weight), fill=color, anchor="mm")


def _avatar(image, center, radius, rng):
    cx, cy = center
    a, b = rng.sample(GLOWS, 2)
    disc = Image.new("RGBA", (radius * 2, radius * 2), (0, 0, 0, 0))
    grad = Image.linear_gradient("L").resize((radius * 2, radius * 2))
    colored = Image.composite(Image.new("RGBA", disc.size, (*a, 255)), Image.new("RGBA", disc.size, (*b, 255)), grad)
    mask = Image.new("L", disc.size, 0)
    md = ImageDraw.Draw(mask)
    md.ellipse((0, 0, radius * 2 - 1, radius * 2 - 1), fill=255)
    disc.paste(colored, (0, 0), mask)
    person = ImageDraw.Draw(disc)
    skin = rng.choice(((255, 224, 196), (241, 194, 150), (198, 134, 92), (141, 85, 52)))
    person.ellipse((radius * .62, radius * .42, radius * 1.38, radius * 1.18), fill=skin)
    person.pieslice((radius * .28, radius * 1.24, radius * 1.72, radius * 2.6), 180, 360, fill=rng.choice(
        ((30, 41, 59), (241, 245, 249), (15, 118, 110), (67, 56, 202), (190, 24, 93))))
    clip = Image.new("L", disc.size, 0)
    ImageDraw.Draw(clip).ellipse((0, 0, radius * 2 - 1, radius * 2 - 1), fill=255)
    disc.putalpha(Image.composite(disc.getchannel("A"), Image.new("L", disc.size, 0), clip))
    _over(image, disc, (cx - radius, cy - radius))


def _spark(draw, box, rng, color=None, width=4, points=14):
    x0, y0, x1, y1 = box
    value, values = .5, []
    for _ in range(points):
        value = min(.95, max(.05, value + rng.uniform(-.22, .26)))
        values.append(value)
    color = color or (UP if values[-1] >= values[0] else DOWN)
    line = [(x0 + (x1 - x0) * i / (points - 1), y1 - (y1 - y0) * v) for i, v in enumerate(values)]
    draw.line(line, fill=color, width=width, joint="curve")


def _candles(draw, box, rng, count=None):
    x0, y0, x1, y1 = box
    count = count or rng.randint(14, 22)
    price, bars = 0.0, []
    for _ in range(count):
        move = rng.gauss(0.12, 1)
        high = max(price, price + move) + abs(rng.gauss(0, .5))
        low = min(price, price + move) - abs(rng.gauss(0, .5))
        bars.append((price, price + move, high, low))
        price += move
    lo, hi = min(b[3] for b in bars), max(b[2] for b in bars)
    scale = (y1 - y0) / (hi - lo or 1)
    step = (x1 - x0) / count
    for i, (o, c, h, low) in enumerate(bars):
        color = UP if c >= o else DOWN
        cx = x0 + step * (i + .5)
        draw.line((cx, y1 - (h - lo) * scale, cx, y1 - (low - lo) * scale), fill=color, width=2)
        top, bottom = y1 - (max(o, c) - lo) * scale, y1 - (min(o, c) - lo) * scale
        draw.rounded_rectangle((cx - step * .3, top, cx + step * .3, max(bottom, top + 3)), radius=2, fill=color)


# ── interface cards ───────────────────────────────────────────────────────────

def _trader_cards(image, area, rng, accent):
    x0, y0, x1, y1 = area
    count = 3
    cw, chh = min(250, (x1 - x0 - 40) / count), min(250, y1 - y0)
    gap = (x1 - x0 - cw * count) / (count + 1)
    tiers = rng.sample(TIERS, count)
    middle = rng.randrange(count)
    pad = 50
    for i in range(count):
        lift = -24 if i == middle else rng.randint(-6, 14)
        left, top = x0 + gap + i * (cw + gap), y0 + 30 + lift
        # Each card is drawn on its own small layer, so a slight tilt costs little.
        card = Image.new("RGBA", (int(cw) + pad * 2, int(chh) + pad * 2), (0, 0, 0, 0))
        lx, ly = pad, pad
        draw = _glass(card, (lx, ly, lx + cw, ly + chh), rng, alpha=34 if i == middle else 24)
        _avatar(card, (lx + cw / 2, ly + 62), 40, rng)
        draw.text((lx + cw / 2, ly + 126), "Trader", font=_font(24, "SemiBold"), fill=WHITE, anchor="mm")
        _pill(draw, (lx + cw / 2 - 48, ly + 144, lx + cw / 2 + 48, ly + 170), tiers[i], (255, 255, 255, 40),
              color=MUTED, size=16, weight="Medium")
        _spark(draw, (lx + 26, ly + 176, lx + cw - 26, ly + 200), rng, width=3, points=10)
        fill = accent if i == middle else (245, 248, 250)
        _pill(draw, (lx + 26, ly + chh - 46, lx + cw - 26, ly + chh - 14), "Copy", fill, size=19)
        card = card.rotate(rng.uniform(-3, 3), resample=Image.Resampling.BICUBIC)
        _over(image, card, (left - pad, top - pad))


def _chart_card(image, area, rng, accent, mode=None):
    x0, y0, x1, y1 = area
    draw = _glass(image, area, rng)
    pair = rng.choice(PAIRS.get(mode, PAIRS[None]))
    draw.text((x0 + 30, y0 + 34), pair, font=_font(26, "SemiBold"), fill=WHITE, anchor="lm")
    label = MODE_NAMES.get(mode, rng.choice(("Forex", "Futures", "Options")))
    _pill(draw, (x1 - 170, y0 + 18, x1 - 26, y0 + 52), label, (255, 255, 255, 36), color=MUTED, size=17, weight="Medium")
    _candles(draw, (x0 + 30, y0 + 70, x1 - 30, y1 - 86), rng)
    half = (x1 - x0 - 76) / 2
    _pill(draw, (x0 + 30, y1 - 66, x0 + 30 + half, y1 - 24), "Up", UP, size=20)
    _pill(draw, (x1 - 30 - half, y1 - 66, x1 - 30, y1 - 24), "Down", DOWN, color=(255, 255, 255), size=20)


def _market_chips(image, area, rng, accent, mode=None):
    names = ["Options", "Forex", "Futures", "Predictions"]
    rng.shuffle(names)
    x0, y0, x1, y1 = area
    draw = ImageDraw.Draw(image, "RGBA")
    for i, name in enumerate(names):
        cx = x0 + (x1 - x0) * rng.uniform(.05, .95)
        cy = y0 + (y1 - y0) * (i + .5) / len(names)
        width = 30 + draw.textlength(name, font=_font(20, "SemiBold"))
        chosen = MODE_NAMES.get(mode) == name
        draw = _glass(image, (cx - width / 2, cy - 22, cx + width / 2, cy + 22), rng, radius=22,
                      tint=accent if chosen else (255, 255, 255), alpha=70 if chosen else 22)
        draw.text((cx, cy), name, font=_font(20, "SemiBold"), fill=WHITE, anchor="mm")


def _phone(image, area, rng, accent):
    x0, y0, x1, y1 = area
    ph = y1 - y0 + 60
    pw = ph * .5
    cx = (x0 + x1) / 2 + rng.randint(-60, 60)
    box = (cx - pw / 2, y0 - 10, cx + pw / 2, y0 - 10 + ph)
    draw = _glass(image, box, rng, radius=44, tint=(10, 14, 22), alpha=210)
    bx0, by0, bx1, by1 = box
    draw.rounded_rectangle((cx - 40, by0 + 16, cx + 40, by0 + 30), radius=7, fill=(0, 0, 0, 255))
    _logo(image, int(bx0 + 34), int(by0 + 52), size=20)
    draw = ImageDraw.Draw(image, "RGBA")
    _candles(draw, (bx0 + 24, by0 + 96, bx1 - 24, by0 + ph * .52), rng, count=12)
    _pill(draw, (bx0 + 24, by0 + ph * .58, bx1 - 24, by0 + ph * .58 + 40), "Trade", accent, size=18)
    for i in range(3):
        top = by0 + ph * .58 + 56 + i * 34
        draw.rounded_rectangle((bx0 + 24, top, bx1 - 24, top + 24), radius=8, fill=(255, 255, 255, 22))
    _market_chips(image, (x0, y0 + 20, x1, y1 - 20), rng, accent)


def _bot_card(image, area, rng, accent):
    x0, y0, x1, y1 = area
    draw = _glass(image, area, rng)
    draw.text((x0 + 30, y0 + 38), "Autotrade", font=_font(28, "SemiBold"), fill=WHITE, anchor="lm")
    draw.rounded_rectangle((x1 - 104, y0 + 20, x1 - 30, y0 + 56), radius=18, fill=accent)
    draw.ellipse((x1 - 66, y0 + 23, x1 - 34, y0 + 53), fill=(255, 255, 255))
    pairs = rng.sample(PAIRS[None], 3)
    rows = (y1 - y0 - 100) / 3
    for i, pair in enumerate(pairs):
        top = y0 + 80 + i * rows
        draw.rounded_rectangle((x0 + 24, top, x1 - 24, top + rows - 14), radius=16, fill=(255, 255, 255, 20))
        up = rng.random() < .6
        arrow = UP if up else DOWN
        mid = top + (rows - 14) / 2
        draw.polygon(((x0 + 52, mid + (8 if up else -8)), (x0 + 64, mid + (-8 if up else 8)), (x0 + 76, mid + (8 if up else -8))),
                     fill=arrow)
        draw.text((x0 + 96, mid), pair, font=_font(22, "SemiBold"), fill=WHITE, anchor="lm")
        _spark(draw, (x1 - 200, mid - 16, x1 - 44, mid + 16), rng, color=arrow, width=3, points=9)


def _wallet_card(image, area, rng, accent, title="Deposit", arrow_up=False):
    x0, y0, x1, y1 = area
    draw = _glass(image, area, rng)
    draw.text((x0 + 30, y0 + 40), title, font=_font(30, "SemiBold"), fill=WHITE, anchor="lm")
    draw.rounded_rectangle((x0 + 30, y0 + 80, x1 - 30, y0 + 140), radius=16, fill=(255, 255, 255, 22))
    draw.text((x0 + 52, y0 + 110), "$", font=_font(30, "SemiBold"), fill=MUTED, anchor="lm")
    draw.rounded_rectangle((x0 + 84, y0 + 102, x0 + 84 + rng.randint(80, 180), y0 + 118), radius=8, fill=(255, 255, 255, 40))
    chips = rng.sample(("Card", "Crypto", "Wallet", "Bank"), 3) if not arrow_up else ("Request", "Review", "Done")
    cw = (x1 - x0 - 60 - 24) / 3
    for i, chip in enumerate(chips):
        left = x0 + 30 + i * (cw + 12)
        _pill(draw, (left, y0 + 158, left + cw, y0 + 192), chip, (255, 255, 255, 34 if i else 60), color=MUTED, size=17,
              weight="Medium")
    _pill(draw, (x0 + 30, y1 - 70, x1 - 30, y1 - 24), title, accent, size=22)
    for _ in range(rng.randint(2, 4)):  # floating coins
        r = rng.randint(18, 34)
        cx = rng.choice((x0 - rng.randint(30, 90), x1 + rng.randint(30, 90)))
        cy = rng.randint(int(y0), int(y1))
        coin = ImageDraw.Draw(image, "RGBA")
        coin.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*accent, 210), outline=(255, 255, 255, 120), width=3)
        coin.text((cx, cy), "$" if not arrow_up else "↑", font=_font(int(r * 1.1), "Bold"), fill=(6, 24, 18), anchor="mm")


def _invite(image, area, rng, accent):
    x0, y0, x1, y1 = area
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    draw = ImageDraw.Draw(image, "RGBA")
    spots = []
    for i in range(5):
        angle = math.pi * (1 + i / 4) + rng.uniform(-.15, .15)  # upper half: the pill sits below the gift
        spots.append((cx + math.cos(angle) * (x1 - x0) * .4, cy + math.sin(angle) * (y1 - y0) * .42 + 40))
    for sx, sy in spots:
        draw.line((cx, cy, sx, sy), fill=(*accent, 120), width=3)
    for sx, sy in spots:
        _avatar(image, (sx, sy), rng.randint(32, 42), rng)
    draw = _glass(image, (cx - 92, cy - 70, cx + 92, cy + 70), rng, alpha=40)
    draw.rectangle((cx - 40, cy - 18, cx + 40, cy + 40), fill=accent)
    draw.rectangle((cx - 48, cy - 36, cx + 48, cy - 14), fill=tuple(max(0, c - 40) for c in accent))
    draw.rectangle((cx - 7, cy - 36, cx + 7, cy + 40), fill=(255, 255, 255))
    _pill(draw, (cx - 70, cy + 82, cx + 70, cy + 118), "+ Mints", accent, size=19)


def _offer(image, area, rng, accent, campaign):
    x0, y0, x1, y1 = area
    draw = _glass(image, area, rng, alpha=30)
    big = campaign.highlight or ""
    size = 150
    while size > 50 and draw.textlength(big, font=_font(size, "Black")) > x1 - x0 - 60:
        size -= 6
    draw.text(((x0 + x1) / 2, y0 + (y1 - y0) * .36), big, font=_font(size, "Black"), fill=accent, anchor="mm")
    if campaign.badge:
        code = campaign.badge
        width = draw.textlength(code, font=_font(40, "Bold")) + 80
        _pill(draw, ((x0 + x1 - width) / 2, y1 - 120, (x0 + x1 + width) / 2, y1 - 56), code, (245, 248, 250), size=40,
              weight="Bold")


# ── composition ───────────────────────────────────────────────────────────────

def _headline(image, campaign, rng, box, accent, align):
    x0, y0, x1, _ = box
    draw = ImageDraw.Draw(image, "RGBA")
    main = (campaign.headline or "").strip()
    accent_words = (campaign.highlight or "").strip()
    if accent_words == main or campaign.expires:
        accent_words = ""
    width = x1 - x0
    size = rng.choice((70, 76, 82))
    while True:
        regular, italic = _font(size, "Medium"), _font(size, "BoldItalic")
        joined = draw.textlength(f"{main} ", font=regular) + draw.textlength(accent_words, font=italic)
        if accent_words and joined <= width:
            lines = [[(main + " ", regular, WHITE), (accent_words, italic, accent)]]
        else:
            lines = [[(line, regular, WHITE)] for line in wrap(draw, main, width, regular)]
            if accent_words:
                lines += [[(line, italic, accent)] for line in wrap(draw, accent_words, width, italic)]
        if len(lines) <= 3 or size <= 44:
            break
        size -= 6
    y = y0
    for line in lines:
        total = sum(draw.textlength(text, font=font) for text, font, _ in line)
        x = x0 + (width - total) / 2 if align == "center" else x0
        for text, font, color in line:
            draw.text((x, y), text, font=font, fill=color, anchor="lt")
            x += draw.textlength(text, font=font)
        y += size + 6
    return y


def render(campaign, seed=None) -> bytes:
    rich = campaign.rich or {}
    seed = rich.get("seed", 0) if seed is None else seed
    rng = random.Random(seed)
    visual = rich.get("visual") or "chart"
    mode = rich.get("mode")
    scene = rng.choice(SCENES.get(visual, ("feature",))) if rng.random() < .35 else None
    image = _background(rng, scene)
    accent = rng.choice(ACCENTS)
    layout = rng.choice(("top", "top", "split"))
    if scene:  # keep the words readable over the photo
        scrim = Image.linear_gradient("L").point(lambda v: int(200 * (1 - v / 255) ** 1.4))
        if layout == "top":
            scrim = scrim.resize((W, 360))
            image.paste((4, 10, 14), (0, 0, W, 360), scrim)
        else:
            scrim = scrim.rotate(90, expand=True).transpose(Image.Transpose.FLIP_LEFT_RIGHT).resize((700, H))
            image.paste((4, 10, 14), (0, 0, 700, H), scrim)
    _logo(image, 60, 48)
    if layout == "top":
        align = rng.choice(("left", "center"))
        bottom = _headline(image, campaign, rng, (60, 112, W - 60, 0), accent, align)
        area = (90, max(bottom + 26, 300), W - 90, H - 30)
    else:
        bottom = _headline(image, campaign, rng, (60, 230, 600, 0), accent, "left")
        area = (650, 70, W - 50, H - 60)
    ax0, ay0, ax1, ay1 = area
    cx = (ax0 + ax1) / 2
    if visual == "traders":
        _trader_cards(image, area, rng, accent)
    elif visual == "phone":
        _phone(image, area, rng, accent)
    elif visual == "bot":
        w = min(560, ax1 - ax0)
        _bot_card(image, (cx - w / 2 + rng.randint(-40, 40), ay0, cx + w / 2, ay1), rng, accent)
    elif visual in {"wallet", "withdraw"}:
        w = min(460, ax1 - ax0 - 160)
        h = min(330, ay1 - ay0)
        top = ay0 + (ay1 - ay0 - h) / 2
        title = "Withdraw" if visual == "withdraw" else "Deposit"
        _wallet_card(image, (cx - w / 2, top, cx + w / 2, top + h), rng, accent, title, visual == "withdraw")
    elif visual == "invite":
        _invite(image, area, rng, accent)
    elif visual == "offer":
        w = min(620, ax1 - ax0)
        _offer(image, (cx - w / 2, ay0, cx + w / 2, ay1), rng, accent, campaign)
    else:
        if layout == "top" and ax1 - ax0 > 800:
            w = 560
            left = ax0 + rng.randint(0, int(ax1 - ax0 - w))
            if left - ax0 > 220:
                _market_chips(image, (ax0, ay0, left - 10, ay1), rng, accent, mode)
            _chart_card(image, (left, ay0, left + w, ay1), rng, accent, mode)
            if ax1 - (left + w) > 220:
                _market_chips(image, (left + w + 10, ay0, ax1, ay1), rng, accent, mode)
        else:
            _chart_card(image, area, rng, accent, mode)
    output = BytesIO()
    image.convert("RGB").save(output, "PNG", compress_level=6)
    return output.getvalue()
