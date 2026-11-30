"""LIVE-генератор скрина результата дня: логинится на binodex.app, подменяет данные
в живом DOM на нашу мартингейл-серию и скринит РЕАЛЬНУЮ платформу в 2× (retina, чётко).

Это не клон вёрстки — это их настоящий рендер (шрифт/иконки/цвета/клип цифр 1:1), мы
только подменяем цифры. Серия: мартингейл, ОДНА сторона (как реальный автотрейд),
итог всегда плюс $100+. Логин — email-OTP (Gmail IMAP). Кроп до сайдбар+панель.

Запуск: python3 bot/services/result_shot_live.py [seed]
"""
from __future__ import annotations

import imaplib
import email as emaillib
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import result_shot as rs  # серия (_gen_session)

EMAIL_ENV = Path("/home/ubuntu/mcp-servers/email-mcp/.env")
LOGIN_EMAIL = "pterahetero@gmail.com"
# Рендерим при 1100 (виден вордмарк BinoDex), инъекцией раздвигаем панель Trade History
# во всю ширину и прячем график + правый кластер топбара, затем кропим слева до CROP_W —
# это даёт сайдбар + широкую панель 1:1 с эталоном (806×1462 в DPR1 → наш DPR2 = 1612×2924).
# Эталон ШЕФА крупнее нативного (~1.55×): сайдбар 95 vs 61, карточка 154 vs 88, крупный
# шрифт, ПЛОТНЫЕ колонки. Воспроизводим без зума (он ломал лейаут): рендерим нативную
# ДОКНУТУЮ панель (её колонки плотные 1:1 с оригиналом), кропим сайдбар+панель и апскейлим
# PIL'ом до ширины эталона. Рендер в DPR3 → апскейл минимальный, картинка резкая.
VIEW_W, VIEW_H = 1100, 960    # 960 высота: ~8-9 карточек + кнопки выхода снизу; кроп 525×960 ≈ пропорция эталона
DPR = 3
CROP_W = 525          # сайдбар(61)+докнутая панель(~464): логическая ширина кропа
OUT_W = 1612          # итоговая ширина (эталон 806 ×2); апскейл 525→1612 ≈ ×3.07 от логики (×1.02 от DPR3)
PANEL_W = 464         # НЕ раздвигаем — нативная докнутая ширина (колонки плотные как в эталоне)
GREEN, RED = "#80F6BC", "#F47272"


def _gmail_creds() -> tuple[str, str, str, int]:
    env = {}
    for line in EMAIL_ENV.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k] = v.strip().strip('"').strip("'")
    return (env["EMAIL_GMAIL_USER"], env["EMAIL_GMAIL_PASS"],
            env.get("EMAIL_GMAIL_IMAP_HOST", "imap.gmail.com"),
            int(env.get("EMAIL_GMAIL_IMAP_PORT", "993")))


def _fetch_otp(after_ts: float, tries: int = 25) -> str | None:
    """Свежий 6-значный sign-in код, пришедший ПОСЛЕ after_ts (по Date письма)."""
    from email.utils import parsedate_to_datetime
    user, pw, host, port = _gmail_creds()

    def body(msg):
        parts = []
        for p in (msg.walk() if msg.is_multipart() else [msg]):
            if p.get_content_type() in ("text/plain", "text/html"):
                try:
                    parts.append(p.get_payload(decode=True).decode(errors="ignore"))
                except Exception:
                    pass
        return "\n".join(parts)

    for _ in range(tries):
        M = imaplib.IMAP4_SSL(host, port); M.login(user, pw); M.select("INBOX")
        ids = M.search(None, "ALL")[1][0].split()[-15:]
        best = None
        for i in reversed(ids):
            msg = emaillib.message_from_bytes(M.fetch(i, "(RFC822)")[1][0][1])
            frm = str(msg.get("From", "")); subj = str(msg.get("Subject", ""))
            if "binodex" not in (frm + subj).lower() or "promo" in frm.lower() or "news@" in frm.lower():
                continue
            try:
                dt = parsedate_to_datetime(msg.get("Date"))
                if dt.timestamp() < after_ts - 20:
                    continue
            except Exception:
                pass
            txt = body(msg)
            if not re.search(r"code|login|verif|sign in", (subj + txt).lower()):
                continue
            m = re.search(r"(?<!\d)(\d{6})(?!\d)", subj) or re.search(r"(?<!\d)(\d{6})(?!\d)", txt)
            if m and not best:
                best = m.group(1)
        M.logout()
        if best:
            return best
        time.sleep(3)
    return None


STATE = Path("/home/ubuntu/binodex-autobot/var/binodex_state.json")


def _login(page) -> None:
    """Email-OTP логин. Ждём элементы явно."""
    page.wait_for_timeout(2000)
    page.evaluate("""() => { const b=[...document.querySelectorAll('button,a,[role=button]')].find(e=>/start trading/i.test(e.textContent||'')); if(b)b.click(); }""")
    page.wait_for_selector("input[type=email], input[placeholder*='email' i]", timeout=15000)
    page.fill("input[type=email], input[placeholder*='email' i]", LOGIN_EMAIL)
    ts = time.time()
    page.evaluate("""() => {
      document.querySelectorAll('input[type=checkbox]').forEach(c=>{const t=(c.closest('label')?.textContent||c.parentElement?.textContent||'').toLowerCase();
        if(/agree|privacy/.test(t)&&!c.checked)c.click(); if(/referral/.test(t)&&c.checked)c.click();});
    }""")
    page.wait_for_timeout(300)
    page.evaluate("""() => { const b=[...document.querySelectorAll('button')].find(x=>/continue/i.test(x.textContent||'')); if(b)b.click(); }""")
    # дождаться экрана ввода кода (6 ячеек)
    page.wait_for_function("""() => [...document.querySelectorAll('input')].filter(i=>i.offsetParent!==null).length>=6 && /enter the code|введите код/i.test(document.body.innerText)""", timeout=20000)
    code = _fetch_otp(ts)
    if not code:
        raise RuntimeError("OTP не пришёл")
    page.evaluate("""(code) => {
      const inputs=[...document.querySelectorAll('input')].filter(i=>i.offsetParent!==null);
      const boxes=inputs.slice(-6);
      const setter=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
      boxes.forEach((inp,k)=>{inp.focus();setter.call(inp,code[k]);
        inp.dispatchEvent(new Event('input',{bubbles:true}));inp.dispatchEvent(new Event('change',{bubbles:true}));
        inp.dispatchEvent(new KeyboardEvent('keyup',{bubbles:true,key:code[k]}));});
    }""", code)
    # дождаться терминала (сайдбар с clock-square)
    page.wait_for_function("""() => [...document.querySelectorAll('svg use')].some(u=>(u.getAttribute('href')||'').includes('clock-square'))""", timeout=25000)


def _series_json(seed: int) -> tuple[str, float, tuple[str, str]]:
    """→ (json payload, итог СЕССИИ, (base,quote) сессии для пилюли топбара)."""
    s = rs._gen_session(seed)
    rows = []
    for t in reversed(s.trades):  # newest-first (как на экране)
        b, q = (t.base or s.base), (t.quote or s.quote)
        rows.append({
            "base": b, "quote": q, "dir": t.direction,
            "sum": "$" + f"{t.stake:,.2f}".replace(",", " "),
            "prof": ("+" if t.profit >= 0 else "−") + "$" + f"{abs(t.profit):,.2f}".replace(",", " "),
            "pos": t.profit >= 0,
            "pct": ("+" if t.profit >= 0 else "") + str(t.payout_pct) + "%",
            "o": t.open_t.strftime("%H:%M:%S"), "c": t.close_t.strftime("%H:%M:%S")})
    payload = {"rows": rows, "pair": [s.base, s.quote], "panelW": PANEL_W}
    return json.dumps(payload, ensure_ascii=False), round(s.session_total, 2), (s.base, s.quote)


_INJECT = r"""
(DATA) => {
  const GREEN="%GREEN%", RED="%RED%";
  const flag=c=>`https://binodex.app/img/coins/currencies/${c}.svg`;
  const rows=DATA.rows, PW=DATA.panelW;
  const [PB,PQ]=DATA.pair;

  // 1) РАЗДВИГАЕМ flyout-панель Trade History (докнутая 464 → PW; классы клампят → !important)
  const setW=(sel,w)=>document.querySelectorAll(sel).forEach(e=>{
    e.style.setProperty('width',w+'px','important');
    e.style.setProperty('max-width',w+'px','important');
    e.style.setProperty('min-width',w+'px','important');});
  ['[class*="_widget_1ldui"]','[class*="_left_sidebar_1no4l"]','[class*="_panel_q3wa4"]','[class*="_content_1no4l"]','[class*="_page_inner_1no4l"]'].forEach(s=>setW(s,PW));
  document.querySelectorAll('[class*="_list_q3wa4"],[class*="_row_jhwx3"],[class*="_group_q3wa4"],article[class*="_card_"]').forEach(e=>{e.style.setProperty('width','100%','important');e.style.setProperty('max-width','100%','important');});

  // 2) ПРЯЧЕМ ТОЛЬКО сам график (canvas + его тело single_chart)
  document.querySelectorAll('canvas').forEach(c=>{c.style.visibility='hidden';});
  document.querySelectorAll('[class*="single_chart"]').forEach(c=>{c.style.visibility='hidden';});

  // 3) ПРЯЧЕМ правый кластер топбара ТОЧЕЧНО по известным классам (без лазания по предкам)
  ['[class*="header_balance"]','[class*="header_add_balance"]','[class*="header_settings"]',
   '[class*="header_right_menu"]','[class*="header_notif"]','[class*="header_demo"]'
  ].forEach(s=>document.querySelectorAll(s).forEach(e=>{e.style.visibility='hidden';}));

  // 4) КАРТОЧКИ: замораживаем ленивый скролл-список и инъектим первые rows.length
  //    (новейшие сверху). Остальные НЕ прячем — они уходят ниже кропа 806×1462.
  document.querySelectorAll('[class*="_list_q3wa4"]').forEach(e=>{e.style.overflow='hidden';});
  const allCards=[...document.querySelectorAll('article[class*="_card_"]')];
  let di=0, n=0;
  for(const card of allCards){
    if(di>=rows.length) break;
    const d=rows[di]; card.style.display='';
    const pn=card.querySelector('[class*="_pair_name"]'); if(pn)pn.textContent=`${d.base}/${d.quote}`;
    const imgs=card.querySelectorAll('[class*="_pair_icon"] img'); if(imgs[0])imgs[0].src=flag(d.base); if(imgs[1])imgs[1].src=flag(d.quote);
    const dir=card.querySelector('[class*="_direction"]'); const col=d.dir==='UP'?GREEN:RED;
    if(dir){ dir.style.color=col;
      const dt=dir.querySelector('[class*="_direction_text"]'); if(dt)dt.textContent=d.dir;
      const ic=dir.querySelector('[class*="_direction_icon"],[class*="_icon"],svg'); if(ic){ic.style.transform=d.dir==='UP'?'rotate(0deg)':'rotate(90deg)';ic.style.color=col;} }
    const sv=card.querySelector('[class*="_col_amount"] [class*="_value"]'); if(sv)sv.textContent=d.sum;
    const pc=card.querySelector('[class*="_col_profit"]');
    if(pc){ const pv=pc.querySelector('[class*="_value"]'); if(pv){pv.textContent=d.prof;pv.style.color=d.pos?GREEN:RED;}
      const bd=[...pc.querySelectorAll('*')].find(e=>/%$/.test((e.textContent||'').trim())&&e.children.length===0);
      if(bd){bd.textContent=d.pct;bd.style.color=d.pos?GREEN:RED;bd.style.background=d.pos?'rgba(128,246,188,.08)':'rgba(244,114,114,.08)';} }
    const fv=card.querySelectorAll('[class*="_foot_value"]'); if(fv[0])fv[0].textContent=d.o; if(fv[1])fv[1].textContent=d.c; if(fv[2])fv[2].textContent='15 sec';
    di++; n++;
  }
  // один день — сегодня; лишние разделители дат прячем
  const days=[...document.querySelectorAll('[class*="_day_"]')];
  days.forEach((dd,i)=>{ if(i===0)dd.textContent=new Date().toLocaleDateString('ru-RU').replace(/\//g,'.'); else dd.style.display='none'; });
  return n;
}
""".replace("%GREEN%", GREEN).replace("%RED%", RED)


# Финальный шаг прямо перед скрином: (1) пере-скрыть лишние/до-загруженные карточки и
# пустые контейнеры дат (ленивый список догружает после инъекции); (2) НАЛОЖИТЬ статичный
# оверлей на пилюлю топбара — редактировать её бесполезно, React возвращает BTC на каждый тик.
_FINALIZE = r"""
([rowsLen, PB, PQ]) => {
  const flag=c=>`https://binodex.app/img/coins/currencies/${c}.svg`;
  // держим скролл-список замороженным и наверху
  document.querySelectorAll('[class*="_list_q3wa4"]').forEach(e=>{e.style.overflow='hidden'; e.scrollTop=0;});
  // лишние разделители дат (оставляем только верхний = сегодня)
  [...document.querySelectorAll('[class*="_day_"]')].forEach((dd,i)=>{ if(i>0)dd.style.display='none'; });

  // прячем инструментальный «+» рядом с пилюлей (освобождаем место под длинную пару)
  document.querySelectorAll('svg use[href="#trade-ui-add"]').forEach(u=>{const r=u.getBoundingClientRect();
    if(r.top<70){const b=u.closest('button,a,[role=button]'); if(b)b.style.visibility='hidden';}});

  // ОВЕРЛЕЙ-пилюля инструмента (таб .select_pair_list_item React перерисовывает → рисуем свой поверх)
  document.getElementById('__mint_pill')?.remove();
  const name=[...document.querySelectorAll('[class*="select_pair_list_item_name"]')]
    .find(e=>{const r=e.getBoundingClientRect(); return r.top<70 && r.left<600 && r.width>0;});
  if(name){
    // прячем родной значок монеты (₿) внутри таба, чтобы не торчал слева
    const tab=name.closest('[class*="select_pair_list_item"]');
    if(tab) tab.querySelectorAll('img,[class*="icon"],[class*="logo"],[class*="coin"],[class*="symbol_img"]').forEach(ic=>{ic.style.visibility='hidden';});
    // поднимаемся к бордюрной «кнопке» пилюли — её и перекрываем
    let box=name;
    for(let i=0;i<6&&box.parentElement;i++){ const cs=getComputedStyle(box); const bw=parseFloat(cs.borderTopWidth)||0;
      if(bw>=1 && !/rgba\(0, 0, 0, 0\)|transparent/.test(cs.borderTopColor||'')) break; box=box.parentElement; }
    const r=box.getBoundingClientRect();
    const ov=document.createElement('div'); ov.id='__mint_pill';
    ov.style.cssText=`position:fixed;left:${r.left-1}px;top:${r.top-1}px;height:${r.height+2}px;min-width:${r.width+2}px;`+
      `display:inline-flex;align-items:center;gap:8px;padding:0 14px;box-sizing:border-box;z-index:99999;`+
      `background:#141b29;border:1.5px solid #3ddc97;border-radius:13px;`+
      `font-family:Gilroy,-apple-system,sans-serif;white-space:nowrap;`;
    ov.innerHTML=
      `<span style="position:relative;display:inline-block;width:40px;height:26px;flex:none;">`+
      `<img src="${flag(PB)}" style="position:absolute;top:1px;left:0;width:24px;height:24px;border-radius:50%">`+
      `<img src="${flag(PQ)}" style="position:absolute;top:0;left:14px;width:26px;height:26px;border-radius:50%;border:2px solid #141b29"></span>`+
      `<span style="color:#fff;font-weight:700;font-size:15px;letter-spacing:.2px;">${PB}/${PQ}</span>`+
      `<span style="color:#8aa0c6;font-size:11px;font-weight:600;background:rgba(138,160,198,.16);border-radius:6px;padding:2px 6px;">OTC</span>`;
    document.body.appendChild(ov);
  }
  // правый край карточек → ширина кропа (чтобы панель обрезалась плотно, без тёмного зазора справа)
  const cards=[...document.querySelectorAll('article[class*="_card_"]')].filter(c=>c.style.display!=='none');
  let right=0; cards.slice(0,rowsLen).forEach(c=>{ right=Math.max(right, c.getBoundingClientRect().right); });
  return Math.round(right + 10);
}
"""


def render(out_path: str, seed: int | None = None) -> tuple[str, float]:
    from playwright.sync_api import sync_playwright
    from PIL import Image

    if seed is None:
        seed = int(date.today().strftime("%Y%m%d"))
    data_json, total, _pair = _series_json(seed)
    data = json.loads(data_json)

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox", "--allow-file-access-from-files"])
        kw = {"viewport": {"width": VIEW_W, "height": VIEW_H}, "device_scale_factor": DPR}
        if STATE.exists():
            kw["storage_state"] = str(STATE)
        ctx = br.new_context(**kw)
        page = ctx.new_page()
        try:
            page.goto("https://binodex.app/trade", wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            logged = page.evaluate("""() => [...document.querySelectorAll('svg use')].some(u=>(u.getAttribute('href')||'').includes('clock-square'))""")
            if not logged:
                page.goto("https://binodex.app", wait_until="domcontentloaded")
                _login(page)
                # сессионные токены binodex — пишем owner-only (0700 папка, 0600 файл)
                STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.chmod(STATE.parent, 0o700)
                state = ctx.storage_state()
                fd = os.open(str(STATE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as fh:
                    json.dump(state, fh)
            page.wait_for_timeout(4500)  # дать терминалу подняться
            page.evaluate("""() => { document.querySelectorAll('button[class*=_close]').forEach(b=>b.click()); }""")
            page.wait_for_timeout(800)
            # настоящий мышиный клик по иконке Trade History в сайдбаре
            loc = page.locator('svg use[href="#trade-ui-clock-square"]').first
            opened = False
            for _ in range(3):
                try:
                    loc.click(force=True, timeout=5000)
                except Exception:
                    page.mouse.click(30, 151)
                try:
                    page.wait_for_function("""() => /Trade History/.test(document.body.innerText)""", timeout=7000)
                    opened = True
                    break
                except Exception:
                    page.wait_for_timeout(1000)
            print("OPENED", opened, file=sys.stderr)
            page.wait_for_timeout(1500)
            try:
                page.wait_for_selector('article[class*="_card_"]', timeout=12000)
            except Exception:
                pass
            page.wait_for_timeout(1200)
            diag = page.evaluate("""() => ({url:location.href, arts:document.querySelectorAll('article').length, cards:[...document.querySelectorAll('article[class*=\"_card_\"]')].filter(a=>a.querySelector('[class*=\"_foot\"]')&&a.querySelector('[class*=\"_pair_name\"]')).length, hist:/Trade History/.test(document.body.innerText)})""")
            print("DIAG", diag, file=sys.stderr)
            edited = page.evaluate(_INJECT, data)
            if not edited:
                page.screenshot(path="/tmp/claude/debug_live.png", full_page=False)
                raise RuntimeError(f"карточки не подменены; diag={diag}")
            page.wait_for_timeout(2500)  # флаги/перелейаут + ленивая до-загрузка карточек
            # финал: заморозка списка + оверлей-пилюля; возвращает высоту кропа (низ посл. карточки)
            crop_right = page.evaluate(_FINALIZE, [len(data["rows"]), _pair[0], _pair[1]])
            page.wait_for_timeout(350)  # флаги в пилюле подгрузиться
            shot = str(Path(out_path).with_suffix(".full.png"))
            page.screenshot(path=shot, full_page=False)
        finally:
            br.close()

    # кроп сайдбар+панель (полная высота — видны кнопки выхода), затем апскейл до ширины эталона
    im = Image.open(shot).convert("RGB")
    sf = im.width / VIEW_W  # = DPR
    crop = im.crop((0, 0, int(CROP_W * sf), im.height))  # фикс. ширина = пропорция эталона
    if crop.width != OUT_W:
        k = OUT_W / crop.width
        crop = crop.resize((OUT_W, round(crop.height * k)), Image.LANCZOS)
    crop.save(out_path)
    Path(shot).unlink(missing_ok=True)
    return out_path, total


if __name__ == "__main__":
    s = int(sys.argv[1]) if len(sys.argv) > 1 else None
    path, total = render("/tmp/claude/mint_live.png", seed=s)
    print(f"{path} · итог +${total:.2f}")
