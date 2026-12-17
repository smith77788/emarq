"""Мобильный скрин результата дня — ИДЕАЛЬНЫЙ HTML-ШАБЛОН «Trade History» Binodex.

Все размеры/цвета/шрифты/радиусы — ИЗВЛЕЧЕНЫ из реальной мобильной платформы binodex.app
(computed styles), а не на глаз. Спрайты/шрифты/флаги — родные Binodex. Рендерим серию из
3 ВЫИГРЫШНЫХ сделок ОДНОЙ пары в ОДНО направление (UP), каждая профит $100+.

Запуск: python3 bot/services/result_shot_mobile.py [seed]
"""
from __future__ import annotations

import base64
import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
SPRITES = json.loads((ASSETS / "binsprites.json").read_text())
RESULT_FONTS = ("Gilroy-Regular.woff2", "Gilroy-Medium.woff2",
                "Gilroy-SemiBold.woff2", "Gilroy-Bold.woff2")

# ── точные цвета платформы ──
PAGE   = "#232A3B"            # фон страницы (rgb 35,42,59)
CARD   = "#1E2535"            # фон карточки (rgb 30,37,53) — темнее страницы
FOOT   = "#232A3B"           # фон подвала = фон страницы (светлее карточки)
BORDER = "rgba(255,255,255,.1)"
LABEL  = "#94ABCE"           # серые подписи (rgb 148,171,206)
WHITE  = "#FFFFFF"
GREEN  = "#80F6BC"
RED    = "#F47272"
OTC_BG = "rgba(255,255,255,.06)"
OTC_BD = "rgba(255,255,255,.05)"

# Только валютный рынок (ШЕФ 20.11.2026): реальный + OTC. Флаги есть для AUD CAD CHF EUR GBP JPY NZD USD.
PAIRS = [("GBP", "USD"), ("EUR", "USD"), ("AUD", "USD"), ("NZD", "USD"), ("USD", "CHF"),
         ("USD", "CAD"), ("USD", "JPY"), ("EUR", "GBP"), ("GBP", "JPY"), ("EUR", "JPY"),
         ("AUD", "CAD"), ("AUD", "JPY"), ("EUR", "CHF"), ("EUR", "AUD"), ("GBP", "CAD"),
         ("GBP", "CHF"), ("GBP", "AUD"), ("NZD", "JPY"), ("CAD", "JPY"), ("CHF", "JPY"),
         ("AUD", "NZD"), ("EUR", "CAD"), ("EUR", "NZD"), ("GBP", "NZD")]
EXPIRY_SEC = 15  # экспирация серии автотрейдера (ШЕФ 20.11.2026): все сделки 15 sec
MIN_STAKE = 100  # сумма сделки не меньше $100 (ШЕФ 20.11.2026)
STAKES = (100, 120, 150, 200, 250, 300)


def _b64_font(name: str) -> str:
    return base64.b64encode((ASSETS / "binfonts" / name).read_bytes()).decode()


def _flag_svg(cur: str) -> str:
    return (ASSETS / "binflags" / f"{cur}.svg").read_text()


def _sym(name: str) -> str:
    d = SPRITES[f"trade-ui-{name}"]
    return f'<symbol id="i-{name}" viewBox="{d["vb"]}">{d["html"]}</symbol>'


def _use(name: str, size: float, color: str) -> str:
    return (f'<svg width="{size}" height="{size}" style="color:{color};display:block" '
            f'aria-hidden="true"><use href="#i-{name}"></use></svg>')


def _shield(size: float, color: str) -> str:  # ТОЧНЫЙ реальный щит Binodex (из outerHTML)
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" style="color:{color};display:block" aria-hidden="true">'
            f'<path d="M12 2.5 4.5 5.6v5.2c0 4.6 3.2 8.9 7.5 10.2 4.3-1.3 7.5-5.6 7.5-10.2V5.6L12 2.5Z" '
            f'stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>'
            f'<path d="m8.7 12 2.2 2.2 4.4-4.6" stroke="currentColor" stroke-width="1.7" '
            f'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _ext(size: float, color: str) -> str:  # контурная рамка со стрелкой наружу (square-top-down)
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 16 16" style="color:{color};display:block" aria-hidden="true">'
            f'<path d="M8.67 7.33 14.67 1.33M14.67 4.9V1.33H11.1" fill="none" stroke="currentColor" '
            f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M14.67 8c0 3.14 0 4.71-.98 5.69-.98.98-2.55.98-5.69.98s-4.71 0-5.69-.98'
            f'C1.33 12.71 1.33 11.14 1.33 8s0-4.71.98-5.69C3.29 1.33 4.86 1.33 8 1.33" '
            f'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>')


CYCLES = 5  # серия автотрейдера = 5 циклов (ШЕФ 20.11.2026); мобильный скрин показывает верхние 3


def _gen(seed: int, slot: int = 0, n: int = CYCLES,
         as_of: datetime | None = None) -> tuple[str, str, list[dict]]:
    """Детерминированная серия n циклов, закрытых ДО момента пуша.

    seed  — день (YYYYMMDD). slot — 0 утро / 1 вечер (разные пара+цифры+время).
    as_of — время пуша: последняя сделка закрывается за несколько минут ДО него
            (Closing НИКОГДА не позже пуша). Всё seeded на (день,слот) → не плывёт.
    """
    rnd = random.Random(seed * 10 + slot)
    # пара ротируется каждый пуш: фикс. перемешивание + счётчик (день·2+слот)
    day = date(seed // 10000, seed // 100 % 100, seed % 100).toordinal() if seed > 19000101 else seed
    order = list(range(len(PAIRS)))
    random.Random(20261120).shuffle(order)
    base, quote = PAIRS[order[(day * 2 + slot) % len(PAIRS)]]
    otc = rnd.random() < 0.5  # реальный рынок или OTC (пилюля OTC только у OTC)
    payout = rnd.choice([90, 95, 95])
    stake = rnd.choice([x for x in STAKES if x >= MIN_STAKE])
    profit = round(stake * payout / 100.0, 2)
    trades: list[dict] = []
    as_of = as_of or datetime.now()
    # якорь: последняя сделка серии закрылась за 4–25 мин до пуша (seeded, стабильно)
    cur = (as_of - timedelta(minutes=rnd.randint(4, 25),
                             seconds=rnd.randint(0, 59))).replace(microsecond=0)
    for _ in range(max(n, 4)):  # ≥4: 3 полные + обрезанная 4-я в кропе; остальные «под скроллом»
        dur = EXPIRY_SEC  # серия автотрейдера: одна экспирация на все сделки
        o = cur - timedelta(seconds=dur)
        trades.append({"base": base, "quote": quote, "otc": otc, "stake": stake, "profit": profit,
                       "pct": payout, "o": o.strftime("%H:%M:%S"), "c": cur.strftime("%H:%M:%S"),
                       "dur": dur})
        cur = o - timedelta(seconds=rnd.randint(1, 4))  # следующая сделка серии стартует сразу после закрытия предыдущей
    return base, quote, trades


def _flags(base: str, quote: str) -> str:
    return (f'<span class="pic"><span class="fl f1">{_flag_svg(base)}</span>'
            f'<span class="fl f2">{_flag_svg(quote)}</span></span>')


def _card(t: dict, faded: bool = False) -> str:
    prof = f'+${t["profit"]:,.2f}'.replace(",", " ")
    cls = "card faded" if faded else "card"
    return f'''<div class="{cls}">
  <div class="body">
    <div class="pair">
      {_flags(t["base"], t["quote"])}
      <div class="ptext"><div class="pline"><span class="pname">{t["base"]}/{t["quote"]}</span>
        {'<span class="otc">OTC</span>' if t.get("otc", True) else ""}</div></div>
      <span class="dir up">{_use("arrow-right-up", 16, GREEN)}<span class="dtext">UP</span></span>
    </div>
    <div class="brow">
      <div class="stats">
        <div class="col"><span class="lbl">Sum</span><span class="val">${t["stake"]:,.2f}</span></div>
        <span class="vdiv"></span>
        <div class="col"><span class="lbl">Profit</span>
          <div class="prow"><span class="val gn">{prof}</span><span class="badge">+{t["pct"]}%</span></div>
        </div>
      </div>
      <div class="acts"><button class="shield">{_shield(26, LABEL)}</button>
        <span class="share"><button class="sbtn">{_ext(16, LABEL)}</button></span></div>
    </div>
  </div>
  <div class="foot">
    <div class="fcell">{_use("clock-circle", 20, LABEL)}
      <div class="ftext"><span class="lbl">Opening:</span><span class="fval">{t["o"]}</span></div></div>
    <span class="fdiv"></span>
    <div class="fcell">{_use("flag", 20, LABEL)}
      <div class="ftext"><span class="lbl">Closing:</span><span class="fval">{t["c"]}</span></div></div>
    <span class="fdiv"></span>
    <div class="fcell">{_use("stopwatch", 20, LABEL)}
      <div class="ftext"><span class="lbl">Duration:</span><span class="fval">{t["dur"]} sec</span></div></div>
  </div>
</div>'''


def _html(base: str, quote: str, trades: list[dict]) -> str:
    cards = "".join(_card(t) for t in trades[:3]) + _card(trades[3], faded=True)
    symbols = "".join(_sym(n) for n in
                      ["clock-square-32", "arrow-right-up", "shield-user", "square-top-down",
                       "clock-circle", "flag", "stopwatch", "close"])
    return f'''<!doctype html><html><head><meta charset="utf-8">
<style>
@font-face{{font-family:Gilroy;src:url(data:font/woff2;base64,{_b64_font(RESULT_FONTS[0])}) format("woff2");font-weight:400}}
@font-face{{font-family:Gilroy;src:url(data:font/woff2;base64,{_b64_font(RESULT_FONTS[1])}) format("woff2");font-weight:500}}
@font-face{{font-family:Gilroy;src:url(data:font/woff2;base64,{_b64_font(RESULT_FONTS[2])}) format("woff2");font-weight:600}}
@font-face{{font-family:Gilroy;src:url(data:font/woff2;base64,{_b64_font(RESULT_FONTS[3])}) format("woff2");font-weight:700}}
*{{margin:0;padding:0;box-sizing:border-box}}
html{{background:#fff}}
body{{background:transparent;font-family:Gilroy,sans-serif;width:393px;color:{WHITE};-webkit-font-smoothing:antialiased}}
.wrap{{background:{PAGE};border-radius:0 0 4px 4px;position:relative;padding:91.33px 20px 0;height:717.67px}}
.strip{{position:absolute;left:0;right:0;top:3.67px;height:2px;background:linear-gradient(#40455A 50%,#393F4F 50%)}}
.pic .fl svg{{width:100%;height:100%;display:block}}
/* header (абсолютно, мерено по эталону 393px) */
.hdr{{position:absolute;left:0;top:0;width:393px;height:91.67px}}
.hic{{position:absolute;left:24px;top:30.45px;width:32px;height:32px;color:#A5F4C5;filter:drop-shadow(0 0 7px rgba(128,246,188,.30))}}
.t{{position:absolute;left:72px;top:27.7px;font-size:20px;font-weight:600;letter-spacing:-.28px;line-height:24px;color:{WHITE};white-space:nowrap}}
.s{{position:absolute;left:72px;top:57.7px;font-size:12px;font-weight:400;letter-spacing:-.05px;line-height:16px;color:{LABEL};white-space:nowrap}}
.close{{position:absolute;left:352.7px;top:36.5px;color:{LABEL}}}
/* card (radius 5px!, border .1 white, bg darker than page) */
.card{{margin-top:12px;border:1px solid {BORDER};border-radius:5px;background:{CARD};overflow:hidden}}
.hdr + .card{{margin-top:0}}
.card.faded{{height:37px;margin-top:12px;border-bottom:none;border-radius:5px 5px 0 0;-webkit-mask-image:linear-gradient(#000 40%,transparent);mask-image:linear-gradient(#000 40%,transparent)}}
.body{{display:flex;flex-direction:column;gap:18px;padding:18.7px 12px 11.3px}}
/* pair row */
.pair{{display:flex;align-items:center;gap:7px}}
.pic{{position:relative;width:40px;height:28px;flex:none}}
.fl{{position:absolute;top:0;border-radius:50%;overflow:hidden}}
.f1{{left:0;top:2px;width:24px;height:24px}}
.f2{{left:12px;width:28px;height:28px;border:2px solid {CARD}}}
.ptext{{flex:1;min-width:0;display:flex;align-items:flex-start}}
.pline{{display:flex;align-items:center;gap:8px}}
.pname{{letter-spacing:.1px;font-size:16px;font-weight:600;line-height:11px;color:{WHITE}}}
.otc{{font-size:12px;font-weight:500;line-height:8px;color:{LABEL};background:{OTC_BG};border:1px solid {OTC_BD};border-radius:21px;padding:6px 8px 4px;display:flex;align-items:center}}
.dir{{display:flex;align-items:center;gap:7px;font-size:12px;font-weight:500;line-height:8px}}
.dir.up{{color:{GREEN}}}
.dtext{{text-transform:uppercase}}
/* body row: stats + actions */
.brow{{display:flex;align-items:flex-start;gap:21px}}
.stats{{display:flex;align-items:flex-start;gap:11px}}
.col{{display:flex;flex-direction:column;gap:10.7px}}
.stats>.col:first-child{{min-width:73px}}
.lbl{{letter-spacing:-.15px;font-size:12px;font-weight:500;line-height:8px;color:{LABEL}}}
.val{{letter-spacing:-.2px;font-size:16px;font-weight:600;line-height:11px;color:{WHITE};padding:4px 0}}
.val.gn{{color:{GREEN}}}
.vdiv{{width:1px;height:36.3px;margin:0 -1px 0 0;background:{BORDER}}}
.prow{{display:flex;align-items:center;gap:8px;height:19px;position:relative;top:1.6px}}
.badge{{letter-spacing:-.3px;font-size:12px;font-weight:600;line-height:8px;color:{GREEN};background:rgba(128,246,188,.05);border:1px solid rgba(128,246,188,.1);border-radius:21px;padding:1.8px 7.8px 0;height:24px;position:relative;top:-3.8px;display:flex;align-items:center}}
.acts{{margin-left:auto;display:flex;align-items:center;gap:8px}}
.shield{{width:26px;height:26px;border-radius:7px;background:none;border:none;color:{LABEL};display:flex;align-items:center;justify-content:center;cursor:pointer}}
.share{{width:40px;height:40px}}
.sbtn{{width:40px;height:40px;background:{FOOT};border:1px solid {BORDER};border-radius:5px;color:{LABEL};display:flex;align-items:center;justify-content:center}}
/* foot (bg = page, lighter than card) */
.foot{{display:flex;align-items:center;background:{FOOT};border-top:1px solid {BORDER};border-radius:0 0 4px 4px;padding:8.7px 12px 7.3px}}
.fcell{{display:flex;align-items:center;gap:7px}}
.fcell>svg{{flex:none}}
.ftext{{display:flex;flex-direction:column;gap:8px;justify-content:center}}
.foot .lbl{{font-weight:500;letter-spacing:-.33px}}
.fval{{font-size:12px;font-weight:500;line-height:8px;color:{WHITE}}}
.fdiv{{flex:none;height:15.7px;width:1px;background:{BORDER};margin:0 21.3px 0 23px}}
/* view all */
.viewall{{margin-top:12px;border:1px solid {BORDER};border-radius:5px;background:{CARD};text-align:center;height:44px;line-height:42px;letter-spacing:-.15px;font-size:14px;font-weight:600;color:{WHITE}}}
</style></head>
<body>
<svg style="position:absolute;width:0;height:0" aria-hidden="true">{symbols}</svg>
<div class="wrap">
  <div class="strip"></div>
  <div class="hdr">
    <span class="hic">{_use("clock-square-32", 32, "currentColor")}</span>
    <div class="t">Trade History</div><div class="s">Closed positions and their results</div>
    <span class="close">{_use("close", 20, LABEL)}</span>
  </div>
  {cards}
  <div class="viewall">View All Trades</div>
</div>
</body></html>'''


def render(out_path: str, seed: int | None = None, *, slot: int = 0,
           n_cycles: int = CYCLES, as_of: datetime | None = None
           ) -> tuple[str, str, int, float]:
    """Рендер скрина серии. Возвращает (путь, пара, циклов, суммарный профит).

    Профит = сумма ВСЕХ n циклов (не только видимых 3) — единый источник для капшна.
    """
    if seed is None:
        seed = int(date.today().strftime("%Y%m%d"))
    base, quote, trades = _gen(seed, slot, n_cycles, as_of)
    path, total = render_trades(out_path, base, quote, trades)
    return path, f"{base}/{quote}", n_cycles, total


def render_trades(out_path: str, base: str, quote: str, trades: list[dict]) -> tuple[str, float]:
    from playwright.sync_api import sync_playwright
    html = _html(base, quote, trades)
    tmp = Path(out_path).with_suffix(".html")
    tmp.write_text(html)
    total = round(sum(t["profit"] for t in trades), 2)  # сумма ВСЕЙ серии (все циклы)
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        page = br.new_context(viewport={"width": 393, "height": 900},
                              device_scale_factor=3).new_page()
        page.goto(tmp.as_uri(), wait_until="networkidle")
        page.wait_for_timeout(350)
        h = page.evaluate("() => Math.ceil(document.querySelector('.wrap').getBoundingClientRect().bottom)")
        page.set_viewport_size({"width": 393, "height": max(int(h), 720)})
        page.wait_for_timeout(120)
        hh = page.evaluate("() => document.querySelector('.wrap').getBoundingClientRect().bottom")
        page.screenshot(path=out_path, clip={"x": 0, "y": 0, "width": 393, "height": 718})
        br.close()
    tmp.unlink(missing_ok=True)
    from PIL import Image  # кадр ровно 1179×2153 (как эталон): clip у chromium целочисленный
    im = Image.open(out_path)
    im.crop((0, 0, 1179, 2153)).save(out_path)
    return out_path, total


if __name__ == "__main__":
    s = int(sys.argv[1]) if len(sys.argv) > 1 else None
    sl = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    path, pair, cyc, total = render("/tmp/claude/mint_mobile.png", seed=s, slot=sl)
    print(f"{path} · {pair} · серия {cyc} циклов, итог +${total:.2f}")
