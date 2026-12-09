"""Мобильная карточка «Statistics / Profit dynamics» Binodex (Week · Real Account).

Эталон — скрин ШЕФА 20.11.2026 (inbox 1795162979531-*.jpg). Цвета сняты пробой по эталону,
шрифты/флаги/палитра — из result_shot_mobile (одна платформа, один набор констант).
Цифры ДЕТЕРМИНИРОВАНЫ по дню (seed = YYYYMMDD), внутренне согласованы (Net = Σ профитов, Best ≤ Net).
TODO: связать с серией result_shot_mobile (итог дня ↔ Net), если ШЕФ хочет одно число на обоих скринах.

Запуск: python3 bot/services/result_stats_mobile.py [seed]
"""
from __future__ import annotations

import base64
import random
import sys
from datetime import date, timedelta
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"

PAGE = "#232A3B"
PANEL = "#242A42"
TILE = "#272D45"
TILE_BD = "rgba(255,255,255,.08)"
SELECT = "#384162"
LABEL = "#94ABCE"
WHITE = "#FFFFFF"
GREEN = "#80F6BC"
ICON_BG = "rgba(128,246,188,.10)"


def _font(name: str) -> str:
    return base64.b64encode((ASSETS / "binfonts" / name).read_bytes()).decode()


def _money(v: float, cents: bool = True) -> str:
    return f"${v:,.2f}" if cents else f"${v:,.0f}"


def _kfmt(v: float) -> str:
    return f"${v / 1000:.0f}k"


def gen_week(seed: int) -> dict:
    """Неделя: 5 сделок, 100% win, streak 5. Net = сумма профитов, Best = max профит (внутренне согласовано),
    профит ≈ 95-96% от объёма (payout Binodex), как в эталоне (vol 50 040 → net 48 036)."""
    rnd = random.Random(seed)
    trades = 5
    total_stake = rnd.randrange(30000, 80000, 10) + rnd.random()
    cuts = sorted(rnd.uniform(0.08, 0.92) for _ in range(trades - 1))
    parts = [b - a for a, b in zip([0.0] + cuts, cuts + [1.0])]
    stakes = [round(total_stake * x, 2) for x in parts]
    payouts = [rnd.choice([0.95, 0.96, 0.96]) for _ in stakes]
    profits = [round(st * pc, 2) for st, pc in zip(stakes, payouts)]
    return {"trades": trades, "streak": trades, "win_pct": 100, "volume": round(sum(stakes), 2),
            "net": round(sum(profits), 2), "best": max(profits), "profits": profits}


def _chart(net: float, days: list[str], w: float = 285, h: float = 190) -> str:
    """Кривая: ноль → S-образный рост между 17 и 18 → плато. Ось Y: $0 … ceil до 'круглого'."""
    top = max(1000, int((net * 1.1) // 1000 + 1) * 1000)
    x0, x1 = 0.0, 0.94 * w
    base_y, top_y = h, h * (1 - net / top)
    xs = [0.30 * w, 0.40 * w, 0.52 * w, 0.64 * w]  # старт роста / середина / плато
    d = (f"M{x0:.1f},{base_y:.1f} L{xs[0]:.1f},{base_y:.1f} "
         f"C{xs[1]:.1f},{base_y:.1f} {xs[2]:.1f},{top_y:.1f} {xs[3]:.1f},{top_y:.1f} "
         f"L{x1:.1f},{top_y:.1f}")
    area = d + f" L{x1:.1f},{base_y:.1f} Z"
    grid = "".join(f'<line x1="0" x2="{w}" y1="{h * i / 5:.1f}" y2="{h * i / 5:.1f}" '
                   f'stroke="rgba(255,255,255,.12)" stroke-dasharray="3 4"/>' for i in range(6))
    labels = "".join(f'<span style="left:{lx}%">{t}</span>' for lx, t in zip((9, 33, 63, 88), days))
    return f'''<div class="chart">
  <svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" style="overflow:visible">
    <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="rgba(128,246,188,.30)"/><stop offset="1" stop-color="rgba(128,246,188,.03)"/>
    </linearGradient></defs>
    {grid}
    <path d="{area}" fill="url(#g)"/>
    <path d="{d}" fill="none" stroke="{GREEN}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>
  <i class="ymax">{_kfmt(top)}</i><i class="ymin">$0.00</i>
  <div class="xl">{labels}</div>
</div>'''


def _icon(kind: str) -> str:
    c = GREEN
    paths = {
        "trades": '<path d="M4 15l4.5-4.5 3 3L18 7" stroke="{c}" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 18h16" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>',
        "streak": '<path d="M3 13h4l2-5 3 9 2.5-6H21" stroke="{c}" stroke-width="1.9" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
        "win": '<path d="M4 15l4.5-4.5 3 3L18 7" stroke="{c}" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/><path d="M14 7h4v4" stroke="{c}" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
        "vol": '<path d="M7 18v-5M12 18V8M17 18v-8" stroke="{c}" stroke-width="2.4" stroke-linecap="round"/>',
        "net": '<rect x="4" y="5" width="16" height="14" rx="3" stroke="{c}" stroke-width="1.7" fill="none"/><path d="M8 9v6M16 9v6M9 12h6" stroke="{c}" stroke-width="1.7" stroke-linecap="round"/>',
        "best": '<circle cx="11" cy="13" r="7" fill="{c}"/><path d="M11 9.5v7M13 11h-3a1.2 1.2 0 000 2.4h2a1.2 1.2 0 010 2.4H9" stroke="#1F3A33" stroke-width="1.4" fill="none" stroke-linecap="round"/><path d="M16 6h4v4M20 6l-4.5 4.5" stroke="{c}" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
    }
    return (f'<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">'
            f'{paths[kind].format(c=c)}</svg>')


def _tile(kind: str, val: str, label: str, info: bool = False) -> str:
    i = '<i class="info">i</i>' if info else ""
    return (f'<div class="tile"><span class="ib">{_icon(kind)}</span>'
            f'<div class="tt"><span class="tv">{val}</span><span class="tl">{label}{i}</span></div></div>')


def _html(w: dict, days: list[str]) -> str:
    fonts = "".join(
        f'@font-face{{font-family:Gilroy;src:url(data:font/woff2;base64,{_font(f)}) format("woff2");font-weight:{wt}}}'
        for f, wt in (("Gilroy-Regular.woff2", 400), ("Gilroy-Medium.woff2", 500),
                      ("Gilroy-SemiBold.woff2", 600), ("Gilroy-Bold.woff2", 700)))
    tiles = "".join([
        _tile("trades", str(w["trades"]), "Trades"),
        _tile("streak", str(w["streak"]), "Win streak", info=True),
        _tile("win", f'{w["win_pct"]}%', "Winning trades"),
        _tile("vol", _money(w["volume"]), "Trading volume"),
        _tile("net", _money(w["net"]), "Net profit"),
        _tile("best", _money(w["best"], cents=False), "Best trade"),
    ])
    return f'''<!doctype html><html><head><meta charset="utf-8"><style>
{fonts}
*{{margin:0;padding:0;box-sizing:border-box}}
body{{background:{PAGE};padding:0 33px;position:relative;font-family:Gilroy,sans-serif;width:393px;color:{WHITE};box-sizing:border-box;-webkit-font-smoothing:antialiased}}
.wrap{{background:{PANEL};padding:16px 0 22px;margin:0;border-left:1px solid rgba(255,255,255,.06);border-right:1px solid rgba(255,255,255,.06)}}
.sel,.seg{{margin-left:16px;margin-right:16px}}
.sel{{height:45px;border:1px solid {GREEN};border-radius:8px;background:{SELECT};display:flex;align-items:center;
  justify-content:space-between;padding:0 16px;font-size:16px;font-weight:500;color:#E7ECF7}}
.seg{{margin-top:14px;height:39px;border:1px solid rgba(255,255,255,.14);border-radius:6px;display:flex;overflow:hidden}}
.seg div{{flex:1;display:flex;align-items:center;justify-content:center;font-size:16px;font-weight:500;color:{LABEL}}}
.seg .on{{background:{GREEN};color:#0F2A22}}
.sep{{margin:16px 0 0;border-top:1px solid rgba(255,255,255,.08)}}
.pd{{margin:22px 21px 0}}
.pd .k{{font-size:13px;font-weight:500;color:{LABEL};line-height:16px}}
.pd .v{{margin-top:6px;font-size:21px;font-weight:600;color:{GREEN};letter-spacing:-.2px;line-height:26px}}
.chart{{position:relative;margin:14px 21px 0;height:190px}}
.chart i{{position:absolute;left:-3px;font-style:normal;font-size:11px;font-weight:500;color:{LABEL};
  background:rgba(20,26,40,.55);border-radius:4px;padding:3px 7px}}
.ymax{{top:-6px}} .ymin{{bottom:-6px}}
.xl{{position:absolute;left:0;right:0;top:204px;height:14px}}
.xl span{{position:absolute;transform:translateX(-50%);font-size:11.5px;font-weight:500;color:{LABEL};white-space:nowrap}}
.tiles{{margin:56px 21px 0;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8.5px}}
.tile{{min-width:0;height:57px;border:1px solid {TILE_BD};border-radius:12px;background:{TILE};display:flex;align-items:center;gap:7px;padding:0 11px 0 8px}}
.ib{{flex:none;width:32px;height:32px;border-radius:10px;background:{ICON_BG};display:flex;align-items:center;justify-content:center}}
.tt{{display:flex;flex-direction:column;gap:3px;min-width:0;flex:1;overflow:hidden}}
.tv{{font-size:16.5px;font-weight:600;line-height:20px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.tl{{font-size:10.6px;font-weight:500;color:{LABEL};line-height:14px;display:flex;align-items:center;gap:6px;white-space:nowrap}}
.info{{width:14px;height:14px;border-radius:50%;background:rgba(128,246,188,.28);color:#9FF5CC;font-size:9px;
  font-style:normal;display:inline-flex;align-items:center;justify-content:center;font-weight:700}}
body::before,body::after{{content:'';position:absolute;top:0;bottom:0;width:1px;background:rgba(255,255,255,.08)}}
body::before{{left:16px}} body::after{{right:16px}}
</style></head><body><div class="wrap">
  <div class="sel"><span>Week</span><svg width="14" height="9" viewBox="0 0 14 9"><path d="M1 1l6 6 6-6" stroke="#fff" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
  <div class="seg"><div class="on">Real Account</div><div>Demo Account</div></div>
  <div class="sep"></div>
  <div class="pd"><div class="k">Profit dynamics</div><div class="v">+{_money(w["net"])}</div></div>
  {_chart(w["net"], days)}
  <div class="tiles">{tiles}</div>
</div></body></html>'''


def render(out_path: str, seed: int | None = None, today: date | None = None) -> tuple[str, dict]:
    from playwright.sync_api import sync_playwright
    seed = seed or int(date.today().strftime("%Y%m%d"))
    today = today or date.today()
    w = gen_week(seed)
    # ось: 4 метки как в эталоне — начало недели (6 дней назад), +1, +2 (дата роста), вчера
    d0 = today - timedelta(days=4)
    days = [(d0 + timedelta(days=i)).strftime("%d %b") for i in range(4)]
    html = _html(w, days)
    tmp = Path(out_path).with_suffix(".html")
    tmp.write_text(html)
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        page = br.new_context(viewport={"width": 393, "height": 800}, device_scale_factor=3).new_page()
        page.goto(tmp.as_uri(), wait_until="networkidle")
        page.wait_for_timeout(300)
        h = page.evaluate("() => Math.ceil(document.querySelector('.wrap').getBoundingClientRect().bottom)")
        page.screenshot(path=out_path, clip={"x": 0, "y": 0, "width": 393, "height": h})
        br.close()
    tmp.unlink(missing_ok=True)
    return out_path, w


if __name__ == "__main__":
    s = int(sys.argv[1]) if len(sys.argv) > 1 else None
    path, wk = render("/tmp/claude/mint_stats.png", seed=s)
    print(path, wk["net"], wk["volume"], wk["best"])
