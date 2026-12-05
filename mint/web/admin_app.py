"""Визуальная админка BLACKBOX — Telegram Mini App (ШЕФ 05.12: «админка в мини-аппе, а не раздел в боте»).

GET  /admin-app                — страница панели (без данных; всё грузится через API).
POST /api/admin/{action}       — {tgdata, ...}: подпись initData + роль (владелец/редактор) на КАЖДЫЙ запрос.

Без правок балансов и реальных денег: только просмотр, ссылки, тумблеры рассылок, канал, доступы.
Каждое изменение пишется в журнал (admin_audit). Зависимости из oauth_app — явно (DI)."""
from __future__ import annotations

import json
import logging
import time
from typing import Callable

from aiohttp import web

from bot import admin_access as access
from bot.services import admin_data, admin_ops, bot_links, runtime_flags

logger = logging.getLogger("binodex.admin_app")

_INITDATA_MAX_AGE_S = 6 * 3600   # панель держат открытой долго; роль всё равно проверяется каждый раз
_STAFF = {"me", "overview", "channel", "channel_toggle"}
_OWNER = {"leads", "lead", "stats", "system", "audit", "roles", "role_set", "links", "link_set", "link_reset",
          "flags", "flag_set", "flag_reset", "halt",
          "mints_adjust", "note_add", "ban", "lead_message", "bc_audience", "bc_test", "bc_start", "bc_cancel",
          "bc_list", "export_csv", "backup"}
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def _flags_payload() -> dict:
    return {"halted": runtime_flags.pushes_halted(),
            "items": [{"key": f.key, "title": f.title, "on": runtime_flags.is_on(f.key), "env": bool(f.attr)}
                      for f in runtime_flags.FLAGS]}


def _links_payload() -> list[dict]:
    return [{"key": i.key, "title": i.title, "hint": i.hint, "value": bot_links.current(i.key),
             "source": bot_links.source(i.key)} for i in bot_links.LINKS]


async def handle(action: str, uid: int, role: str, body: dict) -> dict:
    """Чистая логика API (без HTTP) — её же гоняют тесты."""
    if action == "me":
        return {"uid": uid, "role": role}
    if action == "overview":
        data = await admin_data.overview()
        if role != "owner":   # редактор не видит деньги
            data.pop("deposits", None)
        return data
    if action == "channel":
        return await admin_data.channel()
    if action == "channel_toggle":
        from bot.editor import store
        on = bool(body.get("on"))
        if not await store.channel():
            return {"error": "Канал не подключён"}
        await store.enable(on)
        await access.audit(uid, "channel_" + ("on" if on else "off"))
        return await admin_data.channel()
    if action == "leads":
        return await admin_data.leads(str(body.get("q", "")), str(body.get("segment", "all")), int(body.get("page", 0) or 0))
    if action in {"lead", "mints_adjust", "note_add", "ban", "lead_message"}:
        try:
            tg_id = int(body.get("tg_id"))
        except (TypeError, ValueError):
            return {"error": "Нужен Telegram ID"}
        extra: dict = {}
        if action == "mints_adjust":
            try:
                delta = int(body.get("delta"))
            except (TypeError, ValueError):
                return {"error": "Сумма — целое число"}
            extra = await admin_ops.adjust_mints(tg_id, delta, str(body.get("reason", "")), uid)
            if "error" not in extra:
                await access.audit(uid, f"mints_{extra['applied']:+d}", tg_id)
        elif action == "note_add":
            await admin_ops.add_note(tg_id, str(body.get("text", "")), uid)
        elif action == "ban":
            from bot.services import antispam
            if body.get("on"):
                ok = await antispam.ban(tg_id, "admin_panel", by_id=uid)
            else:
                ok = await antispam.unban(tg_id)
            if ok:
                await access.audit(uid, "ban" if body.get("on") else "unban", tg_id)
            else:
                extra = {"error": "Не изменилось (админа/саппорта забанить нельзя)"}
        elif action == "lead_message":
            extra = await admin_ops.message_lead(tg_id, str(body.get("text", "")), str(body.get("button_text", "")),
                                                 str(body.get("button_url", "")))
            if extra.get("result") == "sent":
                await access.audit(uid, "lead_message", tg_id)
        data = await admin_data.lead(tg_id)
        if not data:
            return {"error": "Лид не найден"}
        from bot.services import antispam
        data |= {"notes": await admin_ops.notes(tg_id), "mint_history": await admin_ops.mint_history(tg_id),
                 "banned": antispam.is_banned_sync(tg_id)}
        return data | extra
    if action == "bc_audience":
        return {"count": len(await admin_ops.audience(str(body.get("segment", ""))))}
    if action in {"bc_test", "bc_start"}:
        args = (str(body.get("text", "")), str(body.get("button_text", "")), str(body.get("button_url", "")))
        if action == "bc_test":
            return await admin_ops.message_lead(uid, *args)
        res = await admin_ops.start_broadcast(str(body.get("segment", "")), *args, uid)
        if "id" in res:
            await access.audit(uid, f"broadcast_start:{body.get('segment')}", res["id"])
        return res | {"items": await admin_ops.broadcasts()}
    if action == "bc_cancel":
        try:
            bid = int(body.get("id"))
        except (TypeError, ValueError):
            return {"error": "Нет id"}
        await admin_ops.cancel_broadcast(bid)
        await access.audit(uid, "broadcast_cancel", bid)
        return {"items": await admin_ops.broadcasts()}
    if action == "bc_list":
        return {"items": await admin_ops.broadcasts()}
    if action == "export_csv":
        seg = str(body.get("segment", "all"))
        ok = await admin_ops.send_file(uid, await admin_ops.leads_csv(seg), f"leads-{seg}-{int(time.time())}.csv",
                                       "Выгрузка лидов из панели")
        await access.audit(uid, "export_csv:" + seg)
        return {"ok": ok} if ok else {"error": "Не смог отправить файл в личку — напиши боту /start"}
    if action == "backup":
        try:
            data = await admin_ops.db_backup_bytes()
        except ValueError as exc:
            return {"error": str(exc)}
        ok = await admin_ops.send_file(uid, data, f"mint-backup-{int(time.time())}.db",
                                       "Резервная копия БД. Храни в надёжном месте: внутри email лидов.")
        await access.audit(uid, "db_backup")
        return {"ok": ok} if ok else {"error": "Не смог отправить файл в личку — напиши боту /start"}
    if action == "stats":
        return await admin_data.partner_stats()
    if action == "system":
        return await admin_data.system()
    if action == "audit":
        return {"items": await admin_data.audit()}
    if action == "roles":
        return await admin_data.roles()
    if action == "role_set":
        try:
            target = int(body.get("tg_id"))
        except (TypeError, ValueError):
            return {"error": "Нужен Telegram ID"}
        ok = await access.change_role(uid, target, str(body.get("role", "")))
        return (await admin_data.roles()) | ({} if ok else {"error": "Изменение запрещено: владельцы и ты сам защищены"})
    if action == "links":
        return {"items": _links_payload()}
    if action in {"link_set", "link_reset"}:
        key = str(body.get("key", ""))
        if key not in bot_links.BY_KEY:
            return {"error": "Неизвестная ссылка"}
        if action == "link_reset":
            await bot_links.reset_link(key)
            await access.audit(uid, "link_reset:" + key)
            return {"items": _links_payload()}
        try:
            value = bot_links.normalize(key, str(body.get("value", "")))
        except ValueError as exc:
            return {"error": str(exc), "items": _links_payload()}
        if key == "manager" and bot_links.tg_nick(value) and bot_links.tg_nick(value) == bot_links.tg_nick(
                bot_links.current("bot_public_url")):
            return {"error": "Это ссылка на самого бота, а нужна ссылка на менеджера", "items": _links_payload()}
        await bot_links.set_link(key, value, uid)
        await access.audit(uid, "link_changed:" + key)
        return {"items": _links_payload(), "saved": key}
    if action == "flags":
        return _flags_payload()
    if action in {"flag_set", "flag_reset"}:
        key = str(body.get("key", ""))
        if key not in runtime_flags.BY_KEY:
            return {"error": "Неизвестный флаг"}
        if action == "flag_reset":
            await runtime_flags.reset_flag(key)
            await access.audit(uid, "flag_reset:" + key)
        else:
            on = bool(body.get("on"))
            await runtime_flags.set_flag(key, on, uid)
            await access.audit(uid, f"flag_{'on' if on else 'off'}:{key}")
        return _flags_payload()
    if action == "halt":
        on = bool(body.get("on"))
        await runtime_flags.set_flag(runtime_flags.HALT, on, uid)
        await access.audit(uid, "pushes_halt" if on else "pushes_resume")
        return _flags_payload()
    return {"error": "Неизвестное действие"}


def register_admin_routes(app: web.Application, *, verify: Callable, user_id: Callable) -> None:
    from bot.config import settings

    async def page(_request: web.Request) -> web.Response:
        return web.Response(text=PAGE, content_type="text/html", headers=_NO_STORE)

    async def api(request: web.Request) -> web.Response:
        action = request.match_info["action"]
        if action not in _STAFF | _OWNER:
            return web.json_response({"error": "not_found"}, status=404, headers=_NO_STORE)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, json.JSONDecodeError):
            return web.json_response({"error": "bad_request"}, status=400, headers=_NO_STORE)
        pairs = verify(str(body.get("tgdata", "")), settings.telegram_bot_token, _INITDATA_MAX_AGE_S)
        uid = user_id(pairs) if pairs else None
        role = await access.role(uid) if uid else None
        if role not in {"owner", "editor"}:
            return web.json_response({"error": "auth"}, status=403, headers=_NO_STORE)
        if action in _OWNER and role != "owner":
            return web.json_response({"error": "Раздел доступен владельцу"}, status=403, headers=_NO_STORE)
        try:
            data = await handle(action, uid, role, body)
        except Exception:  # noqa: BLE001 — панель не должна ронять веб-процесс
            logger.exception("admin api %s failed", action)
            return web.json_response({"error": "Ошибка сервера"}, status=500, headers=_NO_STORE)
        return web.json_response(data, headers=_NO_STORE)

    app.router.add_get("/admin-app", page)
    app.router.add_post("/api/admin/{action}", api)


PAGE = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>BLACKBOX · Админка</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{--bg:#0b0d12;--card:#151922;--card2:#1c2230;--tx:#e9edf5;--mut:#8a93a6;--acc:#3b82f6;--ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;--line:#262d3d}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding-bottom:76px}
header{position:sticky;top:0;z-index:5;background:rgba(11,13,18,.92);backdrop-filter:blur(10px);padding:14px 16px 10px;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between}
header b{font-size:17px;letter-spacing:.3px}header small{color:var(--mut)}
main{padding:14px 14px 0}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.8px;color:var(--mut);margin:18px 2px 8px}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 14px}
.kpi .v{font-size:24px;font-weight:700;margin-top:2px}.kpi .l{color:var(--mut);font-size:12px}.kpi .s{color:var(--mut);font-size:12px;margin-top:2px}
.alert{background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.4);color:#fcd34d;border-radius:12px;padding:10px 12px;margin-bottom:10px;font-size:14px}
.alert.bad{background:rgba(239,68,68,.12);border-color:rgba(239,68,68,.45);color:#fca5a5}
.row{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:11px 0;border-bottom:1px solid var(--line)}
.row:last-child{border-bottom:0}.row .t{flex:1;min-width:0}.row .t div:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mut{color:var(--mut);font-size:12px}
.bar{height:8px;background:var(--card2);border-radius:6px;overflow:hidden;margin-top:6px}.bar i{display:block;height:100%;background:var(--acc);border-radius:6px}
.fn .row{padding:8px 0}
input,select,textarea{font-family:inherit;width:100%;background:var(--card2);color:var(--tx);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font-size:15px;outline:none}
input:focus{border-color:var(--acc)}
button{background:var(--acc);color:#fff;border:0;border-radius:10px;padding:10px 14px;font-size:14px;font-weight:600}
button.ghost{background:var(--card2);color:var(--tx)}button.red{background:var(--bad)}button.sm{padding:6px 10px;font-size:13px}
.chips{display:flex;gap:6px;overflow-x:auto;padding:8px 0}.chip{flex:none;background:var(--card2);border:1px solid var(--line);color:var(--tx);border-radius:20px;padding:6px 12px;font-size:13px}
.chip.on{background:var(--acc);border-color:var(--acc)}
.sw{position:relative;width:46px;height:28px;flex:none}.sw input{display:none}.sw span{position:absolute;inset:0;background:var(--card2);border:1px solid var(--line);border-radius:20px;transition:.2s}
.sw span:after{content:"";position:absolute;left:3px;top:3px;width:20px;height:20px;border-radius:50%;background:#fff;transition:.2s}
.sw input:checked+span{background:var(--ok);border-color:var(--ok)}.sw input:checked+span:after{left:21px}
.tag{display:inline-block;font-size:11px;padding:2px 7px;border-radius:8px;background:var(--card2);color:var(--mut);margin-left:6px}
.tag.ok{background:rgba(34,197,94,.15);color:#86efac}.tag.warn{background:rgba(245,158,11,.15);color:#fcd34d}.tag.blue{background:rgba(59,130,246,.15);color:#93c5fd}
nav{position:fixed;left:0;right:0;bottom:0;display:flex;background:rgba(15,18,25,.96);border-top:1px solid var(--line);padding:6px 4px calc(6px + env(safe-area-inset-bottom));z-index:6}
nav button{flex:1;background:none;color:var(--mut);font-size:11px;font-weight:500;padding:6px 0;display:flex;flex-direction:column;align-items:center;gap:2px}
nav button .i{font-size:19px}nav button.on{color:var(--tx)}
.tl{border-left:2px solid var(--line);margin-left:6px;padding-left:12px}.tl div{padding:4px 0;font-size:13px}.tl .step{color:#93c5fd}
.back{background:none;color:var(--acc);padding:0;margin-bottom:8px}
.toast{position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:#111827;border:1px solid var(--line);padding:10px 14px;border-radius:12px;font-size:14px;z-index:9;display:none;max-width:90%}
svg text{fill:var(--mut);font-size:9px}
.empty{color:var(--mut);text-align:center;padding:30px 0}
</style></head><body>
<header><div><b>BLACKBOX</b> <small>· админка</small></div><small id="who"></small></header>
<main id="view"><div class="empty">Загрузка…</div></main>
<nav id="nav"></nav>
<div class="toast" id="toast"></div>
<script>
const tg=window.Telegram&&Telegram.WebApp;try{tg.ready();tg.expand();tg.setHeaderColor("#0b0d12");tg.setBackgroundColor("#0b0d12")}catch(e){}
const $=s=>document.querySelector(s);let ME=null,TAB="home";
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const usd=c=>"$"+(Math.round(c)/100).toLocaleString("ru-RU",{minimumFractionDigits:0,maximumFractionDigits:2});
const dt=ts=>ts?new Date(ts*1000).toLocaleString("ru-RU",{timeZone:"Europe/Kyiv",day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}):"—";
function toast(t){const e=$("#toast");e.textContent=t;e.style.display="block";clearTimeout(e._t);e._t=setTimeout(()=>e.style.display="none",2600)}
function ask(t){return new Promise(r=>{try{tg.showConfirm(t,ok=>r(!!ok))}catch(e){r(window.confirm(t))}})}
function haptic(){try{tg.HapticFeedback.impactOccurred("light")}catch(e){}}
async function api(a,extra,quiet){const r=await fetch("/api/admin/"+a,{method:"POST",headers:{"Content-Type":"application/json"},
 body:JSON.stringify(Object.assign({tgdata:tg?tg.initData:""},extra||{}))});let d={};try{d=await r.json()}catch(e){}
 if(!r.ok){throw new Error(d.error==="auth"?"Нет доступа. Открой панель из бота кнопкой в /admin.":(d.error||("Ошибка "+r.status)))}
 if(d.error&&!quiet)toast(d.error);return d}
const TABS_OWNER=[["home","📊","Обзор"],["leads","👥","Лиды"],["push","📣","Рассылки"],["links","🔗","Ссылки"],["sys","⚙️","Система"]];
const TABS_EDITOR=[["home","📊","Обзор"],["chan","📰","Канал"]];
function nav(){const tabs=ME.role==="owner"?TABS_OWNER.concat([["chan","📰","Канал"]]):TABS_EDITOR;
 $("#nav").innerHTML=tabs.map(([k,i,l])=>`<button data-k="${k}" class="${k===TAB?"on":""}"><span class="i">${i}</span>${l}</button>`).join("");
 $("#nav").querySelectorAll("button").forEach(b=>b.onclick=()=>{TAB=b.dataset.k;haptic();nav();render()})}
async function render(){const v=$("#view");v.innerHTML='<div class="empty">Загрузка…</div>';
 try{await ({home,leads,push,links,sys,chan}[TAB])(v)}catch(e){v.innerHTML=`<div class="alert bad">${esc(e.message)}</div>`}}
function kpi(l,v,s){return `<div class="card kpi"><div class="l">${esc(l)}</div><div class="v">${esc(v)}</div>${s?`<div class="s">${esc(s)}</div>`:""}</div>`}
function chart(series){const W=340,H=120,P=18,n=series.length,mx=Math.max(1,...series.map(x=>Math.max(x.leads,x.deposits)));const bw=(W-P*2)/n;
 let g="";series.forEach((x,i)=>{const h1=(H-30)*x.leads/mx,h2=(H-30)*x.deposits/mx,X=P+i*bw;
  g+=`<rect x="${X+1}" y="${H-18-h1}" width="${bw/2-2}" height="${h1}" rx="2" fill="#3b82f6"><title>${esc(x.day)}: ${x.leads} лидов</title></rect>`;
  g+=`<rect x="${X+bw/2}" y="${H-18-h2}" width="${bw/2-2}" height="${h2}" rx="2" fill="#22c55e"><title>${esc(x.day)}: ${x.deposits} деп.</title></rect>`;
  if(i%2===0)g+=`<text x="${X+bw/2}" y="${H-5}" text-anchor="middle">${esc(x.day)}</text>`});
 return `<svg viewBox="0 0 ${W} ${H}" width="100%">${g}</svg><div class="mut"><span style="color:#3b82f6">■</span> новые лиды &nbsp; <span style="color:#22c55e">■</span> депозиты (лиды)</div>`}
async function home(v){const d=await api("overview");const m=d.macro;let h="";
 if(d.halted)h+=`<div class="alert bad">🛑 Стоп-кран: все рассылки на паузе</div>`;
 if(!d.manager_ok)h+=`<div class="alert">⚠️ Менеджер не задан — кнопка «Помощь с оплатой» скрыта. ${ME.role==="owner"?"Задай во вкладке «Ссылки».":""}</div>`;
 h+=`<div class="grid">${kpi("Всего лидов",m.total,"+"+d.new_24h+" за сутки · +"+d.new_7d+" за 7 дн")}${kpi("Зарегистрированы",m.registered,m.total?Math.round(m.registered*100/m.total)+"% от лидов":"")}
 ${kpi("Задепали",m.deposited,m.registered?Math.round(m.deposited*100/m.registered)+"% от рег":"")}${kpi("Горячие",d.hot,"открыли оплату за час")}</div>`;
 if(d.deposits){const D=d.deposits;h+=`<h2>Депозиты (по постбэкам)</h2><div class="grid">${kpi("За сутки",usd(D["24h"].cents),D["24h"].count+" деп. · "+D["24h"].leads+" лидов")}
  ${kpi("За 7 дней",usd(D["7d"].cents),D["7d"].count+" деп. · "+D["7d"].leads+" лидов")}${kpi("За 30 дней",usd(D["30d"].cents),D["30d"].count+" деп.")}
  ${kpi("Средний чек 30д",D["30d"].count?usd(D["30d"].cents/D["30d"].count):"—","")}</div>`}
 h+=`<h2>14 дней</h2><div class="card">${chart(d.series)}</div>`;
 const fmax=Math.max(1,...d.funnel.map(x=>x.count));const live=d.funnel.filter(x=>x.count);
 h+=`<h2>Где стоят лиды</h2><div class="card fn">${live.length?live.map(x=>`<div class="row"><div class="t"><div>${esc(x.label)}</div><div class="bar"><i style="width:${x.count*100/fmax}%"></i></div></div><b>${x.count}</b></div>`).join(""):'<div class="empty">Нет данных по подшагам</div>'}</div>`;
 if(ME.role==="owner")h+=`<h2>Binodex (Partner API)</h2><div class="card" id="pstats"><div class="mut">Загрузка…</div></div>`;
 v.innerHTML=h;
 if(ME.role==="owner")api("stats",{},true).then(s=>{$("#pstats").innerHTML=s.ok?`<div class="grid">${kpi("Клики сегодня",s.today.clicks,"всего "+s.overall.clicks)}${kpi("Регистрации сегодня",s.today.registrations,"всего "+s.overall.registrations)}
  ${kpi("Депозиты сегодня",s.today.deposits,"всего "+s.overall.deposits)}${kpi("FTD всего",s.overall.ftd,"трейдеров сегодня "+s.today.traders)}</div>`:`<div class="mut">${esc(s.error)}</div>`}).catch(e=>$("#pstats").innerHTML=`<div class="mut">${esc(e.message)}</div>`)}
let LQ={q:"",segment:"all",page:0};
async function leads(v){const segs=[["all","Все"],["hot","🔥 Горячие"],["unreg","Без реги"],["reg","Рега без депа"],["dep","Задепали"]];
 v.innerHTML=`<input id="q" placeholder="ID, email или имя" value="${esc(LQ.q)}" enterkeyhint="search"><div class="chips">${segs.map(([k,l])=>`<button class="chip ${LQ.segment===k?"on":""}" data-s="${k}">${l}</button>`).join("")}</div><div id="list"></div>`;
 $("#q").onkeydown=e=>{if(e.key==="Enter"){LQ.q=e.target.value;LQ.page=0;e.target.blur();loadLeads()}};
 v.querySelectorAll(".chip").forEach(b=>b.onclick=()=>{LQ.segment=b.dataset.s;LQ.page=0;haptic();leads(v)});await loadLeads()}
async function loadLeads(){const d=await api("leads",LQ);const L=$("#list");if(!L)return;
 const stage=x=>x.dep?'<span class="tag ok">деп</span>':x.reg?'<span class="tag blue">рега</span>':'<span class="tag">лид</span>';
 L.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center;margin:4px 2px 8px"><span class="mut">Найдено: ${d.total}</span><button class="sm ghost" id="csv">⬇️ CSV в личку</button></div><div class="card">${d.items.length?d.items.map(x=>`<div class="row" data-id="${x.tg_id}"><div class="t"><div>${esc(x.first_name||x.email||x.tg_id)}${stage(x)}</div>
 <div class="mut">${x.tg_id} · ${esc((x.country||"").toUpperCase())} · ${esc(x.lang||"")} · ${esc(x.funnel_step||"—")} · ${dt(x.created_at)}</div></div><span class="mut">›</span></div>`).join(""):'<div class="empty">Никого</div>'}</div>
 <div class="chips" style="justify-content:center">${d.page>0?'<button class="chip" id="pv">← Назад</button>':""}<span class="mut" style="padding:6px">${d.pages?d.page+1:0} / ${d.pages}</span>${d.page+1<d.pages?'<button class="chip" id="nx">Дальше →</button>':""}</div>`;
 $("#csv").onclick=async()=>{const r=await api("export_csv",{segment:LQ.segment});if(r.ok)toast("Файл отправлен тебе в личку бота")};
 L.querySelectorAll(".row[data-id]").forEach(r=>r.onclick=()=>openLead(r.dataset.id));
 const pv=$("#pv"),nx=$("#nx");if(pv)pv.onclick=()=>{LQ.page--;loadLeads()};if(nx)nx.onclick=()=>{LQ.page++;loadLeads()}}
async function openLead(id){const v=$("#view");v.innerHTML='<div class="empty">Загрузка…</div>';const d=await api("lead",{tg_id:id});if(d.error){render();return}
 const f=(l,x)=>`<div class="row"><span class="mut">${l}</span><span>${esc(x==null||x===""?"—":x)}</span></div>`;
 v.innerHTML=`<button class="back" id="bk">← К списку</button><div class="card"><div style="font-size:18px;font-weight:700">${esc(d.first_name||d.email||d.tg_id)}</div>
 <div class="mut">${d.live_unlocked?"💎 задепал":d.binodex_user_id?"🟡 зарегистрирован":"⚪️ не зарегистрирован"} · шаг ${esc(d.funnel_step||"—")} с ${dt(d.step_since)}</div></div>
 <h2>Профиль</h2><div class="card">${f("Telegram ID",d.tg_id)}${f("Email",d.email)}${f("Страна / язык",(d.country||"—")+" / "+(d.lang||"—"))}${f("Источник",d.src)}
 ${f("Binodex UID",d.binodex_user_id)}${f("Binodex подключён",d.oauth?"да":"нет")}${f("Режим",d.mode)}${f("Минты",d.tokens)}${f("Демо-сессий",d.demo_sessions)}${f("Пригласил лидов",d.referrals)}${f("Пришёл",dt(d.created_at))}</div>
 <h2>Депозиты и события</h2><div class="card">${d.postbacks.length?d.postbacks.map(p=>`<div class="row"><span>${esc(p.event)}</span><span>${p.cents?usd(p.cents):""} <span class="mut">${dt(p.created_at)}</span></span></div>`).join(""):'<div class="mut">Постбэков нет</div>'}</div>
 <h2>Минты</h2><div class="card"><div class="mut">Баланс: <b>${d.tokens}</b>. Начисление — число, списание — со знаком минус. Причина обязательна.</div>
 <div style="display:flex;gap:8px;margin-top:8px"><input id="md" placeholder="+50 / -20" inputmode="numeric" style="max-width:110px"><input id="mr" placeholder="Причина"></div>
 <button class="sm" id="mb" style="margin-top:8px">Применить</button>
 ${d.mint_history.map(m=>`<div class="row"><span>${m.delta>0?"+":""}${m.delta} → ${m.balance_after}</span><span class="mut">${esc(m.reason)} · ${dt(m.created_at)}</span></div>`).join("")}</div>
 <h2>Написать лиду от бота</h2><div class="card"><textarea id="lm" rows="3" placeholder="Текст сообщения"></textarea>
 <button class="sm" id="lmb" style="margin-top:8px">Отправить</button></div>
 <h2>Заметки</h2><div class="card"><div style="display:flex;gap:8px"><input id="nt" placeholder="Заметка для команды"><button class="sm" id="ntb">+</button></div>
 ${d.notes.map(n=>`<div class="row"><div class="t"><div style="white-space:normal">${esc(n.text)}</div><div class="mut">${n.actor} · ${dt(n.created_at)}</div></div></div>`).join("")}</div>
 <div class="card" style="margin-top:12px;text-align:center"><button id="bn" class="${d.banned?"ghost":"red"} sm">${d.banned?"Разбанить":"Забанить"}</button></div>
 <h2>Путь лида (последние ${d.journey.length})</h2><div class="card"><div class="tl">${d.journey.slice().reverse().map(j=>`<div class="${j.kind==="step"?"step":""}"><span class="mut">${dt(j.ts)}</span> ${esc(j.kind==="step"?"→ шаг "+j.action:j.action)}${j.detail?`<div class="mut">«${esc(j.detail)}»</div>`:""}</div>`).join("")||'<div class="mut">Действий нет</div>'}</div></div>`;
 $("#bk").onclick=()=>{TAB="leads";render()};window.scrollTo(0,0);
 $("#mb").onclick=async()=>{const delta=parseInt($("#md").value,10);const reason=$("#mr").value.trim();if(!delta)return toast("Укажи сумму");if(!reason)return toast("Укажи причину");
  if(!await ask(`${delta>0?"Начислить":"Списать"} ${Math.abs(delta)} Минтов лиду ${id}?`))return;const r=await api("mints_adjust",{tg_id:id,delta,reason});if(r.applied!==undefined)toast("Баланс: "+r.after);openLead(id)};
 $("#lmb").onclick=async()=>{const text=$("#lm").value.trim();if(!text)return;if(!await ask("Отправить сообщение лиду?"))return;
  const r=await api("lead_message",{tg_id:id,text});toast(r.result==="sent"?"Отправлено":r.result==="blocked"?"Лид заблокировал бота":"Не отправилось")};
 $("#ntb").onclick=async()=>{const text=$("#nt").value.trim();if(!text)return;await api("note_add",{tg_id:id,text});openLead(id)};
 $("#bn").onclick=async()=>{const on=!d.banned;if(!await ask(on?"Забанить лида? Он перестанет получать пуши и не откроет мини-аппы.":"Разбанить лида?"))return;await api("ban",{tg_id:id,on});openLead(id)}}
async function push(v){const [d,b]=await Promise.all([api("flags"),api("bc_list")]);drawFlags(v,d);drawBc(v,b)}
const SEGS=[["all","Все лиды"],["unreg","Без регистрации"],["reg","Рега без депозита"],["dep","Задепали"],["hot","Горячие (оплата за час)"]];
function drawBc(v,b){let box=$("#bc");if(!box){box=document.createElement("div");box.id="bc";v.appendChild(box)}
 const st={sending:"идёт",done:"готово",cancelled:"отменена",stopped:"стоп-кран",interrupted:"прервана рестартом",failed:"ошибка"};
 box.innerHTML=`<h2>Рассылка по сегменту</h2><div class="card"><select id="bs">${SEGS.map(([k,l])=>`<option value="${k}">${l}</option>`).join("")}</select>
 <div class="mut" id="bcnt" style="margin:6px 2px"></div><textarea id="bt" rows="5" placeholder="Текст (без разметки), до 3500 символов"></textarea>
 <div style="display:flex;gap:8px;margin-top:8px"><input id="bbt" placeholder="Кнопка: подпись (необязательно)"><input id="bbu" placeholder="https://…"></div>
 <div style="display:flex;gap:8px;margin-top:10px"><button class="sm ghost" id="btest">Тест себе</button><button class="sm" id="bgo">Отправить сегменту</button></div></div>
 <h2>История рассылок</h2><div class="card">${b.items.map(x=>`<div class="row"><div class="t"><div>#${x.id} · ${esc((SEGS.find(s=>s[0]===x.segment)||[0,x.segment])[1])} <span class="tag ${x.status==="done"?"ok":x.status==="sending"?"blue":"warn"}">${esc(st[x.status]||x.status)}</span></div>
 <div class="mut">${esc(x.preview)}</div><div class="mut">${dt(x.created_at)} · отправлено ${x.sent}/${x.total} · блок ${x.blocked} · ошибок ${x.failed}</div></div>${x.status==="sending"?`<button class="sm ghost" data-c="${x.id}">Стоп</button>`:""}</div>`).join("")||'<div class="mut">Рассылок ещё не было</div>'}</div>`;
 const body=()=>({segment:$("#bs").value,text:$("#bt").value,button_text:$("#bbt").value,button_url:$("#bbu").value});
 const cnt=async()=>{const r=await api("bc_audience",{segment:$("#bs").value});$("#bcnt").textContent="Получателей: "+r.count};$("#bs").onchange=cnt;cnt();
 $("#btest").onclick=async()=>{const r=await api("bc_test",body());if(r.result==="sent")toast("Тест отправлен тебе в личку бота")};
 $("#bgo").onclick=async()=>{const n=($("#bcnt").textContent.match(/\d+/)||[0])[0];if(!await ask(`Отправить рассылку ${n} лидам? Это нельзя отменить для уже отправленных.`))return;
  const r=await api("bc_start",body());if(r.id){toast("Рассылка #"+r.id+" запущена");haptic()}drawBc(v,r.items?r:await api("bc_list"))};
 box.querySelectorAll("[data-c]").forEach(x=>x.onclick=async()=>drawBc(v,await api("bc_cancel",{id:x.dataset.c})));
 clearTimeout(window._bcT);if(b.items.some(x=>x.status==="sending"))window._bcT=setTimeout(async()=>{if(TAB==="push"&&$("#bc"))drawBc(v,await api("bc_list"))},4000)}
function drawFlags(v,d){let fl=$("#fl");if(!fl){v.innerHTML='<div id="fl"></div>';fl=$("#fl")}const V=v;v=fl;v.innerHTML=`<div class="card" style="text-align:center">${d.halted?'<div class="alert bad">🛑 Все рассылки на паузе</div><button id="halt" class="ghost">▶️ Возобновить рассылки</button>':'<button id="halt" class="red">🛑 Стоп-кран: остановить все рассылки</button>'}
 <div class="mut" style="margin-top:8px">Стоп-кран мгновенно останавливает все автоматические пуши, не меняя тумблеры.</div></div>
 <h2>Автоматические рассылки</h2><div class="card">${d.items.map(x=>`<div class="row"><div class="t"><div>${esc(x.title)}</div><div class="mut">${x.on?"включено":"выключено"}</div></div>
 <label class="sw"><input type="checkbox" data-k="${x.key}" ${x.on?"checked":""}><span></span></label></div>`).join("")}</div>`;
 $("#halt").onclick=async()=>{const on=!d.halted;if(on&&!await ask("Остановить ВСЕ рассылки?"))return;haptic();drawFlags(V,await api("halt",{on}));toast(on?"Рассылки остановлены":"Рассылки возобновлены")};
 v.querySelectorAll(".sw input").forEach(i=>i.onchange=async()=>{const x=d.items.find(z=>z.key===i.dataset.k);
  if(i.checked&&!await ask(`Включить «${x.title}»? Бот начнёт слать эти пуши лидам.`)){i.checked=false;return}haptic();drawFlags(V,await api("flag_set",{key:x.key,on:i.checked}));toast("Сохранено")})}
async function links(v){const d=await api("links");drawLinks(v,d)}
function drawLinks(v,d){v.innerHTML=`<div class="mut" style="margin:0 2px 10px">Меняются сразу, без деплоя. «Сбросить» возвращает значение из переменных Railway.</div>`+d.items.map(x=>`<div class="card" style="margin-bottom:10px">
 <div style="display:flex;justify-content:space-between;align-items:center"><b>${esc(x.title)}</b><span class="tag ${x.source==="админка"?"blue":x.value?"":"warn"}">${esc(x.source)}</span></div>
 <div class="mut" style="margin:4px 0 8px">${esc(x.hint)}</div><input data-k="${x.key}" value="${esc(x.value)}" placeholder="не задана" autocomplete="off">
 <div style="display:flex;gap:8px;margin-top:8px"><button class="sm" data-save="${x.key}">Сохранить</button>${x.source==="админка"?`<button class="sm ghost" data-reset="${x.key}">Сбросить</button>`:""}</div></div>`).join("");
 v.querySelectorAll("[data-save]").forEach(b=>b.onclick=async()=>{const k=b.dataset.save;const r=await api("link_set",{key:k,value:v.querySelector(`input[data-k="${k}"]`).value});if(r.saved){toast("Сохранено");haptic()}drawLinks(v,r)});
 v.querySelectorAll("[data-reset]").forEach(b=>b.onclick=async()=>{drawLinks(v,await api("link_reset",{key:b.dataset.reset}));toast("Сброшено")})}
async function sys(v){const [s,a,r]=await Promise.all([api("system"),api("audit"),api("roles")]);const up=s.uptime_s;
 const f=(l,x,ok)=>`<div class="row"><span>${l}</span><span class="tag ${ok===true?"ok":ok===false?"warn":""}">${esc(x)}</span></div>`;
 v.innerHTML=`<h2>Состояние</h2><div class="card">${f("Версия",s.version+(s.branch?" · "+s.branch:""))}${f("Работает",Math.floor(up/3600)+" ч "+Math.floor(up%3600/60)+" мин")}
 ${f("База данных",s.db+" · "+s.db_mb+" МБ",s.db==="ok")}${f("Broker OAuth",s.broker?"настроен":"нет",s.broker)}${f("Partner API",s.partner?"настроен":"нет",s.partner)}
 ${f("Менеджер",s.manager_ok?"задан":"не задан",s.manager_ok)}${f("Рассылки",s.halted?"на паузе":"работают",!s.halted)}${f("Реальная торговля",s.live_trading?"включена":"выключена")}</div>
 <div class="card" style="margin-top:10px;text-align:center"><button class="sm ghost" id="bkp">💾 Резервная копия БД в личку</button></div>
 <h2>Доступы</h2><div class="card">${r.owners.map(o=>`<div class="row"><span>${o}</span><span class="tag ok">владелец</span></div>`).join("")}
 ${r.items.filter(x=>!r.owners.includes(x.tg_id)).map(x=>`<div class="row"><span>${x.tg_id}</span><span><span class="tag blue">${esc(x.role)}</span> ${x.role!=="owner"?`<button class="sm ghost" data-rv="${x.tg_id}">Отозвать</button>`:""}</span></div>`).join("")}
 <div style="display:flex;gap:8px;margin-top:10px"><input id="nr" placeholder="Telegram ID нового редактора" inputmode="numeric"><button class="sm" id="ga">Выдать</button></div></div>
 <h2>Журнал действий</h2><div class="card">${a.items.map(x=>`<div class="row"><div class="t"><div>${esc(x.action)}${x.target?" → "+esc(x.target):""}</div><div class="mut">${x.actor} · ${dt(x.created_at)}</div></div></div>`).join("")||'<div class="mut">Пусто</div>'}</div>`;
 $("#bkp").onclick=async()=>{if(!await ask("Отправить копию базы тебе в личку бота? В ней email лидов."))return;const r=await api("backup");if(r.ok)toast("Копия отправлена")};
 $("#ga").onclick=async()=>{const id=$("#nr").value.trim();if(!/^\d+$/.test(id))return toast("Нужен числовой ID");await api("role_set",{tg_id:id,role:"editor"});sys(v)};
 v.querySelectorAll("[data-rv]").forEach(b=>b.onclick=async()=>{if(!await ask("Отозвать доступ у "+b.dataset.rv+"?"))return;await api("role_set",{tg_id:b.dataset.rv,role:"revoke"});sys(v)})}
async function chan(v){const d=await api("channel");if(!d.connected){v.innerHTML='<div class="card empty">Канал не подключён. Подключи его в боте: /channel</div>';return}
 v.innerHTML=`<div class="card"><div class="row"><div class="t"><div><b>${esc(d.title)}</b></div><div class="mut">${esc(d.hours)} · ${esc(d.timezone)}</div></div>
 <label class="sw"><input type="checkbox" id="ce" ${d.enabled?"checked":""}><span></span></label></div></div>
 <h2>Очередь публикаций</h2><div class="card">${d.posts.map(p=>`<div class="row"><div class="t"><div>#${p.id} <span class="tag ${p.status==="queued"?"blue":p.status==="draft"?"":"warn"}">${esc(p.status)}</span> <span class="mut">${dt(p.due_at)}</span></div>
 <div class="mut">${esc(p.preview.replace(/<[^>]+>/g,""))}</div></div></div>`).join("")||'<div class="mut">Очередь пуста</div>'}</div>`;
 $("#ce").onchange=async e=>{haptic();await api("channel_toggle",{on:e.target.checked});toast(e.target.checked?"Публикации запущены":"Пауза")}}
(async()=>{if(!tg||!tg.initData){$("#view").innerHTML='<div class="alert bad">Открой панель из Telegram: /admin → «Открыть панель».</div>';return}
 try{ME=await api("me");$("#who").textContent=ME.role==="owner"?"владелец":"редактор";nav();render()}catch(e){$("#view").innerHTML=`<div class="alert bad">${esc(e.message)}</div>`}})();
</script></body></html>"""
