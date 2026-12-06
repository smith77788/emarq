"""Premium session-result card (ШЕФ 14.11.2026).

The card chrome is the premium 3D MINT layout ШЕФ approved (PROFIT headline,
hero watermark, glass panel, per-cycle chips). Inside the panel: a clean,
EVEN-SPACED session graph modelled on the POCKET ROBOT reference —

  • every cycle gets an EQUAL-width zone, separated by crisp dividers,
  • each step inside a cycle is a marker evenly spaced across its zone
    (blue = cycle start, green = win close, red = loss close),
  • the price line is real (settled close prices), dashed line = opening price,
  • a light price ladder on the right.

Honest data only (prices / wins / losses / cycles come from settled trades).
HTML + inline SVG → chromium headless. Falls back to matplotlib on any failure.
"""
from __future__ import annotations

import html
from datetime import datetime, timezone
from pathlib import Path

from bot.services.session_chart import TradePoint

_ROOT = Path(__file__).resolve().parent.parent.parent
_FONTS = (_ROOT / "design" / "fonts").as_posix()
_HEROES = _ROOT / "design" / "heroes"

W = H = 1080

# Локализация подписей карточки (self-contained — рендер идёт в потоке chromium,
# от языка лида, который прокидывается параметром lang).
_CARD_TXT = {
    "ru": {"kick_win": "РЕЗУЛЬТАТ СЕССИИ", "kick_lose": "СЕССИЯ ЗАВЕРШЕНА",
           "chart": "ГРАФИК СЕССИИ", "cycle": "Цикл",
           "l_start": "старт цикла", "l_win": "плюс", "l_lose": "минус"},
    "en": {"kick_win": "SESSION RESULT", "kick_lose": "SESSION OVER",
           "chart": "SESSION CHART", "cycle": "Cycle",
           "l_start": "cycle start", "l_win": "win", "l_lose": "loss"},
    "uk": {"kick_win": "РЕЗУЛЬТАТ СЕСІЇ", "kick_lose": "СЕСІЮ ЗАВЕРШЕНО",
           "chart": "ГРАФІК СЕСІЇ", "cycle": "Цикл",
           "l_start": "старт циклу", "l_win": "плюс", "l_lose": "мінус"},
}
# Формы множественного числа: step / cycle / trade.
_CARD_PLURAL = {
    "ru": {"step": ("шаг", "шага", "шагов"), "cycle": ("цикл", "цикла", "циклов"),
           "trade": ("сделка", "сделки", "сделок")},
    "uk": {"step": ("крок", "кроки", "кроків"), "cycle": ("цикл", "цикли", "циклів"),
           "trade": ("угода", "угоди", "угод")},
    "en": {"step": ("step", "steps", "steps"), "cycle": ("cycle", "cycles", "cycles"),
           "trade": ("trade", "trades", "trades")},
}


def _ct(lang: str, key: str) -> str:
    return _CARD_TXT.get(lang, _CARD_TXT["en"])[key]

_BG = "#0B0F0E"
_INK = "#F2FFF9"
_MUTE = "#8FB0A2"
_MINT = ("#3DF5A6", "61,245,166")
_RED = ("#FF3B5C", "255,59,92")
_BLUE = "#5B8CFF"


def _fmt(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ")


def _money(v: float) -> str:
    return f'{"+" if v >= 0 else "−"}{_fmt(abs(v))}$'


def _plural(n: int, one: str, few: str, many: str, lang: str = "en") -> str:
    if lang == "en":  # simple English: 1 → singular, else plural
        return one if n == 1 else many
    if 11 <= n % 100 <= 14:  # ru/uk Slavic rule
        return many
    d = n % 10
    if d == 1:
        return one
    if 2 <= d <= 4:
        return few
    return many


def _pl(lang: str, kind: str, n: int) -> str:
    one, few, many = _CARD_PLURAL.get(lang, _CARD_PLURAL["en"])[kind]
    return _plural(n, one, few, many, lang)


def _chart_svg(points: list[TradePoint], cycles: list[float],
               trace: str, trace_rgb: str, lang: str = "en") -> str:
    """Even-cycle session graph: equal-width zone per cycle, steps evenly spaced
    inside, real price on Y, dividers + cycle labels, price ladder on right.
    `trace` colours the price line/area (session accent); markers stay win/loss."""
    # group points by cycle, preserving session order (cycles never interleave)
    groups: dict[int, list[TradePoint]] = {}
    for p in points:
        groups.setdefault(p.cycle, []).append(p)
    cyc_ids = list(groups.keys()) or [1]
    cnt = len(cyc_ids)

    vw, vh = 1000.0, 340.0
    padx = 16.0
    ctop, cbot = 58.0, vh - 20.0           # top room for cycle labels
    lad_w = 86.0                           # price ladder gutter on the right
    x0, x1 = padx, vw - padx - lad_w
    zone = (x1 - x0) / cnt

    prices = [p.price for p in points] or [1.0, 1.0]
    dg = 5 if max(prices) < 100 else 2
    lo, hi = min(prices), max(prices)
    if hi - lo < 10 ** -dg:
        hi, lo = hi + 10 ** -dg, lo - 10 ** -dg
    pad = (hi - lo) * 0.18
    lo, hi = lo - pad, hi + pad
    rng = hi - lo

    def fy(v: float) -> float:
        return ctop + (cbot - ctop) * (1.0 - (v - lo) / rng)

    # place each step evenly inside its cycle zone
    plotted: list[tuple[float, float, TradePoint]] = []
    for ci, cid in enumerate(cyc_ids):
        zs = x0 + ci * zone
        ps = groups[cid]
        s = len(ps)
        for j, p in enumerate(ps):
            x = zs + zone * (j + 1) / (s + 1)
            plotted.append((x, fy(p.price), p))

    line = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f} {y:.1f}"
                    for i, (x, y, _) in enumerate(plotted))
    area = (f"M{plotted[0][0]:.1f} {cbot:.1f} "
            + " ".join(f"L{x:.1f} {y:.1f}" for x, y, _ in plotted)
            + f" L{plotted[-1][0]:.1f} {cbot:.1f} Z")

    # cycle zones: faint alternating tint + dividers + labels
    zones, dividers, labels = [], [], []
    for ci, cid in enumerate(cyc_ids):
        zs = x0 + ci * zone
        if ci % 2 == 1:
            zones.append(f'<rect x="{zs:.1f}" y="{ctop:.1f}" width="{zone:.1f}" '
                         f'height="{cbot - ctop:.1f}" fill="rgba(255,255,255,0.018)"/>')
        if ci > 0:
            dividers.append(f'<line x1="{zs:.1f}" y1="{ctop - 30:.1f}" x2="{zs:.1f}" y2="{cbot:.1f}" '
                            f'stroke="rgba(143,176,162,0.22)" stroke-width="1" stroke-dasharray="3 5"/>')
        cx = zs + zone / 2
        s = len(groups[cid])
        labels.append(
            f'<text x="{cx:.1f}" y="{ctop - 30:.1f}" class="cyl">{_ct(lang, "cycle")} {cid}</text>'
            f'<text x="{cx:.1f}" y="{ctop - 12:.1f}" class="cys">{s} {_pl(lang, "step", s)}</text>')

    # horizontal grid + price ladder
    grid, ladder = [], []
    for k in range(5):
        v = hi - rng * k / 4
        y = fy(v)
        grid.append(f'<line x1="{x0:.0f}" y1="{y:.1f}" x2="{x1:.0f}" y2="{y:.1f}" '
                    f'stroke="rgba(143,176,162,0.10)" stroke-width="1" stroke-dasharray="2 6"/>')
        ladder.append(f'<text x="{x1 + 12:.0f}" y="{y + 4:.1f}" class="lad">{v:.{dg}f}</text>')

    y_start = fy(prices[0])
    start_line = (f'<line x1="{x0:.0f}" y1="{y_start:.1f}" x2="{x1:.0f}" y2="{y_start:.1f}" '
                  f'stroke="rgba(242,255,249,0.28)" stroke-width="1.3" stroke-dasharray="7 7"/>')

    dots = []
    for x, y, p in plotted:
        if p.is_start:
            fill, r = _BLUE, 8.0
        else:
            fill, r = (_MINT[0] if p.won else _RED[0]), 7.0
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}" '
                    f'stroke="#0B0F0E" stroke-width="2.4"/>')

    return f"""<svg viewBox="0 0 {vw:.0f} {vh:.0f}" class="eq">
  <defs>
    <linearGradient id="fill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{trace}" stop-opacity="0.32"/>
      <stop offset="0.75" stop-color="{trace}" stop-opacity="0.06"/>
      <stop offset="1" stop-color="{trace}" stop-opacity="0"/>
    </linearGradient>
    <filter id="glow" x="-5%" y="-40%" width="110%" height="180%">
      <feGaussianBlur stdDeviation="4" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <style>.cyl{{fill:{_INK};font:700 17px Geist,monospace;text-anchor:middle}}
      .cys{{fill:{_MUTE};font:700 13px Geist,monospace;text-anchor:middle}}
      .lad{{fill:{_MUTE};font:700 13px Geist,monospace}}</style>
  </defs>
  {''.join(zones)}
  {''.join(grid)}
  {''.join(dividers)}
  <path d="{area}" fill="url(#fill)"/>
  {start_line}
  <path d="{line}" fill="none" stroke="{trace}" stroke-width="3.4"
        stroke-linejoin="round" stroke-linecap="round" filter="url(#glow)"/>
  {''.join(dots)}
  {''.join(labels)}
  {''.join(ladder)}
</svg>"""


def _cycle_chips(cycles: list[float], lang: str = "en") -> str:
    out = []
    for i, pnl in enumerate(cycles):
        col = _MINT[0] if pnl >= 0 else _RED[0]
        out.append(f'<div class="chip"><span class="cn">{_ct(lang, "cycle")} {i + 1}</span>'
                   f'<span class="cv" style="color:{col}">{_money(pnl)}</span></div>')
    return "".join(out)


def _build_html(*, pair: str, direction: str, total: float,
                cycles: list[float], points: list[TradePoint], trades: int,
                lang: str = "en") -> str:
    pair = html.escape(str(pair), quote=True)      # broker-sourced → never raw in HTML
    win = total >= 0
    accent, rgb = _MINT if win else _RED
    word = "PROFIT" if win else "SESSION"          # бренд-слово, не переводится
    kick = _ct(lang, "kick_win") if win else _ct(lang, "kick_lose")
    arrow = "▲ LONG" if direction == "up" else "▼ SHORT"
    hero = (_HEROES / ("hero_win.png" if win else "hero_bear.png"))
    hero_uri = hero.as_posix() if hero.exists() else (_HEROES / "hero_win.png").as_posix()
    svg = _chart_svg(points, cycles, accent, rgb, lang)
    chips = _cycle_chips(cycles, lang)
    # демо-добор в плюс может дать до 11 циклов → плашки ужимаются, чтобы влезть в ряд
    n_cyc = len(cycles)
    cn_px, cv_px, chip_pad, gap = ((13, 24, "12px 16px", 12) if n_cyc <= 6 else
                                   (11, 18, "10px 10px", 8) if n_cyc <= 8 else
                                   (9, 12, "8px 6px", 5))
    ts = datetime.now(timezone.utc).strftime("%d.%m.%Y · %H:%M UTC")

    return f"""<!doctype html><meta charset=utf-8><style>
@font-face{{font-family:Bric;src:url('file://{_FONTS}/BricolageGrotesque-Bold.ttf');font-weight:700}}
@font-face{{font-family:Geist;src:url('file://{_FONTS}/GeistMono-Bold.ttf');font-weight:700}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:{W}px;height:{H}px;overflow:hidden;background:{_BG};position:relative;font-family:Geist,monospace}}
.hero{{position:absolute;right:-60px;top:-40px;width:520px;height:520px;
  background:url('file://{hero_uri}') center/contain no-repeat;opacity:.16;filter:saturate(1.1)}}
.glow{{position:absolute;left:-140px;top:380px;width:680px;height:520px;
  background:radial-gradient(closest-side,rgba({rgb},.20),rgba({rgb},0));filter:blur(8px)}}
.frame{{position:absolute;inset:16px;border-radius:30px;border:1px solid rgba({rgb},.22);pointer-events:none}}
.brand{{position:absolute;left:56px;top:50px;display:flex;align-items:center;gap:14px}}
.mk{{width:40px;height:40px;border-radius:12px;background:{accent};color:{_BG};display:grid;place-items:center;
  font:700 26px Bric,sans-serif;box-shadow:0 0 26px rgba({rgb},.5)}}
.bn{{font:700 17px Geist;letter-spacing:.24em;color:{_INK};opacity:.9}}
.head{{position:absolute;left:56px;top:150px;right:56px}}
.kick{{font:700 19px Geist;letter-spacing:.26em;color:{accent};text-shadow:0 0 16px rgba({rgb},.55)}}
.word{{margin-top:8px;font:700 150px/0.9 Bric,sans-serif;letter-spacing:-.02em;
  background:linear-gradient(180deg,#fff 0%,{_INK} 44%,{accent} 125%);-webkit-background-clip:text;
  background-clip:text;-webkit-text-fill-color:transparent;filter:drop-shadow(0 0 26px rgba({rgb},.3))}}
.total{{position:absolute;right:56px;top:188px;font:700 68px Geist;color:{accent};
  text-shadow:0 0 28px rgba({rgb},.5);text-align:right}}
.sub{{position:absolute;right:56px;top:270px;font:700 20px Geist;letter-spacing:.08em;color:{_INK};opacity:.72;text-align:right}}
.panel{{position:absolute;left:48px;right:48px;top:360px;height:410px;border-radius:24px;
  background:rgba(255,255,255,.03);border:1px solid rgba({rgb},.16);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.06),0 24px 60px rgba(0,0,0,.45);padding:22px 20px 16px}}
.ptitle{{display:flex;justify-content:space-between;font:700 15px Geist;letter-spacing:.18em;color:{_INK};opacity:.6;margin-bottom:4px}}
.eq{{width:100%;height:348px;display:block}}
.strip{{position:absolute;left:48px;right:48px;bottom:112px;display:flex;gap:{gap}px}}
.chip{{flex:1;min-width:0;background:rgba(255,255,255,.04);border:1px solid rgba({rgb},.14);
  border-radius:16px;padding:{chip_pad};display:flex;flex-direction:column;gap:3px}}
.cn{{font:700 {cn_px}px Geist;letter-spacing:.14em;color:{_INK};opacity:.55;white-space:nowrap}}
.cv{{font:700 {cv_px}px Geist;white-space:nowrap}}
.legend{{position:absolute;left:56px;bottom:60px;font:700 15px Geist;letter-spacing:.04em;color:{_INK};opacity:.62}}
.foot{{position:absolute;left:56px;right:56px;bottom:30px;display:flex;justify-content:space-between;
  font:700 14px Geist;letter-spacing:.16em;color:{_INK};opacity:.45}}
</style><body>
<div class="hero"></div><div class="glow"></div>
<div class="brand"><div class="mk">M</div><div class="bn">MINT AUTOBOT</div></div>
<div class="head"><div class="kick">{kick}</div><div class="word">{word}</div></div>
<div class="total">{_money(total)}</div>
<div class="sub">{pair} · {arrow}</div>
<div class="panel">
  <div class="ptitle"><span>{_ct(lang, "chart")}</span><span>{len(cycles)} {_pl(lang, "cycle", len(cycles))} · {trades} {_pl(lang, "trade", trades)}</span></div>
  {svg}
</div>
<div class="strip">{chips}</div>
<div class="legend"><span style="color:{_BLUE}">●</span> {_ct(lang, "l_start")} &nbsp; <span style="color:{_MINT[0]}">●</span> {_ct(lang, "l_win")} &nbsp; <span style="color:{_RED[0]}">●</span> {_ct(lang, "l_lose")}</div>
<div class="foot"><span>◆ MINT AUTOBOT</span><span>{ts}</span></div>
<div class="frame"></div>
</body>"""


def render(out_path: str | Path, *, pair: str, direction: str, total: float,
           cycles: list[float], points: list[TradePoint], trades: int,
           lang: str = "en") -> str:
    """Render the card to PNG via chromium headless. Raises on failure."""
    from playwright.sync_api import sync_playwright

    out_path = str(out_path)
    html_doc = _build_html(pair=pair, direction=direction, total=total,
                           cycles=cycles, points=points, trades=trades, lang=lang)
    tmp = Path(out_path).with_suffix(".html")
    tmp.write_text(html_doc, encoding="utf-8")
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(args=["--allow-file-access-from-files", "--no-sandbox"])
            try:
                ctx = br.new_context(viewport={"width": W, "height": H}, device_scale_factor=2)
                page = ctx.new_page()
                page.goto(f"file://{tmp.as_posix()}")
                page.wait_for_timeout(400)
                page.screenshot(path=out_path)
            finally:
                br.close()
    finally:
        tmp.unlink(missing_ok=True)
    return out_path
