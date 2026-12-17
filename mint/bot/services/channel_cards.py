"""Result cards for the channel/bot: «Trade History», «Statistics», trade table.

Drawn locally with Pillow (no headless browser on Railway) in the platform's dark/mint
look. Geometry, colours and type sizes are measured off the binodex.app screenshots the
owner supplied (``reference-images``: Trade History, Statistics, the trades table) scaled to
393 pt wide and 3 px/pt (1179 px, a phone screenshot). Everything is supersampled 2x and
downscaled, so circles, curves and text edges are antialiased.

Type: the platform uses Gilroy, a commercial font that is not bundled. If licensed
``Gilroy-{Regular,Medium,SemiBold,Bold}.ttf`` files are put into ``assets/fonts`` they are
used as is; otherwise Outfit (OFL, the closest free match for Gilroy's figures and Latin)
is used, and Onest (OFL) for Cyrillic text, which Outfit lacks.

Every figure comes from ``result_model.Summary`` / ``Trade``, i.e. from closed trades of the
Broker API. Nothing is generated here: a loss is drawn red with its real minus, a refund
grey. A demo account is always marked «Demo Account» on the card, the way the platform
marks it, and the series card states how many trades the series really had and its net. ``sample=True`` stamps a
"SAMPLE" watermark and banner for previews built from a fixture.

Public API (paths in, path out; pure, safe to call from ``asyncio.to_thread``):
``render_series``, ``render_day`` (statistics), ``render_table``.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from bot.services.result_model import (KYIV, Asset, Summary, Trade, asset_of, duration, price, usd,
                                       usd_short)

ROOT = Path(__file__).resolve().parents[3]
FONTS = ROOT / "assets" / "fonts"
FLAGS = Path(__file__).resolve().parents[1] / "assets" / "binflags_png"

OUT_SCALE = 3                     # px per pt in the saved PNG (393 pt → 1179 px)
SS = 2                            # supersampling factor on top of OUT_SCALE
K = OUT_SCALE * SS                # px per pt while drawing
W_PT = 393

# colours sampled from the reference screenshots
PAGE = (35, 42, 60)              # modal / page background
CARD = (30, 37, 53)              # trade card
CARD_LINE = (52, 59, 75)         # card outline
FOOT = (35, 42, 60)              # card footer strip
FOOT_LINE = (57, 64, 82)
DIV = (55, 62, 80)               # small vertical dividers
BTN_LINE = (58, 63, 82)          # outline of the square «open» button
ICON_LIGHT = (148, 171, 205)     # share / flag / close glyphs
ICON_DIM = (91, 107, 132)        # clock / stopwatch discs
SHIELD = (147, 164, 194)
OTC_BG = (41, 47, 64)
OTC_LINE = (55, 62, 78)
PANEL = (36, 42, 66)             # statistics panel
PANEL_LINE = (49, 55, 79)
FRAME_LINE = (60, 66, 85)        # the page's side frame on the statistics screen
PRODUCT = (30, 37, 55)
PRODUCT_LINE = (51, 58, 77)
SELECT = (56, 65, 98)
SWITCH = (34, 40, 64)
SWITCH_LINE = (70, 78, 104)
SWITCH_OFF = (158, 164, 188)
GRID = (49, 55, 79)
TILE = (37, 43, 67)
TILE_LINE = (53, 59, 83)
TILE_ICON_BG = (44, 62, 76)
TILE_ICON = (112, 214, 168)
TIP = (22, 25, 34)
YLAB = (28, 29, 50)
HEAD_ROW = (49, 58, 87)
ROW = (38, 43, 62)
ROW_LINE = (56, 61, 80)
HEAD_TXT = (160, 172, 200)
BORDER = (58, 64, 80)
LABEL = (148, 171, 206)
MUTED = (125, 139, 166)
WHITE = (255, 255, 255)
GREEN = (128, 246, 188)
GREEN_DARK = (15, 42, 34)
RED = (244, 114, 114)
GREY = (148, 171, 206)
HEAD_TILE = (107, 147, 136)
HAND = (167, 243, 197)
SAMPLE_RED = (235, 87, 87)

TEXT = {
    "en": {
        "history": "Trade History", "history_sub": "Closed positions and their results",
        "sum": "Sum", "profit": "Profit", "opening": "Opening:", "closing": "Closing:",
        "duration": "Duration:", "trade_id": "Trade ID", "real": "Real Account", "demo": "Demo Account",
        "all": "This series: {n} trades · {w} won, {l} lost · net {net}", "view_all": "View All Trades",
        "today": "Today", "yesterday": "Yesterday",
        "stats": "Statistics", "product": "Digital Options", "dynamics": "Profit dynamics",
        "trades": "Trades", "streak": "Win streak", "winning": "Winning trades", "volume": "Trading volume",
        "net": "Net profit", "best": "Best trade", "wl": "Wins / losses", "worst": "Worst trade",
        "pair": "Pair", "side": "Side", "open_p": "Opening", "close_p": "Closing", "result": "Result",
        "open_t": "Opened", "close_t": "Closed", "total": "Total",
        "table_more": "+ {n} more on this day, counted in the total",
        "total_line": "{n} trades · {w} won · {l} lost", "refunds": " · {r} refunded",
        "src_real": "Real trades of a Binodex real account, losses included · time {tz}",
        "src_demo": "DEMO account: virtual money, real quotes · time {tz}",
        "risk": "Past results do not guarantee future ones. Trading is high risk.",
        "src_real_short": "Real account · time {tz}",
        "sample": "SAMPLE", "sample_bar": "SAMPLE DATA · NOT REAL TRADES",
        "src_sample": "Sample fixture for a layout preview, not trades of any account",
        "up": "UP", "down": "DOWN", "digital": "Digital", "options": "OPTIONS",
    },
    "ru": {
        "history": "История сделок", "history_sub": "Закрытые позиции и их результат",
        "sum": "Сумма", "profit": "Прибыль", "opening": "Открытие:", "closing": "Закрытие:",
        "duration": "Длительность:", "trade_id": "ID сделки", "real": "Реальный счёт", "demo": "Демо-счёт",
        "all": "Вся серия: сделок {n} · плюс {w}, минус {l} · итог {net}", "view_all": "Все сделки",
        "today": "Сегодня", "yesterday": "Вчера",
        "stats": "Статистика", "product": "Цифровые опционы", "dynamics": "Динамика прибыли",
        "trades": "Сделки", "streak": "Серия побед", "winning": "Прибыльные сделки", "volume": "Объём торгов",
        "net": "Чистая прибыль", "best": "Лучшая сделка", "wl": "Плюс / минус", "worst": "Худшая сделка",
        "pair": "Пара", "side": "Прогноз", "open_p": "Вход", "close_p": "Выход", "result": "Результат",
        "open_t": "Открыта", "close_t": "Закрыта", "total": "Итого",
        "table_more": "+ ещё {n} за этот день, учтены в итоге",
        "total_line": "Сделок {n} · плюс {w} · минус {l}", "refunds": " · возврат {r}",
        "src_real": "Реальные сделки реального счёта Binodex, включая минусы · время {tz}",
        "src_demo": "ДЕМО-счёт: виртуальные деньги, реальные котировки · время {tz}",
        "risk": "Прошлые результаты не гарантируют будущих. Торговля — высокий риск.",
        "src_real_short": "Реальный счёт · время {tz}",
        "sample": "ОБРАЗЕЦ", "sample_bar": "ОБРАЗЕЦ · НЕ НАСТОЯЩИЕ СДЕЛКИ",
        "src_sample": "Образец для просмотра макета, не сделки какого-либо счёта",
        "up": "ВВЕРХ", "down": "ВНИЗ", "digital": "Цифровые", "options": "ОПЦИОНЫ",
    },
}

MONTHS = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "ru": ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"),
}


def _date(d: datetime, lang: str, year: bool = True) -> str:
    """'16 Dec 2026' / '16 дек 2026' without depending on the process locale."""
    mon = MONTHS.get(lang, MONTHS["en"])[d.month - 1]
    return f"{d.day:02d} {mon} {d.year}" if year else f"{d.day:02d} {mon}"


MAX_SERIES_CARDS = 3     # full cards; a 4th is shown faded, like the platform's scroll
MAX_TABLE_ROWS = 12


def _t(lang: str) -> dict[str, str]:
    return TEXT.get(lang, TEXT["en"])


def _tz_label(ts: int | None) -> str:
    if not ts:
        return "Kyiv"
    off = datetime.fromtimestamp(ts, KYIV).utcoffset()
    hours = int(off.total_seconds() // 3600) if off else 0
    return f"Kyiv (UTC{'+' if hours >= 0 else '-'}{abs(hours)})"


GILROY = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "Bold"}
OUTFIT = FONTS / "Outfit-Variable.ttf"


def _cyr(s: str) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in s)


@lru_cache(maxsize=256)
def _face(weight: int, size: float, cyr: bool) -> ImageFont.FreeTypeFont:
    px = max(1, round(size * K))
    gil = FONTS / f"Gilroy-{GILROY.get(weight, 'Medium')}.ttf"
    if gil.exists():
        return ImageFont.truetype(str(gil), px)
    if not cyr and OUTFIT.exists():
        try:
            f = ImageFont.truetype(str(OUTFIT), px)
            f.set_variation_by_axes([weight])
            return f
        except (OSError, ValueError):       # FreeType without variable-font support
            pass
    return ImageFont.truetype(str(FONTS / f"Onest-{min(max(weight, 400), 800)}.ttf"), px)


def _font(weight: int, size: float, s: str = "") -> ImageFont.FreeTypeFont:
    return _face(weight, size, _cyr(s))


@lru_cache(maxsize=16)
def _cap_ratio(weight: int, cyr: bool) -> float:
    """Cap height / em of the face actually used (to place text by its cap top, like CSS)."""
    f = _face(weight, 100 / K, cyr)
    top, bottom = f.getbbox("H", anchor="ls")[1], 0
    return (bottom - top) / 100


def _p(v: float) -> int:
    return round(v * K)


class Canvas:
    """Drawing in points on a supersampled RGB image."""

    def __init__(self, h_pt: float, bg=PAGE, w_pt: float = W_PT) -> None:
        self.w_pt, self.h_pt = w_pt, h_pt
        self.im = Image.new("RGB", (_p(w_pt), _p(h_pt)), bg)
        self.d = ImageDraw.Draw(self.im)

    # primitives -------------------------------------------------------------
    def rect(self, x0, y0, x1, y1, fill=None, outline=None, width=1.0, r=0.0, corners=None):
        box = (_p(x0), _p(y0), _p(x1), _p(y1))
        w = max(1, _p(width)) if outline else 0
        if r:
            self.d.rounded_rectangle(box, radius=_p(r), fill=fill, outline=outline, width=w, corners=corners)
        else:
            self.d.rectangle(box, fill=fill, outline=outline, width=w)

    def line(self, pts, fill, width=1.0):
        self.d.line([(_p(x), _p(y)) for x, y in pts], fill=fill, width=max(1, _p(width)), joint="curve")

    def circle(self, cx, cy, r, fill=None, outline=None, width=1.0):
        self.d.ellipse((_p(cx - r), _p(cy - r), _p(cx + r), _p(cy + r)), fill=fill, outline=outline,
                       width=max(1, _p(width)) if outline else 0)

    def text(self, x, y, s, weight=500, size=12.0, fill=WHITE, anchor="la"):
        self.d.text((_p(x), _p(y)), s, font=_font(weight, size, s), fill=fill, anchor=anchor)

    def cap(self, x, top, s, weight=500, size=12.0, fill=WHITE, align="l"):
        """Text whose capital letters start at ``top`` (how the references were measured)."""
        base = top + _cap_ratio(weight, _cyr(s)) * size
        self.text(x, base, s, weight, size, fill, align + "s")

    def tw(self, s, weight=500, size=12.0) -> float:
        return self.d.textlength(s, font=_font(weight, size, s)) / K

    def fit(self, s: str, weight: int, size: float, max_w: float) -> float:
        """Largest font size ≤ ``size`` at which ``s`` fits ``max_w`` points."""
        while size > 7 and self.tw(s, weight, size) > max_w:
            size -= 0.5
        return size

    def paste(self, img: Image.Image, x, y, mask=None):
        self.im.paste(img, (_p(x), _p(y)), mask)

    def save(self, out: str | Path) -> Path:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        final = self.im.resize((round(self.w_pt * OUT_SCALE), round(self.h_pt * OUT_SCALE)), Image.LANCZOS)
        final.save(out, "PNG", optimize=True)
        return out


# ─────────────────────────── shared pieces ───────────────────────────

def _blend(a, b, t: float):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _result_color(t: Trade):
    return GREEN if t.win else RED if t.loss else GREY


def _hms(ts: int) -> str:
    return datetime.fromtimestamp(ts, KYIV).strftime("%H:%M:%S")


def _arrow(c: Canvas, x, y, size, up: bool, color):
    """↗ / ↘ in a ``size`` box whose top-left is (x, y)."""
    m = size * 0.12
    w = max(1.3, size * 0.14)
    if up:
        a, b = (x + m, y + size - m), (x + size - m, y + m)
        head = [(b[0] - size * 0.55, b[1]), b, (b[0], b[1] + size * 0.55)]
    else:
        a, b = (x + m, y + m), (x + size - m, y + size - m)
        head = [(b[0] - size * 0.55, b[1]), b, (b[0], b[1] - size * 0.55)]
    c.line([a, b], color, w)
    c.line(head, color, w)


def _clock(c: Canvas, cx, cy, r, color=ICON_DIM, hand=CARD):
    c.circle(cx, cy, r, fill=color)
    c.line([(cx, cy - r * 0.5), (cx, cy), (cx + r * 0.35, cy + r * 0.25)], hand, r * 0.16)


def _flag(c: Canvas, cx, cy, r, color=ICON_LIGHT):
    """The platform's «closing» flag: a pole with a swallow-tailed banner."""
    x0 = cx - r * 0.62
    c.line([(x0, cy + r), (x0, cy - r * 0.85)], color, r * 0.17)
    pts = [(x0, cy - r * 0.85), (cx + r * 0.7, cy - r * 0.62), (cx + r * 0.28, cy - r * 0.2),
           (cx + r * 0.72, cy + r * 0.22), (x0, cy + r * 0.05)]
    c.d.polygon([(_p(px), _p(py)) for px, py in pts], fill=color)


def _stopwatch(c: Canvas, cx, cy, r, color=ICON_DIM, hand=CARD):
    c.circle(cx, cy + r * 0.12, r * 0.88, fill=color)
    c.rect(cx - r * 0.3, cy - r * 1.32, cx + r * 0.3, cy - r * 1.12, fill=color, r=r * 0.08)
    c.line([(cx, cy + r * 0.12), (cx, cy - r * 0.4)], hand, r * 0.16)


def _shield(c: Canvas, cx, cy, r, color=SHIELD, w=None):
    """Outline shield with a check — the platform's «protected trade» mark."""
    w = w or max(1.2, r * 0.15)
    pts = [(cx, cy - r), (cx + r * 0.82, cy - r * 0.64), (cx + r * 0.8, cy + r * 0.02),
           (cx + r * 0.5, cy + r * 0.6), (cx, cy + r), (cx - r * 0.5, cy + r * 0.6),
           (cx - r * 0.8, cy + r * 0.02), (cx - r * 0.82, cy - r * 0.64), (cx, cy - r)]
    c.line(pts, color, w)
    c.line([(cx - r * 0.36, cy + r * 0.02), (cx - r * 0.08, cy + r * 0.3), (cx + r * 0.4, cy - r * 0.26)],
           color, w)


def _open_glyph(c: Canvas, cx, cy, s, color, w=1.6):
    """«Open in a new window»: rounded square open at the top-right, arrow out of it."""
    h = s / 2
    c.line([(cx + h * 0.05, cy - h), (cx - h + 2, cy - h), (cx - h, cy - h + 2), (cx - h, cy + h - 2),
            (cx - h + 2, cy + h), (cx + h - 2, cy + h), (cx + h, cy + h - 2), (cx + h, cy - h * 0.05)], color, w)
    c.line([(cx - h * 0.05, cy + h * 0.05), (cx + h * 1.08, cy - h * 1.08)], color, w)
    c.line([(cx + h * 0.42, cy - h * 1.08), (cx + h * 1.08, cy - h * 1.08), (cx + h * 1.08, cy - h * 0.42)],
           color, w)


def _share_button(c: Canvas, x0, y0, size):
    c.rect(x0, y0, x0 + size, y0 + size, fill=PAGE, outline=BTN_LINE, width=1, r=6)
    _open_glyph(c, x0 + size / 2 - 0.5, y0 + size / 2 + 0.5, size * 0.36, ICON_LIGHT, 1.7)


def _chevron(c: Canvas, x, y, color, s=5.0, w=1.6):
    c.line([(x - s, y - s * 0.5), (x, y + s * 0.5), (x + s, y - s * 0.5)], color, w)


def _close_x(c: Canvas, cx, cy, s=4.3, color=ICON_LIGHT):
    c.line([(cx - s, cy - s), (cx + s, cy + s)], color, 1.4)
    c.line([(cx - s, cy + s), (cx + s, cy - s)], color, 1.4)


def _glow(c: Canvas, box, radius, fill, alpha, blur):
    mask = Image.new("L", c.im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(tuple(_p(v) for v in box), radius=_p(radius), fill=alpha)
    mask = mask.filter(ImageFilter.GaussianBlur(_p(blur)))
    c.im.paste(Image.new("RGB", c.im.size, fill), (0, 0), mask)


def _history_icon(c: Canvas, x, y, size=26.5):
    """Header tile of the «Trade History» modal: sage square, mint clock hand, faint halo."""
    cx, cy = x + size / 2, y + size / 2
    _glow(c, (cx - 26, cy - 26, cx + 26, cy + 26), 26, (40, 50, 68), 160, 3)
    c.rect(x, y, x + size, y + size, fill=HEAD_TILE, r=6)
    c.line([(cx - 1.4, cy - 4.6), (cx - 0.8, cy + 0.4), (cx + 2.6, cy + 3.6)], HAND, 1.9)


def _brand(c: Canvas, cx, cy, h, bg):
    """Binodex mark: two parallel slanted capsules, each a bright mint head with a fading tail."""
    d = h * 0.23                                   # capsule thickness
    ax, ay = h * 0.21, h * 0.40                    # axis direction (top-left → bottom-right)
    heads = ((cx + h * 0.02, cy - h * 0.38, +1), (cx - h * 0.02, cy + h * 0.38, -1))
    for hx, hy, sgn in heads:
        tx, ty = hx + sgn * ax, hy + sgn * ay
        n = 28
        for i in range(n, -1, -1):
            u = i / n
            col = _blend(bg, (88, 190, 150), 0.85 - 0.75 * u)
            c.circle(hx + (tx - hx) * u, hy + (ty - hy) * u, d / 2, fill=col)
        c.circle(hx, hy, d / 2, fill=(132, 248, 192))


def _flag_img(cur: str, d_pt: float) -> tuple[Image.Image, Image.Image] | None:
    f = FLAGS / f"{cur}.png"
    if not f.exists():
        return None
    im = Image.open(f).convert("RGBA").resize((_p(d_pt), _p(d_pt)), Image.LANCZOS)
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, im.size[0] - 1, im.size[1] - 1), fill=255)
    mask = ImageChops.multiply(mask, im.getchannel("A"))
    return im.convert("RGB"), mask


def _coin(c: Canvas, code: str, cx, cy, d_pt: float, ring=CARD):
    """One round flag (or a lettered coin for a currency/asset without a flag)."""
    if ring is not None:
        c.circle(cx, cy, d_pt / 2 + 1.3, fill=ring)
    got = _flag_img(code, d_pt)
    if got:
        img, mask = got
        c.paste(img, cx - d_pt / 2, cy - d_pt / 2, mask)
    else:
        c.circle(cx, cy, d_pt / 2, fill=(62, 76, 110))
        letters = (code or "?")[:3]
        c.text(cx, cy, letters, 700, d_pt * (0.36 if len(letters) > 2 else 0.42), WHITE, "mm")


def _pair_icon(c: Canvas, a: Asset, x, cy, small=False, ring=CARD) -> float:
    """Two overlapping round flags, the quote in front (card: 21.5/25 pt; table: 15/18 pt)."""
    d1, d2, dx = (15.0, 18.0, 10.0) if small else (21.5, 25.0, 14.5)
    _coin(c, a.base, x + d1 / 2, cy + (0.4 if small else 0.6), d1, ring=None)
    if a.quote:
        _coin(c, a.quote, x + d1 / 2 + dx, cy, d2, ring=ring)
        return x + d1 / 2 + dx + d2 / 2
    return x + d1


def _pill(c: Canvas, x, y, text, fg, bg, border=None, size=12.0, weight=500, h=22.0, pad=8.0) -> float:
    w = c.tw(text, weight, size) + pad * 2
    c.rect(x, y, x + w, y + h, fill=bg, outline=border, width=1, r=h / 2)
    c.cap(x + w / 2, y + (h - _cap_ratio(weight, _cyr(text)) * size) / 2, text, weight, size, fg, "m")
    return w


def _demo_pill(c: Canvas, x_right, y, lang: str, h=22.0) -> float:
    """«Demo Account» badge, kept on every demo card (the platform marks the demo the same way)."""
    tx = _t(lang)["demo"]
    w = c.tw(tx, 500, 11.5) + 20
    c.rect(x_right - w, y, x_right, y + h, fill=(52, 58, 82), outline=(90, 98, 128), width=1, r=h / 2)
    c.cap(x_right - w / 2, y + (h - _cap_ratio(500, _cyr(tx)) * 11.5) / 2, tx, 500, 11.5, (226, 232, 246), "m")
    return w


def _footer(c: Canvas, y: float, lines: list[tuple[str, tuple | None]]) -> float:
    """Small centred lines under the screen. A line may carry one coloured figure."""
    for s, hl in lines:
        size = c.fit(s, 500, 10.5, c.w_pt - 40)
        if hl:
            fig, col = hl
            head, _, tail = s.partition(fig)
            x = c.w_pt / 2 - c.tw(s, 500, size) / 2
            c.text(x, y, head, 500, size, MUTED, "lt")
            x += c.tw(head, 500, size)
            c.text(x, y, fig, 600, size, col, "lt")
            c.text(x + c.tw(fig, 600, size), y, tail, 500, size, MUTED, "lt")
        else:
            c.text(c.w_pt / 2, y, s, 500, size, MUTED, "mt")
        y += 15
    return y


def _source_lines(s: Summary, lang: str, sample: bool) -> list[tuple[str, tuple | None]]:
    tx = _t(lang)
    tz = _tz_label(s.trades[-1].close_ts if s.trades else None)
    if sample:
        first = tx["src_sample"]
    elif s.demo:
        first = tx["src_demo"].format(tz=tz)
    else:
        first = tx["src_real_short"].format(tz=tz)
    return [(first, None), (tx["risk"], None)]


def _sample_marks(c: Canvas, lang: str) -> None:
    """Visible on every sample preview: red banner on top + diagonal watermark."""
    tx = _t(lang)
    c.rect(0, 0, c.w_pt, 20, fill=SAMPLE_RED)
    c.text(c.w_pt / 2, 10.5, tx["sample_bar"], 700, 11, WHITE, "mm")
    layer = Image.new("L", (_p(c.w_pt * 1.3), _p(90)), 0)
    ImageDraw.Draw(layer).text((layer.size[0] // 2, layer.size[1] // 2), tx["sample"],
                               font=_font(800, 74, tx["sample"]), fill=58, anchor="mm")
    layer = layer.rotate(28, expand=True, resample=Image.BICUBIC)
    for cy in (0.33, 0.72):
        x = (c.im.size[0] - layer.size[0]) // 2
        y = round(c.im.size[1] * cy - layer.size[1] / 2)
        c.im.paste(Image.new("RGB", layer.size, (255, 255, 255)), (x, y), layer)


def _modal_header(c: Canvas, top: float, sub: str, demo: bool, lang: str) -> None:
    """«Trade History» modal head: top rule, icon tile, title, subtitle, close cross."""
    tx = _t(lang)
    c.line([(0, top + 5), (c.w_pt, top + 5)], (63, 68, 87), 2)
    _history_icon(c, 27, top + 32.7)
    c.cap(72.3, top + 30.7, tx["history"], 600, 19.5, WHITE)
    right = 345.0
    if demo:
        right -= _demo_pill(c, right, top + 27, lang) + 10
    c.cap(72.3, top + 60.3, sub, 400, c.fit(sub, 400, 12.4, 350 - 72.3), LABEL)
    _close_x(c, 362.3, top + 47)


# ─────────────────────────── «Trade History» series ───────────────────────────

HEAD_H = 92.0       # modal head, the first card starts here
CARD_TOP_H = 117.0  # pair + sum/profit part of a trade card
CARD_FOOT_H = 41.0  # opening / closing / duration strip
CARD_H = CARD_TOP_H + CARD_FOOT_H
CARD_GAP = 13.0
PEEK_H = 49.0       # the next card peeking under the fold, then the button
BTN_H = 43.0


def _trade_card(c: Canvas, y: float, t: Trade, a: Asset, lang: str = "en") -> float:
    tx = _t(lang)
    x0, x1 = 20.0, c.w_pt - 20.0
    c.rect(x0, y, x1, y + CARD_H, fill=CARD, outline=CARD_LINE, width=1, r=6)
    # pair row
    cy = y + 33
    _pair_icon(c, a, x0 + 13.3, cy)
    nx = x0 + 61
    c.cap(nx, y + 24, a.name, 500, 15.3, WHITE)
    nx += c.tw(a.name, 500, 15.3) + 8.7
    if a.otc:
        _pill(c, nx, y + 23.3, "OTC", LABEL, OTC_BG, OTC_LINE, 12, 400, 19.4, 9.6)
    up = t.action != "down"
    col = GREEN if up else RED
    word = tx["up" if up else "down"]
    c.cap(x1 - 13.7, y + 27.7, word, 500, 11, col, "r")
    _arrow(c, x1 - 13.7 - c.tw(word, 500, 11) - 20.7, y + 27.4, 10, up, col)
    # sum | profit, the shield and the «open» button
    c.cap(x0 + 13.7, y + 63.7, tx["sum"], 400, 11.7, LABEL)
    amount = usd(t.amount)
    c.cap(x0 + 13.7, y + 85, amount, 600, 14.9, WHITE)
    dx = x0 + max(97.3, 13.7 + c.tw(amount, 600, 14.9) + 14)
    c.line([(dx, y + 64.7), (dx, y + 100.7)], DIV, 1)
    px = dx + 11.7
    c.cap(px, y + 63.7, tx["profit"], 400, 11.7, LABEL)
    rc = _result_color(t)
    ptxt = usd(t.profit, sign=True)
    c.cap(px, y + 85, ptxt, 600, 14.9, rc)
    badge = f"{'+' if t.pct > 0 else ''}{t.pct}%"
    bx = px + c.tw(ptxt, 600, 14.9) + 8.3
    bw = _pill(c, bx, y + 79, badge, rc, _blend(CARD, rc, 0.07), _blend(CARD, rc, 0.17), 11.7, 600, 23.7, 9.7)
    _share_button(c, x1 - 52.7, y + 65.3, 39.4)
    if bx + bw < x1 - 74 - 14:
        _shield(c, x1 - 74, y + 84.7, 10.5)
    # opening / closing / duration
    fy = y + CARD_TOP_H
    c.rect(x0 + 0.5, fy, x1 - 0.5, y + CARD_H - 0.5, fill=FOOT, r=5.5, corners=(False, False, True, True))
    c.line([(x0, fy), (x1, fy)], FOOT_LINE, 1)
    cells = ((22.7, 40.3, "opening", _hms(t.open_ts), _clock), (146.0, 163.0, "closing", _hms(t.close_ts), _flag),
             (261.0, 278.3, "duration", duration(t.duration_s, lang), _stopwatch))
    for i, (ix, lx, key, val, icon) in enumerate(cells):
        icon(c, x0 + ix, fy + 20.5, 8.2)
        room = (cells[i + 1][0] - 9 if i < 2 else x1 - x0 - 4) - lx
        c.cap(x0 + lx, fy + 7.7, tx[key], 400, c.fit(tx[key], 400, 12, room), LABEL)
        c.cap(x0 + lx, fy + 23.7, val, 500, c.fit(val, 500, 12, room), WHITE)
    for dvx in (113.3, 229.3):
        c.line([(x0 + dvx, fy + 12.7), (x0 + dvx, fy + 28.7)], DIV, 1)
    return y + CARD_H + CARD_GAP


def _peek(c: Canvas, y: float, t: Trade, a: Asset, lang: str) -> None:
    """The next card under the fold: its top fades into the page, as when the list scrolls."""
    layer = Canvas(PEEK_H, bg=PAGE, w_pt=c.w_pt)
    _trade_card(layer, 0, t, a, lang=lang)
    img = layer.im.crop((0, 0, layer.im.size[0], _p(PEEK_H - 13)))
    mask = Image.linear_gradient("L").rotate(180).resize(img.size).point(lambda v: int(v * 0.8))
    c.im.paste(img, (0, _p(y)), mask)


def render_series(s: Summary, out: str | Path, lang: str = "en", *,
                  pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """«Trade History»: the newest trades of a series as platform cards, newest first.

    Up to MAX_SERIES_CARDS full cards (+ the next one peeking), then «View All Trades».
    Under the screen one line states the whole series exactly: trades, wins, losses, net.
    """
    if not s.trades:
        raise ValueError("empty series")
    tx = _t(lang)
    rows = s.trades[::-1]
    shown = rows[:MAX_SERIES_CARDS]
    peek = rows[MAX_SERIES_CARDS] if len(rows) > MAX_SERIES_CARDS else None
    top = 20.0 if sample else 0.0
    h = top + HEAD_H + len(shown) * (CARD_H + CARD_GAP) + (PEEK_H if peek else 0) + BTN_H + 21 + 52
    c = Canvas(h, bg=PAGE)
    _modal_header(c, top, tx["history_sub"], s.demo, lang)
    y = top + HEAD_H
    for t in shown:
        y = _trade_card(c, y, t, asset_of(t.asset_id, pairs), lang=lang)
    if peek:
        _peek(c, y, peek, asset_of(peek.asset_id, pairs), lang)
        y += PEEK_H
    c.rect(20, y, c.w_pt - 20, y + BTN_H, fill=CARD, outline=CARD_LINE, width=1, r=6)
    c.cap(c.w_pt / 2, y + (BTN_H - 0.7 * 14) / 2, tx["view_all"], 500, 14, WHITE, "m")
    y += BTN_H + 21
    # below the screen: the exact total of the whole series, then source and risk
    c.line([(0, y - 8), (c.w_pt, y - 8)], (44, 51, 70), 1)
    net = usd(s.net, sign=True)
    total = tx["all"].format(n=s.n, w=s.wins, l=s.losses, net=net)
    lines = [(total, (net, GREEN if s.net > 0 else RED if s.net < 0 else WHITE))]
    lines.append(_source_lines(s, lang, sample)[0])
    _footer(c, y, lines)
    if sample:
        _sample_marks(c, lang)
    return c.save(out)


# ─────────────────────────── «Statistics» with profit dynamics ───────────────────────────

def _nice_up(v: Decimal) -> Decimal:
    """Round a positive amount up to 2 significant digits (1550 → 1600, 37.2 → 38)."""
    if v <= 0:
        return Decimal(0)
    e = v.adjusted() - 1
    q = Decimal(1).scaleb(e)
    return (v / q).to_integral_value(rounding="ROUND_CEILING") * q


def _short(v: Decimal) -> str:
    """Axis label like the platform: $0.00, $950, $1.6k, -$2.5k."""
    if v == 0:
        return "$0.00"
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a >= 1000:
        k = (a / 1000).quantize(Decimal("0.1"))
        txt = f"{k.normalize():f}k"
    else:
        txt = f"{a.quantize(Decimal('1')):f}"
    return f"{sign}${txt}"


def _monotone(pts: list[tuple[float, float]], per: int = 24) -> list[tuple[float, float]]:
    """Fritsch–Carlson monotone cubic through the points: smooth, never overshoots a value."""
    n = len(pts)
    if n < 3:
        return pts
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    d = [(ys[i + 1] - ys[i]) / ((xs[i + 1] - xs[i]) or 1e-9) for i in range(n - 1)]
    m = [d[0]] + [0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2 for i in range(1, n - 1)] + [d[-1]]
    for i in range(n - 1):
        if d[i] == 0:
            m[i] = m[i + 1] = 0.0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        r = a * a + b * b
        if r > 9:
            t = 3 / r ** 0.5
            m[i], m[i + 1] = t * a * d[i], t * b * d[i]
    out = []
    for i in range(n - 1):
        hx = xs[i + 1] - xs[i]
        for k in range(per):
            u = k / per
            h00, h10 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u
            h01, h11 = -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
            out.append((xs[i] + hx * u, h00 * ys[i] + h10 * hx * m[i] + h01 * ys[i + 1] + h11 * hx * m[i + 1]))
    out.append(pts[-1])
    return out


def _split_by_sign(pts: list[tuple[float, float]], zero: float) -> list[tuple[bool, list[tuple[float, float]]]]:
    """Polyline → runs above (True) / below (False) the zero line, split at the crossings."""
    runs: list[tuple[bool, list[tuple[float, float]]]] = []
    eps = 0.01

    def side(y: float) -> bool:
        return y <= zero + eps

    cur = side(pts[0][1])
    run = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        sb = side(b[1])
        if sb != cur:
            f = (zero - a[1]) / (b[1] - a[1]) if b[1] != a[1] else 0.0
            cross = (a[0] + (b[0] - a[0]) * f, zero)
            run.append(cross)
            runs.append((cur, run))
            run, cur = [cross], sb
        run.append(b)
    runs.append((cur, run))
    return runs


def _buckets(s: Summary, lang: str) -> tuple[list[tuple[float, Decimal]], list[tuple[float, str]], str]:
    """Cumulative net at the end of each hour (a day) or each day (longer), like the platform.

    Returns (time, cumulative) points starting at 0, x labels and the tooltip label of the
    last point. Every value is an exact sum of closed trades; the last one is the period net.
    """
    closes = [t.close_ts for t in s.trades]
    if s.day:
        t0 = datetime.strptime(s.day, "%Y-%m-%d").replace(tzinfo=KYIV).timestamp()
    else:
        t0 = datetime.fromtimestamp(closes[0], KYIV).replace(hour=0, minute=0, second=0).timestamp()
    span = closes[-1] - t0
    daily = not s.day and span > 2 * 86400
    step = 86400 if daily else 3600
    n = max(3 if not daily else 2, -(-int(span + 1) // step))
    pts: list[tuple[float, Decimal]] = []
    for i in range(n + 1):
        edge = t0 + i * step
        pts.append((edge, sum((t.profit for t in s.trades if t.close_ts <= edge), Decimal(0))))
    pts[-1] = (pts[-1][0], s.net)
    end = datetime.fromtimestamp(pts[-1][0], KYIV)
    mon = MONTHS.get(lang, MONTHS["en"])[end.month - 1].upper()
    if daily:
        every = 1 if n <= 4 else 2
        labels = [(t0 + i * step, _date(datetime.fromtimestamp(t0 + i * step, KYIV), lang, year=False))
                  for i in range(0, n, every)]
        tip = f"{end.day:02d} {mon}"
    else:
        every = 3 if n <= 12 else 6
        labels = [(t0 + h * 3600, f"{h:02d}:00") for h in range(0, n, every)]
        tip = f"{end.day:02d} {mon}, {end.hour:02d}:00" if end.hour or n < 24 else f"{end.day:02d} {mon}, 24:00"
    return pts, labels, tip


def _chart(c: Canvas, s: Summary, gx0, gx1, dx0, dx1, gy_top, gy_bot, lang: str) -> None:
    """Profit dynamics: dashed grid, top and $0 labels, smooth area line, end marker, tooltip."""
    pts, x_labels, tip = _buckets(s, lang)
    vals = [v for _, v in pts]
    hi = _nice_up(max(max(vals), Decimal(0)) * Decimal("1.25"))
    lo = -_nice_up(-min(vals) * Decimal("1.25")) if min(vals) < 0 else Decimal(0)
    if hi == lo:
        hi = Decimal(1)
    t0, t1 = pts[0][0], pts[-1][0]

    def X(ts: float) -> float:
        return dx0 + (dx1 - dx0) * (ts - t0) / ((t1 - t0) or 1)

    def Y(v: Decimal) -> float:      # pixel position only, never money
        return gy_bot - (gy_bot - gy_top) * float((v - lo) / (hi - lo))

    zero = Y(Decimal(0))
    grid = [gy_top + (gy_bot - gy_top) * i / 3 for i in range(4)]
    if all(abs(g - zero) > 4 for g in grid):
        grid.append(zero)
    for gy in grid:
        gx = gx0
        while gx < gx1:
            c.line([(gx, gy), (min(gx + 3.0, gx1), gy)], GRID, 1)
            gx += 6.5

    def ylab(v: Decimal, cy: float) -> None:
        lab = _short(v)
        w = c.tw(lab, 500, 9.8) + 10
        c.rect(gx0 + 6, cy - 7.5, gx0 + 6 + w, cy + 7.5, fill=YLAB, r=3)
        c.text(gx0 + 6 + w / 2, cy + 0.3, lab, 500, 9.8, LABEL, "mm")

    for tx_, lab in x_labels:
        c.text(X(tx_), gy_bot + 19.5, lab, 400, 10, MUTED, "mm")
    # curve
    raw = [(X(ts), Y(v)) for ts, v in pts]
    line = _monotone(raw)
    W_, H_ = c.im.size
    area = Image.new("L", (W_, H_), 0)
    poly = [(_p(px), _p(py)) for px, py in line] + [(_p(line[-1][0]), _p(zero)), (_p(line[0][0]), _p(zero))]
    ImageDraw.Draw(area).polygon(poly, fill=255)
    grad = Image.new("L", (1, H_), 0)
    top_px, bot_px, z_px = _p(gy_top), _p(gy_bot), _p(zero)
    for yy in range(H_):
        if top_px <= yy < z_px:
            a = 0.03 + 0.24 * ((z_px - yy) / max(1, z_px - top_px))
        elif z_px <= yy <= bot_px:
            a = 0.03 + 0.24 * ((yy - z_px) / max(1, bot_px - z_px))
        else:
            a = 0.0
        grad.putpixel((0, yy), round(255 * a))
    alpha = ImageChops.multiply(area, grad.resize((W_, H_)))
    upper = Image.new("L", (W_, H_), 0)
    ImageDraw.Draw(upper).rectangle((0, 0, W_, z_px), fill=255)
    c.im.paste(Image.new("RGB", (W_, H_), GREEN), (0, 0), ImageChops.multiply(alpha, upper))
    c.im.paste(Image.new("RGB", (W_, H_), RED), (0, 0), ImageChops.multiply(alpha, ImageChops.invert(upper)))
    for above, run in _split_by_sign(line, zero):
        if len(run) > 1:
            c.line(run, GREEN if above else RED, 2.0)
    # labels over the grid: the top level above the chart, $0.00 on its line, the low level
    ylab(hi, gy_top - 17.5)
    if lo < 0:
        ylab(lo, gy_bot)
    ylab(Decimal(0), zero - 1.5)
    # end point, its dashed drop line and the tooltip with the exact period net
    ex, ey = raw[-1]
    ecol = GREEN if s.net > 0 else RED if s.net < 0 else LABEL
    val = usd(s.net, sign=True)
    tw_ = c.tw(tip, 400, 10.3) + c.tw(val, 600, 12) + 26
    bx1 = ex - 14
    bx0 = bx1 - tw_
    if bx0 < gx0:
        bx0, bx1 = ex + 14, ex + 14 + tw_
    by0, by1 = gy_top - 29.5, gy_top - 3.5
    yy = by1 + 3
    while yy < gy_bot:
        c.line([(ex, yy), (ex, min(yy + 3, gy_bot))], (104, 114, 144), 1)
        yy += 6.5
    _glow(c, (bx0, by0 + 3, bx1, by1 + 5), 6, (14, 16, 24), 150, 5)
    c.rect(bx0, by0, bx1, by1, fill=TIP, r=6)
    c.text(bx0 + 10, (by0 + by1) / 2 + 0.4, tip, 400, 10.3, LABEL, "lm")
    c.text(bx1 - 10, (by0 + by1) / 2 + 0.4, val, 600, 12, ecol, "rm")
    c.circle(ex, ey, 9, fill=_blend(PANEL, ecol, 0.22))
    c.circle(ex, ey, 5.4, fill=(16, 28, 30), outline=ecol, width=2.2)


def _tile_icon(c: Canvas, kind: str, cx, cy) -> None:
    col = RED if kind == "worst" else TILE_ICON
    if kind == "trades":
        c.d.polygon([(_p(x), _p(y)) for x, y in ((cx - 6, cy + 5), (cx - 6, cy + 1), (cx - 2, cy - 3),
                                                 (cx + 1, cy), (cx + 6, cy - 5), (cx + 6, cy + 5))], fill=col)
        c.line([(cx - 6, cy + 1), (cx - 2, cy - 3), (cx + 1, cy), (cx + 6, cy - 5)], _blend(col, WHITE, 0.4), 1.2)
    elif kind == "streak":
        c.rect(cx - 7, cy - 5.5, cx + 7, cy + 5.5, fill=col, r=2.5)
        c.line([(cx - 5, cy + 0.5), (cx - 2, cy + 0.5), (cx - 0.5, cy - 2.5), (cx + 1.5, cy + 3), (cx + 3, cy + 0.5),
                (cx + 5, cy + 0.5)], TILE_ICON_BG, 1.4)
    elif kind == "winning":
        c.rect(cx - 6.5, cy - 6.5, cx + 6.5, cy + 6.5, fill=col, r=2.5)
        c.line([(cx - 4, cy + 3), (cx - 1, cy), (cx + 1, cy + 1.5), (cx + 4, cy - 2.5)], TILE_ICON_BG, 1.4)
    elif kind == "volume":
        c.rect(cx - 6.5, cy - 6.5, cx + 6.5, cy + 6.5, fill=col, r=2.5)
        for dx, hh in ((-2.5, 3), (0.5, 6), (3.5, 4.5)):
            c.line([(cx + dx, cy + 3.5), (cx + dx, cy + 3.5 - hh)], TILE_ICON_BG, 1.6)
    elif kind == "net":
        c.rect(cx - 7, cy - 6, cx + 7, cy + 6, fill=col, r=2.5)
        c.rect(cx - 4, cy - 3, cx + 4, cy + 3, outline=TILE_ICON_BG, width=1.3, r=1)
        c.circle(cx, cy, 1.6, fill=TILE_ICON_BG)
    elif kind in ("best", "worst"):
        c.circle(cx - 0.5, cy + 0.5, 6.5, fill=col)
        c.text(cx - 0.5, cy + 0.8, "$", 800, 8.5, TILE_ICON_BG, "mm")
        ay = -6.5 if kind == "best" else 6.5
        c.line([(cx + 3.5, cy + ay), (cx + 7, cy + ay), (cx + 7, cy + ay * 0.45)], col, 1.4)
    elif kind == "wl":
        c.line([(cx - 6.5, cy), (cx - 3.5, cy + 3), (cx + 0.5, cy - 3)], TILE_ICON, 1.7)
        c.line([(cx + 2.5, cy - 2.5), (cx + 6.5, cy + 1.5)], RED, 1.7)
        c.line([(cx + 6.5, cy - 2.5), (cx + 2.5, cy + 1.5)], RED, 1.7)


def _tile(c: Canvas, x0, y0, x1, y1, kind: str, value: str, label: str, info=False):
    c.rect(x0, y0, x1, y1, fill=TILE, outline=TILE_LINE, width=1, r=10)
    icy = (y0 + y1) / 2
    bg = _blend(TILE, RED, 0.14) if kind == "worst" else TILE_ICON_BG
    c.rect(x0 + 11, icy - 12.4, x0 + 35.8, icy + 12.4, fill=bg, r=6)
    _tile_icon(c, kind, x0 + 23.4, icy)
    tx0 = x0 + 44.5
    c.cap(tx0, y0 + 13, value, 500, c.fit(value, 500, 15.3, x1 - tx0 - 8), WHITE)
    size = c.fit(label, 400, 10.2, x1 - tx0 - (22 if info else 6))
    c.cap(tx0, y0 + 32, label, 400, size, LABEL)
    if info:
        ix = tx0 + c.tw(label, 400, size) + 9
        c.circle(ix, y0 + 35.6, 5, fill=_blend(TILE, GREEN, 0.4))
        c.text(ix, y0 + 35.8, "i", 700, 7, (210, 255, 232), "mm")


def _period_label(s: Summary, lang: str, now: datetime | None = None) -> str:
    tx = _t(lang)
    if s.day:
        today = (now or datetime.now(KYIV)).astimezone(KYIV).date()
        d = datetime.strptime(s.day, "%Y-%m-%d").date()
        if d == today:
            return tx["today"]
        if (today - d).days == 1:
            return tx["yesterday"]
        return _date(datetime.strptime(s.day, "%Y-%m-%d"), lang)
    if s.period:
        return s.period
    return _date(datetime.fromtimestamp(s.trades[-1].close_ts, KYIV), lang)


def render_day(s: Summary, out: str | Path, lang: str = "en", *,
               pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False,
               now: datetime | None = None) -> Path:
    """«Statistics»: product, period, account switch, profit dynamics chart and 8 tiles."""
    del pairs
    if not s.trades:
        raise ValueError("no trades in period")
    tx = _t(lang)
    top = 20.0 if sample else 0.0
    p0 = top + 6                     # panel top
    tiles_y = p0 + 499.5
    panel_bot = tiles_y + 4 * 62 - 8 + 20
    h = panel_bot + 50
    c = Canvas(h, bg=PAGE)
    for fx in (14.2, c.w_pt - 14.2):
        c.line([(fx, top), (fx, h)], FRAME_LINE, 0.7)
    px0, px1 = 30.3, c.w_pt - 30.3
    c.rect(px0, p0, px1, panel_bot, fill=PANEL, outline=PANEL_LINE, width=1, r=16)
    sx0, sx1 = px0 + 16.2, px1 - 16.2
    # product selector
    y = p0 + 15.5
    c.rect(sx0, y, sx1, y + 43, fill=PRODUCT, outline=PRODUCT_LINE, width=1, r=7)
    _brand(c, sx0 + 22.5, y + 21.5, 21, PRODUCT)
    c.cap(sx0 + 38.8, y + 11.6, tx["digital"], 500, 7.5, GREEN)
    c.cap(sx0 + 38.8, y + 21.2, tx["options"], 700, 12.3, WHITE)
    c.d.polygon([(_p(sx1 - 25), _p(y + 19.5)), (_p(sx1 - 15), _p(y + 19.5)), (_p(sx1 - 20), _p(y + 24.5))],
                fill=(150, 162, 200))
    # period selector
    y = p0 + 73.5
    c.rect(sx0, y, sx1, y + 39, fill=SELECT, outline=_blend(SELECT, WHITE, 0.06), width=1, r=7)
    period = _period_label(s, lang, now)
    c.cap(sx0 + 15, y + 15.4, period, 400, c.fit(period, 400, 11.6, sx1 - sx0 - 50), (232, 237, 248))
    _chevron(c, sx1 - 21, y + 19.5, WHITE, 4.3, 1.5)
    # account switch (the active half is the account the trades belong to)
    y = p0 + 127
    half = (sx1 - sx0) / 2
    c.rect(sx0, y, sx1, y + 38, fill=SWITCH, outline=SWITCH_LINE, width=1, r=6)
    on_x = sx0 + (half if s.demo else 0)
    c.rect(on_x, y, on_x + half, y + 38, fill=GREEN, r=6)
    for i, key in enumerate(("real", "demo")):
        active = (key == "demo") == s.demo
        lab = tx[key]
        size = c.fit(lab, 400, 13.8, half - 14)
        c.cap(sx0 + half * (i + 0.5), y + 19 - 0.35 * size, lab, 400, size,
              (22, 34, 30) if active else SWITCH_OFF, "m")
    y = p0 + 180.5
    c.line([(px0, y), (px1, y)], (56, 62, 86), 1)
    # profit dynamics
    cx0, cx1 = px0 + 20.2, px1 - 20.2
    c.cap(cx0, p0 + 210, tx["dynamics"], 400, 11.5, SWITCH_OFF)
    ncol = GREEN if s.net > 0 else RED if s.net < 0 else WHITE
    c.cap(cx0, p0 + 229, usd(s.net, sign=True), 500, 19.5, ncol)
    _chart(c, s, cx0, cx1 - 9, cx0 + 22.7, cx1 - 16.8, p0 + 290.5, p0 + 448.6, lang)
    # tiles: values exactly as the platform shows them (no sign on a profit, minus on a loss)
    gap = 8.1
    tw_ = (cx1 - cx0 - gap) / 2
    tiles = [
        ("trades", str(s.n), tx["trades"], False),
        ("streak", str(s.max_win_streak), tx["streak"], True),
        ("winning", f"{s.win_rate}%", tx["winning"], False),
        ("volume", usd(s.volume), tx["volume"], False),
        ("net", usd(s.net), tx["net"], False),
        ("best", usd(s.best), tx["best"], False),
        ("wl", f"{s.wins} / {s.losses}", tx["wl"], False),
        ("worst", usd(s.worst), tx["worst"], False),
    ]
    for i, (kind, val, lab, info) in enumerate(tiles):
        x = cx0 + (i % 2) * (tw_ + gap)
        yy = tiles_y + (i // 2) * 62
        _tile(c, x, yy, x + tw_, yy + 54, kind, val, lab, info)
    _footer(c, panel_bot + 13, _source_lines(s, lang, sample))
    if sample:
        _sample_marks(c, lang)
    return c.save(out)


# ─────────────────────────── trade table ───────────────────────────

def render_table(s: Summary, out: str | Path, lang: str = "en", *,
                 pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """Platform trades table, newest first: pair, side, opening, closing, result + icons."""
    if not s.trades:
        raise ValueError("no trades in period")
    tx = _t(lang)
    rows = s.trades[::-1]
    shown = rows[:MAX_TABLE_ROWS]
    more = len(rows) - len(shown)
    with_prices = all(t.open_price is not None and t.close_price is not None for t in shown)
    top = 20.0 if sample else 0.0
    HH, RH = 42.4, 53.3
    h = top + 84 + HH + RH * len(shown) + (26 if more else 0) + 12 + 43 + 16 + 40
    c = Canvas(h, bg=PAGE)
    period = s.period or (_date(datetime.strptime(s.day, "%Y-%m-%d"), lang) if s.day else "")
    _modal_header(c, top, f"{period} · {tx['product']}".strip(" ·"), s.demo, lang)
    x0, x1 = 12.0, c.w_pt - 12.0
    cols = {"pair": 50.0, "side": 108.0, "open": 154.0, "close": 212.0}
    res_r, share_cx, shield_cx = 310.0, 327.0, 350.0
    heads = {"pair": tx["pair"], "side": tx["side"],
             "open": tx["open_p"] if with_prices else tx["open_t"],
             "close": tx["close_p"] if with_prices else tx["close_t"]}
    y = top + 84
    c.rect(x0, y, x1, y + HH, fill=HEAD_ROW, r=6, corners=(True, True, False, False))
    hcap = y + HH / 2 - 0.35 * 11.3
    edges = list(cols.values()) + [res_r - 40]
    for i, (key, x) in enumerate(cols.items()):
        lx = x0 + 6 if key == "pair" else x
        c.cap(lx, hcap, heads[key], 400, c.fit(heads[key], 400, 11.3, edges[i + 1] - lx - 4), HEAD_TXT)
    c.cap(shield_cx - 9, hcap, tx["result"], 400, 11.3, HEAD_TXT, "r")
    y += HH
    c.rect(x0, y, x1, y + RH * len(shown), fill=ROW)
    for t in shown:
        a = asset_of(t.asset_id, pairs)
        cy = y + RH / 2
        _pair_icon(c, a, x0 + 6, cy, small=True, ring=ROW)
        nsize = c.fit(a.name, 500, 10.4, cols["side"] - cols["pair"] - 5)
        c.cap(cols["pair"], cy - 3.6 - (5.5 if a.otc else 0), a.name, 500, nsize, WHITE)
        if a.otc:
            c.cap(cols["pair"], cy + 4.2, "OTC", 400, 8.5, MUTED)
        up = t.action != "down"
        c.cap(cols["side"], cy - 3.6, tx["up" if up else "down"], 500, 10.4, GREEN if up else RED)
        if with_prices:
            o, cl = price(t.open_price, a.digits), price(t.close_price, a.digits)
        else:
            o, cl = _hms(t.open_ts), _hms(t.close_ts)
        c.cap(cols["open"], cy - 3.6, o, 500, c.fit(o, 500, 10.4, 52), WHITE)
        c.cap(cols["close"], cy - 3.6, cl, 500, c.fit(cl, 500, 10.4, 52), WHITE)
        res = usd(t.profit, sign=True)
        c.cap(res_r, cy - 3.5, res, 500, c.fit(res, 500, 10.2, 62), _result_color(t), "r")
        _open_glyph(c, share_cx, cy, 10.5, (188, 200, 222), 1.4)
        _shield(c, shield_cx, cy, 8.6, (188, 200, 222), 1.3)
        y += RH
        c.line([(x0, y), (x1, y)], ROW_LINE, 1)
    if more:
        c.text(c.w_pt / 2, y + 8, tx["table_more"].format(n=more), 500, 10.5, LABEL, "mt")
        y += 26
    # the period's exact total, in the style of the screen's buttons
    y += 12
    c.rect(x0, y, x1, y + 43, fill=CARD, outline=CARD_LINE, width=1, r=6)
    left = tx["total_line"].format(n=s.n, w=s.wins, l=s.losses) + (
        tx["refunds"].format(r=s.refunds) if s.refunds else "")
    net = usd(s.net, sign=True)
    c.cap(x0 + 14, y + 21.5 - 0.35 * 12, left, 500, c.fit(left, 500, 12, x1 - x0 - 40 - c.tw(net, 600, 13.5)), WHITE)
    c.cap(x1 - 14, y + 21.5 - 0.35 * 13.5, net, 600, 13.5, GREEN if s.net > 0 else RED if s.net < 0 else WHITE, "r")
    _footer(c, y + 43 + 16, _source_lines(s, lang, sample))
    if sample:
        _sample_marks(c, lang)
    return c.save(out)
