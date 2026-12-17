"""Result cards for the channel/bot: «Trade History», «Statistics», trade table.

Drawn locally with Pillow (no headless browser on Railway) in the platform's dark/mint
look: the same palette, card geometry and type scale as the Binodex mobile screens, at
393 pt wide and 3 px/pt (1179 px, a phone screenshot). Everything is supersampled 2x and
downscaled, so circles, curves and text edges are antialiased.

Every figure comes from ``result_model.Summary`` / ``Trade``, i.e. from closed trades of the
Broker API. Nothing is generated here: a loss is drawn red with its real minus, a refund
grey; the account pill says which account the trades belong to; each trade card carries its
Binodex trade id so it can be found in the platform history. ``sample=True`` stamps a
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

PAGE = (35, 42, 59)
CARD = (30, 37, 53)
FOOT = (35, 42, 60)
PANEL = (35, 41, 63)
SELECT = (56, 65, 96)
TILE = (39, 45, 66)
ICON_BG = (44, 66, 72)
HEAD_ROW = (55, 64, 93)
ROW = (38, 43, 62)
ROW_LINE = (51, 56, 75)
BORDER = (58, 64, 80)
LABEL = (148, 171, 206)
MUTED = (125, 139, 166)
WHITE = (255, 255, 255)
GREEN = (128, 246, 188)
GREEN_DARK = (15, 42, 34)
RED = (244, 114, 114)
GREY = (148, 171, 206)
HEAD_TILE = (108, 157, 138)
SAMPLE_RED = (235, 87, 87)

TEXT = {
    "en": {
        "history": "Trade History", "history_sub": "Closed positions and their results",
        "sum": "Sum", "profit": "Profit", "opening": "Opening:", "closing": "Closing:",
        "duration": "Duration:", "trade_id": "Trade ID", "real": "Real Account", "demo": "Demo Account",
        "all": "All {n} trades · {w} won, {l} lost · net {net}",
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
        "sample": "SAMPLE", "sample_bar": "SAMPLE DATA · NOT REAL TRADES",
        "src_sample": "Sample fixture for a layout preview, not trades of any account",
        "up": "UP", "down": "DOWN", "digital": "Digital", "options": "OPTIONS",
    },
    "ru": {
        "history": "История сделок", "history_sub": "Закрытые позиции и их результат",
        "sum": "Сумма", "profit": "Прибыль", "opening": "Открытие:", "closing": "Закрытие:",
        "duration": "Длительность:", "trade_id": "ID сделки", "real": "Реальный счёт", "demo": "Демо-счёт",
        "all": "Сделок: {n} · плюс {w}, минус {l} · итог {net}",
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
MAX_TABLE_ROWS = 15


def _t(lang: str) -> dict[str, str]:
    return TEXT.get(lang, TEXT["en"])


def _tz_label(ts: int | None) -> str:
    if not ts:
        return "Kyiv"
    off = datetime.fromtimestamp(ts, KYIV).utcoffset()
    hours = int(off.total_seconds() // 3600) if off else 0
    return f"Kyiv (UTC{'+' if hours >= 0 else '-'}{abs(hours)})"


@lru_cache(maxsize=64)
def _font(weight: int, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Onest-{weight}.ttf"), max(1, round(size * K)))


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
        self.d.text((_p(x), _p(y)), s, font=_font(weight, size), fill=fill, anchor=anchor)

    def tw(self, s, weight=500, size=12.0) -> float:
        return self.d.textlength(s, font=_font(weight, size)) / K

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


# ─────────────────────────── icons (drawn, not copied) ───────────────────────────

def _arrow(c: Canvas, x, y, size, up: bool, color):
    """↗ / ↘ in a ``size`` box whose top-left is (x, y)."""
    m = size * 0.22
    if up:
        a, b = (x + m, y + size - m), (x + size - m, y + m)
        head = [(b[0] - size * 0.42, b[1]), b, (b[0], b[1] + size * 0.42)]
    else:
        a, b = (x + m, y + m), (x + size - m, y + size - m)
        head = [(b[0] - size * 0.42, b[1]), b, (b[0], b[1] - size * 0.42)]
    c.line([a, b], color, size * 0.11)
    c.line(head, color, size * 0.11)


def _clock(c: Canvas, cx, cy, r, color, hand=CARD):
    c.circle(cx, cy, r, fill=color)
    c.line([(cx, cy - r * 0.55), (cx, cy), (cx + r * 0.38, cy + r * 0.22)], hand, r * 0.17)


def _flag(c: Canvas, cx, cy, r, color):
    x0 = cx - r * 0.55
    c.line([(x0, cy + r * 0.95), (x0, cy - r * 0.9)], color, r * 0.16)
    pts = [(x0, cy - r * 0.85), (cx + r * 0.75, cy - r * 0.65), (cx + r * 0.35, cy - r * 0.25),
           (cx + r * 0.8, cy + r * 0.2), (x0, cy + r * 0.05)]
    c.d.polygon([(_p(px), _p(py)) for px, py in pts], fill=color)


def _stopwatch(c: Canvas, cx, cy, r, color, hand=CARD):
    c.circle(cx, cy + r * 0.12, r * 0.86, fill=color)
    c.rect(cx - r * 0.28, cy - r * 1.02, cx + r * 0.28, cy - r * 0.82, fill=color, r=r * 0.06)
    c.line([(cx, cy + r * 0.12), (cx, cy - r * 0.38)], hand, r * 0.17)


def _shield(c: Canvas, cx, cy, r, color):
    """Outline shield with a check — the platform's «protected trade» mark."""
    pts = [(cx, cy - r), (cx + r * 0.85, cy - r * 0.62), (cx + r * 0.8, cy + r * 0.05),
           (cx + r * 0.5, cy + r * 0.62), (cx, cy + r), (cx - r * 0.5, cy + r * 0.62),
           (cx - r * 0.8, cy + r * 0.05), (cx - r * 0.85, cy - r * 0.62), (cx, cy - r)]
    c.line(pts, color, r * 0.13)
    c.line([(cx - r * 0.36, cy + r * 0.02), (cx - r * 0.08, cy + r * 0.3), (cx + r * 0.4, cy - r * 0.26)],
           color, r * 0.13)


def _share(c: Canvas, x0, y0, size, color, border):
    """Square outlined button with the «open in a new window» arrow."""
    c.rect(x0, y0, x0 + size, y0 + size, outline=border, width=1, r=6)
    cx, cy, r = x0 + size / 2, y0 + size / 2, size * 0.2
    w = r * 0.16
    c.line([(cx + r * 0.1, cy - r), (cx - r, cy - r), (cx - r, cy + r), (cx + r, cy + r), (cx + r, cy - r * 0.1)],
           color, w)
    c.line([(cx - r * 0.05, cy + r * 0.05), (cx + r * 1.05, cy - r * 1.05)], color, w)
    c.line([(cx + r * 0.35, cy - r * 1.05), (cx + r * 1.05, cy - r * 1.05), (cx + r * 1.05, cy - r * 0.35)], color, w)


def _chevron(c: Canvas, x, y, color, s=5.0):
    c.line([(x - s, y - s * 0.5), (x, y + s * 0.5), (x + s, y - s * 0.5)], color, 1.6)


def _history_icon(c: Canvas, x, y, size=32.0):
    """Header tile: muted green rounded square with a clock, soft glow."""
    glow = Image.new("L", c.im.size, 0)
    ImageDraw.Draw(glow).rounded_rectangle((_p(x), _p(y), _p(x + size), _p(y + size)), radius=_p(8), fill=110)
    glow = glow.filter(ImageFilter.GaussianBlur(_p(6)))
    c.im.paste(Image.new("RGB", c.im.size, HEAD_TILE), (0, 0), glow)
    c.rect(x, y, x + size, y + size, fill=HEAD_TILE, r=8)
    cx, cy = x + size / 2, y + size / 2
    c.line([(cx - 2, cy - 7), (cx - 2, cy + 1), (cx + 4, cy + 5)], (232, 255, 243), 2.6)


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
    got = _flag_img(code, d_pt)
    if got:
        img, mask = got
        c.paste(img, cx - d_pt / 2, cy - d_pt / 2, mask)
    else:
        c.circle(cx, cy, d_pt / 2, fill=(62, 76, 110))
        letters = (code or "?")[:3]
        c.text(cx, cy, letters, 700, d_pt * (0.36 if len(letters) > 2 else 0.42), WHITE, "mm")
    if ring is not None:
        c.circle(cx, cy, d_pt / 2 + 1.0, outline=ring, width=2.0)


def _pair_icon(c: Canvas, a: Asset, x, cy, small=False):
    """Two overlapping round flags, like the platform (back 24, front 28; table: 18/21)."""
    d1, d2 = (18.0, 21.0) if small else (24.0, 28.0)
    _coin(c, a.base, x + d1 / 2, cy + (1.5 if not small else 1.0), d1, ring=None)
    if a.quote:
        _coin(c, a.quote, x + d1 / 2 + (12 if not small else 9) + (d2 - d1) / 2, cy, d2 - 4, ring=CARD)
    return x + (40 if not small else 30)


def _pill(c: Canvas, x, y, text, fg, bg, border=None, size=12.0, weight=500, h=22.0, pad=8.0) -> float:
    w = c.tw(text, weight, size) + pad * 2
    c.rect(x, y, x + w, y + h, fill=bg, outline=border, width=1, r=h / 2)
    c.text(x + w / 2, y + h / 2 + 0.6, text, weight, size, fg, "mm")
    return w


def _blend(a, b, t: float):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _account_pill(c: Canvas, x_right, y, demo: bool, lang: str) -> None:
    tx = _t(lang)["demo" if demo else "real"]
    w = c.tw(tx, 600, 11.5) + 20
    if demo:
        c.rect(x_right - w, y, x_right, y + 24, fill=(52, 58, 82), outline=(90, 98, 128), width=1, r=12)
        c.text(x_right - w / 2, y + 12.6, tx, 600, 11.5, (226, 232, 246), "mm")
    else:
        c.rect(x_right - w, y, x_right, y + 24, fill=GREEN, r=12)
        c.text(x_right - w / 2, y + 12.6, tx, 600, 11.5, GREEN_DARK, "mm")


def _result_color(t: Trade):
    return GREEN if t.win else RED if t.loss else GREY


def _hms(ts: int) -> str:
    return datetime.fromtimestamp(ts, KYIV).strftime("%H:%M:%S")


def _source_footer(c: Canvas, y: float, demo: bool, lang: str, ts: int | None, sample: bool = False) -> float:
    tx = _t(lang)
    line1 = tx["src_sample"] if sample else (tx["src_demo"] if demo else tx["src_real"]).format(tz=_tz_label(ts))
    for s in (line1, tx["risk"]):
        size = c.fit(s, 500, 10.5, c.w_pt - 40)
        c.text(c.w_pt / 2, y, s, 500, size, MUTED, "mt")
        y += 15
    return y


def _sample_marks(c: Canvas, lang: str) -> None:
    """Visible on every sample preview: red banner on top + diagonal watermark."""
    tx = _t(lang)
    c.rect(0, 0, c.w_pt, 20, fill=SAMPLE_RED)
    c.text(c.w_pt / 2, 10.5, tx["sample_bar"], 700, 11, WHITE, "mm")
    layer = Image.new("L", (_p(c.w_pt * 1.3), _p(90)), 0)
    ImageDraw.Draw(layer).text((layer.size[0] // 2, layer.size[1] // 2), tx["sample"],
                               font=_font(800, 74), fill=58, anchor="mm")
    layer = layer.rotate(28, expand=True, resample=Image.BICUBIC)
    for cy in (0.33, 0.72):
        x = (c.im.size[0] - layer.size[0]) // 2
        y = round(c.im.size[1] * cy - layer.size[1] / 2)
        c.im.paste(Image.new("RGB", layer.size, (255, 255, 255)), (x, y), layer)


# ─────────────────────────── «Trade History» series ───────────────────────────

CARD_H = 146.0
FOOT_H = 38.0


def _trade_card(c: Canvas, y: float, t: Trade, a: Asset, faded: bool = False, lang: str = "en") -> float:
    x0, x1 = 20.0, c.w_pt - 20.0
    if faded:                                     # the platform's next card peeking under the fold
        layer = Canvas(46, bg=PAGE, w_pt=c.w_pt)
        _trade_card(layer, 0, t, a, lang=lang)
        img = layer.im
        mask = Image.linear_gradient("L").rotate(180).resize(img.size)
        mask = mask.point(lambda v: int(v * 0.85))
        c.im.paste(img, (0, _p(y)), mask)
        return y + 46
    c.rect(x0, y, x1, y + CARD_H, fill=CARD, outline=BORDER, width=1, r=5)
    # pair row
    cy = y + 30
    nx = _pair_icon(c, a, x0 + 12, cy) + 7
    c.text(nx, cy + 0.5, a.name, 600, 16.5, WHITE, "lm")
    nx += c.tw(a.name, 600, 16.5) + 9
    if a.otc:
        _pill(c, nx, cy - 11, "OTC", LABEL, _blend(CARD, WHITE, 0.06), _blend(CARD, WHITE, 0.10), 11.5, 500)
    up = t.action != "down"
    col = GREEN if up else RED
    word = _t(lang)["up" if up else "down"]
    ww = c.tw(word, 500, 12.5)
    c.text(x1 - 12, cy + 0.5, word, 500, 12.5, col, "rm")
    _arrow(c, x1 - 12 - ww - 22, cy - 8, 16, up, col)
    # body row
    by = y + 57
    c.text(x0 + 12, by, _t(lang)["sum"], 500, 12, LABEL)
    c.text(x0 + 12, by + 17, usd(t.amount), 600, 17, WHITE)
    vx = x0 + 12 + max(76.0, c.tw(usd(t.amount), 600, 17) + 12)
    c.line([(vx, by - 2), (vx, by + 37)], BORDER, 1)
    px = vx + 12
    c.text(px, by, _t(lang)["profit"], 500, 12, LABEL)
    rc = _result_color(t)
    ptxt = usd(t.profit, sign=True)
    c.text(px, by + 17, ptxt, 600, 17, rc)
    badge = f"{'+' if t.pct > 0 else ''}{t.pct}%"
    _pill(c, px + c.tw(ptxt, 600, 17) + 8, by + 14.5, badge, rc, _blend(CARD, rc, 0.07),
          _blend(CARD, rc, 0.16), 11.5, 600, 23, 8)
    # right: the platform's shield + «open» button; above them, small, the Binodex trade id
    # (lets anyone find this exact trade in the platform history)
    sx = x1 - 12 - 37
    pill_end = px + c.tw(ptxt, 600, 17) + 8 + c.tw(badge, 600, 11.5) + 16
    _share(c, sx, by + 1, 37, (206, 214, 232), BORDER)
    if pill_end < sx - 38:
        _shield(c, sx - 24, by + 19.5, 12.5, (206, 214, 232))
    c.text(x1 - 12, by - 4, f"ID {t.id}", 500, 9.5, MUTED, "rb")
    # footer
    fy = y + CARD_H - FOOT_H
    c.rect(x0 + 0.5, fy, x1 - 0.5, y + CARD_H - 0.5, fill=FOOT, r=4.5, corners=(False, False, True, True))
    c.line([(x0, fy), (x1, fy)], BORDER, 1)
    cells = (("opening", _hms(t.open_ts), _clock), ("closing", _hms(t.close_ts), _flag),
             ("duration", duration(t.duration_s, lang), _stopwatch))
    cw = (x1 - x0) / 3
    for i, (key, val, icon) in enumerate(cells):
        cx = x0 + 12 + i * cw + (6 if i else 0)
        icon(c, cx + 9, fy + FOOT_H / 2, 9, (118, 132, 160))
        c.text(cx + 25, fy + 7.5, _t(lang)[key], 500, 11.5, LABEL)
        c.text(cx + 25, fy + 22, val, 500, 12, WHITE)
        if i:
            dx = x0 + i * cw - 2
            c.line([(dx, fy + 11), (dx, fy + FOOT_H - 11)], BORDER, 1)
    return y + CARD_H + 12


def render_series(s: Summary, out: str | Path, lang: str = "en", *,
                  pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """«Trade History»: the newest trades of a series as platform cards, newest first.

    Shows up to MAX_SERIES_CARDS full cards (+ the next one faded); the bottom bar always
    carries the number of ALL trades of the series and its exact net result.
    """
    if not s.trades:
        raise ValueError("empty series")
    tx = _t(lang)
    rows = s.trades[::-1]
    shown = rows[:MAX_SERIES_CARDS]
    peek = rows[MAX_SERIES_CARDS] if len(rows) > MAX_SERIES_CARDS else None
    top = 20.0 if sample else 0.0
    h = top + 92 + len(shown) * (CARD_H + 12) + (46 + 12 if peek else 0) + 44 + 14 + 40
    c = Canvas(h)
    c.line([(0, top + 3.7), (c.w_pt, top + 3.7)], (64, 69, 90), 2)
    _history_icon(c, 24, top + 30)
    c.text(72, top + 28, tx["history"], 600, 20, WHITE)
    c.text(72, top + 56, tx["history_sub"], 400, 12, LABEL)
    _account_pill(c, c.w_pt - 20, top + 31, s.demo, lang)
    y = top + 91
    for t in shown:
        y = _trade_card(c, y, t, asset_of(t.asset_id, pairs), lang=lang)
    if peek:
        y = _trade_card(c, y, peek, asset_of(peek.asset_id, pairs), faded=True, lang=lang) + 12
    # «View All Trades» bar → the whole series with its exact total
    c.rect(20, y, c.w_pt - 20, y + 44, fill=CARD, outline=BORDER, width=1, r=5)
    net_txt = usd(s.net, sign=True)
    bar = tx["all"].format(n=s.n, w=s.wins, l=s.losses, net=net_txt)
    head, _, _ = bar.partition(net_txt)
    size = c.fit(bar, 600, 14, c.w_pt - 64)
    x = c.w_pt / 2 - c.tw(bar, 600, size) / 2
    c.text(x, y + 22.5, head, 600, size, WHITE, "lm")
    c.text(x + c.tw(head, 600, size), y + 22.5, net_txt, 600, size,
           GREEN if s.net > 0 else RED if s.net < 0 else WHITE, "lm")
    y += 44 + 14
    _source_footer(c, y, s.demo, lang, s.trades[-1].close_ts, sample)
    if sample:
        _sample_marks(c, lang)
    return c.save(out)


# ─────────────────────────── «Statistics» with profit dynamics ───────────────────────────

def _nice_step(span: Decimal, target: int = 4) -> Decimal:
    raw = span / target if span > 0 else Decimal(1)
    mag = Decimal(10) ** (len(str(int(raw))) - 1) if raw >= 1 else Decimal("0.01")
    for m in (1, 2, Decimal("2.5"), 5, 10):
        if raw <= mag * m:
            return mag * m
    return mag * 10


def _axis(lo: Decimal, hi: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    step = _nice_step(hi - lo)
    a = (lo / step).to_integral_value(rounding="ROUND_FLOOR") * step
    b = (hi / step).to_integral_value(rounding="ROUND_CEILING") * step
    if a == b:
        b = a + step
    return a, b, step


def _ease(u: float) -> float:
    return u * u * (3 - 2 * u)


def _curve_points(s: Summary, t0: float, t1: float, X, Y, n: int = 420) -> list[tuple[float, float]]:
    """Cumulative net over time, sampled for drawing.

    Each trade moves the line by exactly its realized profit, in a short eased step that ends
    at the trade's close (flat in between). Steps of trades that close close together add up
    instead of overlapping, so the curve never shows a value the account did not pass through
    beyond the ease itself, and the last point is exactly the period's net.
    """
    w = (t1 - t0) * 0.012
    steps = [(ts, float(t.profit)) for ts, t in zip((c[0] for c in s.curve), s.trades)]  # pixels only
    end = max(ts for ts, _ in steps)
    pts = []
    for i in range(n + 1):
        t = t0 + (end - t0) * i / n
        v = 0.0
        for ts, p in steps:
            if t >= ts:
                v += p
            elif t > ts - w:
                v += p * _ease((t - (ts - w)) / w)
        pts.append((X(t), Y(Decimal(str(round(v, 6))))))
    pts[-1] = (X(end), Y(s.net))
    return pts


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


def _chart(c: Canvas, s: Summary, x0, y0, x1, y1, t0: float, t1: float, x_labels: list[tuple[float, str]],
           tip: str) -> None:
    vals = [Decimal(0)] + [v for _, v in s.curve]
    lo, hi, step = _axis(min(vals), max(vals))
    span = float(hi - lo)

    def X(ts: float) -> float:
        return x0 + (x1 - x0) * min(max((ts - t0) / (t1 - t0), 0.0), 1.0)

    def Y(v: Decimal) -> float:      # pixel position only, never money
        return y1 - (y1 - y0) * float(v - lo) / span

    zero = Y(Decimal(0))
    # grid + y labels (pill labels like the platform)
    v = lo
    while v <= hi:
        gy = Y(v)
        dash = 3.0
        gx = x0
        while gx < x1:
            c.line([(gx, gy), (min(gx + dash, x1), gy)], (66, 74, 98) if v else (92, 101, 128), 1)
            gx += dash * 2.3
        v += step
    for v in (hi, Decimal(0), lo):
        if v == lo and v == 0:
            continue
        lab = usd_short(v) if v else "$0.00"
        w = c.tw(lab, 500, 10) + 10
        c.rect(x0 - w - 6, Y(v) - 9, x0 - 6, Y(v) + 9, fill=(28, 33, 48), r=4)
        c.text(x0 - 6 - w / 2, Y(v) + 0.5, lab, 500, 10, LABEL, "mm")
    for tx_, lab in x_labels:
        c.text(X(tx_), y1 + 16, lab, 500, 10.5, LABEL, "mt")

    pts = _curve_points(s, t0, t1, X, Y)
    end_x, end_y = pts[-1]
    W_, H_ = c.im.size
    # area between the curve and zero: green above, red below, fading toward zero
    area = Image.new("L", (W_, H_), 0)
    poly = [(_p(px), _p(py)) for px, py in pts] + [(_p(end_x), _p(zero)), (_p(pts[0][0]), _p(zero))]
    ImageDraw.Draw(area).polygon(poly, fill=255)
    grad = Image.new("L", (1, H_), 0)
    top_px, bot_px, z_px = _p(y0), _p(y1), _p(zero)
    for yy in range(H_):
        if top_px <= yy < z_px:
            a = 0.04 + 0.30 * ((z_px - yy) / max(1, z_px - top_px))
        elif z_px <= yy <= bot_px:
            a = 0.04 + 0.30 * ((yy - z_px) / max(1, bot_px - z_px))
        else:
            a = 0.0
        grad.putpixel((0, yy), round(255 * a))
    alpha = ImageChops.multiply(area, grad.resize((W_, H_)))
    upper = Image.new("L", (W_, H_), 0)
    ImageDraw.Draw(upper).rectangle((0, 0, W_, z_px), fill=255)
    lower = ImageChops.invert(upper)
    c.im.paste(Image.new("RGB", (W_, H_), GREEN), (0, 0), ImageChops.multiply(alpha, upper))
    c.im.paste(Image.new("RGB", (W_, H_), RED), (0, 0), ImageChops.multiply(alpha, lower))
    # the line itself, green above zero and red below
    for above, run in _split_by_sign(pts, zero):
        if len(run) > 1:
            c.line(run, GREEN if above else RED, 2.2)
    # end marker + tooltip with the exact final figure
    ecol = GREEN if s.net > 0 else RED if s.net < 0 else LABEL
    gx = end_x
    gyy = end_y
    while gyy < y1:
        c.line([(gx, gyy), (gx, min(gyy + 3, y1))], (110, 120, 150), 1)
        gyy += 6.5
    c.circle(end_x, end_y, 8.5, fill=_blend(PANEL, ecol, 0.22))
    c.circle(end_x, end_y, 5.2, fill=(16, 28, 30), outline=ecol, width=2.2)
    val = usd(s.net, sign=True)
    tw_ = c.tw(tip, 500, 10.5) + c.tw(val, 700, 12) + 30
    bx1 = min(end_x + tw_ * 0.25, x1 + 10)
    bx0 = max(bx1 - tw_, x0 - 30)
    by0 = max(end_y - 46, y0 - 34)
    c.rect(bx0, by0, bx0 + tw_, by0 + 26, fill=(20, 24, 34), r=6)
    c.text(bx0 + 11, by0 + 13.5, tip, 500, 10.5, LABEL, "lm")
    c.text(bx0 + tw_ - 11, by0 + 13.5, val, 700, 12, ecol, "rm")


def _tile_icon(c: Canvas, kind: str, cx, cy) -> None:
    col = GREEN
    if kind == "trades":
        c.line([(cx - 6, cy + 3), (cx - 2, cy - 1), (cx + 1, cy + 2), (cx + 6, cy - 4)], col, 1.6)
        c.line([(cx - 6, cy + 6), (cx + 6, cy + 6)], col, 1.6)
    elif kind == "streak":
        c.line([(cx - 7, cy + 1), (cx - 3, cy + 1), (cx - 1, cy - 4), (cx + 2, cy + 5), (cx + 4, cy - 1),
                (cx + 7, cy - 1)], col, 1.7)
    elif kind == "winning":
        c.line([(cx - 6, cy + 4), (cx - 1, cy - 1), (cx + 2, cy + 2), (cx + 6, cy - 3)], col, 1.6)
        c.line([(cx + 2, cy - 3), (cx + 6, cy - 3), (cx + 6, cy + 1)], col, 1.6)
    elif kind == "volume":
        for dx, hh in ((-4.5, 5), (0, 9), (4.5, 7)):
            c.line([(cx + dx, cy + 6), (cx + dx, cy + 6 - hh)], col, 2.4)
    elif kind == "net":
        c.rect(cx - 7, cy - 6, cx + 7, cy + 6, outline=col, width=1.5, r=3)
        c.circle(cx, cy, 2.4, outline=col, width=1.5)
    elif kind == "best":
        c.circle(cx - 1, cy + 1, 5.5, fill=col)
        c.text(cx - 1, cy + 1.3, "$", 800, 8, GREEN_DARK, "mm")
        c.line([(cx + 3.5, cy - 6.5), (cx + 7, cy - 6.5), (cx + 7, cy - 3)], col, 1.4)
    elif kind == "wl":
        c.line([(cx - 6, cy), (cx - 3, cy + 3), (cx + 1, cy - 3)], GREEN, 1.7)
        c.line([(cx + 3, cy - 2), (cx + 7, cy + 2)], RED, 1.7)
        c.line([(cx + 7, cy - 2), (cx + 3, cy + 2)], RED, 1.7)
    elif kind == "worst":
        c.circle(cx - 1, cy - 1, 5.5, fill=RED)
        c.text(cx - 1, cy - 0.7, "$", 800, 8, (60, 20, 24), "mm")
        c.line([(cx + 3.5, cy + 6.5), (cx + 7, cy + 6.5), (cx + 7, cy + 3)], RED, 1.4)


def _tile(c: Canvas, x0, y0, x1, y1, kind: str, value: str, label: str, color=WHITE, info=False):
    c.rect(x0, y0, x1, y1, fill=TILE, outline=(55, 62, 86), width=1, r=11)
    ic = RED if kind == "worst" else GREEN
    c.rect(x0 + 9, (y0 + y1) / 2 - 15, x0 + 39, (y0 + y1) / 2 + 15, fill=_blend(TILE, ic, 0.13), r=8)
    _tile_icon(c, kind, x0 + 24, (y0 + y1) / 2)
    tx0 = x0 + 48
    size = c.fit(value, 600, 17, x1 - tx0 - 8)
    c.text(tx0, y0 + 11, value, 600, size, color)
    c.text(tx0, y0 + 34, label, 500, 10.8, LABEL)
    if info:
        ix = tx0 + c.tw(label, 500, 10.8) + 9
        c.circle(ix, y0 + 40.5, 5.5, fill=_blend(TILE, GREEN, 0.35))
        c.text(ix, y0 + 40.8, "i", 700, 7.5, (200, 255, 228), "mm")


def _period_bounds(s: Summary, lang: str = "en") -> tuple[float, float, list[tuple[float, str]], str, str]:
    """Chart time domain, x labels, period label, tooltip date."""
    if s.day:
        start = datetime.strptime(s.day, "%Y-%m-%d").replace(tzinfo=KYIV).timestamp()
        labels = [(start + h * 3600, f"{h:02d}:00") for h in (0, 6, 12, 18)]
        d = datetime.strptime(s.day, "%Y-%m-%d")
        return start, start + 86400, labels, _date(d, lang), _date(d, lang).upper()
    first, last = s.trades[0].close_ts, s.trades[-1].close_ts
    start = datetime.fromtimestamp(first, KYIV).replace(hour=0, minute=0, second=0).timestamp()
    end = max(last + 1, start + 86400)
    n = 4
    labels = [(start + (end - start) * i / n,
               _date(datetime.fromtimestamp(start + (end - start) * i / n, KYIV), lang, year=False))
              for i in range(n)]
    tip = _date(datetime.fromtimestamp(last, KYIV), lang).upper()
    return start, end, labels, s.period or tip.title(), tip


def render_day(s: Summary, out: str | Path, lang: str = "en", *,
               pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """«Statistics»: account switch, period, profit dynamics chart and 8 tiles."""
    del pairs
    if not s.trades:
        raise ValueError("no trades in period")
    tx = _t(lang)
    top = 20.0 if sample else 0.0
    h = top + 72 + 16 + 56 + 52 + 54 + 24 + 74 + 170 + 46 + 4 * (57 + 8.5) + 22 + 50
    c = Canvas(h)
    c.text(24, top + 26, tx["stats"], 600, 25, WHITE)
    px0, px1 = 20.0, c.w_pt - 20.0
    py0 = top + 72
    c.rect(px0, py0, px1, h - 50, fill=PANEL, outline=(58, 66, 92), width=1, r=16)
    ix0, ix1 = px0 + 16, px1 - 16
    # product selector
    y = py0 + 16
    c.rect(ix0, y, ix1, y + 44, fill=(30, 35, 54), outline=(66, 74, 100), width=1, r=7)
    for dx, lo_, hi_, b0, b1, col in ((0, 31, 13, 26, 17, GREEN), (9, 33, 19, 30, 23, RED)):
        cx_ = ix0 + 18 + dx
        c.line([(cx_, y + hi_), (cx_, y + lo_)], col, 1.2)
        c.rect(cx_ - 2.6, y + b1, cx_ + 2.6, y + b0, fill=col, r=0.8)
    c.text(ix0 + 38, y + 14.5, tx["digital"], 500, 9, GREEN, "ls")
    c.text(ix0 + 38, y + 30, tx["options"], 700, 15, WHITE, "ls")
    c.d.polygon([(_p(ix1 - 22), _p(y + 20)), (_p(ix1 - 12), _p(y + 20)), (_p(ix1 - 17), _p(y + 25.5))],
                fill=LABEL)
    # period selector
    t0, t1, x_labels, period, tip = _period_bounds(s, lang)
    y += 56
    c.rect(ix0, y, ix1, y + 40, fill=SELECT, r=7)
    c.text(ix0 + 16, y + 20.5, period, 500, 15, (232, 237, 248), "lm")
    _chevron(c, ix1 - 20, y + 20, WHITE, 5)
    # account switch
    y += 52
    half = (ix1 - ix0) / 2
    c.rect(ix0, y, ix1, y + 38, fill=(33, 39, 61), outline=(70, 78, 104), width=1, r=6)
    on_x = ix0 if not s.demo else ix0 + half
    c.rect(on_x, y, on_x + half, y + 38, fill=GREEN, r=6)
    c.text(ix0 + half / 2, y + 19.5, tx["real"], 500, 14.5, GREEN_DARK if not s.demo else LABEL, "mm")
    c.text(ix0 + half * 1.5, y + 19.5, tx["demo"], 500, 14.5, GREEN_DARK if s.demo else LABEL, "mm")
    y += 54
    c.line([(px0, y), (px1, y)], (58, 66, 92), 1)
    # profit dynamics
    y += 24
    c.text(ix0 + 4, y, tx["dynamics"], 500, 13, LABEL)
    ncol = GREEN if s.net > 0 else RED if s.net < 0 else WHITE
    c.text(ix0 + 4, y + 18, usd(s.net, sign=True), 600, 22, ncol)
    cy0 = y + 74
    cy1 = cy0 + 170
    _chart(c, s, ix0 + 50, cy0, ix1 - 6, cy1, t0, t1, x_labels, tip)
    # tiles
    y = cy1 + 46
    gap = 8.5
    tw_ = (ix1 - ix0 - gap) / 2
    tiles = [
        ("trades", str(s.n), tx["trades"] + (tx["refunds"].format(r=s.refunds) if s.refunds else ""),
         WHITE, False),
        ("streak", str(s.max_win_streak), tx["streak"], WHITE, True),
        ("winning", f"{s.win_rate}%", tx["winning"], WHITE, False),
        ("volume", usd(s.volume), tx["volume"], WHITE, False),
        ("net", usd(s.net, sign=True), tx["net"], ncol, False),
        ("best", usd(s.best, sign=True), tx["best"], WHITE, False),
        ("wl", f"{s.wins} / {s.losses}", tx["wl"], WHITE, False),
        ("worst", usd(s.worst, sign=True), tx["worst"], RED if s.worst < 0 else WHITE, False),
    ]
    for i, (kind, val, lab, col, info) in enumerate(tiles):
        x = ix0 + (i % 2) * (tw_ + gap)
        yy = y + (i // 2) * (57 + gap)
        _tile(c, x, yy, x + tw_, yy + 57, kind, val, lab, col, info)
    _source_footer(c, h - 38, s.demo, lang, s.trades[-1].close_ts, sample)
    if sample:
        _sample_marks(c, lang)
    return c.save(out)


# ─────────────────────────── trade table ───────────────────────────

def render_table(s: Summary, out: str | Path, lang: str = "en", *,
                 pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """Platform-style table of the period's trades, newest first: pair, side, prices, result."""
    if not s.trades:
        raise ValueError("no trades in period")
    tx = _t(lang)
    rows = s.trades[::-1]
    shown = rows[:MAX_TABLE_ROWS]
    more = len(rows) - len(shown)
    with_prices = all(t.open_price is not None and t.close_price is not None for t in shown)
    top = 20.0 if sample else 0.0
    RH = 50.0
    h = top + 92 + 44 + RH * len(shown) + (30 if more else 0) + 56 + 60
    c = Canvas(h)
    _history_icon(c, 24, top + 28)
    c.text(72, top + 26, tx["history"], 600, 20, WHITE)
    period = s.period or (_date(datetime.strptime(s.day, "%Y-%m-%d"), lang) if s.day else "")
    c.text(72, top + 54, f"{period} · {tx['product']}".strip(" ·"), 400, 12, LABEL)
    _account_pill(c, c.w_pt - 16, top + 29, s.demo, lang)
    x0, x1 = 12.0, c.w_pt - 12.0
    y = top + 84
    cols = [(x0 + 12, "pair", "la"), (x0 + 116, "side", "la"), (x0 + 192, "open", "ma"),
            (x0 + 256, "close", "ma"), (x1 - 12, "result", "ra")]
    heads = {"pair": tx["pair"], "side": tx["side"], "result": tx["result"],
             "open": tx["open_p"] if with_prices else tx["open_t"],
             "close": tx["close_p"] if with_prices else tx["close_t"]}
    c.rect(x0, y, x1, y + 44, fill=HEAD_ROW, r=6, corners=(True, True, False, False))
    for cx, key, anc in cols:
        c.text(cx, y + 22.5, heads[key], 500, 13, (196, 208, 230), anc[0] + "m")
    y += 44
    c.rect(x0, y, x1, y + RH * len(shown), fill=ROW)
    for t in shown:
        a = asset_of(t.asset_id, pairs)
        cy = y + RH / 2
        nx = _pair_icon(c, a, x0 + 10, cy, small=True) + 5
        c.text(nx, cy - (6 if a.otc else 0), a.name, 600, 12, WHITE, "lm")
        if a.otc:
            c.text(nx, cy + 8, "OTC", 500, 9.5, LABEL, "lm")
        up = t.action != "down"
        c.text(cols[1][0], cy, tx["up" if up else "down"], 500, 13, GREEN if up else RED, "lm")
        if with_prices:
            o, cl = price(t.open_price, a.digits), price(t.close_price, a.digits)
        else:
            o, cl = _hms(t.open_ts), _hms(t.close_ts)
        c.text(cols[2][0], cy, o, 500, c.fit(o, 500, 12.5, 58), WHITE, "mm")
        c.text(cols[3][0], cy, cl, 500, c.fit(cl, 500, 12.5, 58), WHITE, "mm")
        res = usd(t.profit, sign=True)
        c.text(x1 - 12, cy, res, 600, c.fit(res, 600, 13, 74), _result_color(t), "rm")
        y += RH
        c.line([(x0, y), (x1, y)], ROW_LINE, 1)
    if more:
        c.text(c.w_pt / 2, y + 9, tx["table_more"].format(n=more), 500, 11, LABEL, "mt")
        y += 30
    # totals
    y += 10
    c.rect(x0, y, x1, y + 46, fill=CARD, outline=BORDER, width=1, r=6)
    left = tx["total_line"].format(n=s.n, w=s.wins, l=s.losses) + (
        tx["refunds"].format(r=s.refunds) if s.refunds else "")
    c.text(x0 + 14, y + 23.5, left, 600, c.fit(left, 600, 13, x1 - x0 - 130), WHITE, "lm")
    ncol = GREEN if s.net > 0 else RED if s.net < 0 else WHITE
    c.text(x1 - 14, y + 23.5, usd(s.net, sign=True), 700, 15, ncol, "rm")
    y += 46 + 16
    _source_footer(c, y, s.demo, lang, s.trades[-1].close_ts, sample)
    if sample:
        _sample_marks(c, lang)
    return c.save(out)
