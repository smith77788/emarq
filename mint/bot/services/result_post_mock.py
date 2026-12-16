"""Preview only: draw a whole Telegram post (card + caption + buttons) as one PNG.

Used by ``result_preview`` so the owner can compare a generated post with the reference
screenshots side by side before anything is published. It understands the small subset of
Telegram HTML the captions use (<b>, <i>, <code>, <a>, <blockquote>) and draws emoji with a
colour emoji font when one is installed (Noto Color Emoji); without it emoji are skipped.
Not used by the bot at runtime.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from bot.services.channel_cards import FONTS

S = 3                                   # px per pt, same output scale as the cards (1179 px wide)
W = 393 * S
BG = (17, 21, 30)
BUBBLE = (33, 38, 52)
TEXT = (236, 240, 247)
MUTED = (168, 178, 198)
LINK = (110, 176, 255)
CODE_BG = (48, 55, 74)
QUOTE_BAR = (110, 176, 255)
QUOTE_BG = (40, 48, 68)
BTN = {"danger": (196, 72, 78), "primary": (82, 104, 214), "success": (46, 120, 86), None: (49, 56, 78)}
EMOJI_FONTS = ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
               "/usr/share/fonts/noto/NotoColorEmoji.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc")
MONO = ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",)

_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF]\uFE0F?|\u2705|\u23F0")


@dataclass
class Button:
    text: str
    style: str | None = None


def _font(weight: int, size_pt: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Onest-{weight}.ttf"), round(size_pt * S))


def _mono(size_pt: float) -> ImageFont.FreeTypeFont:
    for p in MONO:
        if Path(p).exists():
            return ImageFont.truetype(p, round(size_pt * S))
    return _font(500, size_pt)


_emoji_cache: dict[str, Image.Image | None] = {}


def _emoji(ch: str, px: int) -> Image.Image | None:
    key = f"{ch}@{px}"
    if key in _emoji_cache:
        return _emoji_cache[key]
    img = None
    for p in EMOJI_FONTS:
        if Path(p).exists():
            try:
                f = ImageFont.truetype(p, 109)
                tile = Image.new("RGBA", (140, 140), (0, 0, 0, 0))
                ImageDraw.Draw(tile).text((4, 4), ch, font=f, embedded_color=True)
                box = tile.getbbox()
                if box:
                    img = tile.crop(box)
                    img = img.resize((px, max(1, round(img.height * px / img.width))), Image.LANCZOS)
            except OSError:
                img = None
            break
    _emoji_cache[key] = img
    return img


# ─────────────────────────── tiny HTML → styled runs ───────────────────────────

@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: bool = False
    quote: bool = False


def parse(caption: str) -> list[Run]:
    runs: list[Run] = []
    st = {"b": 0, "i": 0, "code": 0, "a": 0, "blockquote": 0}
    for tok in re.split(r"(<[^>]+>)", caption):
        if not tok:
            continue
        m = re.match(r"<(/?)(\w+)", tok)
        if m and tok.startswith("<"):
            tag = m.group(2).lower()
            if tag in st:
                st[tag] += -1 if m.group(1) else 1
            continue
        runs.append(Run(html.unescape(tok), st["b"] > 0, st["i"] > 0, st["code"] > 0, st["a"] > 0,
                        st["blockquote"] > 0))
    return runs


def _style_font(r: Run, size: float) -> ImageFont.FreeTypeFont:
    if r.code:
        return _mono(size - 1)
    return _font(700 if r.bold else 400, size)


def _color(r: Run):
    if r.link:
        return LINK
    if r.italic:
        return MUTED
    return TEXT


def _pieces(text: str):
    """Split text into words, spaces and emoji, keeping newlines."""
    pos = 0
    for m in _EMOJI_RE.finditer(text):
        if m.start() > pos:
            yield from re.findall(r"\n|[^\S\n]+|[^\s]+", text[pos:m.start()])
        yield ("emoji", m.group(0).replace("\uFE0F", ""))
        pos = m.end()
    if pos < len(text):
        yield from re.findall(r"\n|[^\S\n]+|[^\s]+", text[pos:])


def _layout(runs: list[Run], max_w: int, size: float):
    """→ list of lines; a line is (items, quote_flag); an item is (kind, payload, run, width)."""
    lines: list[tuple[list, bool]] = [([], False)]
    x = 0
    em_px = round(size * S * 1.08)
    for r in runs:
        f = _style_font(r, size)
        for p in _pieces(r.text):
            if p == "\n":
                lines.append(([], r.quote))
                x = 0
                continue
            if isinstance(p, tuple):
                w, item = em_px + 4, ("emoji", p[1], r, em_px + 4)
            else:
                w = round(f.getlength(p))
                item = ("text", p, r, w)
                if p.isspace() and x == 0:
                    continue
            if x + w > max_w and x > 0 and not (item[0] == "text" and item[1].isspace()):
                lines.append(([], r.quote))
                x = 0
            items, q = lines[-1]
            lines[-1] = (items + [item], q or r.quote)
            x += w
    return lines


def render_post(card: Path | None, caption: str, buttons: list[Button], out: Path,
                channel: str = "Channel preview", size: float = 15.5) -> Path:
    pad = 12 * S
    bx0, bx1 = 10 * S, W - 46 * S
    inner = bx1 - bx0 - 2 * pad
    runs = parse(caption)
    lines = _layout(runs, inner - (14 * S), size)
    lh = round(size * S * 1.38)
    text_h = lh * len(lines)
    img_h = 0
    card_im = None
    if card:
        card_im = Image.open(card).convert("RGB")
        cw = bx1 - bx0
        card_im = card_im.resize((cw, round(card_im.height * cw / card_im.width)), Image.LANCZOS)
        img_h = card_im.height
    btn_h, btn_gap = 44 * S, 6 * S
    head = 56 * S
    bubble_h = img_h + pad + text_h + pad
    H = head + 12 * S + bubble_h + 8 * S + len(buttons) * (btn_h + btn_gap) + 24 * S
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    # header bar
    d.rectangle((0, 0, W, head), fill=(24, 29, 40))
    d.ellipse((14 * S, 10 * S, 50 * S, 46 * S), fill=(60, 200, 150))
    d.text((60 * S, 15 * S), channel, font=_font(600, 16), fill=TEXT)
    d.text((60 * S, 35 * S), "preview · not published", font=_font(400, 11), fill=MUTED)
    by = head + 12 * S
    # bubble
    mask = Image.new("L", (bx1 - bx0, bubble_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bx1 - bx0 - 1, bubble_h - 1), radius=14 * S, fill=255)
    bub = Image.new("RGB", (bx1 - bx0, bubble_h), BUBBLE)
    if card_im:
        bub.paste(card_im, (0, 0))
    im.paste(bub, (bx0, by), mask)
    y = by + img_h + pad
    # quote blocks backgrounds
    i = 0
    while i < len(lines):
        if lines[i][1]:
            j = i
            while j < len(lines) and lines[j][1]:
                j += 1
            d.rounded_rectangle((bx0 + pad - 4 * S, y + i * lh - 3 * S, bx1 - pad, y + j * lh + 3 * S),
                                radius=5 * S, fill=QUOTE_BG)
            d.rectangle((bx0 + pad - 4 * S, y + i * lh - 3 * S, bx0 + pad - 1 * S, y + j * lh + 3 * S),
                        fill=QUOTE_BAR)
            i = j
        else:
            i += 1
    for k, (items, quote) in enumerate(lines):
        x = bx0 + pad + (8 * S if quote else 0)
        cy = y + k * lh
        for kind, payload, r, w in items:
            if kind == "emoji":
                e = _emoji(payload, w - 4)
                if e:
                    im.paste(e, (int(x) + 2, int(cy + (lh - e.height) / 2 - 2 * S)), e)
            else:
                f = _style_font(r, size)
                if r.code and not payload.isspace():
                    d.rounded_rectangle((x - 2 * S, cy + 1 * S, x + w + 2 * S, cy + lh - 5 * S), radius=3 * S,
                                        fill=CODE_BG)
                d.text((x, cy + 2 * S), payload, font=f, fill=_color(r))
                if r.link and not payload.isspace():
                    d.line((x, cy + lh - 6 * S, x + w, cy + lh - 6 * S), fill=LINK, width=S)
            x += w
    # buttons
    yb = by + bubble_h + 8 * S
    for b in buttons:
        d.rounded_rectangle((bx0, yb, bx1, yb + btn_h), radius=10 * S, fill=BTN.get(b.style, BTN[None]))
        parts = list(_pieces(b.text))
        f = _font(600, 14.5)
        widths = [(p, (round(14.5 * S * 1.1) + 6) if isinstance(p, tuple) else round(f.getlength(p))) for p in parts]
        tot = sum(w for _, w in widths)
        x = (bx0 + bx1 - tot) / 2
        for p, w in widths:
            if isinstance(p, tuple):
                e = _emoji(p[1], w - 6)
                if e:
                    im.paste(e, (int(x), int(yb + (btn_h - e.height) / 2)), e)
            else:
                d.text((x, yb + btn_h / 2), p, font=f, fill=(245, 247, 252), anchor="lm")
            x += w
        yb += btn_h + btn_gap
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, optimize=True)
    return out
