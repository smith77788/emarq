"""OAuth callback web app for mint.nfsspace.com (aiohttp).

  GET /health          — liveness probe
  GET /oauth/callback  — ?code&state after a lead approves on Binodex:
                         validate state → exchange code for the lead's tokens →
                         store them encrypted → tell the lead to return to the bot.

Bound to 127.0.0.1 only; nginx terminates TLS for https://mint.nfsspace.com.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html

_html_escape = html.escape  # pay_page затеняет имя html локальной переменной
import json
from pathlib import Path
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from aiohttp import web

from bot.config import settings
from bot.db.database import (
    add_tokens, create_oauth_state, get_lead, get_ref_by, grant_ftd_gift,
    init_db, is_live_unlocked, lead_event_history, log_action, peek_oauth_state, queue_popup,
    minti_met, record_postback, reward_referrer, save_tokens, set_country_ip, set_funnel_step, set_mode,
    state_owner, take_oauth_state, tg_by_binodex_user_id, unlock_live_on_deposit,
)
from bot.i18n import SUPPORTED_LANGS, detect_lang, set_current_lang, t
from bot.services.auth import ensure_fresh_token
from bot.services.broker_api import BrokerApi, BrokerError, build_authorize_url
from bot.services.crypto import crypto
from bot.services.partner_api import USER_NOT_FOUND, PartnerApi, PartnerApiAuthError, PartnerApiError
from bot.services.partner_api import count as _api_count
from bot.services.levels import (
    FTD_GIFT_MINTS, LIVE_UNLOCK_DETECT_USD, MINTS_PER_USD, REFERRAL_DEPOSIT_RATE,
    REFERRAL_FLAT_MINTS,
)

logger = logging.getLogger("binodex.oauth")

BIND_HOST = "127.0.0.1"
BIND_PORT = 8090

# pay-SDK pinned to an exact version (public npm), loaded as ESM from a CDN.
PAY_SDK_URL = "https://unpkg.com/@binopartner/pay-sdk@0.3.1/dist/index.js"
# Deposit = Elements DepositForm (pay-sdk 0.3.4, card onramp framed in-app, ШЕФ 26.11), bundled
# locally by web/paybuild/build.sh → web/pay_assets/. Withdraw stays on the iframe mount() above.
# If the Elements form fails to load or mount, the page falls back to that iframe mount()
# (Broker API → «Переход с iframe-виджета»: start with the iframe as the fallback).
_PAY_ASSETS = Path(__file__).resolve().parent / "pay_assets"
_INLINE_CARDS = Path(__file__).resolve().parents[2] / "assets" / "cards"
# Rollout gate: non-empty → Elements only for these tg_ids (test first), empty → everyone.
_ELEM_ONLY_FOR: frozenset[int] = frozenset()


def _pay_asset_url(name: str) -> str:
    p = _PAY_ASSETS / name
    return f"/pay-assets/{name}?v={int(p.stat().st_mtime)}" if p.exists() else ""

_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:#0f1420;color:#e8edf5;font-family:system-ui,-apple-system,sans-serif}}
  .card{{text-align:center;padding:40px 28px;max-width:360px}}
  .ok{{font-size:56px;margin-bottom:12px}}
  h1{{font-size:22px;margin:0 0 10px}} p{{color:#9fb0c7;line-height:1.5;margin:0 0 24px}}
  a{{display:inline-block;background:#53e3a6;color:#07130d;font-weight:700;
     text-decoration:none;padding:14px 26px;border-radius:12px}}
</style></head><body><div class="card">
  <div class="ok">{icon}</div><h1>{title}</h1><p>{text}</p>
  <a href="{bot_url}">{back}</a>
</div></body></html>"""


def _lang_from_request(request: web.Request) -> str:
    """Pick ru/uk/en from the browser's Accept-Language (used for pages shown
    BEFORE the lead is resolved — errors on an expired/unknown state)."""
    al = (request.headers.get("Accept-Language", "") or "").lower()
    for code in ("uk", "ru", "en"):
        if code in al:
            return code
    return "en"


async def _lead_lang(tg_id: int | None) -> str:
    """Stored locale of a resolved lead (falls back to ru like the DB default)."""
    if tg_id is None:
        return "en"
    lead = await get_lead(tg_id)
    lang = str((lead or {}).get("lang") or "en")
    cc = str((lead or {}).get("country") or "").upper()
    if lang == "ru" and cc and cc not in {"RU", "BY", "KZ", "KG", "TJ", "UZ", "AM", "AZ", "MD", "UA", "GE", "TM"}:
        return "en"   # ru-код от Telegram у лида не из СНГ (индус/нигериец) → не русский (ШЕФ 24.11)
    return lang


def _page(icon: str, title_key: str, text_key: str, lang: str) -> web.Response:
    """Render a branded status page in the lead's language. title_key/text_key are
    i18n keys; the back-button is localised too so no Russian leaks to en/uk leads."""
    html = _PAGE.format(icon=icon, title=t(title_key, lang=lang), text=t(text_key, lang=lang),
                        back=t("page_back", lang=lang), bot_url=settings.bot_public_url)
    return web.Response(text=html, content_type="text/html")


async def go_redirect(request: web.Request) -> web.Response:
    """Click-redirector that sits in front of the bot (ad links point here, not
    straight to t.me). The lead's ad CLICK hits us from THEIR device → we read
    their real IP → ip-api → countryCode → forward to the bot deep-link carrying
    the geo in the start payload (`<orig>__<CC>`). cmd_start strips it and stores
    the geo, so every lead has a real country from the very first touch — the
    same scheme the competitor runs via a landing page. Fail-open: no geo → plain
    forward, bot still works."""
    orig = re.sub(r"[^A-Za-z0-9_]", "", request.query.get("s", "") or "")[:48]
    ip = _client_ip(request)
    geo = await _geo_from_ip(ip) if _is_public_ip(ip) else None
    start = f"{orig}__{geo}" if geo else orig
    bot_url = (settings.bot_public_url).rstrip("/")
    location = f"{bot_url}?start={start}" if start else bot_url
    logger.info("go redirect ip=%s geo=%s orig=%r -> %s", ip, geo, orig, start)
    raise web.HTTPFound(location)


from bot.services.bot_links import is_telegram_link as _is_tg_link, manager_url as _manager_url  # noqa: E402


_PAY_EVT = {"sdk_ok", "sdk_fail", "mount_ok", "frame_ok", "frame_timeout", "el_fallback", "credited", "jserr", "fail", "pm", "close_app"}


async def pay_evt(request: web.Request) -> web.Response:
    """Клиентские события виджета оплаты → lead_actions (pay:<ev>, detail = текст ошибки). Без авторизации
    по cookie: лида определяет state из URL виджета; мусор/чужое отсекается белым списком и state."""
    try:
        j = await request.json()
    except Exception:  # noqa: BLE001
        raise web.HTTPBadRequest()
    ev = str(j.get("ev", ""))
    mode = "withdraw" if j.get("mode") == "withdraw" else "deposit"
    state = str(j.get("state", ""))[:64]
    if ev not in _PAY_EVT or not state:
        return web.json_response({"ok": False})
    tg_id = await peek_oauth_state(state, mode) or await state_owner(state, mode)
    if tg_id is None:
        return web.json_response({"ok": False})
    msg = str(j.get("msg", ""))[:120] or None
    await log_action(tg_id, "app", f"pay:{'wd_' if mode == 'withdraw' else ''}{ev}", msg)
    return web.json_response({"ok": True})


async def out_platform(request: web.Request) -> web.Response:
    """Кнопка «Пополнить/Вывести на платформе»: логируем клик и форвардим на платформу.
    Telegram не сообщает боту о url-кнопках — без этого редиректа клик невидим в трекере."""
    state = request.query.get("s", "")
    mode = "withdraw" if request.query.get("mode") == "withdraw" else "deposit"
    from bot.services.track_url import with_ref
    target = settings.partner_ref_url or settings.broker_platform_url
    if mode == "deposit" and settings.platform_deposit_url:
        target = settings.platform_deposit_url  # ШЕФ 26.11: сразу окно депозита, рефка r= внутри
    target = with_ref(target)
    if not target:
        raise web.HTTPNotFound()
    tg_id = (await peek_oauth_state(state, mode) or await state_owner(state, mode)) if state else None
    if tg_id is not None:
        try:
            await log_action(tg_id, "app", "pay:wd_platform" if mode == "withdraw" else "pay:platform")
        except Exception as exc:  # noqa: BLE001 — лог не должен ломать переход
            logger.warning("out_platform log failed tg=%s: %s", tg_id, exc)
    raise web.HTTPFound(target)


async def out_generic(request: web.Request) -> web.Response:
    """/out/<kind>?u=<tg_id>&h=<hmac> — любая трекаемая url/web_app-кнопка (менеджер, платформа):
    пишем клик в lead_actions и форвардим. Подпись не сошлась → всё равно форвардим, но не логируем
    (кнопка живая, трекер не подделать)."""
    from bot.services import track_url
    kind = request.match_info.get("kind", "")
    dst = track_url.target(kind) if kind in track_url.KINDS else ""
    if not dst:
        raise web.HTTPNotFound()
    try:
        tg_id = int(request.query.get("u", ""))
    except ValueError:
        tg_id = 0
    if tg_id and track_url.verify(tg_id, kind, request.query.get("h", "")):
        try:
            if kind == "plat":
                # This trace is optional; the terminal must not inherit the default 5s busy wait.
                await log_action(tg_id, "app", "out:plat", sqlite_timeout_s=0.2)
            else:
                await log_action(tg_id, "app", f"out:{kind}")
        except Exception as exc:  # noqa: BLE001 — лог не должен ломать переход
            logger.warning("out_generic telemetry unavailable kind=%s error=%s", kind, type(exc).__name__)
    if kind == "mgr" and dst.startswith("https://t.me/"):
        # Старые уже разосланные кнопки ведут сюда: вместо 302 в браузер — сразу нативный диалог в Telegram.
        uname = dst.rsplit("/", 1)[-1]
        deep = (f"tg://message?slug={html.escape(uname, quote=True)}" if "/t.me/m/" in dst
                else f"tg://resolve?domain={html.escape(uname, quote=True)}")
        page = (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                f'<body style="background:#0f1420;color:#e8edf5;font-family:system-ui;text-align:center;padding-top:40vh">'
                f'<a style="color:#3DF5A6;font-size:20px" href="{dst}">Telegram</a>'
                f'<script>location.replace("{deep}");'
                f'setTimeout(function(){{location.replace("{dst}")}},1200);</script></body>')
        return web.Response(text=page, content_type="text/html")
    if kind == "plat":
        return web.Response(text=_PLAT_PAGE.replace("@@HREF@@", html.escape(dst, quote=True)),
                            content_type="text/html",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    raise web.HTTPFound(dst)


# Already issued chat menus keep their signed /out/plat URL. Only pass the
# Telegram launch fragment to the same-origin sign-in form.
_PLAT_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<script src="https://telegram.org/js/telegram-web-app.js"></script></head>
<body><a id="terminal" href="@@HREF@@">Binodex</a>
<script>
const app = window.Telegram && window.Telegram.WebApp;
const launch = new URLSearchParams(location.hash.slice(1));
if (launch.has("tgWebAppData") || (app && (app.initData || (app.platform && app.platform !== "unknown")))) {
  location.replace("/reg-app?entry=platform&m=1" + location.hash);
} else {
  location.replace(document.getElementById("terminal").href);
}
</script></body></html>"""


async def health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


# ─────────────────────────── deposit widget ────────────────────────────────

# Telegram carries launch context across same-origin Mini App pages. Read
# existing values only; the server verifies them on every payment request.
_PAY_INIT_DATA_JS = """function payInitData() {
  try {
    const data = window.Telegram?.WebApp?.initData;
    if (typeof data === "string" && data) return data;
  } catch (e) {}
  try {
    const data = new URLSearchParams(location.hash.slice(1)).get("tgWebAppData");
    if (data) return data;
  } catch (e) {}
  try {
    const data = JSON.parse(sessionStorage.getItem("__telegram__initParams") || "null")?.tgWebAppData;
    if (typeof data === "string" && data) return data;
  } catch (e) {}
  return "";
}"""

_PAY_PAGE = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
{elem_css}
<style>
  :root{{color-scheme:dark}}
  *{{box-sizing:border-box}}
  #pay .bp-root{{width:100%;max-width:520px;margin:0 auto}}
  body{{margin:0;min-height:100vh;background:#0f1420;color:#e8edf5;
       font-family:system-ui,-apple-system,sans-serif}}
  #pay{{display:flex;flex-direction:column}}
  [data-binodex-pay="frame"]{{flex:1;width:100%;border:0}}
  [data-binodex-pay="frame"] iframe{{width:100%;height:100%;border:0;display:block}}
  .note{{position:fixed;inset-x:0;top:0;padding:14px;text-align:center;
        color:#9fb0c7;font-size:14px}}
  .err{{color:#ff6b6b}}
  body{{padding-bottom:84px}}
  /* Менеджер при оплате (ШЕФ 23.11): не текст, а явная КНОПКА — рамка, иконка чата, стрелка,
     пульс при открытии → лид понимает, что сюда надо тапнуть */
  .help{{position:fixed;left:0;right:0;bottom:0;z-index:6;padding:10px 14px calc(12px + env(safe-area-inset-bottom));
        background:linear-gradient(to top,#000 70%,rgba(0,0,0,0))}}
  .help a{{display:flex;align-items:center;gap:12px;width:100%;min-height:54px;padding:10px 14px;
          border:1.5px solid #3DF5A6;border-radius:14px;background:rgba(61,245,166,.10);
          color:#F2FFF9;font-size:15px;font-weight:700;line-height:1.25;text-decoration:none;
          -webkit-tap-highlight-color:transparent;animation:helpPulse 1.6s ease-out .8s 3}}
  .help a:active{{transform:scale(.98);background:rgba(61,245,166,.18)}}
  .help .ic{{flex:none;width:34px;height:34px;border-radius:50%;background:#3DF5A6;
            display:flex;align-items:center;justify-content:center}}
  .help .tx{{flex:1;text-align:start}}
  .help .ar{{flex:none;color:#3DF5A6;font-size:22px;font-weight:700}}
  @keyframes helpPulse{{0%{{box-shadow:0 0 0 0 rgba(61,245,166,.55)}}100%{{box-shadow:0 0 0 12px rgba(61,245,166,0)}}}}
  /* Минти стоит НА верхнем краю таблицы пополнения/вывода; ниже — таблица на весь экран (листаешь вниз) */
  /* Минти — поверх пустой зоны НАД окном Binodex (окно остаётся по центру, как без Минти).
     Лид ушёл в окно пополнения → пузырь сворачивается; тап по Минти → снова говорит. */
  /* Минти — ШАПКА В ПОТОКЕ над окном Binodex (ШЕФ 23.11): не absolute, ничего не перекрывает.
     Листаешь форму вниз — шапка уезжает вместе со страницей; поля/кнопки формы всегда свободны. */
  .mi{{position:relative;z-index:1;display:flex;align-items:center;gap:8px;padding:10px 12px 6px;height:150px}}
  .mi .coin{{width:76px;height:92px;flex:none;cursor:pointer;
    filter:drop-shadow(0 8px 12px rgba(0,0,0,.45)) drop-shadow(0 0 14px rgba(61,245,166,.22))}}
  .mi .bub{{flex:1;background:#102019;border:1px solid rgba(61,245,166,.28);border-radius:16px 16px 16px 4px;
    padding:9px 12px;font-size:13.5px;line-height:1.4;color:#F2FFF9;min-height:44px;max-height:132px;overflow-y:auto}}
  .mi .bub b{{color:#3DF5A6}}
  .mi .nm{{font-size:11px;letter-spacing:.12em;color:#3DF5A6;font-weight:800;margin-bottom:3px}}
</style></head><body>
{mascot}
<div id="pay">
  <div class="note" data-binodex-pay="loader">{loader}</div>
  <div class="note err" data-binodex-pay="status"></div>
  <div data-binodex-pay="frame"></div>
</div>
<div id="exit" style="display:none;padding:18px 14px;text-align:center">
  <div id="maint" dir="auto" style="display:none;margin:0 auto 16px;max-width:420px;color:#F2FFF9;font-size:15px;
    line-height:1.45">{maint}</div>
  <a href="{plat_url}" id="platbtn" role="button" style="display:none;margin:0 auto 12px;max-width:420px;padding:13px 26px;
    border-radius:14px;background:#3DF5A6;color:#07130d;font-weight:800;font-size:15px;text-decoration:none">{plat}</a>
  <a href="{bot_url}" id="exitbtn" role="button" style="display:inline-block;padding:13px 26px;border-radius:14px;
    background:#3DF5A6;color:#07130d;font-weight:800;font-size:15px;text-decoration:none">{back}</a>
</div>
<div class="help" style="{help_display}"><a id="help" href="{mgr_url}" role="button" data-tg="{mgr_tg}">
  <span class="ic"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#07130d" stroke-width="2.4"
    stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg></span>
  <span class="tx" dir="auto">{help}</span><span class="ar">›</span>
</a></div>
<script type="module">
  const state = "{state}", mode = "{mode}", ELEM_JS = "{elem_js}";
  const closeApp = () => {{ try {{ Telegram.WebApp.close(); }} catch (x) {{}} }};
  // ШЕФ 26.11 (закон «нет тупиков»): ошибка / окно не загрузилось → видимая кнопка выхода в бота
  // ШЕФ 26.11: депозит упал → не голое «назад», а «тех. работы, пополни через платформу» + кнопка
  // на окно депозита Binodex (через /out/platform: клик в трекер, рефка r= в ссылке)
  let exitShown = false;
  const showExit = () => {{
    if (exitShown) return; exitShown = true;
    if (mode === "deposit") {{
      document.querySelector('[data-binodex-pay="status"]').textContent = "";
      const ld = document.querySelector('[data-binodex-pay="loader"]'); if (ld) ld.style.display = "none";
      document.getElementById("maint").style.display = "block";
      document.getElementById("platbtn").style.display = "block";
      const eb = document.getElementById("exitbtn");
      eb.style.background = "transparent"; eb.style.color = "#3DF5A6"; eb.style.border = "1.5px solid #3DF5A6";
      evt("maint_shown");
    }}
    document.getElementById("exit").style.display = "block";
  }};
  const fail = (m) => {{ document.querySelector('[data-binodex-pay="status"]').textContent = m; showExit(); }};
  // ШЕФ 23.11: видеть, где ломается оплата у лида (SDK не загрузился / окно не появилось / ошибка JS)
  const evt = (ev, msg) => {{ try {{ fetch("/api/pay-evt", {{ method: "POST", keepalive: true,
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{ state, mode, ev, msg: String(msg || "").slice(0, 120) }}) }}); }} catch (e) {{}} }};
  // «глаза» внутрь окна Binodex (ШЕФ 23.11): всё, что iframe шлёт нашей странице через postMessage.
  // Пишем только тип/статус/код/текст ошибки, без прочих полей (карт и персональных данных там быть не должно).
  let pmN = 0;
  // ШЕФ 26.11: крестик в окне Binodex → закрываем ВСЮ апку (иначе пустой экран-тупик).
  const BINODEX_HOSTS = ["binodex.app", "bdape.com"];
  const fromBinodex = (o) => {{ try {{ const h = new URL(o).hostname;
    return BINODEX_HOSTS.some((b) => h === b || h.endsWith("." + b)); }} catch (x) {{ return false; }} }};
  window.addEventListener("message", (e) => {{
    try {{
      if (e.data && e.data.type === "binodex-embed:close" && fromBinodex(e.origin)) {{
        evt("close_app");
        closeApp();
        return;
      }}
    }} catch (x) {{}}
  }});
  window.addEventListener("message", (e) => {{
    try {{
      if (e.origin === location.origin || pmN >= 25) return;
      pmN++;
      const d = (e.data && typeof e.data === "object") ? e.data : {{ v: e.data }};
      const keep = ["type", "event", "name", "action", "status", "state", "code", "error", "reason", "message", "msg"];
      const parts = keep.filter((k) => d[k] !== undefined).map((k) => k + "=" + (typeof d[k] === "object" ? JSON.stringify(d[k]) : d[k]));
      let host = ""; try {{ host = new URL(e.origin).host; }} catch (x) {{}}
      evt("pm", (host + " " + (parts.join(" ") || Object.keys(d).join(","))).slice(0, 120));
    }} catch (x) {{}}
  }});
  window.addEventListener("error", (e) => evt("jserr", e.message));
  window.addEventListener("unhandledrejection", (e) => evt("jserr", e.reason && (e.reason.message || e.reason)));
  {pay_init_data_js}
  let tgdata = "";
  try {{ Telegram.WebApp.ready(); Telegram.WebApp.expand(); tgdata = Telegram.WebApp.initData || ""; }} catch (e) {{}}
  if (mode === "withdraw" && !tgdata) tgdata = payInitData();
  document.getElementById("exitbtn").addEventListener("click", (ev) => {{ ev.preventDefault(); closeApp(); }});
  document.getElementById("platbtn").addEventListener("click", (ev) => {{
    try {{ Telegram.WebApp.openLink(new URL(ev.currentTarget.getAttribute("href"), location.href).href);
          ev.preventDefault(); }} catch (e) {{}}
  }});
  document.getElementById("help").addEventListener("click", (ev) => {{
    // t.me → нативный чат менеджера; любая другая ссылка (wa.me, сайт) → openLink
    try {{ const h = ev.currentTarget.getAttribute("href"); if (!h) return;
          if (ev.currentTarget.dataset.tg) Telegram.WebApp.openTelegramLink(h); else Telegram.WebApp.openLink(h);
          ev.preventDefault(); }} catch (e) {{}}
  }});

  async function endpointFor() {{
    if (mode !== "withdraw") return "/api/widget-session?state=" + state + "&mode=deposit";
    // initData goes in the POST BODY (never the URL) → server returns a short-lived nonce.
    const r = await fetch("/api/wd-auth", {{
      method: "POST", headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ state, tgdata }}),
    }});
    if (!r.ok) throw new Error("wd-auth");
    const {{ nonce }} = await r.json();
    return "/api/widget-session?mode=withdraw&nonce=" + encodeURIComponent(nonce);
  }}

  (async () => {{
    try {{
      const endpoint = await endpointFor();
      let elemOk = false;
      if (mode === "deposit" && ELEM_JS) {{
       try {{
        // ШЕФ 26.11: депозит = своя форма Binodex Elements, карта (Coindisco) открывается ВНУТРИ апки
        let mountDeposit;
        try {{ ({{ mountDeposit }} = await import(ELEM_JS)); evt("sdk_ok", "elements"); }}
        catch (e) {{ evt("sdk_fail", e && e.message); throw e; }}
        mountDeposit(document.getElementById("pay"), {{
          sessionEndpoint: endpoint, locale: "{sdk_lang}",
          onClose: () => {{ evt("close_app"); closeApp(); }},
          onEvent: (e) => {{
            if (e.type === "deposit.credited") {{
              const amt = e.amountUsd ? "$" + e.amountUsd : "";
              evt("credited", amt);
              try {{ window.__miSay && window.__miSay("credited", "cheer"); }} catch (x) {{}}
              try {{ Telegram.WebApp.showAlert("{done}" + (amt ? ": " + amt : "")); }} catch (x) {{}}
            }} else if (e.type === "error") {{
              evt("fail", (e.scope || "") + ":" + (e.code || ""));
            }} else if (e.type === "method.selected") {{
              evt("el_method", e.methodId);
            }} else if (e.type === "deposit.created") {{
              evt("el_created", e.kind + " " + e.methodId);
            }} else if (e.type === "session.ready" && !e.renewed) {{
              evt("el_ready");
            }}
          }},
        }});
        evt("mount_ok", "elements");
        elemOk = true;
       }} catch (e) {{
        // Elements не загрузились / не смонтировались → прежнее окно Pay SDK (iframe) как запасное
        evt("el_fallback", e && e.message);
        const box = document.getElementById("pay"); while (box.firstChild) box.removeChild(box.firstChild);
       }}
      }}
      if (elemOk) {{
        setTimeout(() => {{
          const ok = !!document.querySelector("#pay .bp-root, #pay iframe");
          evt(ok ? "frame_ok" : "frame_timeout", "elements");
          if (!ok) showExit();
        }}, 12000);
        return;
      }}
      let mount;
      try {{ ({{ mount }} = await import("{sdk}")); evt("sdk_ok"); }}
      catch (e) {{ evt("sdk_fail", e && e.message); throw e; }}
      // окно Binodex = ровно свободный экран между шапкой Минти и кнопкой менеджера (ШЕФ 23.11):
      // иначе SDK ставит 720–900px, форма (прижата к низу окна) уезжает под кнопку, сверху чёрная дыра
      const vh = (window.Telegram && Telegram.WebApp && Telegram.WebApp.viewportStableHeight) || window.innerHeight;
      const top = document.querySelector(".mi") ? 150 : 0;   // шапка Минти фикс. высоты (см. .mi)
      const avail = Math.max(380, Math.round(vh - top - 84));
      mount(document.getElementById("pay"), {{
        mode, sessionEndpoint: endpoint, open: true, lang: "{sdk_lang}",
        initialHeight: avail, minHeight: Math.min(avail, 380), maxHeight: avail,
        onCredited: ({{ amount, asset }}) => {{
          evt("credited", amount + " " + (asset || ""));
          try {{ window.__miSay && window.__miSay("credited", "cheer"); }} catch (e) {{}}
          try {{ Telegram.WebApp.showAlert("{done}: " + amount + " " + (asset||"")); }} catch (e) {{}}
        }},
        // SDK сам закрыл окно (крестик виджета) → закрываем апку, пустоты не оставляем
        onOpenChange: (isOpen) => {{ if (!isOpen) {{ evt("close_app"); closeApp(); }} }},
        onError: (err) => {{ evt("fail", (err && (err.code || err.message)) || "sdk_error"); showExit(); }},
      }});
      evt("mount_ok");
      setTimeout(() => {{
        const ok = !!document.querySelector("#pay iframe");
        evt(ok ? "frame_ok" : "frame_timeout");
        if (!ok) showExit();
      }}, 12000);
    }} catch (e) {{
      evt("fail", e && e.message);
      fail("{fail}");
    }}
  }})();
</script></body></html>"""


_INITDATA_MAX_AGE_S = 300    # withdraw initData must be fresh (5 min) — money path
_REG_INITDATA_MAX_AGE_S = 3600  # registration: lead waits for the emailed code (minutes)
_WD_NONCE_TTL_S = 300        # server-side nonce handed to the widget after auth


_REG_WRAP = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<title>Binodex</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>html,body{{margin:0;height:100%;background:#0B0F0E;color:#8a9a90;
 font-family:system-ui,sans-serif}}
 .l{{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;font-size:15px}}</style>
</head><body><div class="l">Открываю платформу…</div>
<script>
try {{
  var w = Telegram.WebApp; w.ready(); w.expand();
}} catch (e) {{}}
setTimeout(function(){{ location.replace("{url}"); }}, 60);
</script></body></html>"""


_OAUTH_APP = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer"><title>Binodex</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>html,body{margin:0;height:100%;background:#0B0F0E;color:#8a9a90;font-family:system-ui,sans-serif}
 .l{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;font-size:22px}</style>
</head><body><div class="l" id="m">…</div>
<script>
(function(){
  var w=null,d="";
  try{ w=Telegram.WebApp; w.ready(); w.expand();
       d=w.initData||""; }catch(e){}
  function back(){ try{ w.close(); }catch(e){} document.getElementById("m").textContent="⚠️"; }
  if(!d){ back(); return; }
  fetch("/api/oauth-start",{method:"POST",headers:{"Content-Type":"application/json"},
                            body:JSON.stringify({tgdata:d})})
  .then(function(r){ return r.json().catch(function(){ return {}; }); })
  .then(function(j){ if(j.url){ location.replace(j.url); }
                     else if(j.msg){ document.getElementById("m").style.cssText+="padding:24px;text-align:center;font-size:17px;line-height:1.5";
                                     document.getElementById("m").textContent=j.msg; }
                     else { back(); } })
  .catch(back);
})();
</script></body></html>"""


async def oauth_start(request: web.Request) -> web.Response:
    """Signed initData → fresh one-time OAuth state for THAT Telegram user → Binodex authorize URL.
    Geo is captured from the lead's own IP right here (ШЕФ: гео лида видно всегда)."""
    body = await _reg_json(request)
    pairs = verify_webapp_init_data(body.get("tgdata", ""), settings.telegram_bot_token,
                                    max_age=_REG_INITDATA_MAX_AGE_S)
    tg_id = _init_data_user_id(pairs) if pairs else None
    if tg_id is None:
        return web.json_response({"error": "auth"}, status=403)
    if not settings.broker_ready:
        # Без BROKER_CLIENT_ID/SECRET Binodex отвечает «Ссылка недействительна или устарела» —
        # не шлём лида на заведомо битую ссылку, а говорим честно и громко пишем в лог.
        logger.error("oauth start tg=%s refused: BROKER_CLIENT_ID/BROKER_CLIENT_SECRET not set", tg_id)
        lang = await _lead_lang(tg_id)
        return web.json_response({"error": "not_configured", "msg": t("oauth_unavailable_x", lang=lang)},
                                  status=503)
    state = await create_oauth_state(tg_id, "oauth")
    asyncio.create_task(_capture_geo(tg_id, _client_ip(request)))
    logger.info("oauth start tg=%s", tg_id)
    return web.json_response({"url": build_authorize_url(state)})


async def reg_page(request: web.Request) -> web.Response:
    """Full-screen wrapper opened as the Telegram WebApp: it loads
    telegram-web-app.js, expands without hiding Telegram's header, then
    forwards to the real Binodex OAuth page (same state).
    The lead registers on Binodex from their own device → Binodex sees their real
    IP → correct geo at the source."""
    state = request.query.get("state", "")
    if not state:
        # статичная кнопка «Есть Binodex — войти»: state выдаём по подписанному initData
        # на каждом открытии → кнопка в старых сообщениях не протухает (ШЕФ 23.11)
        return web.Response(text=_OAUTH_APP, content_type="text/html",
                            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
    if not settings.broker_ready:
        logger.error("reg page refused: BROKER_CLIENT_ID/BROKER_CLIENT_SECRET not set")
        return _page("⚠️", "oauth_binodex_t", "oauth_unavailable_x", _lang_from_request(request))
    url = build_authorize_url(state)
    page = _REG_WRAP.format(url=html.escape(url, quote=True))
    return web.Response(text=page, content_type="text/html",
                        headers={"Referrer-Policy": "no-referrer"})


async def _is_our_trader(uid: int | str | None) -> bool | None:
    """Аккаунт Binodex создан по НАШЕЙ партнёрке? Partner API знает только наших трейдеров:
    наш → данные, чужой → «Trader not found». ШЕФ 23.11: чужой аккаунт в бота не пускаем
    (иначе лид торгует нашим ботом и депает в чужую партнёрку). True/False — ответ,
    None — API так и не ответил (тоже НЕ пускаем, лиду «попробуй через минуту»)."""
    if uid is None:
        return None
    for attempt in range(3):
        try:
            async with PartnerApi(settings.partner_api_url, settings.partner_api_key) as api:
                await api.stats_trader(uid)
            return True
        except PartnerApiAuthError as exc:
            # Ключ партнёрки пуст/отозван → ретраи бесполезны, а без проверки
            # не пускаем никого: громко в лог, чтобы было видно в Railway.
            logger.error("partner check uid=%s: PARTNER_API_KEY problem: %s", uid, exc)
            return None
        except PartnerApiError as exc:
            msg = str(exc).split(": ", 1)[-1].lower()   # «<path>: <message>» → только ответ API
            # Спека Partner API: чужой/несуществующий трейдер → 404 reason=USER_NOT_FOUND.
            # Текст message не контракт — по нему только запасной путь для старых ответов.
            if getattr(exc, "reason", None) == USER_NOT_FOUND or "trader not found" in msg \
                    or "user not found" in msg:
                return False   # точный ответ партнёрки: трейдер не наш
            if "not found" in msg or "http 404" in msg:
                # 404 без «Trader not found» = не тот адрес Partner API (PARTNER_API_URL),
                # а не чужой аккаунт. Раньше это молча превращалось в «аккаунт не подходит».
                logger.error("partner check uid=%s: endpoint not found, check PARTNER_API_URL: %s", uid, exc)
                return None
            logger.warning("partner check uid=%s attempt %s failed: %s", uid, attempt + 1, exc)
        except Exception as exc:  # noqa: BLE001 — сбой сети/ответа не должен ронять колбэк в 500
            logger.warning("partner check uid=%s attempt %s error: %r", uid, attempt + 1, exc)
        await asyncio.sleep(1.5 * (attempt + 1))
    return None


async def _account_admitted(tg_id: int, uid: int | str | None,
                            user: dict | None = None) -> bool | None:
    """Можно ли привязать этот аккаунт Binodex к лиду. True/False/None как у _is_our_trader.

    `user` — объект `user` из ответа входа (OAuth /token или email-OTP login). Broker API сам
    говорит, наш ли это клиент: `is_partner_client` = привязан к партнёру этого OAuth-клиента.
    Есть это поле → решаем по нему, без похода в Partner API; нет (старый ответ) → как раньше.

    Не спрашиваем партнёрку, если ответ уже известен:
      • этот же лид раньше уже был привязан к этому же uid (повторный вход после выхода/протухшего
        токена) — аккаунт тогда уже прошёл проверку;
      • владелец/админ бота — подключает свой рабочий аккаунт для проверки бота, даже если тот
        заведён не по нашей партнёрке (иначе владелец не может сам войти в своё приложение)."""
    if uid is None:
        return None
    try:
        lead = await get_lead(tg_id)
        if lead and lead.get("binodex_user_id") is not None and str(lead["binodex_user_id"]) == str(uid):
            return True
    except Exception as exc:  # noqa: BLE001 — сбой БД не должен ронять колбэк
        logger.warning("account admit: lead lookup failed tg=%s: %s", tg_id, exc)
    try:
        from bot.admin_access import allowed
        if await allowed(tg_id, "owner"):
            logger.info("account admit: owner tg=%s binodex_user=%s bypasses partner check", tg_id, uid)
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("account admit: owner check failed tg=%s: %s", tg_id, exc)
    flag = user.get("is_partner_client") if isinstance(user, dict) else None
    if isinstance(flag, bool):
        return flag
    return await _is_our_trader(uid)


async def oauth_callback(request: web.Request) -> web.Response:
    code = request.query.get("code")
    state = request.query.get("state")
    error = request.query.get("error")

    hdr_lang = _lang_from_request(request)
    if error:
        logger.warning("oauth callback error=%s state=%s", error, state)
        return _page("⚠️", "oauth_denied_t", "oauth_denied_x", hdr_lang)
    if not code or not state:
        return _page("⚠️", "oauth_nocode_t", "oauth_nocode_x", hdr_lang)

    tg_id = await take_oauth_state(state, "oauth")  # deposit states can't be replayed here
    if tg_id is None:
        logger.warning("oauth callback: unknown/expired state=%s", state)
        return _page("⚠️", "oauth_expired_t", "oauth_expired_x", hdr_lang)

    lang = await _lead_lang(tg_id)  # с этого момента знаем лида — его язык
    try:
        async with BrokerApi() as api:
            bundle = await api.exchange_code(code)
    except BrokerError as exc:
        logger.error("token exchange failed for tg=%s: %s", tg_id, exc)
        return _page("⚠️", "oauth_binodex_t", "oauth_binodex_x", lang)

    binodex_user_id = bundle.user.get("id") if isinstance(bundle.user, dict) else None
    ours = await _account_admitted(tg_id, binodex_user_id, bundle.user)
    if ours is not True:
        await _track(tg_id, "reg:foreign" if ours is False else "reg:check_fail")
        logger.warning("oauth tg=%s binodex_user=%s rejected: %s", tg_id, binodex_user_id,
                       "foreign account" if ours is False else "partner check unavailable")
        if ours is None:
            return _page("⚠️", "oauth_binodex_t", "oauth_check_x", lang)
        html_ = _PAGE.format(icon="⚠️", title=t("oauth_foreign_t", lang=lang),
                             text=t("oauth_foreign_x", lang=lang, btn=t("btn_register", lang=lang)),
                             back=t("page_back", lang=lang), bot_url=settings.bot_public_url)
        return web.Response(text=html_, content_type="text/html")
    # Store the real expiry (docs: access token 7 days, `expires_in`). With None the token was
    # never refreshed proactively and an OAuth lead silently lost the session after a week.
    expires_at = int(time.time()) + bundle.expires_in if bundle.expires_in else None
    await save_tokens(
        tg_id=tg_id,
        access_token_enc=crypto.encrypt(bundle.access_token),
        refresh_token_enc=crypto.encrypt(bundle.refresh_token) if bundle.refresh_token else "",
        token_expires_at=expires_at,
        binodex_user_id=binodex_user_id,
    )
    # The callback is hit by the LEAD's browser → capture their real geo now, so a
    # lead who registers via OAuth (not the webapp form) still gets a true country
    # instead of the server-side PL. Mirrors reg_login / pay_page.
    asyncio.create_task(_capture_geo(tg_id, _client_ip(request)))
    logger.info("lead tg=%s connected binodex_user=%s", tg_id, binodex_user_id)
    return _page("✅", "oauth_ok_t", "oauth_ok_x", lang)


def verify_webapp_init_data(init_data: str, bot_token: str,
                            max_age: int = _INITDATA_MAX_AGE_S) -> dict | None:
    """Validate Telegram WebApp initData (HMAC-SHA256) and return its fields.

    secret = HMAC_SHA256("WebAppData", bot_token); the data-check-string is the
    sorted `k=v` lines (minus `hash`). Returns the parsed dict on a valid, fresh
    signature, else None. This proves the request really comes from the Telegram
    client of the user it claims — required before any withdraw.
    """
    if not init_data:
        return None
    try:
        fields = parse_qsl(init_data, strict_parsing=True)
        pairs = dict(fields)
        if len(fields) != len(pairs):
            return None
    except ValueError:
        return None
    recv_hash = pairs.pop("hash", None)
    if not recv_hash:
        return None
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, recv_hash):
        return None
    try:
        age = time.time() - int(pairs.get("auth_date", 0))
        if age < -30 or age > max_age:
            return None
    except (TypeError, ValueError):
        return None
    return pairs


def _initdata_reason(init_data: str, bot_token: str, max_age: int) -> str:
    """Почему initData не принят — для лога (без самих данных): empty/parse/nohash/badhash/expired."""
    if not init_data:
        return "empty"
    try:
        pairs = dict(parse_qsl(init_data, strict_parsing=True))
    except ValueError:
        return f"parse(len={len(init_data)})"
    recv = pairs.pop("hash", None)
    if not recv:
        return f"nohash(keys={sorted(pairs)})"
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), recv):
        return f"badhash(keys={sorted(pairs)})"
    try:
        return f"expired(age={int(time.time() - int(pairs.get('auth_date', 0)))}s>{max_age})"
    except (TypeError, ValueError):
        return "auth_date?"


def _init_data_user_id(pairs: dict) -> int | None:
    try:
        uid = int(json.loads(pairs.get("user", "{}")).get("id"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    from bot.services.antispam import is_banned_sync   # забаненный антиспамом — мини-апки закрыты
    return None if is_banned_sync(uid) else uid


def _public_origin(request: web.Request) -> str:
    """Origin as the end user sees it (behind nginx): the registered https host."""
    proto = request.headers.get("X-Forwarded-Proto", "https")
    host = request.headers.get("X-Forwarded-Host") or request.headers.get("Host", "")
    return f"{proto}://{host}"


def _client_ip(request: web.Request) -> str | None:
    """End user's browser IP — first X-Forwarded-For hop nginx appended."""
    xff = request.headers.get("X-Forwarded-For", "")
    return xff.split(",")[0].strip() or request.headers.get("X-Real-IP") or None


def _is_public_ip(ip: str | None) -> bool:
    """Skip loopback/private/CGNAT ranges — ip-api only resolves public IPs."""
    if not ip:
        return False
    try:
        import ipaddress
        addr = ipaddress.ip_address(ip)
        return not (addr.is_private or addr.is_loopback or addr.is_link_local
                    or addr.is_reserved or addr.is_multicast)
    except ValueError:
        return False


async def _geo_from_ip(ip: str) -> str | None:
    """Resolve a 2-letter countryCode from the lead's own IP via ip-api.com
    (free, no key — same source the competitor's bot uses). Fail-safe: any
    error/timeout returns None and never blocks the caller."""
    try:
        import aiohttp
        timeout = aiohttp.ClientTimeout(total=4)
        url = f"http://ip-api.com/json/{ip}?fields=status,countryCode"
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.get(url) as r:
                if r.status != 200:
                    return None
                d = await r.json()
                if d.get("status") != "success":
                    return None
                cc = (d.get("countryCode") or "").strip().upper()
                return cc if len(cc) == 2 and cc.isalpha() else None
    except Exception as exc:  # noqa: BLE001 — geo is best-effort garnish
        logger.warning("geo lookup failed for %s: %s", ip, exc)
        return None


async def _capture_geo(tg_id: int, ip: str | None) -> None:
    """Background: lead tapped a web screen from their own device → resolve their
    real geo from that IP and overwrite the bogus server-side PL. Never awaited in
    the request path, so a slow ip-api never delays the page/widget."""
    if not _is_public_ip(ip):
        return
    cc = await _geo_from_ip(ip)  # type: ignore[arg-type]
    if cc:
        await set_country_ip(tg_id, cc)
        logger.info("geo captured tg=%s ip-country=%s", tg_id, cc)


# Окно оплаты Binodex знает ТОЛЬКО эти языки (локали-чанки binodex.app/embed/pay: en, ru, cs, de, fr,
# it, tr, uk). Любой другой lang (en-NG, hi, ph, pt, es, ar…) окно роняет на РУССКИЙ → лид из
# Нигерии/Индии/Португалии видит русскую платёжку (ШЕФ 24.11). Незнакомый язык → en.
_WIDGET_LANGS = frozenset({"en", "ru", "cs", "de", "fr", "it", "tr", "uk"})


def _widget_lang(lang: str) -> str:
    base = (lang or "en").split("-")[0].lower()
    return base if base in _WIDGET_LANGS else "en"


async def pay_page(request: web.Request) -> web.Response:
    state = request.query.get("state", "")
    mode = "withdraw" if request.query.get("mode") == "withdraw" else "deposit"
    tg_id = await peek_oauth_state(state, mode) if state else None
    if tg_id is None:
        # Кнопка в чате живёт вечно, а state — 15 мин (ШЕФ 23.11: 12 лидов упёрлись в «Ссылка
        # устарела»). Внутри Telegram перевыпускаем по подписанному initData через /pay-app —
        # без тупика. Вне Telegram initData нет → /pay-app покажет ошибку, как и раньше.
        if state:
            old = await state_owner(state, mode)
            if old is not None:
                lang = await _lead_lang(old)
                raise web.HTTPFound(f"/pay-app?mode={mode}&lang={quote(lang)}")
        return _page("⚠️", "pay_expired_t", "pay_expired_x", _lang_from_request(request))
    asyncio.create_task(_capture_geo(tg_id, _client_ip(request)))
    # ШЕФ 23.11: в трекере должно быть видно «Пополнить здесь» (мини-апка) vs «на платформе»
    await log_action(tg_id, "app", "pay:wd_open" if mode == "withdraw" else "pay:open")
    lang = await _lead_lang(tg_id)
    # Минти ведёт депозит/вывод у ВСЕХ (ШЕФ 22.11). Знаком → «Снова я», впервые → знакомится.
    met = await minti_met(tg_id, mark=True)
    lead = await get_lead(tg_id)
    geo_hint = _DEP_GEO_HINT.get(str((lead or {}).get("country") or "").upper())
    mascot = _pay_minti_html(lang, mode, met, geo_hint)
    elem_on = mode == "deposit" and (not _ELEM_ONLY_FOR or tg_id in _ELEM_ONLY_FOR)
    elem_js = _pay_asset_url("pay-elements.js") if elem_on else ""
    elem_css = (f'<link rel="stylesheet" href="{_pay_asset_url("pay-elements.css")}">'
                if elem_js else "")
    _mgr_url = _manager_url()  # из админки; пусто → блок «Проблемы с оплатой?» скрыт (не ведёт в бот)
    html = _PAY_PAGE.format(sdk=PAY_SDK_URL, elem_js=elem_js, elem_css=elem_css, state=state, mode=mode, lang=lang, sdk_lang=_widget_lang(lang), mascot=mascot,
                            pay_init_data_js=_PAY_INIT_DATA_JS,
                            title=t("pay_title", lang=lang), loader=t("pay_loader", lang=lang),
                            fail=t("pay_fail", lang=lang), done=t("pay_done", lang=lang),
                            back=_html_escape(t("page_back", lang=lang)),
                            bot_url=_html_escape(settings.bot_public_url),
                            maint=_html_escape(t("pay_maint", lang=lang)),
                            plat=_html_escape(t("btn_pay_dep_there", lang=lang)),
                            plat_url=_html_escape(f"/out/platform?s={quote(state)}&mode=deposit"),
                            # ШЕФ 23.11: менеджер при оплате — всегда на виду под формой
                            help=_html_escape(t("wd_help_web" if mode == "withdraw" else "pay_help_web",
                                                   lang=lang)),
                            mgr_url=_html_escape(_mgr_url),
                            help_display="" if _mgr_url else "display:none",
                            mgr_tg="1" if _is_tg_link(_mgr_url) else "")
    return web.Response(text=html, content_type="text/html",
                        headers={"Referrer-Policy": "no-referrer"})


_DEP_GEO_HINT = {"NG": "ng", "GB": "crypto", "HT": "crypto", "PK": "crypto"}


def _pay_minti_html(lang: str, mode: str, met: bool = True, geo_hint: str | None = None) -> str:
    """Шапка с 3D-Минти для /pay: пузырь + реплики (deposit/withdraw). Нет перевода → ''.
    met=False — лид видит Минти впервые: приветствие со знакомством (hello_new)."""
    lines = _minti_lines(lang, prefix="mi_wd_" if mode == "withdraw" else "mi_dep_")
    if not lines:
        return ""
    first = lines.pop("hello_new", None)
    if not met and first:
        lines["hello"] = first
    # ШЕФ 23.11: подсказка по стране, где карта не проходит ни у одного провайдера Onramper
    # (проверено квотами): NG → NGN + Bank Transfer; GB/HT/PK → вообще нет фиата, только крипта.
    # Минти говорит это первым и по тапу.
    hint = {"ng": lines.pop("ng", None), "crypto": lines.pop("crypto", None)}.get(geo_hint or "")
    if hint and mode == "deposit":
        lines["hello"] = hint
        lines["tap_1"] = hint
    from bot.warmup import bot_script   # sr: после реги бот на латинице → и Минти тут латиницей
    lines = {k: bot_script(v, lang) for k, v in lines.items()}
    name = html.escape(lines.pop("name", "MINTI"))
    return (
        '<div class="mi"><div class="coin" id="mic"></div>'
        f'<div class="bub"><div class="nm">{name}</div><div id="mib">…</div></div></div>'
        f"<script>window.__MI={json.dumps(lines, ensure_ascii=False)};</script>"
        + _MINTI_SAY_JS + _MINTI3D_TAGS
    )


async def wd_auth(request: web.Request) -> web.Response:
    """Exchange Telegram initData (in the POST BODY, never the URL) for a short,
    server-side nonce the withdraw widget then uses. Keeps the HMAC credential
    out of nginx logs / Referer."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    state = body.get("state", "")
    tg_id = await peek_oauth_state(state, "withdraw") if state else None
    if tg_id is None:
        return web.json_response({"error": {"message": "link expired"}}, status=403)
    pairs = verify_webapp_init_data(body.get("tgdata", ""), settings.telegram_bot_token)
    if pairs is None or _init_data_user_id(pairs) != tg_id:
        logger.warning("withdraw auth rejected tg=%s", tg_id)
        return web.json_response({"error": {"message": "withdraw auth required"}}, status=403)
    nonce = await create_oauth_state(tg_id, "wd_nonce", ttl_s=_WD_NONCE_TTL_S)
    return web.json_response({"nonce": nonce})


async def widget_session_api(request: web.Request) -> web.Response:
    mode = "withdraw" if request.query.get("mode") == "withdraw" else "deposit"
    if mode == "withdraw":
        # withdraw rides the nonce from /api/wd-auth (initData already verified there)
        tg_id = await peek_oauth_state(request.query.get("nonce", ""), "wd_nonce")
    else:
        tg_id = await peek_oauth_state(request.query.get("state", ""), "deposit")
    if tg_id is None:
        return web.json_response({"error": {"message": "link expired"}}, status=403)
    asyncio.create_task(_capture_geo(tg_id, _client_ip(request)))

    token = await ensure_fresh_token(tg_id)
    if not token:
        return web.json_response({"error": {"message": "session expired, re-login in bot"}}, status=401)
    try:
        async with BrokerApi() as api:
            data = await api.widget_session(
                token, _public_origin(request), mode, user_ip=_client_ip(request),
            )
    except BrokerError as exc:
        logger.error("widget_session failed tg=%s: %s", tg_id, exc)
        return web.json_response({"error": {"message": str(exc)}}, status=502)
    return web.json_response(data)


# ───────────── deposit as a standalone Mini App (static URL) ──────────────
# BotFather /newapp → URL https://mint.nfsspace.com/pay-app → t.me/mintstyle_bot/<name>.
# The link carries no per-lead state: the page proves who opened it with signed
# Telegram initData (POST body, never the URL), gets a fresh purpose-bound deposit
# state and continues on the regular /pay page. Not logged in → registration
# mini-app; never started the bot → open the bot on its deposit deep-link.
_PAY_APP_PAGE = """<!doctype html><html lang="@@LANG@@"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<title>@@TITLE@@</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  :root{color-scheme:dark}
  body{margin:0;min-height:100vh;background:#0f1420;color:#9fb0c7;padding:24px;
       font-family:system-ui,-apple-system,sans-serif;font-size:15px;
       display:flex;align-items:center;justify-content:center;text-align:center}
</style></head><body><div id="m">@@LOADER@@</div>
<script>
(function(){
  @@PAY_INIT_DATA_JS@@
  var tg=null, d="", m=document.getElementById("m");
  // ШЕФ 26.11 (нет тупиков): ошибка → текст + кнопка выхода в бота (закрывает апку)
  function fail(){
    m.textContent=@@FAIL@@;
    var b=document.createElement("a"); b.textContent=@@BACK@@; b.href="#";
    b.style.cssText="display:block;margin:18px auto 0;width:max-content;padding:13px 26px;border-radius:14px;background:#3DF5A6;color:#07130d;font-weight:800;text-decoration:none";
    b.onclick=function(ev){ ev.preventDefault(); try{ tg.close(); }catch(e){ location.href=@@BOT@@; } };
    m.appendChild(b);
  }
  try{ tg=Telegram.WebApp; tg.ready(); tg.expand(); d=tg.initData||""; }catch(e){}
  var mode=(new URLSearchParams(location.search).get("mode")==="withdraw")?"withdraw":"deposit";
  if(mode==="withdraw"&&!d)d=payInitData();
  if(!d){ fail(); return; }
  fetch("/api/dep-auth",{method:"POST",headers:{"Content-Type":"application/json"},
                         body:JSON.stringify({tgdata:d,mode:mode})})
  .then(function(r){ return r.json().catch(function(){ return {}; }); })
  .then(function(j){
    if(j.state){ location.replace("/pay?mode="+mode+"&state="+encodeURIComponent(j.state)); return; }
    if(j.need==="login"){ location.replace("/reg-app?lang="+encodeURIComponent(j.lang||"en")); return; }
    if(j.need==="bot" && j.bot){
      try{ tg.openTelegramLink(j.bot); tg.close(); }catch(e){ location.replace(j.bot); }
      return;
    }
    fail();
  }).catch(fail);
})();
</script></body></html>"""


async def pay_app_page(request: web.Request) -> web.Response:
    raw = (request.query.get("lang") or "").lower()   # перевыпуск старой кнопки несёт язык лида
    lang = next((x for x in SUPPORTED_LANGS if x.lower() == raw), None) or _lang_from_request(request)
    page = (_PAY_APP_PAGE
            .replace("@@PAY_INIT_DATA_JS@@", _PAY_INIT_DATA_JS)
            .replace("@@LANG@@", html.escape(lang, quote=True))
            .replace("@@TITLE@@", html.escape(t("pay_title", lang=lang)))
            .replace("@@LOADER@@", html.escape(t("pay_loader", lang=lang)))
            .replace("@@FAIL@@", json.dumps(t("pay_fail", lang=lang), ensure_ascii=False)
                     .replace("</", "<\\/"))
            .replace("@@BACK@@", json.dumps(t("page_back", lang=lang), ensure_ascii=False)
                     .replace("</", "<\\/"))
            .replace("@@BOT@@", json.dumps(settings.bot_public_url)))
    return web.Response(text=page, content_type="text/html",
                        headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


async def dep_auth(request: web.Request) -> web.Response:
    """Signed initData → deposit state for THAT Telegram user (money-in only)."""
    body = await _reg_json(request)
    pairs = verify_webapp_init_data(body.get("tgdata", ""), settings.telegram_bot_token,
                                    max_age=_REG_INITDATA_MAX_AGE_S)
    tg_id = _init_data_user_id(pairs) if pairs else None
    if tg_id is None:
        return web.json_response({"error": "auth"}, status=403)
    lead = await get_lead(tg_id)
    if not lead:
        return web.json_response({"need": "bot",
                                  "bot": f"{settings.bot_public_url}?start=deposit"})
    if not await ensure_fresh_token(tg_id):
        return web.json_response({"need": "login", "lang": str(lead.get("lang") or "en")})
    # withdraw: state лишь открывает страницу; сам вывод всё равно требует свежий initData
    # этого же юзера в /api/wd-auth — перевыпуск безопасен.
    mode = "withdraw" if body.get("mode") == "withdraw" else "deposit"
    state = await create_oauth_state(tg_id, mode)
    logger.info("pay mini-app tg=%s mode=%s", tg_id, mode)
    return web.json_response({"state": state})


# ─────────────────────────── affiliate postback ────────────────────────────
# bdclick/binopartner fires a server-to-server postback on deposit events. We
# credit Mints from it (lead: $1→10 Mints; referrer: $1→5 Mints, lifetime).
# Attribution (Binodex panel, confirmed from the postback builder):
#   • {a} = «ID трейдера»  → param `a` → mapped via leads.binodex_user_id (primary)
#   • {id} = dedup key     → param `id` → our idempotency txid
#   • {sub_id} = «ID партнёра» (constant) → NOT a lead id; ignored unless it
#     happens to be a real lead's Telegram id (defensive, see below)
_ID_TRADER = ("trader_id", "a", "user_id", "userid", "uid", "client_id")
_ID_SUB = ("sub_id", "subid", "sub1", "sub_id1", "s1")
# payment_id FIRST: it is the payment itself, so the SAME deposit dedups once even
# if Binodex fires both the FTD and the Deposit action for the first deposit. The
# postback {id} differs per action and would let that first deposit credit twice.
_TXID = ("txid", "payment_id", "transaction_id", "trans_id", "tid", "order_id", "id", "click_id")
# Amount ONLY from deposit-specific keys — never revenue/payout/value (those are
# our commission / a winning trade's payout, not the lead's deposit).
_AMOUNT = ("amount", "sumdep", "sum", "deposit", "dep_sum")
_EVENT = ("event", "status", "goal", "type", "action")
# Narrow allowlist: credit only on an explicit deposit event. No "1"/"approved"
# and no "event-missing" fallback — an unrecognised payload is logged, not credited.
_DEPOSIT_EVENTS = {"deposit", "dep", "ftd", "redeposit", "rd"}
_MAX_DEP_USD = 50_000.0  # sanity ceiling against absurd/spoofed amounts
# Allowlist of keys whose VALUES are safe to log; everything else is masked, so a
# new/unknown field never leaks its value — but its name still shows in the keys dump.
_LOGGABLE = {*_ID_TRADER, *_ID_SUB, *_TXID, *_AMOUNT, *_EVENT}


def _pick(params: dict, keys: tuple[str, ...]) -> str | None:
    for k in keys:
        v = params.get(k)
        if v not in (None, ""):
            return v
    return None


def _apply_lang(lead: dict | None) -> None:
    """Set the i18n context to a lead's stored locale so every notification text
    that follows (DM + popup) renders in the lead's own language, not Russian."""
    lang = (lead or {}).get("lang") or "en"
    set_current_lang(str(lang))


async def _notify(tg_id: int, text: str) -> None:
    """Best-effort Telegram ping from the web process; never blocks crediting."""
    try:
        from aiogram import Bot
        from aiogram.client.default import DefaultBotProperties
        bot = Bot(settings.telegram_bot_token,
                  default=DefaultBotProperties(parse_mode="HTML"))
        try:
            await bot.send_message(tg_id, text)
        finally:
            await bot.session.close()
    except Exception as exc:  # noqa: BLE001 — notification is garnish
        logger.warning("postback notify failed tg=%s: %s", tg_id, exc)


async def _notify_claim(tg_id: int, nudge_key: str) -> None:
    """Пинг о бонусе с кнопкой «Забрать»: сам бонус уже лежит в очереди popup
    (queue_popup) и выскочит РАМКОЙ (alert) при тапе — как бонус регистрации.
    Кнопка-ссылка (поддержка) рядом, если support_url задан. Язык — из контекста."""
    try:
        from aiogram import Bot
        from aiogram.client.default import DefaultBotProperties
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        rows = [[InlineKeyboardButton(text=t("btn_claim_bonus"),
                                      callback_data="gift:claim")]]
        if _manager_url():
            rows.append([InlineKeyboardButton(text=t("btn_support"), url=_manager_url())])
        bot = Bot(settings.telegram_bot_token,
                  default=DefaultBotProperties(parse_mode="HTML"))
        try:
            await bot.send_message(tg_id, t(nudge_key),
                                   reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        finally:
            await bot.session.close()
    except Exception as exc:  # noqa: BLE001 — notification is garnish
        logger.warning("postback claim-nudge failed tg=%s: %s", tg_id, exc)


# ─────────────────────── Events feed (ops conversion cards) ─────────────────
# Every recognised postback (registration / FTD / deposit) is posted as a card
# to the Events channel so the team watches the funnel live — same idea as
# phantom's "Events NFS". Set EVENTS_CHAT_ID to the channel id (@mintstyle_bot
# must be an admin there); unset → fall back to the first admin's DM.
_KYIV = ZoneInfo("Europe/Kyiv")
_EVENT_META = {
    "register": ("✨", "РЕГИСТРАЦИЯ"),
    "ftd": ("💎", "ПЕРВЫЙ ДЕПОЗИТ"),
    "deposit": ("🔁", "ДЕПОЗИТ"),
    "redeposit": ("🔁", "РЕДЕПОЗИТ"),
    "withdraw": ("📤", "ВЫВОД"),
    "withdraw_cancel": ("🔴", "ВЫВОД ОТМЕНЁН"),
}


def _normalize_event(e: str) -> str:
    e = (e or "").lower()
    if e in ("register", "registration", "reg", "signup", "sign_up"):
        return "register"
    if e in ("deposit", "dep"):
        return "deposit"
    if e in ("redeposit", "rd"):
        return "redeposit"
    if e in ("withdraw_cancel", "wd_cancel", "cancel", "canceled", "cancelled",
             "withdraw_cancelled", "withdraw_reject", "reject"):
        return "withdraw_cancel"
    if e in ("withdraw", "withdrawal", "payout", "wd", "withdraw_approve", "withdraw_approved"):
        return "withdraw"
    return e  # ftd stays ftd; unknown passes through (won't card)


def _country_flag(code: str) -> str:
    code = (code or "").strip()
    if len(code) != 2 or not code.isalpha():
        return ""
    base = 0x1F1E6
    return chr(base + ord(code[0].upper()) - ord("A")) + chr(base + ord(code[1].upper()) - ord("A"))


def _event_card_chat() -> int | None:
    if settings.events_chat_id:
        return settings.events_chat_id
    ids = settings.admin_ids
    return ids[0] if ids else None


def _fmt_delta(seconds: float) -> str:
    s = int(abs(seconds))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m, _ = divmod(r, 60)
    if d:
        return f"{d}д {h}ч" if h else f"{d}д"
    if h:
        return f"{h}ч {m}м" if m else f"{h}ч"
    if m:
        return f"{m}м"
    return f"{s}с"


def _kyiv(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).astimezone(_KYIV).strftime("%H:%M · %d.%m")


def _event_txid(params: dict, norm: str, tg_id: int) -> str:
    """Dedup/log key: the affiliate id when present, else a synthetic one. register
    collapses to one row per lead; others get a timestamped key."""
    tid = _pick(params, _TXID)
    if tid:
        return str(tid)
    if norm == "register":
        return f"reg:{tg_id}"
    return f"{norm}:{tg_id}:{int(time.time())}"


def _funnel_lines(lead: dict | None, history: list[dict]) -> list[str]:
    """старт → рега → 1-й деп → редеп → вывод, each with the ⏱ gap from the prior
    step — the lead's whole journey in time (same idea as phantom's funnel)."""
    steps: list[tuple[str, int, float]] = []
    if lead and lead.get("created_at"):
        steps.append(("старт ", int(lead["created_at"]), 0.0))
    seen_dep = False
    for row in history:
        e = _normalize_event(str(row.get("event") or ""))
        ts = int(row.get("created_at") or 0)
        usd = float(row.get("usd") or 0)
        if e == "register":
            label = "рега  "
        elif e == "ftd" or (e in ("deposit", "redeposit") and not seen_dep):
            label, seen_dep = "1-й деп", True
        elif e in ("deposit", "redeposit"):
            label = "редеп "
        elif e == "withdraw":
            label = "вывод "
        elif e == "withdraw_cancel":
            label = "вывод✗"
        else:
            continue
        steps.append((label, ts, usd))
    if len(steps) < 2:
        return []
    out: list[str] = []
    prev: int | None = None
    for label, ts, usd in steps:
        money = f"  ${usd:.0f}" if usd else ""
        if prev is None:
            out.append(f"🕐 {label} {_kyiv(ts)}{money}")
        else:
            out.append(f"     → {label} {_kyiv(ts)}  (⏱ {_fmt_delta(ts - prev)}){money}")
        prev = ts
    return out


async def _tg_send(chat_id: int, text: str, reply_markup=None) -> None:
    """Best-effort send from the web process (new Bot per call — events are rare)."""
    try:
        from aiogram import Bot
        from aiogram.client.default import DefaultBotProperties
        bot = Bot(settings.telegram_bot_token,
                  default=DefaultBotProperties(parse_mode="HTML"))
        try:
            await bot.send_message(chat_id, text, disable_web_page_preview=True,
                                   reply_markup=reply_markup)
        finally:
            await bot.session.close()
    except Exception as exc:  # noqa: BLE001 — the feed is monitoring, never blocks crediting
        logger.warning("event card send failed chat=%s: %s", chat_id, exc)


async def _tg_send_registered(chat_id: int, text: str, reply_markup=None, after=None) -> None:
    """Registration success push: the success sticker (as the in-chat path does),
    then the success text + «Start trading» button. The webapp path shipped text
    only — the sticker was never sent here; this restores it."""
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from bot.registration import SUCCESS_STICKER
    bot = Bot(settings.telegram_bot_token,
              default=DefaultBotProperties(parse_mode="HTML"))
    try:
        try:
            await bot.send_sticker(chat_id, SUCCESS_STICKER)
        except Exception as exc:  # noqa: BLE001 — sticker is garnish, never block success
            logger.debug("reg(web) sticker failed chat=%s: %s", chat_id, exc)
        await bot.send_message(chat_id, text, reply_markup=reply_markup,
                               disable_web_page_preview=True)
        if after is not None:
            await after(bot, chat_id)
    except Exception as exc:  # noqa: BLE001 — never block the reg response
        logger.warning("reg(web) success push failed chat=%s: %s", chat_id, exc)
    finally:
        await bot.session.close()


# TG-Ads buyer by label (click_id = the part of the deep-link after "tgads_").
# Our buyers come from settings (TGADS_BUYERS «label:@buyer,…», TGADS_DEFAULT_BUYER);
# the upstream archive hard-coded another team's buyers here — never ours.
def _tgads_buyers() -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (settings.tgads_buyers or "").split(","):
        label, sep, buyer = part.partition(":")
        if sep and label.strip() and buyer.strip():
            out[label.strip().lower()] = buyer.strip()
    return out


def _parse_buyer_tag(src: str | None) -> tuple[str | None, str | None]:
    """Start deep-link tag → (buyer, метка).
    - "tgads_<label>" → TG-Ads: buyer from TGADS_BUYERS by exact label, else
      TGADS_DEFAULT_BUYER (or unknown); метка = the label after tgads_.
    - "<buyer>-<label>" → split on the first dash.
    - no dash → the whole tag is the метка, buyer unknown."""
    src = (src or "").strip()
    if not src:
        return None, None
    low = src.lower()
    if low.startswith("tgads_"):
        tag = src[len("tgads_"):]
        buyer = _tgads_buyers().get(tag.lower()) or (settings.tgads_default_buyer or None)
        return buyer, (tag or None)
    if "-" in src:
        b, lbl = src.split("-", 1)
        return (b.strip() or None), (lbl.strip() or None)
    return None, src


from bot.premium_emoji import CARD, MONEY, MONEY_MOUTH, emoji as _pe  # noqa: E402

# firstDeposit/lastDeposit.type по спеке: crypto | card | card_ru («не крипта — значит карта»).
_PAY_LABEL = {"card": _pe(CARD, "💳") + " карта", "card_ru": _pe(CARD, "💳") + " карта РФ",
              "crypto": _pe(MONEY_MOUTH, "🤑") + " крипта"}


_PAY_SNAP = Path(__file__).resolve().parents[1] / "var" / "pay_counts.json"


def _snap_load() -> dict:
    try:
        return json.loads(_PAY_SNAP.read_text())
    except (OSError, ValueError):
        return {}


def _pay_counts(st: dict) -> tuple[int, int, int]:
    """(card_all, card_intl, crypto) из stats/trader. Карты = depositsCardCount +
    depositsCardRuCount (последний API шлёт только когда > 0)."""
    card_intl = _api_count(st, "depositsCardCount")
    return card_intl + _api_count(st, "depositsCardRuCount"), card_intl, _api_count(st, "depositsCryptoCount")


def _card_now(prev: list, card_all: int, card_intl: int) -> int:
    """Текущий счётчик карт, сравнимый со снимком prev. Снимок v1 ([card, crypto]) хранил карты
    без RU — сравниваем его с card_intl, иначе первый же редеп покажет «карта» у лида с RU-картами."""
    return card_all if len(prev) >= 3 else card_intl


def _snap_save(uid: str, card: int, crypto: int) -> None:
    d = _snap_load()
    d[str(uid)] = [card, crypto, 2]   # 3-й элемент — версия: card включает RU-карты
    try:
        _PAY_SNAP.write_text(json.dumps(d))
    except OSError as exc:
        logger.warning("pay snapshot save failed: %s", exc)


async def _fetch_trader(uid) -> dict | None:
    uid = str(uid).strip()
    if not (uid.isascii() and uid.isdigit() and len(uid) <= 12):   # uid идёт в путь Partner API — только число
        logger.warning("pay method lookup skipped: non-numeric uid=%r", uid)
        return None
    try:
        async with PartnerApi(settings.partner_api_url, settings.partner_api_key) as api:
            return await asyncio.wait_for(api.stats_trader(uid), timeout=8)
    except (PartnerApiError, asyncio.TimeoutError, OSError) as exc:
        logger.warning("pay method lookup failed uid=%s: %s", uid, exc)
        return None


async def _pay_method_line(norm: str, params: dict, lead: dict | None) -> str:
    """Чем платил лид (карта/крипта) — Partner API stats/trader. Постбэк этого не несёт, а API даёт
    только тип 1-го деп и счётчики карта/крипта: тип редепа = прирост счётчика относительно снимка
    (var/pay_counts.json), снятого на прошлом депозите. Выводов в API нет. Сбой → карточка без строки."""
    if norm not in ("ftd", "deposit", "redeposit"):
        return ""
    uid = str(params.get("a") or (lead or {}).get("binodex_user_id") or "").strip()
    if not (uid.isascii() and uid.isdigit() and len(uid) <= 12):   # один канон для API-пути и ключа снимка
        return ""
    st = await _fetch_trader(uid)
    if st is None:
        return ""
    card, card_intl, crypto = _pay_counts(st)
    st2: dict | None = None
    if norm == "ftd":
        _snap_save(uid, card, crypto)
        t = str((st.get("firstDeposit") or {}).get("type") or "").lower()
        if not t:
            return ""
        return _pe(MONEY, "💰") + f" Оплата: <b>{_PAY_LABEL.get(t, html.escape(t))}</b>"
    prev = _snap_load().get(str(uid))
    if prev is not None and _card_now(prev, card, card_intl) == prev[0] and crypto == prev[1]:
        await asyncio.sleep(6)   # API мог отстать от постбэка
        st2 = await _fetch_trader(uid)
        if st2:
            card, card_intl, crypto = _pay_counts(st2)
    _snap_save(uid, card, crypto)
    card_grew = prev is not None and _card_now(prev, card, card_intl) > prev[0]
    if prev is not None and (card_grew or crypto > prev[1]):
        parts = []
        if card_grew:
            ld = (st2 or st).get("lastDeposit")   # опускается при единственном депозите
            last = str(ld.get("type") or "").lower() if isinstance(ld, dict) else ""
            parts.append(_PAY_LABEL["card_ru" if last == "card_ru" else "card"])
        if crypto > prev[1]:
            parts.append(_PAY_LABEL["crypto"])
        return _pe(MONEY, "💰") + " Оплата: <b>" + " + ".join(parts) + "</b>"
    if not (card or crypto):
        return ""
    return (_pe(MONEY, "💰") + " Оплаты всего: " + _pe(CARD, "💳") + f" карта {card} · "
            + _pe(MONEY_MOUTH, "🤑") + f" крипта {crypto}")


def _fmt_event_card(norm: str, params: dict, tg_id: int | None, lead: dict | None,
                    mints: int, bal: int | None, note: str, history: list[dict],
                    pay_line: str = "") -> str:
    icon, title = _EVENT_META.get(norm, ("•", norm.upper()))
    try:
        amount = float(_pick(params, _AMOUNT) or 0)
    except (TypeError, ValueError):
        amount = 0.0
    head = f"{icon} <b>{title}</b>" + (f" · <b>${amount:.2f}</b>" if amount > 0 else "")
    div = "━" * 16
    # Geo ONLY from the lead's real IP (set_country_ip via webapp/pay) or TG
    # language — NEVER the postback's own country: registrations are created
    # server-to-server from our Warsaw box, so Binodex reports PL for everyone.
    country = html.escape(((lead or {}).get("country") or "").upper())
    flag = _country_flag(country)
    geo = f"{flag} {country}" if flag else (country or "—")
    lines = [head, "🤖 MINT AUTOBOT", div,
             f"{geo}  ·  {datetime.now(timezone.utc).astimezone(_KYIV).strftime('%H:%M · %d.%m')}"]

    if tg_id and lead is not None:
        who = f"tg <code>{tg_id}</code>"
        email = lead.get("email")
        if email:
            who += f" · {html.escape(str(email))}"
        lines.append(f"👤 {who}")
    else:
        lines.append("👤 <i>лид не сопоставлен</i>")

    bin_uid = params.get("a") or (lead or {}).get("binodex_user_id")
    lines.append(f"🆔 Binodex: <code>{html.escape(str(bin_uid or '—'))}</code>")

    # Buyer / метка — same two-line shape as phantom (👤 Баер + 🏷 Метка, with the
    # "не определён" fallback). Source is the start deep-link tag captured as `src`;
    # convention: "<buyer>-<label>" (split on the first dash), else the whole tag is
    # the метка and the buyer is unknown.
    buyer_disp, label = _parse_buyer_tag((lead or {}).get("src"))
    lines.append(f"👤 Баер: <b>{html.escape(buyer_disp)}</b>" if buyer_disp
                 else "👤 Баер: <i>не определён</i>")
    if label:
        lines.append(f"🏷 Метка: <b>{html.escape(label)}</b>")

    if pay_line:
        lines.append(pay_line)

    if mints:
        lines.append(f"🪙 Начислено: <b>+{mints}</b> Минтов" + (f" (баланс {bal})" if bal is not None else ""))

    # Funnel goes in an expandable blockquote — Telegram keeps it collapsed so it
    # barely takes space, taps to reveal the full старт→рега→деп→редеп→вывод chain.
    funnel = _funnel_lines(lead, history)
    if funnel:
        lines.append("<blockquote expandable>" + "\n".join(funnel) + "</blockquote>")

    if note:
        lines.append(f"⚠️ <i>{html.escape(note)}</i>")
    elif norm == "register":
        lines.append("🟡 <i>ждём депозит</i>")
    elif norm == "ftd":
        lines.append("🟢 <i>лид активирован</i>")
    elif norm in ("deposit", "redeposit"):
        lines.append("🟢 <i>лид в активе</i>")
    elif norm == "withdraw":
        lines.append("🟢 <i>успешная выплата — деньги ушли</i>")
    elif norm == "withdraw_cancel":
        lines.append("⚪️ <i>заявка отменена — деньги НЕ ушли</i>")
    return "\n".join(lines)


async def _send_event_card(event: str, params: dict, tg_id: int | None,
                           lead: dict | None, *, mints: int = 0,
                           bal: int | None = None, note: str = "") -> None:
    norm = _normalize_event(event)
    if norm not in _EVENT_META:
        return
    chat = _event_card_chat()
    if chat is None:
        logger.info("event card skipped (%s) — no EVENTS_CHAT_ID / admin", norm)
        return
    # The reg card races the real-IP geo capture (webapp/oauth → ip-api). Wait a
    # short window for the lead's true country so the card never ships a blank/PL;
    # the postback's own country (server-side Warsaw PL) is no longer used at all.
    if norm == "register" and tg_id and not (lead or {}).get("country"):
        for _ in range(8):
            await asyncio.sleep(1)
            fresh = await get_lead(tg_id)
            if fresh and fresh.get("country"):
                lead = fresh
                break
    history = await lead_event_history(tg_id) if tg_id else []
    pay_line = await _pay_method_line(norm, params, lead)
    await _tg_send(chat, _fmt_event_card(norm, params, tg_id, lead, mints, bal, note, history, pay_line))


async def postback(request: web.Request) -> web.Response:
    # 1) shared-secret gate — prefer a header (keeps the secret out of nginx
    #    access logs / Referer); fall back to query for affiliate panels that
    #    can only template a URL. Fail-safe: closed while the secret is unset.
    # secret may ride the URL PATH (/postback/<secret>/<event>) — the Binodex panel
    # auto-builds the query string from checkboxes and can't take a static ?secret=,
    # so the path is the reliable channel; header/query stay as fallbacks.
    raw_secret = (request.match_info.get("secret")
                  or request.headers.get("X-Postback-Secret")
                  or request.query.get("secret", "")).encode("utf-8", "replace")
    if not settings.postback_secret or not hmac.compare_digest(
            raw_secret, settings.postback_secret.encode("utf-8")):
        logger.warning("postback rejected: bad/missing secret from %s", _client_ip(request))
        return web.json_response({"error": "forbidden"}, status=403)

    params: dict[str, str] = dict(request.query)
    if request.method == "POST":
        try:
            body = await request.post()
            params.update({k: str(v) for k, v in body.items()})
        except Exception:  # noqa: BLE001
            try:
                params.update(await request.json())
            except Exception:  # noqa: BLE001
                pass
    params.pop("secret", None)  # strip AFTER merging every source
    # Log all key NAMES (to learn the live payload shape) but mask the value of
    # any key not on the non-sensitive allowlist — so PII/secrets never leak.
    safe = {k: (v if k in _LOGGABLE else "***") for k, v in params.items()}
    logger.info("postback keys=%s safe=%s", sorted(params), safe)

    # event comes from the URL PATH (/postback/<secret>/<event>) because the panel
    # fires one postback per "Действие" and exposes no {event} macro; a query/body
    # event still wins if present.
    event = (_pick(params, _EVENT) or request.match_info.get("event") or "").lower()
    txid = _pick(params, _TXID)
    amount_s = _pick(params, _AMOUNT)

    # 2) resolve the lead — prefer the trader-id → lead mapping (trustworthy).
    #    sub_id is honoured only if that lead actually exists AND does not
    #    contradict a trader id in the same payload (anti-spoofing).
    tg_id: int | None = None
    trader = _pick(params, _ID_TRADER)
    if trader is not None:
        try:
            tg_id = await tg_by_binodex_user_id(int(float(trader)))
        except (TypeError, ValueError):
            tg_id = None
    sub = _pick(params, _ID_SUB)
    if sub is not None:
        try:
            sub_tg = int(float(sub))
        except (TypeError, ValueError):
            sub_tg = None
        # In the Binodex panel sub_id carries the PARTNER id (a constant, not a
        # lead) — it must never be read as a Telegram id. Only act on sub_id when
        # it is genuinely one of our leads; otherwise ignore it entirely so it
        # can neither credit nor trip the anti-spoof conflict guard.
        if sub_tg is not None and await get_lead(sub_tg) is not None:
            if tg_id is not None and sub_tg != tg_id:
                logger.warning("postback attribution conflict trader→%s vs sub→%s — reject",
                               tg_id, sub_tg)
                return web.json_response({"ok": True, "credited": False, "reason": "id conflict"})
            if tg_id is None:
                tg_id = sub_tg  # sub_id trusted only for an existing lead

    # NB: we deliberately DON'T persist the postback's country — it's always our
    # Warsaw server IP (PL for everyone, since accounts are created server-side).
    # The lead's geo comes only from their real IP (set_country_ip on any webapp /
    # pay tap) or their TG language — the single trustworthy source.

    # 3) only an explicit deposit event credits Mints
    is_deposit = event in _DEPOSIT_EVENTS
    try:
        usd = float(amount_s) if amount_s is not None else 0.0
    except (TypeError, ValueError):
        usd = 0.0

    if not (is_deposit and tg_id and 0 < usd <= _MAX_DEP_USD):
        logger.info("postback not credited event=%r tg=%s usd=%s (logged only)", event, tg_id, usd)
        norm = _normalize_event(event)
        # Non-crediting events still belong in the funnel: log register/withdraw
        # (so they show in the timeline) and card ONCE per unique id.
        if tg_id and norm in ("register", "withdraw", "withdraw_cancel"):
            is_new = await record_postback(_event_txid(params, norm, tg_id), tg_id, usd, norm)
            if is_new:
                await _send_event_card(norm, params, tg_id, await get_lead(tg_id))
        elif is_deposit:
            lead = await get_lead(tg_id) if tg_id else None
            reason = "лид не сопоставлен" if not tg_id else "сумма не распознана"
            await _send_event_card(norm, params, tg_id, lead, note=f"депозит НЕ зачтён — {reason}")
        return web.json_response({"ok": True, "credited": False})

    # 4) idempotency — one affiliate txid credits exactly once
    if not txid:
        logger.warning("postback deposit without txid tg=%s usd=%s — skipped (no dedup key)", tg_id, usd)
        return web.json_response({"ok": True, "credited": False, "reason": "no txid"})
    if not await record_postback(txid, tg_id, usd, event or "deposit"):
        logger.info("postback duplicate txid=%s — already credited", txid)
        return web.json_response({"ok": True, "credited": False, "reason": "duplicate"})

    # 5) credit the lead: deposit Mints ($1→1) + one-time FTD gift (+100 on the
    #    FIRST deposit, guarded in DB so duplicate ftd/deposit postbacks pay it once).
    dep_mints = int(round(usd * MINTS_PER_USD))
    ftd_bal = await grant_ftd_gift(tg_id, FTD_GIFT_MINTS)   # None if not the first deposit
    gift = FTD_GIFT_MINTS if ftd_bal is not None else 0
    lead_bal = await add_tokens(tg_id, dep_mints)
    lead_mints = dep_mints + gift
    logger.info("postback credited tg=%s usd=%s +%s Mints (dep=%s gift=%s bal=%s) txid=%s",
                tg_id, usd, lead_mints, dep_mints, gift, lead_bal, txid)
    # Бонус прилетает РАМКОЙ-popup по тапу кнопки (как бонус регистрации), а НЕ
    # голым текстом. Кладём контент рамки в очередь (queue_popup) в ЯЗЫКЕ ЛИДА —
    # он выскочит alert'ом при нажатии «Забрать бонус». Язык из профиля депозитора.
    _apply_lang(await get_lead(tg_id))
    if gift:
        await queue_popup(tg_id, t("pop_ftd", gift=gift, dep=dep_mints,
                                   total=lead_mints, bal=lead_bal))
    else:
        await queue_popup(tg_id, t("pop_dep", usd=usd, dep=dep_mints, bal=lead_bal))
    # Разлок реала (как phantom): по СУММЕ депа с поправкой на комиссию. Деп $20
    # после комиссии Binodex приходит ~$17.85 — детект от $17, чтобы лид не остался
    # заблокированным из-за комиссии. Липкий флаг, редеп замок не трогает.
    try:
        newly_unlocked = await unlock_live_on_deposit(tg_id, usd, LIVE_UNLOCK_DETECT_USD)
        if newly_unlocked:
            await queue_popup(tg_id, t("pop_unlock"))
        # ЦЕЛЬ — вести лида на РЕАЛ+автобот. Задепал и реал разлочен → переключаем
        # режим на real АВТОМАТИЧЕСКИ (и при первом разлоке, и при редепе, если лид
        # остался/вернулся в demo). Иначе задепавший тупит в демо, пока сам не ткнёт
        # тумблер — чего он не делает (данные: $208-деп остался mode=demo, demo_sess=0).
        if newly_unlocked or await is_live_unlocked(tg_id):
            await set_mode(tg_id, "real")
            logger.info("postback auto-switch tg=%s → mode=real (dep=$%s)", tg_id, usd)
        else:
            # ШЕФ 23.11: деп пришёл, но до разлока не хватает → шаг D0, цепочка «до $20»
            from bot.services import warm_push_texts as _wtx
            if "D0" in _wtx.LIVE_STEPS:
                await set_funnel_step(tg_id, "D0")
                logger.info("postback tg=%s dep=$%s below unlock → funnel D0", tg_id, usd)
    except Exception as exc:  # noqa: BLE001 — unlock never blocks crediting
        logger.warning("live unlock/switch failed tg=%s: %s", tg_id, exc)
    # Один пинг с кнопкой на весь деп (FTD-подарок + разлок уже в очереди, выскочат
    # одной рамкой при тапе — queue_popup накапливает).
    await _notify_claim(tg_id, "dm_bonus_nudge")

    # Events feed: conversion card (fires once per unique txid — gated by the
    # record_postback dedup above, so retries never double-post).
    await _send_event_card(event, params, tg_id, await get_lead(tg_id),
                           mints=lead_mints, bal=lead_bal)

    # Referrer earns ONLY from the friend's real money (never from a bare signup —
    # that is farmable with empty accounts). flat 250 on the friend's FIRST deposit
    # (FTD, once via ref_rewarded guard) + 50% share on every deposit, lifetime.
    ref_by = await get_ref_by(tg_id)
    if ref_by:
        share = int(round(usd * REFERRAL_DEPOSIT_RATE))
        flat_res = await reward_referrer(tg_id, REFERRAL_FLAT_MINTS)  # FTD flat, once
        flat = REFERRAL_FLAT_MINTS if flat_res is not None else 0
        ref_bal = await add_tokens(ref_by, share) if share > 0 else (
            flat_res[1] if flat_res else None)
        total = share + flat
        if total > 0:
            logger.info("postback ref ref=%s +%s (share=%s flat=%s) bal=%s from tg=%s txid=%s",
                        ref_by, total, share, flat, ref_bal, tg_id, txid)
            # Рефереру — его язык (отдельный лид). Рамка в очередь + один пинг
            # с кнопкой: тап → бонус выскочит alert'ом, как бонус регистрации.
            _apply_lang(await get_lead(ref_by))
            if flat:
                await queue_popup(ref_by, t("pop_ref_ftd", flat=flat, share=share,
                                            total=total, bal=ref_bal))
            else:
                await queue_popup(ref_by, t("pop_ref_share", share=share, bal=ref_bal))
            await _notify_claim(ref_by, "dm_ref_nudge")

    return web.json_response({"ok": True, "credited": True, "mints": lead_mints})


# ─────────────────── registration mini-app (path B, real geo) ───────────────
# Lead taps «Create account» → THIS mini-app opens on OUR domain, so the request
# hits us from the lead's own device → we read their real IP and forward it to
# Binodex (email_login ip=) → correct geo at the source (fixes the server-side
# PL in events). Email+OTP happen in-app; the bot gets a server push afterwards.
# Opens on the lead's own language (?lang=), RTL for ar/fa/ur.

_REG_RTL_LANGS = {"ar", "fa", "ur", "he"}
_REG_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_REG_CODE_RE = re.compile(r"^\d{6}$")

_REG_APP_PAGE = r"""<!doctype html><html lang="@@LANG@@" dir="@@DIR@@"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<title>@@TITLE@@</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
 :root{color-scheme:dark}*{box-sizing:border-box}
 body{margin:0;min-height:100vh;background:#0B0F0E;color:#F2FFF9;
  font-family:-apple-system,system-ui,"Segoe UI",Roboto,sans-serif;
  display:flex;align-items:flex-start;justify-content:center;padding:34px 18px}
 .wrap{width:100%;max-width:400px;position:relative}
 .glow{position:fixed;top:-18%;left:50%;transform:translateX(-50%);width:440px;height:440px;
  border-radius:50%;background:radial-gradient(circle,rgba(61,245,166,.15),transparent 65%);pointer-events:none}
 .card{position:relative;background:rgba(255,255,255,.03);border:1px solid rgba(61,245,166,.14);
  border-radius:22px;padding:26px 22px;box-shadow:inset 0 1px 0 rgba(255,255,255,.05),0 24px 60px rgba(0,0,0,.5)}
 .langbar{display:flex;justify-content:flex-end;margin-bottom:14px}
 select#lang{background:#0b100e;border:1px solid rgba(255,255,255,.12);color:#F2FFF9;
  font-size:13px;padding:8px 30px 8px 11px;border-radius:10px;outline:none;cursor:pointer;
  appearance:none;-webkit-appearance:none;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' stroke='%233DF5A6' stroke-width='1.6' fill='none' stroke-linecap='round'/%3E%3C/svg%3E");
  background-repeat:no-repeat;background-position:right 11px center}
 select#lang:focus{border-color:#3DF5A6}
 .logo{font-weight:800;letter-spacing:.14em;font-size:12.5px;color:#3DF5A6;margin-bottom:16px}
 h1{font-size:21px;margin:0 0 7px;font-weight:800}
 .sub{color:#8CA79B;font-size:14px;line-height:1.5;margin:0 0 22px}
 label{display:block;font-size:11.5px;color:#8CA79B;margin:0 0 7px;letter-spacing:.07em;text-transform:uppercase}
 input{width:100%;background:#0b100e;border:1px solid rgba(255,255,255,.12);border-radius:13px;
  color:#F2FFF9;font-size:17px;padding:15px 16px;outline:none;transition:border-color .15s}
 input:focus{border-color:#3DF5A6}
 #regional label{margin:14px 0 0;font-size:13px;line-height:1.45;letter-spacing:normal;text-transform:none;color:#c5d9ce;cursor:pointer}
 #use-region{width:17px;height:17px;margin:0 7px 0 0;vertical-align:middle;accent-color:#3df5a6}
 #sections a{display:block;padding:14px 12px;margin-top:8px;border:1px solid #294438;
  background:#15231d;border-radius:12px;color:#e8fff4;font-weight:600;text-decoration:none}
 #sections a:focus-visible,#sections a:active{outline:2px solid #3df5a6}
 #sections a::after{content:"›";float:right;color:#3df5a6}
 input.code{letter-spacing:.4em;text-align:center;font-weight:700;font-size:22px}
 button{width:100%;margin-top:18px;background:#3DF5A6;color:#07130d;font-weight:800;font-size:16px;
  border:0;border-radius:13px;padding:16px;cursor:pointer;transition:opacity .15s}
 button:disabled{opacity:.5;cursor:default}
 .err{color:#FF3B5C;font-size:13.5px;margin-top:12px;min-height:16px;line-height:1.4}
 .hint{color:#5f7268;font-size:12.5px;margin-top:15px;text-align:center}
 .note{background:rgba(61,245,166,.07);border:1px solid rgba(61,245,166,.22);border-radius:12px;
  color:#CFE9DC;font-size:13px;line-height:1.5;padding:11px 13px;margin:-8px 0 20px}
 [hidden]{display:none!important}
 .mi{display:flex;align-items:flex-end;gap:6px;margin:0 0 -34px;position:relative;z-index:2;pointer-events:none}
 .mi .coin{width:118px;height:142px;flex:none;margin:-18px -8px 0 -6px;cursor:pointer;pointer-events:auto;
  filter:drop-shadow(0 10px 14px rgba(0,0,0,.45)) drop-shadow(0 0 18px rgba(61,245,166,.22))}
 .mi .bub{position:relative;flex:1;margin-bottom:44px;pointer-events:auto;background:#102019;border:1px solid rgba(61,245,166,.28);
  border-radius:16px 16px 16px 4px;padding:11px 13px;font-size:14.5px;line-height:1.45;min-height:46px;
  box-shadow:0 10px 30px rgba(0,0,0,.35)}
 .mi .bub b{color:#3DF5A6}
 .mi .nm{font-size:11px;letter-spacing:.12em;color:#3DF5A6;font-weight:800;margin-bottom:3px}
</style></head><body>
<div class="glow"></div>
<div class="wrap">@@MASCOT@@<div class="card">
 <div class="langbar"><select id="lang" aria-label="Language">@@LANGOPTS@@</select></div>
 <div class="logo">⬢ MINT AUTOBOT</div>
 <div id="s-email">
  <h1>@@TITLE@@</h1><p class="sub">@@SUB@@</p>
  <div class="note" id="mint-only">@@MINT_ONLY@@</div>
  <label>@@EMAIL_LABEL@@</label>
  <input id="email" type="email" inputmode="email" autocomplete="email" autocapitalize="off"
   spellcheck="false" placeholder="@@EMAIL_PH@@">
  <button id="b1">@@EMAIL_BTN@@</button>
  <div class="err" id="e1"></div>
 </div>
 <div id="s-code" hidden>
  <h1>@@CODE_TITLE@@</h1><p class="sub">@@CODE_SUB@@</p>
  <div class="note">@@SPAM_NOTE@@</div>
  <label>@@CODE_LABEL@@</label>
  <input id="code" class="code" type="text" inputmode="numeric" autocomplete="one-time-code"
   maxlength="6" placeholder="------">
  <div id="regional" hidden>
   <label><input type="checkbox" id="use-region">@@REGIONAL@@</label>
  </div>
  <button id="b2">@@CODE_BTN@@</button>
  <div class="err" id="e2"></div>
  <div class="hint">@@RESEND@@</div>
  <div class="hint"><a href="#" id="chg" style="color:#3DF5A6;text-decoration:none">← @@EMAIL_LABEL@@: <span id="em-shown"></span></a></div>
 </div>
 <div id="s-resume" hidden>
  <h1>@@PLATFORM_TITLE@@</h1>
  <p class="sub">@@RESUME_NOTE@@</p>
  <button id="b-resume">@@PLATFORM_TITLE@@ →</button>
  <nav id="sections">@@SECTIONS@@</nav>
 </div>
</div></div>
<script>
var T=@@TJS@@, tg;
// entry=platform: the chat menu «Платформа», which opens the terminal in this window
// as the original MINT bot did. entry=sections: the fallback screen with the terminal
// in Telegram's browser and direct section links (PR #172/#173).
const entryName = new URLSearchParams(location.search).get("entry");
const sectionsEntry = entryName === "sections";
const platformEntry = entryName === "platform" || sectionsEntry;
const entryQuery = platformEntry ? "&entry=" + entryName : "";
// Expand inside Telegram's own header. Immersive fullscreen survives the
// same-WebView redirect and can put native Binodex controls under Telegram overlays.
try{tg=Telegram.WebApp;tg.ready();tg.expand();}catch(e){}
// Language safety-net: the button already carries ?lang=<lead lang>, but if that
// ever differs from the lead's actual Telegram client language, switch to it.
try{
 var _u=(tg&&tg.initDataUnsafe&&tg.initDataUnsafe.user)||{};
 var _lc=(_u.language_code||"").toLowerCase(), _SUP=@@SUPPORTED@@, _cur="@@CURLANG@@";
 var _cand=_SUP.indexOf(_lc)>=0?_lc:(_SUP.indexOf(_lc.split("-")[0])>=0?_lc.split("-")[0]:"");
 if(_cand && _cand.split("-")[0]!==_cur.split("-")[0]){
  location.replace("/reg-app?lang="+encodeURIComponent(_cand)+"@@MQ@@"+entryQuery); }
}catch(e){}
const regional = document.getElementById("use-region");
if (platformEntry && tg && tg.platform === "android" && @@HAS_REGION@@) {
  document.getElementById("regional").hidden = false;
}
var _ls=document.getElementById("lang");
if(_ls)_ls.onchange=function(){location.replace("/reg-app?lang="+encodeURIComponent(this.value)+"@@MQ@@"+entryQuery);};
// Минти — талисман MINT: монета-Lottie + реплики по шагам (только если сервер отдал MI)
var MI=@@MIJS@@, _typ=null;
function _mi(){return window.__minti||null;}
function act(n){try{var m=_mi();if(m&&m[n])m[n]();}catch(e){}}
function say(h,emo){if(!MI||!h)return;var el=document.getElementById("mib");if(!el)return;clearInterval(_typ);
 var tmp=document.createElement("div");tmp.innerHTML=h;var plain=tmp.textContent,i=0;el.textContent="";
 try{var m=_mi();if(m)m.talk(true);}catch(e){}
 if(emo)act(emo);
 _typ=setInterval(function(){i+=2;if(i>=plain.length){clearInterval(_typ);el.innerHTML=h;try{var m=_mi();if(m)m.talk(false);}catch(e){}return;}
  el.textContent=plain.slice(0,i);},22);
 try{tg.HapticFeedback.impactOccurred("light");}catch(e){}}
function _lottieCoin(){var _sc=document.createElement("script");_sc.src="/wheel-assets/lottie_light.min.js";
 _sc.onload=function(){fetch("/wheel-assets/mint_coin.json").then(function(r){return r.json();}).then(function(d){
  try{lottie.loadAnimation({container:document.getElementById("mic"),renderer:"svg",loop:true,autoplay:true,animationData:d});}catch(e){}});};
 document.head.appendChild(_sc);}
if(MI){window.__mintiFail=function(){if(!window.__mintiLot){window.__mintiLot=1;_lottieCoin();}};setTimeout(function(){if(!window.__minti)window.__mintiFail();},7000);
 // Минти выбегает на карточку → потом знакомится (без 3D — сразу; страховка 6с)
 var _hi=0;function hello(){if(_hi++)return;say(MI.hello,"wave");setTimeout(function(){act("point");},2600);}
 if(window.__mintiReady)hello();else{addEventListener("minti:ready",hello);setTimeout(hello,6000);}
 // тап по Минти → подпрыгнул и ответил (как в «Фортуне»); реплики по кругу
 var _taps=["tap_1","tap_2","tap_3"].map(function(k){return MI[k];}).filter(Boolean),_tn=0,_lastAct=Date.now();
 document.getElementById("mic").addEventListener("click",function(){if(!_taps.length)return;_lastAct=Date.now();
  say(_taps[_tn++%_taps.length],"hop");});
 // живой: иногда подпрыгивает на карточке / оглядывается, пока лид думает
 setInterval(function(){if(Date.now()-_lastAct<9000)return;_lastAct=Date.now();act(Math.random()<.5?"hop":"point");},4000);}
// initData: из telegram-web-app.js, а если скрипт с telegram.org не загрузился/пустой (26.11:
// лид из Индии 15× «Something went wrong» — 403 auth) — сами из #tgWebAppData, его даёт клиент TG
function idata(){try{if(tg&&tg.initData)return tg.initData;}catch(e){}
 try{var d=new URLSearchParams(location.hash.slice(1)).get("tgWebAppData");if(d)return d;}catch(e){}
 try{var s=sessionStorage.getItem("__telegram__initParams");if(s){var p=JSON.parse(s);if(p&&p.tgWebAppData)return p.tgWebAppData;}}catch(e){}
 return "";}
// Трекер шагов лида: «открыл форму реги» (клик по web_app-кнопке боту не приходит).
// гейт единого пути: лид не прошёл разминку → мини-апка закрывается, в чате его шаг разминки
function _gateClose(){try{tg.close();}catch(e){location.replace("@@BOTURL@@");}}
async function _checkOpen(){
 const opts={method:"POST",headers:{"Content-Type":"application/json"},
  body:JSON.stringify({tgdata:idata(),entry:platformEntry ? "platform" : ""}),keepalive:true};
 let timer;
 try{
  if(platformEntry){
   const ctl=new AbortController();
   opts.signal=ctl.signal;
   $("b1").disabled=true;$("b2").disabled=true;
   timer=setTimeout(function(){ctl.abort();},4000);
  }
  const r=await fetch("/api/reg/open",opts);
  const j=r.ok?await r.json():null;
  if(j&&j.plat){location.replace(j.plat);return;}
  if(j&&j.gate){_gateClose();return;}
  if(platformEntry&&j&&j.resume&&j.resume.terminal){
   if(sectionsEntry)_showResume(j.resume);else location.replace(j.resume.terminal);
  }
 }catch(e){}finally{
  if(platformEntry){clearTimeout(timer);$("b1").disabled=false;$("b2").disabled=false;}
 }
}
_checkOpen();
function $(i){return document.getElementById(i);}
var EMAIL=/^[^@\s]+@[^@\s]+\.[^@\s]+$/, S={email:""};
// Шаг «код» переживает перезагрузку мини-апки: лид уходит в почту за кодом, TG
// перезапускает WebApp → раньше он снова видел ввод почты и слал новый код (×3, tg 9095977908).
var _RK="mint_reg_"+(function(){try{return (tg.initDataUnsafe.user||{}).id||"0";}catch(e){return "0";}})(), _RTTL=15*60*1000;
function _rsave(em){try{localStorage.setItem(_RK,JSON.stringify({e:em,t:Date.now()}));}catch(e){}}
function _rclear(){try{localStorage.removeItem(_RK);}catch(e){}}
function _showResume(links){
 _rclear();
 $("email").value="";$("code").value="";S.email="";
 $("s-email").hidden=true;$("s-code").hidden=true;
 const button=$("b-resume"), region=$("regional");
 if(!region.hidden && links.regional)$("s-resume").insertBefore(region,button);
 button.onclick=function(){_openTerminal(!region.hidden && regional.checked && links.regional
  ?links.regional:links.terminal);};
 $("s-resume").hidden=false;
}
// binodex.app's Profile, Withdraw, Support and product switch fail to load inside a
// Telegram Mini App webview but work in a browser, so inside Telegram the terminal opens
// in Telegram's built-in browser (as PR #133/#143 did). openLink works only on a user
// tap, which is why this runs from the resume button. Outside Telegram: plain navigation.
// Direct section links load each Binodex page as a new document in this window
// (PR #159): their in-site menu fails here, a direct page load does not.
document.querySelectorAll("#sections a[data-regional]").forEach(function(a){
 a.addEventListener("click",function(ev){
  var region=document.getElementById("regional");
  if(region&&!region.hidden&&regional.checked){ev.preventDefault();location.href=a.dataset.regional;}
 });
});
function _inTelegram(){
 try{return !!(tg&&typeof tg.openLink==="function"&&tg.platform&&tg.platform!=="unknown");}catch(e){return false;}
}
function _openTerminal(u){
 if(_inTelegram()){try{tg.openLink(u,{try_instant_view:false});return;}catch(e){}}
 location.replace(u);
}
function _toCode(em){S.email=em;$("em-shown").textContent=em;$("s-email").hidden=true;$("s-code").hidden=false;$("code").focus();}
try{var _r=JSON.parse(localStorage.getItem(_RK)||"null");
 if(_r&&_r.e&&Date.now()-_r.t<_RTTL){$("email").value=_r.e;_toCode(_r.e);}else if(_r)_rclear();}catch(e){}
$("chg").onclick=function(ev){ev.preventDefault();_rclear();$("s-code").hidden=true;$("s-email").hidden=false;$("email").focus();};
var _wait=0;
async function post(u,b){
 var r=await fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});
 var j={};try{j=await r.json();}catch(e){}
 if(!r.ok||!j.ok){_wait=j.wait||0;throw (j.error||0);}
 return j;}
// чужой аккаунт Binodex / проверка недоступна → назад на шаг почты (код уже израсходован)
function _toEmail(msg){_rclear();$("s-code").hidden=true;$("s-email").hidden=false;$("code").value="";
 $("e1").textContent=msg;$("b2").disabled=false;try{$("email").focus();}catch(e){}}
$("b1").onclick=async function(){
 var em=$("email").value.trim().toLowerCase();$("e1").textContent="";
 if(!EMAIL.test(em)){$("e1").textContent=T.err_email;say(MI&&MI.bad_email,"think");return;}
 this.disabled=true;
 try{await post("/api/reg/send-code",{tgdata:idata(),email:em});
  _rsave(em);_toCode(em);say(MI&&MI.code,"hop");}
 catch(e){if(e==="warmup"){_gateClose();return;}
  // лимит кнопки: код уже ушёл — ведём на ввод кода, а не «ошибка»
  if(e==="rate"){$("e1").textContent=T.err_rate.replace("{s}",_wait);
   if(S.email===em||(function(){try{return JSON.parse(localStorage.getItem(_RK)||"{}").e===em;}catch(x){return false;}})()){_toCode(em);}}
  else $("e1").textContent=T.err_net;}
 this.disabled=false;};
$("b2").onclick=async function(){
 var cd=$("code").value.trim();$("e2").textContent="";
 if(!/^[0-9]{6}$/.test(cd)){$("e2").textContent=T.err_code;return;}
 this.disabled=true;
 try{
  const result = await post("/api/reg/login", {
    tgdata:idata(), email:S.email, code:cd, regional:regional.checked, entry:platformEntry ? "platform" : ""
  });
  _rclear();
  if (result.terminal) {
    $("code").value = $("email").value = "";
    // Telegram opens a link only on a tap, and this runs after a network wait:
    // show the one-tap button instead of opening here.
    if (sectionsEntry && _inTelegram()) _showResume({terminal: result.terminal, regional: ""});
    else location.replace(result.terminal);
    return;
  }
  if(MI){say(MI.done,"cheer");await new Promise(function(r){setTimeout(r,2200);});}
  try{tg.close();}catch(e){location.replace("@@BOTURL@@");}}
 catch(e){
  if(e==="foreign"){_toEmail(T.err_foreign);say(MI&&MI.bad_email,"think");return;}
  if(e==="check"){_toEmail(T.err_check);return;}
  $("e2").textContent=T.err_code;say(MI&&MI.bad_code,"think");this.disabled=false;}};
</script>@@MINTI3D@@</body></html>"""


_MINTI_SAY_JS = (
    "<script>(function(){var MI=window.__MI||{},typ=null;"
    "function act(n){try{var m=window.__minti;if(m&&m[n])m[n]();}catch(e){}}"
    "window.__miSay=function(key,emo){var h=MI[key];var el=document.getElementById('mib');if(!h||!el)return;"
    "var bx=document.querySelector('.mi');if(bx)bx.classList.remove('min');"
    "clearInterval(typ);var tmp=document.createElement('div');tmp.innerHTML=h;var plain=tmp.textContent,i=0;el.textContent='';"
    "try{window.__minti&&window.__minti.talk(true);}catch(e){}if(emo)act(emo);"
    "typ=setInterval(function(){i+=2;if(i>=plain.length){clearInterval(typ);el.innerHTML=h;"
    "try{window.__minti&&window.__minti.talk(false);}catch(e){}return;}el.textContent=plain.slice(0,i);},22);};"
    "window.__mintiFail=function(){};"
    "var hi=0;function hello(){if(hi++)return;window.__miSay('hello','wave');}"
    "if(window.__mintiReady)hello();else{addEventListener('minti:ready',hello);setTimeout(hello,6000);}"
    "var tk=['tap_1','tap_2','tap_3'].filter(function(k){return MI[k];}),tn=0;"
    "var host=document.getElementById('mic'),box=document.querySelector('.mi');"
    "if(host)host.addEventListener('click',function(){if(box)box.classList.remove('min');"
    "if(tk.length)window.__miSay(tk[tn++%tk.length],'hop');});"
    # фокус ушёл в окно Binodex (iframe) → лид пополняет/выводит: пузырь сворачиваем, не мешаем
    # (ШЕФ 23.11) Минти — шапка В ПОТОКЕ над формой, без подгонки отступа под окно Binodex:
    # прежняя подгонка ставила его поверх формы и перекрывала поля/кнопки.
    "window.addEventListener('blur',function(){if(box)setTimeout(function(){"
    "if(document.activeElement&&document.activeElement.tagName==='IFRAME')box.classList.add('min');},0);});"
    "})();</script>"
)


_MINTI3D_TAGS_RAW = (
    '<script type="importmap">{"imports":{"three":"/wheel-assets/three/three.module.min.js"}}</script>'
    '<script type="module">'
    'import {mountMinti} from "/wheel-assets/minti3d.js?v=@@MV@@";'
    'const host=document.getElementById("mic");host.style.transform="translateX(-160px)";'
    'const ready=()=>{window.__mintiReady=1;dispatchEvent(new Event("minti:ready"));};'
    'try{const m=await mountMinti(host);if(m){window.__minti=m;if(m.enter)await m.enter();else host.style.transform="";ready();}'
    'else{host.style.transform="";window.__mintiFail&&window.__mintiFail();ready();}}'
    'catch(e){host.style.transform="";window.__mintiFail&&window.__mintiFail();ready();}'
    '</script>'
)
# версия модуля в URL → Telegram/браузер не держит старый minti3d.js из кэша
_MINTI3D_TAGS = _MINTI3D_TAGS_RAW.replace('@@MV@@', str(int((Path(__file__).resolve().parent / 'wheel_assets' / 'minti3d.js').stat().st_mtime)))


_WU_LOC_PATH = Path(__file__).resolve().parent.parent / "bot" / "i18n" / "warmup_locales.json"


def _minti_lines(lang: str, prefix: str = "mi_") -> dict[str, str] | None:
    """Реплики Минти для мини-апки реги (warmup_locales.json, ключи mi_*). Нет перевода → None."""
    try:
        loc = json.loads(_WU_LOC_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    base = lang.split("-")[0].lower()
    src = loc.get(lang) or loc.get(base) or (loc.get("ru") if base in ("uk", "be", "kk") else None)
    if not src or f"{prefix}hello" not in src:
        return None
    out = {k[len(prefix):]: v for k, v in src.items() if k.startswith(prefix) and not k[len(prefix):].startswith(("dep_", "wd_"))}
    if "mi_name" in src:
        out.setdefault("name", src["mi_name"])
    return out


def _regional_terminal(terminal: str) -> str:
    """Only transfer public attribution to the RU primary from Binodex /config."""
    url = urlsplit(terminal)
    if (url.scheme, url.netloc, url.path) != ("https", "binodex.app", "/trade") or url.fragment:
        return ""
    params = parse_qsl(url.query, keep_blank_values=True)
    if any(key not in {"r", "ref"} for key, _ in params):
        return ""
    return "https://binrus.org/trade?" + urlencode(params + [("noredirect", "1")])


# Binodex routes that open when loaded directly in the Telegram window (PR #159).
_SECTION_ROUTES = (("Options", ""), ("Forex", "/forex"), ("Futures", "/features"),
                   ("Predictions", "/predictions"), ("tab_profile", "/profile"),
                   ("withdraw", None), ("tab_support", "/payments/support"))


def _platform_sections(lang: str) -> list[tuple[str, str, str]]:
    """(label, href, regional href) for each section; withdraw uses our Pay SDK page."""
    from bot.services.track_url import target
    from web.cabinet_app import texts

    terminal = target("plat")
    if not terminal:
        return []
    labels = texts(lang)
    url = urlsplit(terminal)
    regional = _regional_terminal(terminal)
    out = []
    for key, suffix in _SECTION_ROUTES:
        label = labels.get(key, key)
        if suffix is None:
            out.append((label, f"/pay-app?mode=withdraw&lang={quote(lang)}", ""))
            continue
        path = url.path.rstrip("/") + suffix
        href = urlunsplit(url._replace(path=path))
        alt = urlunsplit(urlsplit(regional)._replace(path=path)) if regional else ""
        out.append((label, href, alt))
    return out


def _sections_html(lang: str) -> str:
    parts = []
    for label, href, alt in _platform_sections(lang):
        extra = f' data-regional="{html.escape(alt, quote=True)}"' if alt else ""
        parts.append(f'<a href="{html.escape(href, quote=True)}" referrerpolicy="no-referrer"{extra}>'
                     f"{html.escape(label)}</a>")
    return "".join(parts)


def _reg_app_render(lang: str, mascot: bool = False) -> str:
    from bot.i18n import SUPPORTED_LANGS, LANG_LABELS
    from bot.services.track_url import target
    mi = _minti_lines(lang) if mascot else None
    mascot_html = ('<div class="mi"><div class="coin" id="mic"></div>'
                   f'<div class="bub"><div class="nm">{html.escape(mi.get("name", "MINTI"))}</div>'
                   '<div id="mib">…</div></div></div>') if mi else ""
    lang_opts = "".join(
        f'<option value="{html.escape(l, quote=True)}"'
        f'{" selected" if l == lang else ""}>{html.escape(LANG_LABELS.get(l, l))}</option>'
        for l in SUPPORTED_LANGS
    )
    repl = {
        "@@PLATFORM_TITLE@@": html.escape(t("menu_platform", lang=lang), quote=True),
        "@@RESUME_NOTE@@": ("Аккаунт уже подключён к MINT. Binodex может отдельно попросить войти."
                           if lang == "ru" else
                           "Your account is already linked to MINT. Binodex may ask you to sign in separately."),
        "@@SECTIONS@@": _sections_html(lang),
        "@@HAS_REGION@@": json.dumps(bool(_regional_terminal(target("plat")))),
        "@@REGIONAL@@": ("Если вкладки не открываются, использовать российский сайт Binodex (binrus.org). "
                         "Может потребоваться повторный вход." if lang == "ru" else
                         "If tabs fail, use the Russian Binodex site (binrus.org). You may need to sign in again."),
        "@@LANGOPTS@@": lang_opts,
        "@@LANG@@": html.escape(lang, quote=True),
        "@@DIR@@": "rtl" if lang in _REG_RTL_LANGS else "ltr",
        "@@CURLANG@@": html.escape(lang, quote=True),
        "@@SUPPORTED@@": json.dumps(list(SUPPORTED_LANGS)),
        "@@TITLE@@": html.escape(t("reg_app_title", lang=lang), quote=True),
        "@@SUB@@": html.escape(t("reg_app_sub", lang=lang), quote=True),
        # Регу в Binodex для бота делаем только через MINT: заранее говорим, что чужой аккаунт не пустят.
        "@@MINT_ONLY@@": html.escape(t("reg_app_mint_only", lang=lang), quote=True),
        "@@EMAIL_LABEL@@": html.escape(t("reg_app_email_label", lang=lang), quote=True),
        "@@EMAIL_PH@@": html.escape(t("reg_app_email_ph", lang=lang), quote=True),
        "@@EMAIL_BTN@@": html.escape(t("reg_app_email_btn", lang=lang), quote=True),
        "@@CODE_TITLE@@": html.escape(t("reg_app_code_title", lang=lang), quote=True),
        "@@CODE_SUB@@": html.escape(t("reg_app_code_sub", lang=lang), quote=True),
        "@@SPAM_NOTE@@": html.escape(t("reg_app_spam_note", lang=lang), quote=True),
        "@@CODE_LABEL@@": html.escape(t("reg_app_code_label", lang=lang), quote=True),
        "@@CODE_BTN@@": html.escape(t("reg_app_code_btn", lang=lang), quote=True),
        "@@RESEND@@": html.escape(t("reg_app_resend", lang=lang), quote=True),
        "@@TJS@@": json.dumps({
            "err_email": t("reg_app_err_email", lang=lang),
            "err_code": t("reg_app_err_code", lang=lang),
            "err_net": t("reg_app_err_net", lang=lang),
            "err_rate": t("reg_app_err_rate", lang=lang, s="{s}"),
            "err_foreign": t("reg_app_err_foreign", lang=lang),
            "err_check": t("reg_app_err_check", lang=lang),
        }, ensure_ascii=False),
        "@@BOTURL@@": html.escape(settings.bot_public_url, quote=True),
        "@@MASCOT@@": mascot_html,
        "@@MIJS@@": json.dumps(mi, ensure_ascii=False) if mi else "null",
        "@@MQ@@": "&m=1" if mi else "",
        "@@MINTI3D@@": _MINTI3D_TAGS if mi else "",
    }
    page = _REG_APP_PAGE
    for k, v in repl.items():
        page = page.replace(k, v)
    return page


async def reg_app_page(request: web.Request) -> web.Response:
    from bot.i18n import SUPPORTED_LANGS, DEFAULT_LANG
    raw = (request.query.get("lang") or DEFAULT_LANG).lower()
    lang = next((x for x in SUPPORTED_LANGS if x.lower() == raw), DEFAULT_LANG)  # en-NG с заглавными
    mascot = request.query.get("m") != "0"   # Минти ведёт регу у ВСЕХ (ШЕФ 22.11); m=0 — выкл.
    return web.Response(text=_reg_app_render(lang, mascot), content_type="text/html",
                        headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


async def _reg_json(request: web.Request) -> dict:
    try:
        return await request.json()
    except Exception:  # noqa: BLE001
        return {}


async def _track(tg_id: int | None, action: str) -> None:
    """Шаг лида в мини-апке реги → лог действий (тот же, что клики в боте)."""
    if not tg_id:
        return
    try:
        await log_action(tg_id, "app", action)
    except Exception as exc:  # noqa: BLE001 — трекинг никогда не ломает регу
        logger.warning("track %s tg=%s failed: %s", action, tg_id, exc)


async def _reg_gated(tg_id: int) -> bool:
    """Единый путь (ШЕФ 23.11): ни разу не зареганный лид, не прошедший ни одного уровня
    разминки, мини-апку реги не проходит — даже по старой web_app-кнопке из истории чата
    (её шлагбаум колбэков не видит). Зареганные / со слетевшей сессией — не трогаем."""
    from bot import warmup
    from bot.db.database import warmup_get
    if not warmup.LIVE:
        return False
    if tg_id in settings.admin_ids:
        # Владелец/админ проверяет бота на своём аккаунте: шлагбаум ему мини-апку не закрывает
        # (как и колбэки разминки, у которых для admin_ids то же исключение). Без этого кнопка меню
        # «Войти в приложение» у владельца открывала форму и тут же её закрывала.
        return False
    lead = await get_lead(tg_id) or {}
    if lead.get("access_token_enc") or lead.get("binodex_user_id"):
        return False
    st = await warmup_get(tg_id) or {}
    return int(st.get("level_done") or 0) < 1


_GATE_SENT: dict[int, float] = {}


async def _send_warmup(tg_id: int) -> None:
    """Мини-апку закрыли — в чат приходит его шаг разминки (как на /start)."""
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from bot import warmup
    now = time.time()
    if now - _GATE_SENT.get(tg_id, 0) < 120:   # маяк + смена языка страницы = 2 запроса → одно сообщение
        return
    _GATE_SENT[tg_id] = now
    lang = await _lead_lang(tg_id)
    bot = Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    try:
        set_current_lang(lang)
        await warmup.entry(bot, tg_id, tg_id, pin=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("reg gate: warmup send failed tg=%s: %s", tg_id, exc)
    finally:
        await bot.session.close()


async def _registered(tg_id: int) -> bool:
    try:
        return bool((await get_lead(tg_id) or {}).get("access_token_enc"))
    except Exception as exc:  # noqa: BLE001 — сбой БД → обычная форма
        logger.warning("reg open: lead lookup failed tg=%s: %s", tg_id, exc)
        return False


async def _fix_platform_menu(tg_id: int) -> None:
    """Зарегистрированному лиду в чате с ботом — кнопка меню «Платформа» вместо «Войти в приложение»."""
    from aiogram import Bot
    from bot.registration import set_platform_menu
    bot = Bot(settings.telegram_bot_token)
    try:
        await set_platform_menu(bot, tg_id, await _lead_lang(tg_id))
    except Exception as exc:  # noqa: BLE001
        logger.debug("platform menu fix failed tg=%s: %s", tg_id, exc)
    finally:
        await bot.session.close()


async def _platform_reg_state(tg_id: int) -> tuple[bool, bool]:
    """Registered vs. locally resumable; this open must not rotate broker tokens."""
    try:
        lead = await get_lead(tg_id) or {}
    except Exception:  # noqa: BLE001 — transient store failure falls back to the form
        logger.warning("platform open: lead lookup failed")
        return False, False
    access = lead.get("access_token_enc")
    if not access:
        return False, False
    uid, exp = lead.get("binodex_user_id"), lead.get("token_expires_at")
    if (lead.get("tg_id") != tg_id or type(uid) is not int or uid <= 0
            or type(exp) is not int or exp <= time.time() or not isinstance(access, str)):
        return True, False
    try:
        return True, bool(crypto.decrypt(access).strip())
    except (RuntimeError, ValueError):
        return True, False


async def reg_open(request: web.Request) -> web.Response:
    """Маяк «лид открыл форму реги» из мини-апки (клик по web_app-кнопке боту не виден)."""
    body = await _reg_json(request)
    pairs = verify_webapp_init_data(body.get("tgdata", ""), settings.telegram_bot_token,
                                    max_age=_REG_INITDATA_MAX_AGE_S)
    tg_id = _init_data_user_id(pairs) if pairs else None
    if tg_id and body.get("entry") == "platform":
        registered, resumable = await _platform_reg_state(tg_id)
        if registered:
            if resumable:
                from bot.services.track_url import target
                terminal = target("plat")
                if terminal:
                    await _track(tg_id, "reg:to_plat")
                    return web.json_response({
                        "ok": True,
                        "resume": {"terminal": terminal, "regional": _regional_terminal(terminal)},
                    }, headers={"Cache-Control": "no-store"})
            await _track(tg_id, "reg:open")
            return web.json_response({"ok": True})
    elif tg_id and await _registered(tg_id):
        # Уже вошёл (глобальная кнопка «Войти в приложение» / main app из профиля бота) →
        # не форма реги, а сама платформа в этом же окне мини-аппа; кнопку меню чиним на «Платформа».
        from bot.services.track_url import tracked
        plat = tracked("plat", tg_id)
        if plat:
            await _track(tg_id, "reg:to_plat")
            asyncio.create_task(_fix_platform_menu(tg_id))
            return web.json_response({"ok": True, "plat": plat})
    if tg_id and await _reg_gated(tg_id):
        await _track(tg_id, "reg:gated")
        asyncio.create_task(_send_warmup(tg_id))
        return web.json_response({"ok": True, "gate": True})
    await _track(tg_id, "reg:open")
    if tg_id:   # открыл форму реги → прогрев «введи почту» (A2), монотонно
        await set_funnel_step(tg_id, "A2")
        await minti_met(tg_id, mark=True)   # Минти познакомился в реге → дальше «Снова я»
    return web.json_response({"ok": True})


# Лимит кнопки «Get code» (ШЕФ 26.11): не чаще 1 раза в 45 с и не больше 5 раз в час —
# и на лида, и на почту (чтобы через нас не бомбили чужой ящик). Память процесса: рестарт
# сбрасывает счётчики — это ок, цель — отсечь долбёжку, а не учёт.
_CODE_COOLDOWN_S = 45
_CODE_HOUR_MAX = 5
_code_hits: dict[str, list[float]] = {}


def _code_rate_wait(tg_id: int, email: str) -> int:
    """0 — можно слать (и отметка поставлена); иначе сколько секунд ждать."""
    now = time.time()
    keys = (f"tg:{tg_id}", f"em:{email}")
    wait = 0.0
    for k in keys:
        hits = [t for t in _code_hits.get(k, []) if now - t < 3600]
        _code_hits[k] = hits
        if hits and now - hits[-1] < _CODE_COOLDOWN_S:
            wait = max(wait, _CODE_COOLDOWN_S - (now - hits[-1]))
        if len(hits) >= _CODE_HOUR_MAX:
            wait = max(wait, 3600 - (now - hits[0]))
    if wait:
        return int(wait) + 1
    for k in keys:
        _code_hits[k].append(now)
    if len(_code_hits) > 20000:   # страховка памяти
        for k in [k for k, v in _code_hits.items() if not v or now - v[-1] > 3600]:
            _code_hits.pop(k, None)
    return 0


async def reg_send_code(request: web.Request) -> web.Response:
    body = await _reg_json(request)
    pairs = verify_webapp_init_data(body.get("tgdata", ""), settings.telegram_bot_token,
                                    max_age=_REG_INITDATA_MAX_AGE_S)
    tg_id = _init_data_user_id(pairs) if pairs else None
    if tg_id is None:
        logger.warning("reg(web) %s 403 auth ip=%s reason=%s", request.path, _client_ip(request),
                       _initdata_reason(body.get("tgdata", ""), settings.telegram_bot_token,
                                        _REG_INITDATA_MAX_AGE_S))
        return web.json_response({"ok": False, "error": "auth"}, status=403)
    email = str(body.get("email", "")).strip().lower()
    if not _REG_EMAIL_RE.match(email):
        await _track(tg_id, "reg:email_bad")
        return web.json_response({"ok": False, "error": "email"}, status=400)
    if await _reg_gated(tg_id):   # страховка, если маяк открытия не дошёл
        await _track(tg_id, "reg:gated")
        asyncio.create_task(_send_warmup(tg_id))
        return web.json_response({"ok": False, "error": "warmup"}, status=409)
    wait = _code_rate_wait(tg_id, email)
    if wait:
        await _track(tg_id, "reg:code_rate")
        return web.json_response({"ok": False, "error": "rate", "wait": wait}, status=429)
    ip = _client_ip(request)
    try:
        async with BrokerApi() as api:
            await api.send_email_code(email, ip=ip if _is_public_ip(ip) else None)
    except BrokerError as exc:
        logger.warning("reg(web) send-code failed: %s", exc)
        await _track(tg_id, "reg:code_send_fail")
        return web.json_response({"ok": False, "error": "send"}, status=502)
    await _track(tg_id, "reg:code_sent")
    if tg_id:   # код ушёл на почту → прогрев «введи код» (A3)
        await set_funnel_step(tg_id, "A3")
    return web.json_response({"ok": True})


async def reg_login(request: web.Request) -> web.Response:
    body = await _reg_json(request)
    pairs = verify_webapp_init_data(body.get("tgdata", ""), settings.telegram_bot_token,
                                    max_age=_REG_INITDATA_MAX_AGE_S)
    tg_id = _init_data_user_id(pairs) if pairs else None
    if tg_id is None:
        logger.warning("reg(web) %s 403 auth ip=%s reason=%s", request.path, _client_ip(request),
                       _initdata_reason(body.get("tgdata", ""), settings.telegram_bot_token,
                                        _REG_INITDATA_MAX_AGE_S))
        return web.json_response({"ok": False, "error": "auth"}, status=403)
    email = str(body.get("email", "")).strip().lower()
    code = str(body.get("code", "")).strip()
    if not _REG_EMAIL_RE.match(email) or not _REG_CODE_RE.match(code):
        await _track(tg_id, "reg:code_bad")
        return web.json_response({"ok": False, "error": "input"}, status=400)
    ip = _client_ip(request)
    pub_ip = ip if _is_public_ip(ip) else None
    from bot.services.track_url import ref_code, target

    terminal = None
    if body.get("entry") == "platform":
        terminal = target("plat")
        if body.get("regional") is True:
            terminal = _regional_terminal(terminal)
        if not terminal:
            return web.json_response({"ok": False, "error": "check"}, status=503)

    # Binodex assigns new users to the client's default campaign when the code is omitted.
    partner = ref_code()
    try:
        async with BrokerApi() as api:
            bundle = await api.email_login(
                email, code, partner_code=partner or None, ip=pub_ip)
    except BrokerError as exc:
        logger.warning("reg(web) login failed tg=%s: %s", tg_id, exc)
        await _track(tg_id, "reg:code_wrong")
        return web.json_response({"ok": False, "error": "login"}, status=400)
    uid = bundle.user.get("id") if isinstance(bundle.user, dict) else None
    # старая почта = вход в СУЩЕСТВУЮЩИЙ аккаунт; наш partner_code к нему не цепляется →
    # чужой аккаунт не пускаем, токены не сохраняем (ШЕФ 23.11)
    ours = await _account_admitted(tg_id, uid, bundle.user)
    if ours is not True:
        await _track(tg_id, "reg:foreign" if ours is False else "reg:check_fail")
        logger.warning("reg(web) tg=%s uid=%s rejected: %s", tg_id, uid,
                       "foreign account" if ours is False else "partner check unavailable")
        return web.json_response({"ok": False, "error": "foreign" if ours is False else "check"},
                                 status=409 if ours is False else 503)
    fresh_lead = {}
    if terminal:
        # Mini App can be reached without /start. Let the admitted Platform
        # login materialize its lead together with the encrypted token write.
        language = json.loads(pairs["user"]).get("language_code")
        fresh_lead["create_if_missing_lang"] = detect_lang(language if isinstance(language, str) else None)
    await _track(tg_id, "reg:done")
    expires_in = getattr(bundle, "expires_in", 0) or 0
    expires_at = int(time.time()) + expires_in if expires_in else None
    await save_tokens(
        tg_id=tg_id,
        access_token_enc=crypto.encrypt(bundle.access_token),
        refresh_token_enc=crypto.encrypt(bundle.refresh_token) if bundle.refresh_token else "",
        token_expires_at=expires_at,
        binodex_user_id=int(uid) if uid is not None else None,
        email=email,
        **fresh_lead,
    )
    # Real-IP geo captured at the source → overrides the server-side PL in events.
    asyncio.create_task(_capture_geo(tg_id, pub_ip))
    logger.info("reg(web) tg=%s uid=%s ip=%s", tg_id, uid, ip)
    lang = await _lead_lang(tg_id)
    # Push the success card into the chat with the SAME «Start trading» button as
    # the in-chat path (→ cb_trade_start grants the welcome Mints popup), so the
    # lead who returns from the mini-app continues the flow 1:1.
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from bot.premium_emoji import GIFT, MONEY, ROCKET
    from bot.editor.store import followup

    rows = [[InlineKeyboardButton(text=t("btn_start_trading", lang=lang), callback_data="trade:start",
                                  style="success", icon_custom_emoji_id=ROCKET)]]
    try:
        action = await asyncio.wait_for(followup(tg_id), timeout=0.5)
    except Exception:
        # The registration has already succeeded. Channel context is optional.
        logger.warning("Could not load channel continuation for successful login")
        action = None
    if action == "deposit":
        rows.append([InlineKeyboardButton(text=t("btn_topup", lang=lang), callback_data="real:start",
                                         icon_custom_emoji_id=MONEY)])
    elif action == "referral":
        rows.append([InlineKeyboardButton(text=t("btn_invite", lang=lang), callback_data="demo:invite",
                                         icon_custom_emoji_id=GIFT)])
    elif action and (settings.webapp_base or action == "autotrade"):
        from bot.registration import campaign_action_button

        rows.append([campaign_action_button(action, lang)])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    from bot import warmup  # лид из разминки → мостик «то же самое на демо $10 000» + снять закреп
    from bot.registration import _attach_reply_kb

    async def _after(bot, chat_id: int) -> None:
        set_current_lang(lang)
        await warmup.after_registered(bot, chat_id)
        await _attach_reply_kb(bot, chat_id, chat_id)   # нижняя клава + меню «Платформа» — с этого момента

    text = await warmup.reg_success_text(tg_id, lang, uid or "—", email)
    await _tg_send_registered(tg_id, text or t("success", lang=lang, uid=uid or "—", email=email),
                              reply_markup=kb, after=_after)
    if terminal:
        return web.json_response({"ok": True, "terminal": terminal},
                                 headers={"Cache-Control": "no-store"})
    return web.json_response({"ok": True})


async def _on_startup(_app: web.Application) -> None:
    await init_db()


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/go", go_redirect)
    app.router.add_get("/out/platform", out_platform)
    app.router.add_post("/api/pay-evt", pay_evt)
    app.router.add_get("/out/{kind}", out_generic)
    app.router.add_get("/reg", reg_page)
    app.router.add_get("/reg-app", reg_app_page)
    app.router.add_post("/api/reg/open", reg_open)
    app.router.add_post("/api/reg/send-code", reg_send_code)
    app.router.add_post("/api/reg/login", reg_login)
    app.router.add_get("/oauth/callback", oauth_callback)
    app.router.add_post("/api/oauth-start", oauth_start)
    app.router.add_get("/pay", pay_page)
    app.router.add_get("/pay-app", pay_app_page)
    if _PAY_ASSETS.is_dir():
        app.router.add_static("/pay-assets/", _PAY_ASSETS, show_index=False)
    from bot.floor.handlers import register_routes as register_hall_routes
    register_hall_routes(app)
    from bot.inline_menu.menu import register_routes as register_pair_charts
    register_pair_charts(app)        # картинки-графики пар для inline-карточек        # картинка живого зала (график раунда с линией входа)
    if _INLINE_CARDS.is_dir():   # картинки карточек inline-меню (@бот в любом чате)
        app.router.add_static("/inline-cards/", _INLINE_CARDS, show_index=False, follow_symlinks=False)
    app.router.add_post("/api/dep-auth", dep_auth)
    app.router.add_post("/api/wd-auth", wd_auth)
    app.router.add_post("/api/widget-session", widget_session_api)
    app.router.add_get("/postback", postback)
    app.router.add_post("/postback", postback)
    # secret (+ optional event) carried in the path — what the Binodex panel needs,
    # since it can't template a static ?secret=/&event= into the query string.
    app.router.add_get("/postback/{secret}", postback)
    app.router.add_post("/postback/{secret}", postback)
    app.router.add_get("/postback/{secret}/{event}", postback)
    app.router.add_post("/postback/{secret}/{event}", postback)
    # Колесо Фортуны (мини-апка): страница + API + ассеты. Зависимости — явно (DI).
    from web.wheel_app import register_wheel_routes
    register_wheel_routes(app, verify=verify_webapp_init_data, user_id=_init_data_user_id,
                          lead_lang=_lead_lang)
    # Кабинет MINT (мини-апп): профиль, балансы, пополнение/вывод, поддержка — через Broker API.
    from web.cabinet_app import register_cabinet_routes
    register_cabinet_routes(app, verify=verify_webapp_init_data, user_id=_init_data_user_id,
                            lead_lang=_lead_lang)
    # Визуальная админка (мини-апп): страница + API, роль проверяется на каждый запрос.
    from web.admin_app import register_admin_routes
    register_admin_routes(app, verify=verify_webapp_init_data, user_id=_init_data_user_id)
    app.on_startup.append(_on_startup)
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # access_log OFF: the postback secret rides the URL path (panel can't send a
    # header/static query), so the generic access log would capture it. The app
    # logs its own meaningful events (oauth connect, postback keys/credit) WITHOUT
    # the secret, so nothing security-relevant is lost.
    web.run_app(build_app(), host=BIND_HOST, port=BIND_PORT, access_log=None)


if __name__ == "__main__":
    main()
