"""Result cards in the look of Binodex «Broker Desk», the partner terminal of binodex/broker-web.

Same data and same public API as ``channel_cards`` (``render_series``, ``render_day``,
``render_table``), drawn with the terminal's own design tokens and components instead of the
binodex.app mobile screens:

* tokens from ``src/app/globals.css``: background #0b0e11, sidebar #0e1116, card #12161c,
  secondary #1e2329, border #2b3139, foreground #eaecef, muted #848e9c, primary #80f6bc,
  up #0ecb81, down #f6465d, radius 2–6 px;
* font IBM Plex Sans (``next/font`` in ``layout.tsx``), OFL, shipped in ``assets/fonts``;
* layout of the terminal at phone width (393 CSS px): the app header with the brand mark,
  «Broker Desk» and the DEMO/REAL switch (``app-shell.tsx``), the «History» panel with its
  Closed/Open and All/Real/Demo segments and the mobile trade rows (``history-table.tsx``:
  pair mark, OTC, side, account badge, amount, prices, time, ``#id``), the stat strip and
  the trades table of ``overview-board.tsx``, the area chart of ``price-chart.tsx``.

Every figure is a closed trade of the Broker API (``result_model``): nothing is invented, a
loss is red with its minus, each row carries its Binodex trade id. Which account the trades
belong to is drawn three times (the header switch, the History segment, the badge on each
row) and named in the footer, so a demo card can never pass for a real account.
``sample=True`` adds the red «SAMPLE» bar and watermark used by layout previews.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from bot.services import channel_cards as base
from bot.services.result_model import KYIV, Asset, Summary, Trade, asset_of

FONT_FILES = {400: "IBMPlexSans-Regular.ttf", 500: "IBMPlexSans-Medium.ttf",
              600: "IBMPlexSans-SemiBold.ttf", 700: "IBMPlexSans-Bold.ttf"}

# broker-web/src/app/globals.css (dark theme, the only one the terminal ships)
BG = (11, 14, 17)            # --background #0b0e11
SIDEBAR = (14, 17, 22)       # --sidebar #0e1116
CARD = (18, 22, 28)          # --card #12161c
SECONDARY = (30, 35, 41)     # --secondary / --muted #1e2329
BORDER = (43, 49, 57)        # --border #2b3139
FG = (234, 236, 239)         # --foreground #eaecef
MUTED = (132, 142, 156)      # --muted-foreground #848e9c
PRIMARY = (128, 246, 188)    # --primary #80f6bc
UP = (14, 203, 129)          # --up #0ecb81
DOWN = (246, 70, 93)         # --down #f6465d
SAMPLE_RED = base.SAMPLE_RED

W = 393.0                    # the terminal at phone width, in CSS px (= our points)
MAX_SERIES_ROWS = 6
MAX_SERIES_CARDS = MAX_SERIES_ROWS     # same names as channel_cards, read by the captions
MAX_TABLE_ROWS = 10
MAX_RECENT = 6

TEXT = {
    "en": {
        "desk": "Broker Desk", "history": "History", "closed": "Closed", "open": "Open", "all": "All",
        "real": "Real", "demo": "Demo", "binodex": "Binodex", "desk_hint": "desk", "stats": "Statistics",
        "trades": "Trades", "wl": "Won / Lost", "win_rate": "Win rate", "streak": "Win streak",
        "volume": "Volume", "net": "Net result", "best": "Best trade", "worst": "Worst trade",
        "curve": "Net result", "id": "ID", "side": "Side", "amount": "Amount", "result": "Result",
        "time": "Time", "prev": "Prev", "next": "Next", "refunds": " · {r} refunded",
        "more": "+ {n} more, counted in the totals above", "series": "Series",
        "src_real": "Closed trades of a Binodex REAL account, losses included · time {tz}",
        "src_demo": "DEMO ACCOUNT · virtual money, real quotes · time {tz}",
        "src_sample": "Sample fixture for a layout preview, not trades of any account",
        "risk": "Past results do not guarantee future ones. Trading is high risk.",
        "sample": "SAMPLE", "sample_bar": "SAMPLE DATA · NOT REAL TRADES",
    },
    "ru": {
        "desk": "Broker Desk", "history": "История", "closed": "Закрытые", "open": "Открытые", "all": "Все",
        "real": "Реал", "demo": "Демо", "binodex": "Binodex", "desk_hint": "desk", "stats": "Статистика",
        "trades": "Сделки", "wl": "Плюс / минус", "win_rate": "Доля в плюс", "streak": "Серия побед",
        "volume": "Объём", "net": "Итог", "best": "Лучшая", "worst": "Худшая",
        "curve": "Итог", "id": "ID", "side": "Прогноз", "amount": "Сумма", "result": "Результат",
        "time": "Время", "prev": "Назад", "next": "Далее", "refunds": " · возврат {r}",
        "more": "+ ещё {n}, учтены в итогах выше", "series": "Серия",
        "src_real": "Закрытые сделки РЕАЛЬНОГО счёта Binodex, включая минусы · время {tz}",
        "src_demo": "ДЕМО-СЧЁТ · виртуальные деньги, реальные котировки · время {tz}",
        "src_sample": "Образец для просмотра макета, не сделки какого-либо счёта",
        "risk": "Прошлые результаты не гарантируют будущих. Торговля — высокий риск.",
        "sample": "ОБРАЗЕЦ", "sample_bar": "ОБРАЗЕЦ · НЕ НАСТОЯЩИЕ СДЕЛКИ",
    },
}
MONTHS = {"en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
          "ru": ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")}

CENT = Decimal("0.01")
K = base.K


def _t(lang: str) -> dict[str, str]:
    return TEXT.get(lang, TEXT["en"])


@lru_cache(maxsize=64)
def _font(weight: int, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(base.FONTS / FONT_FILES[weight]), max(1, round(size * K)))


class Canvas(base.Canvas):
    """The base canvas with the terminal's font."""

    def __init__(self, h_pt: float, bg=BG, w_pt: float = W) -> None:
        super().__init__(h_pt, bg=bg, w_pt=w_pt)

    def text(self, x, y, s, weight=400, size=12.0, fill=FG, anchor="la"):
        self.d.text((base._p(x), base._p(y)), s, font=_font(weight, size), fill=fill, anchor=anchor)

    def tw(self, s, weight=400, size=12.0) -> float:
        return self.d.textlength(s, font=_font(weight, size)) / K


def _mix(a, b, t: float):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ─────────────────────────── format.ts ───────────────────────────

def money(x: Decimal, sign: bool = False) -> str:
    """``money()`` of the terminal: en-US, two decimals, no currency sign; ``+`` on a profit."""
    q = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    body = f"{abs(q):,.2f}"
    if q < 0:
        return "-" + body
    return ("+" + body) if sign and q > 0 else body


def _digits(api: int | None, v: Decimal) -> int:
    """``quoteDigits()``: the pair's digits, else by magnitude."""
    if api:
        return min(8, api)
    a = abs(v)
    return 5 if a == 0 else 2 if a >= 100 else 4 if a >= 1 else 5 if a >= Decimal("0.01") else 6 if a >= Decimal(
        "0.0001") else 8


def price(v: Decimal | None, digits: int | None) -> str:
    if v is None:
        return "—"
    return f"{Decimal(v):,.{_digits(digits, Decimal(v))}f}"


def when(ts: int, lang: str, seconds: bool = True) -> str:
    """``when()``: «Dec 16, 14:05:33» (Kyiv time, 24 h like the reference screenshots)."""
    d = datetime.fromtimestamp(ts, KYIV)
    mon = MONTHS.get(lang, MONTHS["en"])[d.month - 1]
    hm = d.strftime("%H:%M:%S" if seconds else "%H:%M")
    return f"{mon} {d.day:02d}, {hm}" if lang == "en" else f"{d.day:02d} {mon}, {hm}"


def _hms(ts: int) -> str:
    return datetime.fromtimestamp(ts, KYIV).strftime("%H:%M:%S")


def _tz(ts: int | None) -> str:
    return base._tz_label(ts)


# ─────────────────────────── brand-mark.tsx (the SVG path, drawn exactly) ───────────────────────────

BRAND_PATH = ("M9 8h8.1c3.35 0 5.5 1.75 5.5 4.35 0 1.65-.95 2.95-2.55 3.55 1.85.6 3.05 2.05 3.05 4.05"
              "C23.1 22.85 20.7 25 16.6 25H9V8Zm3.25 2.55v4.15h4.55c1.55 0 2.55-.75 2.55-2.05s-1-2.1-2.55-2.1"
              "h-4.55Zm0 6.35V22.4h5.15c1.75 0 2.85-.85 2.85-2.25s-1.1-2.25-2.85-2.25h-5.15Z")


def _svg_subpaths(d: str) -> list[list[tuple[float, float]]]:
    """Flatten the M/m H/h V/v C/c S/s Z commands that brand-mark.tsx uses into polygons."""
    toks = re.findall(r"[MmHhVvCcSsZz]|-?(?:\d+\.?\d*|\.\d+)", d)
    out: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    x = y = 0.0
    sx = sy = 0.0
    last_c2: tuple[float, float] | None = None
    i, cmd = 0, ""

    def num() -> float:
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    def cubic(p0, p1, p2, p3):
        for k in range(1, 13):
            t = k / 12
            mt = 1 - t
            cur.append((mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * p3[0],
                        mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * p3[1]))

    while i < len(toks):
        if re.fullmatch(r"[A-Za-z]", toks[i]):
            cmd = toks[i]
            i += 1
        rel = cmd.islower()
        c = cmd.upper()
        if c == "Z":
            if cur:
                out.append(cur)
            cur, x, y, last_c2 = [], sx, sy, None
            continue
        if c == "M":
            nx, ny = num(), num()
            x, y = (x + nx, y + ny) if rel else (nx, ny)
            sx, sy = x, y
            cur = [(x, y)]
            cmd = "l" if rel else "L"
            last_c2 = None
        elif c == "L":
            nx, ny = num(), num()
            x, y = (x + nx, y + ny) if rel else (nx, ny)
            cur.append((x, y))
            last_c2 = None
        elif c == "H":
            nx = num()
            x = x + nx if rel else nx
            cur.append((x, y))
            last_c2 = None
        elif c == "V":
            ny = num()
            y = y + ny if rel else ny
            cur.append((x, y))
            last_c2 = None
        elif c in "CS":
            if c == "C":
                a = [num() for _ in range(6)]
                p1 = (x + a[0], y + a[1]) if rel else (a[0], a[1])
                rest = a[2:]
            else:
                a = [num() for _ in range(4)]
                p1 = (2 * x - last_c2[0], 2 * y - last_c2[1]) if last_c2 else (x, y)
                rest = a
            p2 = (x + rest[0], y + rest[1]) if rel else (rest[0], rest[1])
            p3 = (x + rest[2], y + rest[3]) if rel else (rest[2], rest[3])
            cubic((x, y), p1, p2, p3)
            last_c2, (x, y) = p2, p3
    if cur:
        out.append(cur)
    return out


BRAND_POLYS = _svg_subpaths(BRAND_PATH)


def _brand_mark(c: Canvas, x, y, size) -> None:
    """``<BrandMark>``: #80f6bc square (rx 6 of 32) with the dark «B» — outer shape, then the two
    counters cut back in the mint colour (even-odd fill of the original path)."""
    s = size / 32
    c.rect(x, y, x + size, y + size, fill=PRIMARY, r=6 * s)
    for n, poly in enumerate(BRAND_POLYS):
        pts = [(base._p(x + px * s), base._p(y + py * s)) for px, py in poly]
        c.d.polygon(pts, fill=BG if n == 0 else PRIMARY)


# ─────────────────────────── lucide icons ───────────────────────────

def _clock3(c: Canvas, cx, cy, size, color):
    r = size * 10 / 24
    w = size * 2 / 24
    c.circle(cx, cy, r, outline=color, width=w)
    c.line([(cx, cy - r * 0.6), (cx, cy), (cx + r * 0.6, cy)], color, w)


def _chart_line(c: Canvas, x, y, size, color):
    s, w = size / 24, size * 2 / 24
    c.line([(x + 3 * s, y + 3 * s), (x + 3 * s, y + 21 * s), (x + 21 * s, y + 21 * s)], color, w)
    c.line([(x + 7 * s, y + 16 * s), (x + 11 * s, y + 11 * s), (x + 15 * s, y + 14 * s), (x + 20 * s, y + 7 * s)],
           color, w)


def _arrow_v(c: Canvas, cx, cy, size, up: bool, color):
    """lucide ArrowUp / ArrowDown."""
    s, w = size / 24, size * 2 / 24
    d = -1 if up else 1
    c.line([(cx, cy - 7 * s * d), (cx, cy + 7 * s * d)], color, w)
    c.line([(cx - 7 * s, cy + 0 * s), (cx, cy + 7 * s * d), (cx + 7 * s, cy + 0 * s)], color, w)


def _external(c: Canvas, cx, cy, size, color):
    s, w = size / 24, size * 2 / 24
    x0, y0 = cx - 12 * s, cy - 12 * s
    c.line([(x0 + 15 * s, y0 + 3 * s), (x0 + 21 * s, y0 + 3 * s), (x0 + 21 * s, y0 + 9 * s)], color, w)
    c.line([(x0 + 10 * s, y0 + 14 * s), (x0 + 21 * s, y0 + 3 * s)], color, w)
    c.line([(x0 + 18 * s, y0 + 13 * s), (x0 + 18 * s, y0 + 19 * s), (x0 + 16 * s, y0 + 21 * s),
            (x0 + 5 * s, y0 + 21 * s), (x0 + 3 * s, y0 + 19 * s), (x0 + 3 * s, y0 + 8 * s),
            (x0 + 5 * s, y0 + 6 * s), (x0 + 11 * s, y0 + 6 * s)], color, w)


def _chevron(c: Canvas, cx, cy, size, left: bool, color):
    s, w = size / 24, size * 2 / 24
    d = 1 if left else -1
    c.line([(cx + 3 * s * d, cy - 6 * s), (cx - 3 * s * d, cy), (cx + 3 * s * d, cy + 6 * s)], color, w)


# ─────────────────────────── components ───────────────────────────

def _app_header(c: Canvas, y: float, demo: bool) -> float:
    """``app-shell.tsx`` header: bg-sidebar h-12, brand mark, «Broker Desk», DEMO|REAL switch."""
    c.rect(0, y, c.w_pt, y + 48, fill=SIDEBAR)
    c.line([(0, y + 47.5), (c.w_pt, y + 47.5)], _mix(SIDEBAR, FG, 0.06), 1)
    _brand_mark(c, 12, y + 10, 28)
    c.text(48, y + 24.5, "Broker Desk", 600, 13, FG, "lm")
    # the account switch, active side on bg-secondary
    items = ("demo", "real")
    widths = [c.tw(i.upper(), 400, 11) + 16 for i in items]
    x = c.w_pt - 12 - sum(widths)
    c.rect(x, y + 10, x + sum(widths), y + 38, fill=SIDEBAR, outline=_mix(SIDEBAR, FG, 0.10), width=1, r=4)
    for item, w in zip(items, widths):
        on = (item == "demo") == demo
        if on:
            c.rect(x + 0.5, y + 10.5, x + w - 0.5, y + 37.5, fill=SECONDARY,
                   r=3.5, corners=(item == "demo", item == "real", item == "real", item == "demo"))
        c.text(x + w / 2, y + 24.5, item.upper(), 400, 11, FG if on else MUTED, "mm")
        x += w
    return y + 48


def _seg(c: Canvas, x, y, items: list[tuple[str, bool]]) -> float:
    """``Seg``: h-7 rounded-[2px] border, active item bg-secondary text-foreground."""
    widths = [c.tw(lab, 400, 11) + 20 for lab, _ in items]
    total = sum(widths)
    c.rect(x, y, x + total, y + 28, outline=BORDER, width=1, r=2)
    for (lab, on), w in zip(items, widths):
        if on:
            c.rect(x + 0.5, y + 0.5, x + w - 0.5, y + 27.5, fill=SECONDARY)
        c.text(x + w / 2, y + 14.5, lab, 400, 11, FG if on else MUTED, "mm")
        x += w
    return total


def _chip(c: Canvas, x, y, label, hint=None, link=False) -> float:
    """``TerminalJump`` chips: bg-primary/12 text-primary h-7 rounded-md px-2 text-[11px]."""
    w = c.tw(label, 400, 11) + 16 + (c.tw(hint, 400, 11) + 4 if hint else 0) + (16 if link else 0)
    c.rect(x, y, x + w, y + 28, fill=_mix(BG, PRIMARY, 0.12), r=4)
    tx = x + 8
    c.text(tx, y + 14.5, label, 400, 11, PRIMARY, "lm")
    tx += c.tw(label, 400, 11) + 4
    if hint:
        c.text(tx, y + 14.5, hint, 400, 11, _mix(BG, PRIMARY, 0.6), "lm")
    if link:
        _external(c, tx + 6, y + 14, 12, PRIMARY)
    return w


def _history_bar(c: Canvas, y: float, demo: bool, lang: str, title: str | None = None, icon=_clock3) -> float:
    """History panel header at phone width (flex-col gap-2 px-3 py-2): title, jump chips, segments."""
    tx = _t(lang)
    title = title or tx["history"]
    y += 8
    icon(c, 19, y + 9, 14, PRIMARY) if icon is _clock3 else icon(c, 12, y + 2, 14, PRIMARY)
    c.text(32, y + 9.5, title, 500, 13, FG, "lm")
    y += 19 + 8
    x = 12 + _chip(c, 12, y, "Broker Desk", tx["desk_hint"]) + 6
    _chip(c, x, y, "Binodex", link=True)
    y += 28 + 8
    x = 12 + _seg(c, 12, y, [(tx["closed"], True), (tx["open"], False)]) + 6
    _seg(c, x, y, [(tx["all"], False), (tx["real"], not demo), (tx["demo"], demo)])
    y += 28 + 8
    c.line([(0, y - 0.5), (c.w_pt, y - 0.5)], _mix(BG, FG, 0.06), 1)
    return y


def _flag(c: Canvas, code: str, cx, cy, d: float, ring: bool) -> None:
    got = base._flag_img(code, d)
    if got:
        img, mask = got
        c.paste(img, cx - d / 2, cy - d / 2, mask)
    else:
        c.circle(cx, cy, d / 2, fill=SECONDARY)
        c.text(cx, cy, code[:3], 600, d * 0.34, MUTED, "mm")
    if ring:
        c.circle(cx, cy, d / 2 + 0.5, outline=BG, width=1)


def _pair_mark(c: Canvas, a: Asset, x, y, size=32.0) -> None:
    """``PairMark``: two round flags at 72 % — base top-left, quote top-right with a border;
    a non-forex asset falls back to the square initials mark."""
    d = size * 0.72
    if a.quote and base._flag_img(a.base, d) and base._flag_img(a.quote, d):
        _flag(c, a.base, x + d / 2, y + d / 2, d, False)
        _flag(c, a.quote, x + size - d / 2, y + d / 2, d, True)
    else:
        c.rect(x, y, x + size, y + size, fill=SECONDARY, r=3)
        c.text(x + size / 2, y + size / 2 + 0.5, (a.base or "?")[:3].upper(), 600, 10, MUTED, "mm")


def _side_badge(c: Canvas, x, cy, action: str, lang: str) -> float:
    up = action != "down"
    col = UP if up else DOWN
    _arrow_v(c, x + 6, cy, 12, up, col)
    word = "UP" if up else "DOWN"
    c.text(x + 16, cy + 0.5, word, 400, 11, col, "lm")
    return 16 + c.tw(word, 400, 11)


def _account_badge(c: Canvas, x, cy, demo: bool) -> float:
    """``AccountBadge``: rounded-[2px] px-1.5 py-0.5 text-[10px] uppercase."""
    word = "DEMO" if demo else "REAL"
    w = c.tw(word, 400, 10) + 12
    c.rect(x, cy - 8, x + w, cy + 8, fill=SECONDARY if demo else _mix(BG, PRIMARY, 0.15), r=2)
    c.text(x + w / 2, cy + 0.5, word, 400, 10, MUTED if demo else PRIMARY, "mm")
    return w


def _res_color(t: Trade):
    return UP if t.profit > 0 else DOWN if t.profit < 0 else MUTED


ROW_H = 78.0


def _mobile_row(c: Canvas, y: float, t: Trade, a: Asset, lang: str) -> float:
    """``MobileRow`` of history-table.tsx (px-3 py-2.5, gap-2.5)."""
    _pair_mark(c, a, 12, y + 12)
    x = 54.0
    ly = y + 19
    c.text(x, ly, a.name, 500, 13, FG, "lm")
    if a.otc:
        c.text(x + c.tw(a.name, 500, 13) + 4, ly + 1, "OTC", 400, 10, PRIMARY, "lm")
    c.text(c.w_pt - 12, ly, money(t.profit, sign=True), 400, 13, _res_color(t), "rm")
    ly += 21
    x += _side_badge(c, x, ly, t.action, lang) + 8
    if not t.is_demo:                         # demo: marked once, by the header's Demo tab
        x += _account_badge(c, x, ly, t.is_demo) + 8
    amt = money(t.amount)
    c.text(x, ly + 0.5, amt, 400, 11, MUTED, "lm")
    x += c.tw(amt, 400, 11) + 8
    pr = price(t.open_price, a.digits) if t.open_price is not None else ""
    if pr:
        if t.close_price is not None:
            pr += " → " + price(t.close_price, a.digits)
        c.text(x, ly + 0.5, pr, 400, 11, MUTED, "lm")
    ly += 19
    c.text(54, ly, f"{when(t.close_ts, lang)} · #{t.id}", 400, 11, MUTED, "lm")
    c.line([(0, y + ROW_H - 0.5), (c.w_pt, y + ROW_H - 0.5)], BORDER, 1)
    return y + ROW_H


def _stats_grid(c: Canvas, y: float, cells: list[tuple[str, str, Any]]) -> float:
    """``Stat`` cells of overview-board.tsx (grid-cols-2 border-b, px-3 py-2, 11 px label / 15 px value)."""
    rows = (len(cells) + 1) // 2
    for i, (label, value, col) in enumerate(cells):
        x = 12 + (i % 2) * (c.w_pt / 2)
        yy = y + (i // 2) * 46
        c.text(x, yy + 8, label, 400, 11, MUTED)
        c.text(x, yy + 24, value, 400, 15, col or FG)
    y += rows * 46
    c.line([(0, y - 0.5), (c.w_pt, y - 0.5)], BORDER, 1)
    return y


def _footer(c: Canvas, y: float, shown: int, total: int, lang: str) -> float:
    """Pagination bar of history-table.tsx (h-10 border-t): «from-to», Prev, page, Next."""
    tx = _t(lang)
    c.text(12, y + 20.5, f"1-{shown}" if shown else "0-0", 400, 11, MUTED, "lm")
    xr = c.w_pt - 12
    nw = c.tw(tx["next"], 400, 12) + 30
    dim = _mix(BG, MUTED, 0.4)
    c.rect(xr - nw, y + 6, xr, y + 34, outline=BORDER, width=1, r=2)
    c.text(xr - nw + 8, y + 20.5, tx["next"], 400, 12, MUTED if total > shown else dim, "lm")
    _chevron(c, xr - 12, y + 20, 14, False, MUTED if total > shown else dim)
    xr -= nw + 4
    c.text(xr - 16, y + 20.5, "1", 400, 12, MUTED, "mm")
    xr -= 36
    pw = c.tw(tx["prev"], 400, 12) + 30
    c.rect(xr - pw, y + 6, xr, y + 34, outline=BORDER, width=1, r=2)
    _chevron(c, xr - pw + 12, y + 20, 14, True, dim)
    c.text(xr - pw + 22, y + 20.5, tx["prev"], 400, 12, dim, "lm")
    return y + 40


def _disclosure(c: Canvas, y: float, demo: bool, lang: str, ts: int | None, sample: bool) -> float:
    tx = _t(lang)
    c.line([(0, y), (c.w_pt, y)], BORDER, 1)
    y += 12
    if sample:
        first, col = tx["src_sample"], MUTED
    elif demo:
        first, col = "", MUTED                # demo: the header's Demo tab is the one mark
    else:
        first, col = tx["src_real"].format(tz=_tz(ts)), MUTED
    for s, fill in ((first, col), (tx["risk"], MUTED)):
        if not s:
            continue
        size = c.fit(s, 400, 10.5, c.w_pt - 24)
        c.text(c.w_pt / 2, y, s, 400, size, fill, "mt")
        y += 15
    return y


def _sample_marks(c: Canvas, lang: str) -> None:
    tx = _t(lang)
    c.rect(0, 0, c.w_pt, 20, fill=SAMPLE_RED)
    c.text(c.w_pt / 2, 10.5, tx["sample_bar"], 700, 11, (255, 255, 255), "mm")
    layer = Image.new("L", (base._p(c.w_pt * 1.3), base._p(90)), 0)
    ImageDraw.Draw(layer).text((layer.size[0] // 2, layer.size[1] // 2), tx["sample"],
                               font=_font(700, 74), fill=52, anchor="mm")
    layer = layer.rotate(28, expand=True, resample=Image.BICUBIC)
    for cy in (0.33, 0.72):
        x = (c.im.size[0] - layer.size[0]) // 2
        y = round(c.im.size[1] * cy - layer.size[1] / 2)
        c.im.paste(Image.new("RGB", layer.size, (255, 255, 255)), (x, y), layer)


def _summary_cells(s: Summary, lang: str) -> list[tuple[str, str, Any]]:
    tx = _t(lang)
    ncol = UP if s.net > 0 else DOWN if s.net < 0 else FG
    trades = str(s.n) + (tx["refunds"].format(r=s.refunds) if s.refunds else "")
    return [(tx["trades"], trades, FG), (tx["wl"], f"{s.wins} / {s.losses}", FG),
            (tx["volume"], money(s.volume), FG), (tx["net"], money(s.net, sign=True), ncol)]


# ─────────────────────────── screens ───────────────────────────

def _history_screen(s: Summary, out, lang: str, pairs, sample: bool, limit: int) -> Path:
    if not s.trades:
        raise ValueError("no trades")
    rows = s.trades[::-1]
    shown = rows[:limit]
    more = len(rows) - len(shown)
    top = 20.0 if sample else 0.0
    h = top + 48 + 107 + 92 + ROW_H * len(shown) + (26 if more else 0) + 40 + 50
    c = Canvas(h)
    y = _app_header(c, top, s.demo)
    y = _history_bar(c, y, s.demo, lang)
    y = _stats_grid(c, y, _summary_cells(s, lang))
    for t in shown:
        y = _mobile_row(c, y, t, asset_of(t.asset_id, pairs), lang)
    if more:
        c.text(c.w_pt / 2, y + 7, _t(lang)["more"].format(n=more), 400, 11, MUTED, "mt")
        y += 26
    y = _footer(c, y, len(shown), len(rows), lang)
    _disclosure(c, y, s.demo, lang, s.trades[-1].close_ts, sample)
    if sample:
        _sample_marks(c, lang)
    return c.save(out)


def render_series(s: Summary, out: str | Path, lang: str = "en", *,
                  pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """The series as the terminal's History panel: totals of ALL its trades on top, the newest
    MAX_SERIES_ROWS rows below."""
    if not s.trades:
        raise ValueError("empty series")
    return _history_screen(s, out, lang, pairs, sample, MAX_SERIES_ROWS)


def render_table(s: Summary, out: str | Path, lang: str = "en", *,
                 pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """The period's trades as the History panel, newest first (MAX_TABLE_ROWS rows)."""
    if not s.trades:
        raise ValueError("no trades in period")
    return _history_screen(s, out, lang, pairs, sample, MAX_TABLE_ROWS)



def _nice_step(span: Decimal, target: int = 4) -> Decimal:
    raw = span / target if span > 0 else Decimal(1)
    mag = Decimal(10) ** (len(str(int(raw))) - 1) if raw >= 1 else Decimal("0.01")
    for m in (1, 2, Decimal("2.5"), 5, 10):
        if raw <= mag * m:
            return mag * m
    return mag * 10


def _axis(lo: Decimal, hi: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """Round axis bounds and step for the desk chart (exact Decimal)."""
    step = _nice_step(hi - lo)
    a = (lo / step).to_integral_value(rounding="ROUND_FLOOR") * step
    b = (hi / step).to_integral_value(rounding="ROUND_CEILING") * step
    if a == b:
        b = a + step
    return a, b, step

def _area_chart(c: Canvas, s: Summary, x0, y0, x1, y1, lang: str) -> None:
    """``price-chart.tsx`` look: chart-stage backdrop, primary area series (0.28 → 0.02 fill),
    right price scale with #2b3139 border and #848e9c text, last-value label."""
    # chart-stage: dark vertical gradient + a faint mint glow
    bg = Image.new("RGB", (base._p(x1 - x0), base._p(y1 - y0)))
    grad = Image.linear_gradient("L").resize(bg.size)
    bg = Image.composite(Image.new("RGB", bg.size, (6, 8, 12)), Image.new("RGB", bg.size, (16, 21, 28)), grad)
    c.paste(bg, x0, y0)
    scale_w = 58.0
    px0, px1, py0, py1 = x0 + 8, x1 - scale_w, y0 + 16, y1 - 34
    t0 = datetime.fromtimestamp(s.trades[0].open_ts, KYIV).timestamp()
    t1 = max(s.trades[-1].close_ts, t0 + 1)
    pts_v = [(t0, Decimal(0))]
    for ts, v in s.curve:            # LineType.WithSteps: the value changes only at a close
        pts_v += [(ts, pts_v[-1][1]), (ts, v)]
    lo = min(v for _, v in pts_v)
    hi = max(v for _, v in pts_v)
    a, b, step = _axis(lo, hi)
    span = float(b - a) or 1.0

    def X(ts: float) -> float:
        return px0 + (px1 - px0) * (ts - t0) / (t1 - t0)

    def Y(v: Decimal) -> float:
        return py1 - (py1 - py0) * float(v - a) / span   # pixels only

    # horizontal grid + price scale
    v = a
    while v <= b:
        yy = Y(v)
        c.line([(x0, yy), (px1, yy)], _mix(BG, FG, 0.05), 1)
        if py0 - 8 <= yy <= y1 - 30:
            c.text(x1 - 6, yy, money(v), 400, 10, MUTED, "rm")
        v += step
    c.line([(px1, y0), (px1, y1)], BORDER, 1)
    c.line([(x0, y1 - 22), (x1, y1 - 22)], BORDER, 1)
    # time scale
    for k in range(4):
        ts = t0 + (t1 - t0) * (k + 0.5) / 4
        d = datetime.fromtimestamp(ts, KYIV)
        lab = d.strftime("%H:%M") if (t1 - t0) < 86400 * 1.5 else when(int(ts), lang).split(",")[0]
        c.text(X(ts), y1 - 11, lab, 400, 10, MUTED, "mm")
    pts = [(X(ts), Y(v)) for ts, v in pts_v]
    # area fill: rgba(128,246,188,0.28) at the line → 0.02 at the bottom
    mask = Image.new("L", c.im.size, 0)
    md = ImageDraw.Draw(mask)
    poly = [(base._p(px), base._p(py)) for px, py in pts] + [(base._p(pts[-1][0]), base._p(py1)),
                                                             (base._p(pts[0][0]), base._p(py1))]
    md.polygon(poly, fill=255)
    fade = Image.linear_gradient("L").resize((c.im.size[0], base._p(py1 - py0)))
    fade = fade.point(lambda p: int(0.28 * 255 - (0.28 - 0.02) * p))
    full = Image.new("L", c.im.size, 0)
    full.paste(fade, (0, base._p(py0)))
    mask = Image.composite(full, Image.new("L", c.im.size, 0), mask)
    c.im.paste(Image.new("RGB", c.im.size, PRIMARY), (0, 0), mask)
    c.line(pts, PRIMARY, 2)
    # price line + last-value label on the scale
    ly = pts[-1][1]
    xx = x0
    while xx < px1:
        c.line([(xx, ly), (min(xx + 4, px1), ly)], _mix(BG, PRIMARY, 0.55), 1)
        xx += 8
    lab = money(s.net, sign=True)
    lw = c.tw(lab, 500, 10) + 10
    c.rect(px1 + 1, ly - 9, px1 + 1 + max(lw, scale_w - 4), ly + 9, fill=PRIMARY, r=2)
    c.text(px1 + 1 + max(lw, scale_w - 4) / 2, ly + 0.5, lab, 500, 10, BG, "mm")
    c.circle(pts[-1][0], ly, 3.5, fill=PRIMARY, outline=BG, width=1.5)


def render_day(s: Summary, out: str | Path, lang: str = "en", *,
               pairs: dict[int, dict[str, Any]] | None = None, sample: bool = False) -> Path:
    """Statistics as the terminal's overview board: Stat strip, the net result as an area
    chart, and the board's recent-trades table (ID, Side, Amount, Result, Time)."""
    del pairs
    if not s.trades:
        raise ValueError("no trades in period")
    tx = _t(lang)
    recent = s.trades[::-1][:MAX_RECENT]
    more = s.n - len(recent)
    top = 20.0 if sample else 0.0
    h = top + 48 + 107 + 4 * 46 + 32 + 210 + 36 + 34 * len(recent) + (26 if more else 0) + 12 + 50
    c = Canvas(h)
    y = _app_header(c, top, s.demo)
    period = s.period or (datetime.strptime(s.day, "%Y-%m-%d").strftime("%d.%m.%Y") if s.day else "")
    y = _history_bar(c, y, s.demo, lang, title=f"{tx['stats']} · {period}".strip(" ·"), icon=_chart_line)
    ncol = UP if s.net > 0 else DOWN if s.net < 0 else FG
    cells = [
        (tx["trades"], str(s.n) + (tx["refunds"].format(r=s.refunds) if s.refunds else ""), FG),
        (tx["win_rate"], f"{s.win_rate}%", FG),
        (tx["wl"], f"{s.wins} / {s.losses}", FG),
        (tx["streak"], str(s.max_win_streak), FG),
        (tx["volume"], money(s.volume), FG),
        (tx["net"], money(s.net, sign=True), ncol),
        (tx["best"], money(s.best, sign=True), UP if s.best > 0 else FG),
        (tx["worst"], money(s.worst, sign=True), DOWN if s.worst < 0 else FG),
    ]
    y = _stats_grid(c, y, cells)
    # small bar above the chart, like the board's h-8 bar
    c.text(12, y + 16.5, tx["curve"], 400, 12, MUTED, "lm")
    c.text(c.w_pt - 12, y + 16.5, money(s.net, sign=True), 500, 12, ncol, "rm")
    c.line([(0, y + 31.5), (c.w_pt, y + 31.5)], BORDER, 1)
    y += 32
    _area_chart(c, s, 0, y, c.w_pt, y + 210, lang)
    y += 210
    c.line([(0, y), (c.w_pt, y)], BORDER, 1)
    # overview-board table
    cols = [(12, tx["id"], "l"), (100, tx["side"], "l"), (205, tx["amount"], "r"), (288, tx["result"], "r"),
            (c.w_pt - 12, tx["time"], "r")]
    for x, lab, al in cols:
        c.text(x, y + 18.5, lab, 500, 12, FG, al + "m")
    y += 36
    c.line([(0, y - 0.5), (c.w_pt, y - 0.5)], BORDER, 1)
    for t in recent:
        cy = y + 17
        c.text(12, cy, f"#{t.id}", 400, 12, FG, "lm")
        up = t.action != "down"
        c.text(100, cy, "UP" if up else "DOWN", 400, 12, UP if up else DOWN, "lm")
        c.text(205, cy, money(t.amount), 400, 12, FG, "rm")
        c.text(288, cy, money(t.profit, sign=True), 400, 12, _res_color(t), "rm")
        tm = _hms(t.close_ts) if s.day else when(t.close_ts, lang, seconds=False)
        c.text(c.w_pt - 12, cy, tm, 400, c.fit(tm, 400, 12, 82), MUTED, "rm")
        y += 34
        c.line([(0, y - 0.5), (c.w_pt, y - 0.5)], BORDER, 1)
    if more:
        c.text(c.w_pt / 2, y + 7, tx["more"].format(n=more), 400, 11, MUTED, "mt")
        y += 26
    _disclosure(c, y + 12, s.demo, lang, s.trades[-1].close_ts, sample)
    if sample:
        _sample_marks(c, lang)
    return c.save(out)
