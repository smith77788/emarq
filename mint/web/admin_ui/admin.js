// Визуальная админка BinoDex App. Разделы — в реестре SECTIONS: id, группа, подпись, иконка, «зачем» и функция-отрисовка.
// Новый раздел = запись в SECTIONS + функция (view) => {...}. Права всё равно проверяет сервер на каждый запрос.
const tg=window.Telegram&&Telegram.WebApp;try{tg.ready();tg.expand();tg.setHeaderColor("#0b0d12");tg.setBackgroundColor("#0b0d12")}catch(e){}
const $=s=>document.querySelector(s);let ME=null,TAB="home",ATT={items:[],counts:{}};
let VIEW_RUN=0,ATT_RUN=0;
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

// ─────────── разделы ───────────
const G_WORK="Работа с лидами",G_CONTENT="Контент",G_DATA="Аналитика",G_MANAGE="Управление";
const SECTIONS=[
 {id:"home",group:"",icon:"🏠",label:"Главное",desc:"Что требует внимания прямо сейчас и быстрые действия.",staff:true,draw:home},
 {id:"leads",group:G_WORK,icon:"👥",label:"Лиды",desc:"Поиск и сегменты. В карточке: минты, заметки, сообщение от бота, бан.",draw:leads},
 {id:"push",group:G_WORK,icon:"📣",label:"Рассылки",desc:"Сообщение сегменту лидов: проба себе, запуск, история.",draw:push},
 {id:"content",group:G_CONTENT,icon:"✦",label:"Content Studio",desc:"Визуальные форматы, автогенерация черновиков и расписание.",draw:contentStudio},
 {id:"profit",group:G_CONTENT,icon:"📊",label:"Profit Studio",desc:"Карточки Binodex из сделок реального счёта, отчёты и ручные иллюстрации.",draw:profitStudio},
 {id:"chan",group:G_CONTENT,icon:"📰",label:"Канал",desc:"Расписание, публикации и доставка в канал и бот.",staff:true,draw:chan},
 {id:"links",group:G_CONTENT,icon:"🔗",label:"Ссылки",desc:"Менеджер, реф-ссылка, пополнение, канал. Меняются сразу, без деплоя.",draw:links},
 {id:"stats",group:G_DATA,icon:"📈",label:"Статистика",desc:"Депозиты по постбэкам, 14 дней, воронка и Partner API Binodex.",draw:stats},
 {id:"flags",group:G_MANAGE,icon:"🎛",label:"Тумблеры",desc:"Автоматические пуши лидам и стоп-кран.",draw:flags},
 {id:"env",group:G_MANAGE,icon:"🧩",label:"Переменные",desc:"Что задано в Railway. Секреты скрыты, только просмотр.",draw:envs},
 {id:"team",group:G_MANAGE,icon:"🛡",label:"Команда и журнал",desc:"Кто имеет доступ к панели и кто что менял.",draw:team},
 {id:"sys",group:G_MANAGE,icon:"⚙️",label:"Система",desc:"Версия, база, интеграции, резервная копия.",draw:sys},
];
const allowed=()=>SECTIONS.filter(s=>ME.role==="owner"||s.staff);
const cur=()=>SECTIONS.find(s=>s.id===TAB)||SECTIONS[0];
function badge(id){const n=ATT.counts[id];if(!n)return"";const lv=ATT.items.filter(x=>x.tab===id).map(x=>x.level);
 return `<span class="badge ${lv.includes("bad")?"bad":lv.includes("warn")?"warn":""}">${n>99?"99+":n}</span>`}
function head(){const s=cur();$("#secI").textContent=s.icon;$("#secL").textContent=s.label;
 const other=Object.entries(ATT.counts).filter(([k])=>k!==TAB).reduce((a,[,n])=>a+n,0);$("#secW").textContent=other?"дела: "+other:"";
 let h="",g=null;for(const x of allowed()){if(x.group!==g){g=x.group;if(g)h+=`<p>${esc(g)}</p>`}
  h+=`<button data-k="${x.id}" class="${x.id===TAB?"on":""}"><span class="mi">${x.icon}</span><span class="mt"><b>${esc(x.label)}</b><span>${esc(x.desc)}</span></span>${badge(x.id)}</button>`}
 $("#menu").innerHTML=h;$("#menu").querySelectorAll("button").forEach(b=>b.onclick=()=>go(b.dataset.k))}
function menu(open){$("#menu").hidden=!open;$("#sec").setAttribute("aria-expanded",String(open))}
$("#sec").onclick=()=>{haptic();menu($("#menu").hidden)};
document.addEventListener("pointerdown",e=>{if(!$("#top").contains(e.target))menu(false)});
document.addEventListener("keydown",e=>{if(e.key==="Escape")menu(false)});
let PS_OPEN=null;
function go(id,opts){PS_OPEN=opts?.draft||null;TAB=id;menu(false);haptic();if(opts&&opts.segment)LQ={q:"",segment:opts.segment,page:0};head();render();window.scrollTo(0,0)}
function backBtn(fn){try{if(fn){tg.BackButton.onClick(window._bb=()=>{tg.BackButton.offClick(window._bb);tg.BackButton.hide();fn()});tg.BackButton.show()}
 else{if(window._bb)tg.BackButton.offClick(window._bb);tg.BackButton.hide()}}catch(e){}}
async function refreshAttention(active=()=>true){
 const run=++ATT_RUN;let snapshot={items:[],counts:{},complete:false};
 try{const d=await api("attention",{},true);
  if(Array.isArray(d.items)&&d.counts&&typeof d.complete==="boolean")snapshot=d;
 }catch(e){}
 if(run===ATT_RUN&&active()){ATT=snapshot;head()}
 return snapshot;
}
async function render(){const run=++VIEW_RUN,active=()=>run===VIEW_RUN;
 const v=$("#view");backBtn(null);v.innerHTML='<div class="empty">Загрузка…</div>';const s=cur();
 try{const box=document.createElement("div");await s.draw(box,active);if(!active())return;
  v.innerHTML=`<div class="desc">${esc(s.desc)}</div>`;v.appendChild(box)}
 catch(e){if(active())v.innerHTML=`<div class="alert bad">${esc(e.message)}</div>`}}
function kpi(l,v,s){return `<div class="card kpi"><div class="l">${esc(l)}</div><div class="v">${esc(v)}</div>${s?`<div class="s">${esc(s)}</div>`:""}</div>`}

// ─────────── Главное ───────────
async function home(v,active){const [d,snapshot]=await Promise.all([api("overview"),refreshAttention(active)]);const m=d.macro;let h="";
 const q=snapshot.items;h+=`<h2 style="margin-top:0">Требует внимания</h2><div class="card q">${q.length?q.map((x,i)=>`<div class="row tap" data-i="${i}"><span class="dot ${x.level}"></span><div class="t"><div>${esc(x.text)}</div>${x.hint?`<div class="mut">${esc(x.hint)}</div>`:""}</div><span class="mut">›</span></div>`).join(""):snapshot.complete?'<div class="row"><span class="dot" style="background:var(--ok)"></span><div class="t">Всё спокойно</div></div>':""}
 ${snapshot.complete?"":'<div class="row" role="status"><div class="t">Часть данных недоступна. Очередь не подтверждена.</div><button id="attRetry" type="button">Повторить</button></div>'}</div>`;
 h+=`<h2>Сегодня</h2><div class="grid g4">${kpi("Лиды",m.total,"+"+d.new_24h+" за сутки")}${kpi("Рега",m.registered,m.total?Math.round(m.registered*100/m.total)+"%":"")}
  ${kpi("Депы",m.deposited,m.registered?Math.round(m.deposited*100/m.registered)+"% от рег":"")}${d.deposits?kpi("Сумма 24ч",usd(d.deposits["24h"].cents),d.deposits["24h"].count+" деп."):kpi("Горячие",d.hot,"за час")}</div>`;
 if(ME.role==="owner"){h+=`<h2>Быстрые действия</h2><div class="acts">
  <button data-go="leads" data-seg="hot">🔥 Горячие лиды</button><button data-go="push">📣 Новая рассылка</button>
  <button data-go="links">🔗 Менеджер и ссылки</button><button id="qh" class="${d.halted?"":"red"}">${d.halted?"▶️ Снять стоп-кран":"🛑 Стоп-кран"}</button></div>`}
 v.innerHTML=h;
 v.querySelectorAll(".row[data-i]").forEach(r=>r.onclick=()=>{const x=q[+r.dataset.i];go(x.tab,{segment:x.segment})});
 v.querySelectorAll("[data-go]").forEach(b=>b.onclick=()=>go(b.dataset.go,{segment:b.dataset.seg}));
 const retry=v.querySelector("#attRetry");if(retry)retry.onclick=()=>{if(active())render()};
 const qh=v.querySelector("#qh");if(qh)qh.onclick=async()=>{const on=!d.halted;if(on&&!await ask("Остановить ВСЕ автоматические рассылки?"))return;await api("halt",{on});toast(on?"Рассылки остановлены":"Рассылки возобновлены");render()}}

// ─────────── Статистика ───────────
function chart(series){const W=340,H=110,P=14,n=series.length,mx=Math.max(1,...series.map(x=>Math.max(x.leads,x.deposits)));const bw=(W-P*2)/n;
 let g="";series.forEach((x,i)=>{const h1=(H-28)*x.leads/mx,h2=(H-28)*x.deposits/mx,X=P+i*bw;
  g+=`<rect x="${X+1}" y="${H-16-h1}" width="${bw/2-2}" height="${h1}" rx="2" fill="#3b82f6"><title>${esc(x.day)}: ${x.leads} лидов</title></rect>`;
  g+=`<rect x="${X+bw/2}" y="${H-16-h2}" width="${bw/2-2}" height="${h2}" rx="2" fill="#22c55e"><title>${esc(x.day)}: ${x.deposits} деп.</title></rect>`;
  if(i%2===0)g+=`<text x="${X+bw/2}" y="${H-4}" text-anchor="middle">${esc(x.day)}</text>`});
 return `<svg viewBox="0 0 ${W} ${H}" width="100%">${g}</svg><div class="mut"><span style="color:#3b82f6">■</span> новые лиды &nbsp; <span style="color:#22c55e">■</span> депозиты (лиды)</div>`}
async function stats(v){const d=await api("overview");const m=d.macro;let h="";
 h+=`<div class="grid g4">${kpi("Всего лидов",m.total,"+"+d.new_7d+" за 7 дн")}${kpi("Рега",m.registered,m.total?Math.round(m.registered*100/m.total)+"% от лидов":"")}
  ${kpi("Задепали",m.deposited,m.registered?Math.round(m.deposited*100/m.registered)+"% от рег":"")}${kpi("Горячие",d.hot,"оплата за час")}</div>`;
 if(d.deposits){const D=d.deposits;h+=`<h2>Депозиты (по постбэкам)</h2><div class="grid g4">${kpi("Сутки",usd(D["24h"].cents),D["24h"].count+" деп. · "+D["24h"].leads+" лид.")}
  ${kpi("7 дней",usd(D["7d"].cents),D["7d"].count+" деп. · "+D["7d"].leads+" лид.")}${kpi("30 дней",usd(D["30d"].cents),D["30d"].count+" деп.")}
  ${kpi("Ср. чек 30д",D["30d"].count?usd(D["30d"].cents/D["30d"].count):"—","")}</div>`}
 h+=`<h2>14 дней</h2><div class="card">${chart(d.series)}</div>`;
 const fmax=Math.max(1,...d.funnel.map(x=>x.count));const live=d.funnel.filter(x=>x.count);
 h+=`<h2>Где стоят лиды</h2><div class="card">${live.length?live.map(x=>`<div class="row"><div class="t"><div>${esc(x.label)}</div><div class="bar"><i style="width:${x.count*100/fmax}%"></i></div></div><b>${x.count}</b></div>`).join(""):'<div class="empty">Нет данных по подшагам</div>'}</div>`;
 h+=`<h2>Binodex (Partner API)</h2><div class="card" id="pstats"><div class="mut">Загрузка…</div></div>`;v.innerHTML=h;
 api("stats",{},true).then(s=>{const b=v.querySelector("#pstats");b.innerHTML=s.ok?`<div class="grid g4">${kpi("Клики сегодня",s.today.clicks,"всего "+s.overall.clicks)}${kpi("Реги сегодня",s.today.registrations,"всего "+s.overall.registrations)}
  ${kpi("Депы сегодня",s.today.deposits,"всего "+s.overall.deposits)}${kpi("FTD всего",s.overall.ftd,"трейдеров сегодня "+s.today.traders)}</div>`:`<div class="mut">${esc(s.error)}</div>`}).catch(e=>{v.querySelector("#pstats").innerHTML=`<div class="mut">${esc(e.message)}</div>`})}

// ─────────── Лиды ───────────
let LQ={q:"",segment:"all",page:0};
async function leads(v){const segs=[["all","Все"],["hot","🔥 Горячие"],["unreg","Без реги"],["reg","Рега без депа"],["dep","Задепали"]];
 v.innerHTML=`<input id="q" placeholder="ID, email или имя" value="${esc(LQ.q)}" enterkeyhint="search"><div class="chips">${segs.map(([k,l])=>`<button class="chip ${LQ.segment===k?"on":""}" data-s="${k}">${l}</button>`).join("")}</div><div id="list"></div>`;
 v.querySelector("#q").onkeydown=e=>{if(e.key==="Enter"){LQ.q=e.target.value;LQ.page=0;e.target.blur();loadLeads(v)}};
 v.querySelectorAll(".chip").forEach(b=>b.onclick=()=>{LQ.segment=b.dataset.s;LQ.page=0;haptic();leads(v)});await loadLeads(v)}
async function loadLeads(v){const d=await api("leads",LQ);const L=v.querySelector("#list");if(!L)return;
 const stage=x=>x.dep?'<span class="tag ok">деп</span>':x.reg?'<span class="tag blue">рега</span>':'<span class="tag">лид</span>';
 L.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center;margin:2px 2px 6px"><span class="mut">Найдено: ${d.total}</span><button class="sm ghost" id="csv">⬇️ CSV в личку</button></div><div class="card">${d.items.length?d.items.map(x=>`<div class="row tap" data-id="${x.tg_id}"><div class="t"><div>${esc(x.first_name||x.email||x.tg_id)}${stage(x)}</div>
 <div class="mut">${x.tg_id} · ${esc((x.country||"").toUpperCase())} · ${esc(x.lang||"")} · ${esc(x.funnel_step||"—")} · ${dt(x.created_at)}</div></div><span class="mut">›</span></div>`).join(""):'<div class="empty">Никого</div>'}</div>
 <div class="chips" style="justify-content:center">${d.page>0?'<button class="chip" id="pv">← Назад</button>':""}<span class="mut" style="padding:6px">${d.pages?d.page+1:0} / ${d.pages}</span>${d.page+1<d.pages?'<button class="chip" id="nx">Дальше →</button>':""}</div>`;
 L.querySelector("#csv").onclick=async()=>{const r=await api("export_csv",{segment:LQ.segment});if(r.ok)toast("Файл отправлен тебе в личку бота")};
 L.querySelectorAll(".row[data-id]").forEach(r=>r.onclick=()=>openLead(r.dataset.id));
 const pv=L.querySelector("#pv"),nx=L.querySelector("#nx");if(pv)pv.onclick=()=>{LQ.page--;loadLeads(v)};if(nx)nx.onclick=()=>{LQ.page++;loadLeads(v)}}
async function openLead(id){const v=$("#view");v.innerHTML='<div class="empty">Загрузка…</div>';const d=await api("lead",{tg_id:id});if(d.error){render();return}
 const f=(l,x)=>`<div class="row"><span class="mut">${l}</span><span>${esc(x==null||x===""?"—":x)}</span></div>`;
 backBtn(()=>go("leads"));
 v.innerHTML=`<button class="back" id="bk">← К списку</button><div class="card"><div style="font-size:16px;font-weight:700">${esc(d.first_name||d.email||d.tg_id)}</div>
 <div class="mut">${d.live_unlocked?"💎 задепал":d.binodex_user_id?"🟡 зарегистрирован":"⚪️ не зарегистрирован"} · шаг ${esc(d.funnel_step||"—")} с ${dt(d.step_since)}</div></div>
 <h2>Профиль</h2><div class="card">${f("Telegram ID",d.tg_id)}${f("Email",d.email)}${f("Страна / язык",(d.country||"—")+" / "+(d.lang||"—"))}${f("Источник",d.src)}
 ${f("Binodex UID",d.binodex_user_id)}${f("Binodex подключён",d.oauth?"да":"нет")}${f("Режим",d.mode)}${f("Минты",d.tokens)}${f("Демо-сессий",d.demo_sessions)}${f("Пригласил лидов",d.referrals)}${f("Пришёл",dt(d.created_at))}</div>
 <h2>Депозиты и события</h2><div class="card">${d.postbacks.length?d.postbacks.map(p=>`<div class="row"><span>${esc(p.event)}</span><span>${p.cents?usd(p.cents):""} <span class="mut">${dt(p.created_at)}</span></span></div>`).join(""):'<div class="mut">Постбэков нет</div>'}</div>
 <h2>Минты</h2><div class="card"><div class="mut">Баланс: <b>${d.tokens}</b>. Начисление — число, списание — со знаком минус. Причина обязательна.</div>
 <div class="line"><input id="md" placeholder="+50 / -20" inputmode="numeric" style="max-width:100px"><input id="mr" placeholder="Причина"><button class="sm" id="mb">OK</button></div>
 ${d.mint_history.map(m=>`<div class="row"><span>${m.delta>0?"+":""}${m.delta} → ${m.balance_after}</span><span class="mut">${esc(m.reason)} · ${dt(m.created_at)}</span></div>`).join("")}</div>
 <h2>Написать лиду от бота</h2><div class="card"><textarea id="lm" rows="3" placeholder="Текст сообщения"></textarea>
 <button class="sm" id="lmb" style="margin-top:6px">Отправить</button></div>
 <h2>Заметки</h2><div class="card"><div class="line" style="margin-top:0"><input id="nt" placeholder="Заметка для команды"><button class="sm" id="ntb">+</button></div>
 ${d.notes.map(n=>`<div class="row"><div class="t"><div style="white-space:normal">${esc(n.text)}</div><div class="mut">${n.actor} · ${dt(n.created_at)}</div></div></div>`).join("")}</div>
 <h2>Путь лида (последние ${d.journey.length})</h2><div class="card"><div class="tl">${d.journey.slice().reverse().map(j=>`<div class="${j.kind==="step"?"step":""}"><span class="mut">${dt(j.ts)}</span> ${esc(j.kind==="step"?"→ шаг "+j.action:j.action)}${j.detail?`<div class="mut">«${esc(j.detail)}»</div>`:""}</div>`).join("")||'<div class="mut">Действий нет</div>'}</div></div>
 <div class="card" style="margin-top:10px;text-align:center"><button id="bn" class="${d.banned?"ghost":"red"} sm">${d.banned?"Разбанить":"Забанить"}</button></div>`;
 $("#bk").onclick=()=>go("leads");window.scrollTo(0,0);
 $("#mb").onclick=async()=>{const delta=parseInt($("#md").value,10);const reason=$("#mr").value.trim();if(!delta)return toast("Укажи сумму");if(!reason)return toast("Укажи причину");
  if(!await ask(`${delta>0?"Начислить":"Списать"} ${Math.abs(delta)} Минтов лиду ${id}?`))return;const r=await api("mints_adjust",{tg_id:id,delta,reason});if(r.applied!==undefined)toast("Баланс: "+r.after);openLead(id)};
 $("#lmb").onclick=async()=>{const text=$("#lm").value.trim();if(!text)return;if(!await ask("Отправить сообщение лиду?"))return;
  const r=await api("lead_message",{tg_id:id,text});toast(r.result==="sent"?"Отправлено":r.result==="blocked"?"Лид заблокировал бота":"Не отправилось")};
 $("#ntb").onclick=async()=>{const text=$("#nt").value.trim();if(!text)return;await api("note_add",{tg_id:id,text});openLead(id)};
 $("#bn").onclick=async()=>{const on=!d.banned;if(!await ask(on?"Забанить лида? Он перестанет получать пуши и не откроет мини-аппы.":"Разбанить лида?"))return;await api("ban",{tg_id:id,on});openLead(id)}}

// ─────────── Рассылки ───────────
const SEGS=[["all","Все лиды"],["unreg","Без регистрации"],["reg","Рега без депозита"],["dep","Задепали"],["hot","Горячие (оплата за час)"]];
async function push(v){const [b,f]=await Promise.all([api("bc_list"),api("flags")]);
 if(f.halted)v.innerHTML=`<div class="alert bad">🛑 Стоп-кран включён: рассылки не уходят. Снять — в «Тумблерах».</div>`;drawBc(v,b)}
function drawBc(v,b){let box=v.querySelector("#bc");if(!box){box=document.createElement("div");box.id="bc";v.appendChild(box)}
 const st={sending:"идёт",done:"готово",cancelled:"отменена",stopped:"стоп-кран",interrupted:"прервана рестартом",failed:"ошибка"};
 box.innerHTML=`<div class="card"><select id="bs">${SEGS.map(([k,l])=>`<option value="${k}">${l}</option>`).join("")}</select>
 <div class="mut" id="bcnt" style="margin:5px 2px"></div><textarea id="bt" rows="4" placeholder="Текст (без разметки), до 3500 символов"></textarea>
 <div class="line"><input id="bbt" placeholder="Кнопка: подпись (необяз.)"><input id="bbu" placeholder="https://…"></div>
 <div class="line"><button class="sm ghost" id="btest">Тест себе</button><button class="sm" id="bgo">Отправить сегменту</button></div></div>
 <h2>История</h2><div class="card">${b.items.map(x=>`<div class="row"><div class="t"><div>#${x.id} · ${esc((SEGS.find(s=>s[0]===x.segment)||[0,x.segment])[1])} <span class="tag ${x.status==="done"?"ok":x.status==="sending"?"blue":"warn"}">${esc(st[x.status]||x.status)}</span></div>
 <div class="mut">${esc(x.preview)}</div><div class="mut">${dt(x.created_at)} · отправлено ${x.sent}/${x.total} · блок ${x.blocked} · ошибок ${x.failed}</div></div>${x.status==="sending"?`<button class="sm ghost" data-c="${x.id}">Стоп</button>`:""}</div>`).join("")||'<div class="mut">Рассылок ещё не было</div>'}</div>`;
 const q=s=>box.querySelector(s);const body=()=>({segment:q("#bs").value,text:q("#bt").value,button_text:q("#bbt").value,button_url:q("#bbu").value});
 const cnt=async()=>{const r=await api("bc_audience",{segment:q("#bs").value});q("#bcnt").textContent="Получателей: "+r.count};q("#bs").onchange=cnt;cnt();
 q("#btest").onclick=async()=>{const r=await api("bc_test",body());if(r.result==="sent")toast("Тест отправлен тебе в личку бота")};
 q("#bgo").onclick=async()=>{const n=(q("#bcnt").textContent.match(/\d+/)||[0])[0];if(!await ask(`Отправить рассылку ${n} лидам? Это нельзя отменить для уже отправленных.`))return;
  const r=await api("bc_start",body());if(r.id){toast("Рассылка #"+r.id+" запущена");haptic();refreshAttention()}drawBc(v,r.items?r:await api("bc_list"))};
 box.querySelectorAll("[data-c]").forEach(x=>x.onclick=async()=>drawBc(v,await api("bc_cancel",{id:x.dataset.c})));
 clearTimeout(window._bcT);if(b.items.some(x=>x.status==="sending"))window._bcT=setTimeout(async()=>{if(TAB==="push"&&document.contains(box))drawBc(v,await api("bc_list"))},4000)}

// ─────────── Тумблеры ───────────
async function flags(v){drawFlags(v,await api("flags"));const t=document.createElement("div");v.appendChild(t);await notifyTest(t)}
function drawFlags(v,d){const keep=v.querySelector("#nt");v.innerHTML=`<div class="card"><div class="row"><div class="t"><div><b>${d.halted?"🛑 Стоп-кран включён":"Стоп-кран"}</b></div><div class="mut">Мгновенно останавливает все автоматические пуши, не меняя тумблеры.</div></div>
 <button id="halt" class="sm ${d.halted?"ghost":"red"}">${d.halted?"Снять":"Остановить"}</button></div></div>
 <h2>Автоматические рассылки</h2><div class="card">${d.items.map(x=>`<div class="row"><div class="t"><div>${esc(x.title)}</div><div class="mut">${x.on?"включено":"выключено"}${d.halted&&x.on?" · на паузе стоп-краном":""}</div></div>
 <label class="sw"><input type="checkbox" data-k="${x.key}" ${x.on?"checked":""}><span></span></label></div>`).join("")}</div>`;
 v.querySelector("#halt").onclick=async()=>{const on=!d.halted;if(on&&!await ask("Остановить ВСЕ рассылки?"))return;haptic();drawFlags(v,await api("halt",{on}));toast(on?"Рассылки остановлены":"Рассылки возобновлены");refreshAttention()};
 v.querySelectorAll(".sw input").forEach(i=>i.onchange=async()=>{const x=d.items.find(z=>z.key===i.dataset.k);
  if(i.checked&&!await ask(`Включить «${x.title}»? Бот начнёт слать эти пуши лидам.`)){i.checked=false;return}haptic();drawFlags(v,await api("flag_set",{key:x.key,on:i.checked}));toast("Сохранено")});
 if(keep)v.appendChild(keep)}

// Ручная проверка: одно уведомление выбранного типа — только на сохранённый тестовый ID (сервер берёт ID из базы).
const NT_OPTS={wheel:[["1","Вариант 1"],["2","Вариант 2"],["3","Вариант 3"]],channel_invite:[["1","Вариант 1"],["2","Вариант 2"]]};
const NT_POST={morning:"утренний",series:"серия",daystats:"статистика за вчера",daytrades:"сделки за вчера",weekstats:"неделя",promo:"промокод"};
let RESULT_PREVIEW_FONT = null;
function setResultPreviewFont(node, fonts){
 const weights=["400","500","600","700"];
 node.style.fontFamily="";
 if(!window.FontFace || !document.fonts || !weights.every(w=>typeof fonts?.[w]==="string"))return;
 if(!RESULT_PREVIEW_FONT){
  RESULT_PREVIEW_FONT=Promise.all(weights.map(w=>new FontFace("MintOwnerPreviewGilroy",
   Uint8Array.from(atob(fonts[w]),c=>c.charCodeAt(0)).buffer,{weight:w}).load()))
   .then(faces=>{faces.forEach(face=>document.fonts.add(face));return true;})
   .catch(()=>false);
 }
 RESULT_PREVIEW_FONT.then(ok=>{if(ok&&node.isConnected)node.style.fontFamily="MintOwnerPreviewGilroy, system-ui"});
}
async function notifyTest(box){box.id="nt";drawNotify(box,await api("notify_test"))}
function drawNotify(box,d){const opt=x=>x.key==="channel_post"?d.channel_kinds.map(k=>[k,NT_POST[k]||k]):NT_OPTS[x.key];
 box.innerHTML=`<h2>Проверка доставки</h2><div class="card"><div class="mut" style="margin-bottom:6px">Каждая кнопка шлёт ОДНО уведомление этого типа только на твой тестовый аккаунт — мимо тумблеров и стоп-крана. Лидам и в канал ничего не уходит. Аккаунт должен один раз нажать /start в боте.</div>
 <div class="line" style="margin-top:0"><input id="ntid" inputmode="numeric" placeholder="Telegram ID тестового аккаунта" value="${esc(d.target||"")}" autocomplete="off"><button class="sm" id="ntsave">Сохранить</button></div>
 <div class="mut" style="margin-top:4px">${d.target?"Получатель проверок: "+esc(d.target):"Тестовый ID не сохранён — кнопки неактивны."}</div></div>
 <div class="card"><h2>Итоги дня · личный пуш</h2>
 <div class="mut">Диагностика и синтетический пример на этом экране. Ничего не отправляется в Telegram.</div>
 <div class="line"><select id="ntresultslot" aria-label="Вариант итогов дня"><option value="morning">Утро</option><option value="evening">Вечер</option></select><button class="sm" id="ntresult">Проверить</button></div>
 <div class="mut" id="ntresultstatus" role="status" style="white-space:pre-line"></div></div>
 <div class="card">${d.kinds.map(x=>{const o=opt(x);return `<div class="row"><div class="t"><div>${esc(x.title)}</div><div class="mut">${esc(x.hint)}</div><div class="mut" data-res="${x.key}"></div></div>
 ${o?`<select data-o="${x.key}" style="width:auto;margin-right:6px">${o.map(([k,l])=>`<option value="${esc(k)}">${esc(l)}</option>`).join("")}</select>`:""}
 <button class="sm" data-send="${x.key}" ${d.target?"":"disabled"}>Отправить</button></div>`}).join("")}</div>`;
 const resultBtn=box.querySelector("#ntresult"), resultStatus=box.querySelector("#ntresultstatus"), resultSlot=box.querySelector("#ntresultslot");
 resultBtn.onclick=async()=>{resultBtn.disabled=true;resultSlot.disabled=true;resultStatus.textContent="Проверяю…";
  try{
   const x=await api("notify_result_preview",{slot:resultSlot.value},true);
   if(x.error){resultStatus.textContent="⚠️ "+x.error;return}
   const route={halted:"На паузе стоп-краном",dispatcher:"Активен диспетчер основы",legacy:"Активен планировщик итогов дня",off:"Оба маршрута выключены"};
   const messages=[x.label,route[x.route]||"Маршрут не определён"];
   if(x.assets_unavailable)messages.push("Не удалось прочитать ресурсы генератора");
   else if(x.missing_fonts.length)messages.push("Шрифты старого модуля рассылки отсутствуют: "+x.missing_fonts.join(", "));
   else messages.push("Шрифты старого модуля рассылки найдены");
   if(!x.playwright_installed)messages.push("Компонент рендера не установлен");
   if(x.example)messages.push(x.example.pair+" · "+x.example.cycles+" циклов · "+new Intl.NumberFormat("ru-RU",{style:"currency",currency:"USD"}).format(x.example.simulated_total_cents/100)+" (симуляция)");
   messages.push("Рендер и доставка в Telegram не проверялись.");
   resultStatus.textContent=messages.join("\n");
   setResultPreviewFont(resultStatus,x.preview_fonts);
  }catch(e){resultStatus.textContent="⚠️ "+e.message}finally{resultBtn.disabled=false;resultSlot.disabled=false}
 };
 box.querySelector("#ntsave").onclick=async()=>{const r=await api("notify_test_target",{tg_id:box.querySelector("#ntid").value});if(r.saved){haptic();toast("Тестовый ID сохранён");drawNotify(box,r)}};
 box.querySelectorAll("[data-send]").forEach(b=>b.onclick=async()=>{const k=b.dataset.send,sel=box.querySelector(`[data-o="${k}"]`),res=box.querySelector(`[data-res="${k}"]`);
  const extra={kind:k};if(sel)extra[k==="channel_post"?"post_kind":"variant"]=sel.value;
  b.disabled=true;res.textContent="Отправляю…";
  try{const r=await api("notify_test_send",extra,true);if(r.error){res.textContent="⚠️ "+r.error;return}
   const x=r.result,when=new Date().toLocaleTimeString("ru-RU",{timeZone:"Europe/Kyiv",hour:"2-digit",minute:"2-digit"});
   res.innerHTML=x.status==="delivered"?`<span style="color:var(--ok)">✅ Доставлено в ${esc(when)}</span>${x.detail?" · "+esc(x.detail):""}`:`<span style="color:var(--bad)">❌ ${esc(x.detail)}</span>`;haptic()}
  catch(e){res.textContent="⚠️ "+e.message}finally{b.disabled=false}})}

// ─────────── Ссылки ───────────
async function links(v){drawLinks(v,await api("links"))}
function drawLinks(v,d){v.innerHTML=`<div class="mut" style="margin:0 2px 8px">«Сбросить» возвращает значение из переменных Railway.</div><div class="card">`+d.items.map(x=>`<div style="padding:8px 0;border-bottom:1px solid var(--line)">
 <div style="display:flex;justify-content:space-between;align-items:center"><b>${esc(x.title)}</b><span class="tag ${x.source==="админка"?"blue":x.value?"":"warn"}">${esc(x.source)}</span></div>
 <div class="mut" style="margin:2px 0 6px">${esc(x.hint)}</div><div class="line" style="margin-top:0"><input data-k="${x.key}" value="${esc(x.value)}" placeholder="не задана" autocomplete="off">
 <button class="sm" data-save="${x.key}">✓</button>${x.source==="админка"?`<button class="sm ghost" data-reset="${x.key}" title="Сбросить">↺</button>`:""}</div></div>`).join("")+`</div>`;
 v.querySelectorAll("[data-save]").forEach(b=>b.onclick=async()=>{const k=b.dataset.save;const r=await api("link_set",{key:k,value:v.querySelector(`input[data-k="${k}"]`).value});if(r.saved){toast("Сохранено");haptic();refreshAttention()}drawLinks(v,r)});
 v.querySelectorAll("[data-reset]").forEach(b=>b.onclick=async()=>{drawLinks(v,await api("link_reset",{key:b.dataset.reset}));toast("Сброшено")})}

// ─────────── Переменные ───────────
let EF="all";
async function envs(v){const d=await api("env");const show=x=>EF==="all"||(EF==="set")===!!x.set;
 const val=x=>x.secret?(x.configured?"задано":""):(x.value===""||x.value==null?"":String(x.value));
 v.innerHTML=`<div class="chips" style="padding-top:0">${[["all","Все"],["set","Заданные"],["unset","Пустые"]].map(([k,l])=>`<button class="chip ${EF===k?"on":""}" data-f="${k}">${l}</button>`).join("")}</div>`+
 d.groups.map(g=>{const it=g.items.filter(show);return it.length?`<h2>${esc(g.title)}</h2><div class="card">${it.map(x=>`<div class="row" style="align-items:flex-start"><div class="t"><div class="kv">${esc(x.name)}${x.secret?" 🔒":""}</div>
 ${x.hint?`<div class="mut">${esc(x.hint)}</div>`:""}</div><div style="text-align:right;max-width:48%"><div class="kv" style="color:${val(x)?"var(--tx)":"var(--mut)"}">${esc(val(x)||"не задано")}</div>${x.set?`<span class="tag ${x.source==="Railway"?"blue":"ok"}" style="margin:2px 0 0">${esc(x.source)}</span>`:""}</div></div>`).join("")}</div>`:""}).join("")+
 `<div class="mut" style="margin:10px 2px 0">${esc(d.note)}</div>`;
 v.querySelectorAll("[data-f]").forEach(b=>b.onclick=()=>{EF=b.dataset.f;envs(v)})}

// ─────────── Команда и журнал ───────────
async function team(v){const [a,r]=await Promise.all([api("audit"),api("roles")]);
 v.innerHTML=`<div class="card">${r.owners.map(o=>`<div class="row"><span>${o}</span><span class="tag ok">владелец</span></div>`).join("")}
 ${r.items.filter(x=>!r.owners.includes(x.tg_id)).map(x=>`<div class="row"><span>${x.tg_id}</span><span><span class="tag blue">${esc(x.role)}</span> ${x.role!=="owner"?`<button class="sm ghost" data-rv="${x.tg_id}">Отозвать</button>`:""}</span></div>`).join("")}
 <div class="line"><input id="nr" placeholder="Telegram ID нового редактора" inputmode="numeric"><button class="sm" id="ga">Выдать</button></div>
 <div class="mut" style="margin-top:6px">Редактор видит «Главное» и «Канал». Остальное — только владельцу.</div></div>
 <h2>Журнал действий</h2><div class="card">${a.items.map(x=>`<div class="row"><div class="t"><div>${esc(x.action)}${x.target?" → "+esc(x.target):""}</div><div class="mut">${x.actor} · ${dt(x.created_at)}</div></div></div>`).join("")||'<div class="mut">Пусто</div>'}</div>`;
 v.querySelector("#ga").onclick=async()=>{const id=v.querySelector("#nr").value.trim();if(!/^\d+$/.test(id))return toast("Нужен числовой ID");await api("role_set",{tg_id:id,role:"editor"});team(v)};
 v.querySelectorAll("[data-rv]").forEach(b=>b.onclick=async()=>{if(!await ask("Отозвать доступ у "+b.dataset.rv+"?"))return;await api("role_set",{tg_id:b.dataset.rv,role:"revoke"});team(v)})}

// ─────────── Система ───────────
async function sys(v){const s=await api("system");const up=s.uptime_s;
 const f=(l,x,ok)=>`<div class="row"><span>${l}</span><span class="tag ${ok===true?"ok":ok===false?"warn":""}">${esc(x)}</span></div>`;
 v.innerHTML=`<div class="card">${f("Версия",s.version+(s.branch?" · "+s.branch:""))}${f("Работает",Math.floor(up/3600)+" ч "+Math.floor(up%3600/60)+" мин")}
 ${f("База данных",s.db+" · "+s.db_mb+" МБ",s.db==="ok")}${f("Broker OAuth",s.broker?"настроен":"нет",s.broker)}${f("Partner API",s.partner?"настроен":"нет",s.partner)}
 ${f("Менеджер",s.manager_ok?"задан":"не задан",s.manager_ok)}${f("Рассылки",s.halted?"на паузе":"работают",!s.halted)}${f("Реальная торговля",s.live_trading?"включена":"выключена")}</div>
 <div class="card" style="margin-top:8px;text-align:center"><button class="sm ghost" id="bkp">💾 Резервная копия БД в личку</button></div>`;
 v.querySelector("#bkp").onclick=async()=>{if(!await ask("Отправить копию базы тебе в личку бота? В ней email лидов."))return;const r=await api("backup");if(r.ok)toast("Копия отправлена")}}

// ─────────── Канал ───────────
let CH_QUEUE={page:0,history:false}, CH_TAB="publish", CH_LIBRARY="actions", CH_DAY="";
const CHANNEL_LIBRARY=[
 ["actions","Действия",[["deposit","Внести депозит","Пополнение счёта"],["withdraw","Вывести средства","Путь к форме вывода"],["referral","Пригласить друзей","Реферальная программа"],["mini_app","Открыть BinoDex App","Приложение в Telegram"]]],
 ["trading","Торговля",[["series","Серия сделок","Карточки закрытий"],["daystats","Итоги дня","График и статистика"],["weekstats","Итоги недели","График и статистика"],["autotrade","Автотрейд","Запуск через бота"],["copy","Копитрейдинг","Инструкция по шагам"],["markets","Четыре рынка","Обзор с кнопками"]]],
 ["offers","Акции",[["bonus","Бонус на депозит","Процент, код и условия"],["reminder","Последние часы","Напоминание перед окончанием"],["contest","Торговый турнир","Призовой фонд и участие"]]],
];
const CHANNEL_PLANS=[
 ["intro","Знакомство с BinoDex App",["mini_app","markets","autotrade","copy","referral","deposit"]],
 ["trading","Вовлечение в торговлю",["series","autotrade","markets","copy","daystats","deposit","weekstats"]],
 ["funding","Пополнение и возврат",["mini_app","deposit","withdraw","autotrade","copy","referral","bonus"]],
];
async function chan(v,active=()=>true){
 const d=await api("channel",CH_QUEUE),owner=ME.role==="owner";if(!active())return;
 if(!d.connected){v.innerHTML=owner?'<div class="card ps-fields"><label>Канал<input id="chTarget" placeholder="@username или -100…"></label><div class="mut">Добавь бота администратором с правом публикации. Автопостинг при подключении не включается.</div><button id="chConnect">Подключить канал</button></div>':'<div class="card empty">Канал не подключён</div>';if(owner)v.querySelector("#chConnect").onclick=async()=>{const r=await api("channel_connect",{target:v.querySelector("#chTarget").value});if(r.ok)go("chan")};return}
 const delivery=d.delivery;
 const states={
  auto:["Автопилот включён","BinoDex App готовит посты по расписанию."],
  manual:["Ручной режим","Расписание не запускает генерацию."],
  review:["На проверку","По расписанию новые публикации сохраняются в черновики."],
  paused:["Канал на паузе","Включи отправку переключателем рядом с названием канала."],
  rejected:["Telegram отклонил отправку","Проверь право бота публиковать и пост со статусом ошибки в очереди."],
  halted:["Рассылки остановлены","Включён общий стоп-кран в разделе «Тумблеры»."],
  sending:["Пост отправляется","Дождись подтверждения Telegram и обнови раздел."],
  uncertain:["Нужно проверить доставку","Сверь публикацию с каналом и отметь проверку в очереди."],
 };
 const [status,description]=states[delivery.mode];
 const canPublish=d.enabled&&["auto","manual","review"].includes(delivery.mode);
 const topics=d.funnel?.topics||{};
 const program=d.funnel?.program;
 let flow=[...(program?.topics||d.funnel?.defaults||Object.keys(topics))];
 const canSend=canPublish&&Boolean(delivery.next);
 const plan=d.today?.scheduled||0, posted=d.today?.channel||0;
 const progress=plan?Math.min(100,Math.round(posted/plan*100)):0;
 const dmReady=Boolean(program?.feed_since);
 const formatCount=new Intl.NumberFormat("ru");
 const stageButton=(group,key,label,hint)=>{
  const off=group==="offers"&&!d.funnel?.offers?.[key];
  return `<button class="ch-library-item" data-quick-kind="${key}" aria-pressed="false" ${off?"disabled":""}>
   <strong>${esc(label)}</strong><span>${off?(key==="reminder"?"В последние три часа акции":"Нет действующих условий"):esc(hint)}</span>
  </button>`;
 };
 v.innerHTML=`<header class="ch-console">
 <div class="ch-console-top">
   <div><div class="ch-console-state" data-mode="${esc(delivery.mode)}">${esc(status)}</div><h2>${esc(d.title)}</h2></div>
   <label class="sw"><input type="checkbox" id="ce" aria-label="Включить отправку в канал" ${d.enabled?"checked":""}><span></span></label>
 </div>
 <p class="ch-console-description">${esc(description)}</p>
 <div class="ch-overview">
   <div class="ch-overview-tile"><span>Канал сегодня</span><strong>${posted}<small> / ${plan}</small></strong><progress value="${progress}" max="100" aria-label="Выполнено ${progress}% дневного плана"></progress></div>
   <div class="ch-overview-tile"><span>Доставлено в личку</span><strong>${formatCount.format(d.today?.dm||0)}</strong><small>${d.today?.scheduled_bot?`Выпуски ${d.today.bot_editions||0} / ${d.today.scheduled_bot}`:
    dmReady?"Рассылка включена":"Рассылка выключена"}${d.today?.dm_failed?` · ${formatCount.format(d.today.dm_failed)} ошибок`:""}</small></div>
 </div>
 <div class="ch-console-bottom"><span>Следующий выпуск <b>${esc(delivery.next||"—")}</b></span><span>${esc(d.timezone)}</span></div>
 </header>
 ${owner?`<nav class="ch-tabs" aria-label="Разделы канала">
 ${[["publish","Публикация"],["queue","Очередь"],["settings","Настройки"]].map(([key,label])=>
  `<button class="ghost" data-channel-tab="${key}" aria-pressed="${CH_TAB===key}">${label}</button>`).join("")}</nav>
 <section data-channel-panel="publish" ${CH_TAB==="publish"?"":"hidden"}>
 <div class="ch-compose">
  <div class="card ps-fields ch-quick"><div class="ch-section-head"><h2>Новый выпуск</h2><span>Тип публикации</span></div>
   <nav class="ch-library-nav" aria-label="Типы публикаций">${CHANNEL_LIBRARY.map(([key,label])=>
    `<button class="ghost" data-library="${key}" aria-pressed="${CH_LIBRARY===key}">${esc(label)}</button>`).join("")}</nav>
   ${CHANNEL_LIBRARY.map(([key,,items])=>`<div class="ch-library-grid" data-library-panel="${key}" ${CH_LIBRARY!==key?"hidden":""}>
    ${items.map(([topic,label,hint])=>stageButton(key,topic,label,hint)).join("")}</div>`).join("")}
   <div id="chQuickStatus" class="mut" role="status"></div>
  </div>
  <div id="chQuickPanel" class="card ps-fields ch-quick ch-compose-preview" hidden>
   <div class="ch-section-head"><h2>Предпросмотр</h2><button class="ghost sm" id="chQuickVariant">Другой вариант</button></div>
   <div id="chQuickPreview" class="ch-post-preview" hidden></div>
   <details id="chQuickEdit" hidden><summary>Изменить текст</summary><div class="ps-fields ch-queue-schedule">
    <label>Текст публикации<textarea id="chQuickCaption" maxlength="950" rows="5"></textarea></label>
    <button class="ghost" id="chQuickApprove">Обновить предпросмотр</button>
   </div></details>
   <label>Куда отправить<select id="chQuickAudience"><option value="channel">Только канал</option>
     <option value="bot">Только в бот</option><option value="both">Канал и личка пользователей</option></select></label>
   <div class="ch-quick-grid"><button class="ghost" id="chQuickTest">Отправить себе</button><button class="ghost" id="chQuickSave">Сохранить черновик</button></div>
   <button id="chQuickSend" ${canPublish?"":"disabled"}>Опубликовать</button>
   <details><summary>Запланировать</summary><div class="ps-fields ch-queue-schedule">
    <label>Дата и время · ${esc(d.timezone)}<input id="chQuickWhen" type="datetime-local"></label>
    <button class="ghost" id="chQuickSchedule">Поставить в расписание</button>
   </div></details>
   ${canPublish?"":`<div class="mut">${delivery.mode==="halted"?"Включён общий стоп-кран.":"Отправка в канал приостановлена."} Черновики и тестовая отправка доступны.</div>`}
  </div>
 </div>
 <details class="card ch-secondary"><summary>Следующий пост по расписанию</summary><div class="ps-fields ch-queue-schedule">
 <button class="ghost" id="chPreviewNext">Предпросмотр следующего поста</button>
 <div id="chNextPanel" class="ps-fields" hidden>
  <div id="chNextWhen" class="mut"></div><div id="chNextPreview" class="ch-post-preview" hidden></div>
  <button id="chPublishNext" ${canSend?"":"disabled"}>Опубликовать сейчас</button>
  <div class="mut">Ручная отправка займёт этот слот.</div>
 </div></div></details>
 </section>
 <section data-channel-panel="settings" ${CH_TAB==="settings"?"":"hidden"}>
 <h2>Расписание</h2><div class="card ps-fields"><label>Часовой пояс<input id="chZone"></label><label>Время публикаций<input id="chHours" placeholder="09:00,12:00,15:00,18:00,21:00"></label><button class="ghost" id="chSchedule">Сохранить расписание</button></div>
 <h2>Воронка канала</h2><div class="card ps-fields">
 <label>Что делать по расписанию<select id="chFunnelMode"><option value="off">Ручной режим</option><option value="review">Готовить черновики</option><option value="auto">Публиковать автоматически</option></select></label>
 <label class="ps-trade"><input id="chFlowDM" type="checkbox" ${program?.feed!==false?"checked":""}><span>В режиме автопилота дублировать выпуски в личку пользователям бота</span></label>
 <label>Язык публикаций<select id="chFunnelLang"><option value="ru">Русский</option><option value="en">English</option></select></label>
 <div class="ch-section-head"><h3>Последовательность тем</h3></div>
 <div class="ch-plans">${CHANNEL_PLANS.map(([id,label])=>`<button class="ghost sm" type="button" data-channel-plan="${id}">${esc(label)}</button>`).join("")}</div>
 <ol id="chFlow" class="ch-flow"></ol>
 <label>Добавить тему<select id="chFlowAdd"></select></label>
 <details class="ch-slot-rules"><summary>Правила по времени</summary>
 <p class="mut">Закрепи тему за временем или оставь очередность. Отдельный выпуск можно отправлять только в канал.</p>
 <div class="ch-clock-list">${d.hours.split(",").map(hour=>`<div class="ch-clock" data-clock="${esc(hour)}">
   <time>${esc(hour)}</time>
   <label>Тема<select data-slot-topic><option value="">Из последовательности</option>${Object.entries(topics).map(([key,label])=>
    `<option value="${esc(key)}">${esc(label)}</option>`).join("")}</select></label>
   <label>Получатели<select data-slot-audience><option value="default">По общим настройкам</option><option value="channel">Только канал</option>
    <option value="bot">Только в бот</option><option value="both">Канал и личка</option></select></label>
 </div>`).join("")}</div></details>
 <label class="ps-trade"><input id="chFlowOffers" type="checkbox" ${program?.offers!==false?"checked":""}><span>Подставлять действующий бонус в подходящий слот один раз за акцию</span></label>
 <details id="chContest"><summary>Условия турнира</summary><div class="ps-fields ch-queue-schedule">
  <label class="ps-trade"><input id="chContestEnabled" type="checkbox" ${program?.contest?"checked":""}><span>Есть действующий турнир</span></label>
  <div id="chContestFields" class="ps-fields" ${program?.contest?"":"hidden"}>
   <label>Название<input data-contest="title" maxlength="72"></label>
   <label>Призовой фонд в USD<input data-contest="prize_pool" inputmode="decimal"></label>
   <label>Окончание по времени устройства<input data-contest="expires" type="datetime-local"></label>
   <label>Промокод, если есть<input data-contest="code" maxlength="24"></label>
   <label>Краткие условия<textarea data-contest="terms" rows="3" maxlength="480"></textarea></label>
   <label>Ссылка на правила<input data-contest="source" type="url" maxlength="180"></label>
   <label>Ссылка на участие<input data-contest="join" type="url" maxlength="180"></label>
  </div>
 </div></details>
 <button id="chFunnelSave">Сохранить воронку</button>
 </div></section>`:""}
 <section data-channel-panel="queue" ${owner&&CH_TAB!=="queue"?"hidden":""}>
 <h2 id="chQueueHeading">Очередь публикаций</h2>
 <div class="card ps-fields">
  <div class="line"><button class="${d.pagination?.history?"ghost":""}" id="chQueueOpen">Активные</button><button class="${d.pagination?.history?"":"ghost"}" id="chQueueHistory">История</button></div>
  <div id="chQueueRows"></div>
  <div class="row" id="chPages" hidden><button id="chBack" class="ghost sm">Назад</button><span id="chPageLabel" class="mut"></span><button id="chForward" class="ghost sm">Далее</button></div>
 </div>
 <div id="chUpcoming"></div><div id="chMetrics"></div></section>`;
 const current=d.pagination||{page:0,total:d.posts.length,size:20,history:false};
 const statusNames={queued:"Запланирован",draft:"Черновик",failed:"Ошибка отправки",uncertain:"Проверь доставку",sending:"Отправляется",sent:"Опубликован",cancelled:"Отменён",missed:"Пропущен",reviewed:"Доставка проверена"};
 const editable=p=>["queued","draft","failed"].includes(p.status);
 const when=p=>p.local?p.local.replace("T"," "):dt(p.due_at);
 v.querySelector("#chQueueRows").innerHTML=d.posts.map(p=>`<div class="ps-fields ch-queue-post" data-post="${p.id}">
  <div><b>#${p.id}</b> · ${esc(statusNames[p.status]||p.status)} · ${esc(when(p))}${p.audience==="bot"?" · Только в бот":p.audience==="both"?" · Канал и личка":""}</div>
  <div class="ps-body">${esc(p.preview||"Слот пропущен по решению редактора.")}</div>
  ${owner&&p.media_type==="funnel"&&!current.history?`<button class="ghost" data-funnel-preview="${p.id}">Показать баннер и кнопки</button><div class="ch-post-preview" hidden></div>`:""}
  ${owner&&editable(p)?`<div class="line">${["series","daystats","weekstats"].includes(p.format)?"":'<button data-op="edit" class="ghost">Редактировать</button>'}<button data-op="cancel" class="ghost">Отменить</button></div>
    <details><summary>Отправка и время</summary><div class="ps-fields ch-queue-schedule">
    <button data-op="send">Отправить сейчас</button>
    <label>Время по ${esc(d.timezone)}<input type="datetime-local" data-when value="${esc(p.local||"")}"></label>
    <button data-op="schedule" class="ghost">Сохранить время</button></div></details>`:""}
  ${owner&&p.status==="uncertain"?'<button data-op="resolve" class="ghost">Проверено, убрать из очереди</button>':""}
  <div class="ps-fields" data-editor hidden></div></div>`).join("")||'<div class="mut">Публикаций нет</div>';
 const calendar=v.querySelector("#chUpcoming");
 const days=[...new Set((d.upcoming||[]).map(p=>p.day))];
 if(!days.includes(CH_DAY))CH_DAY=days[0]||"";
 const dayCaption=day=>new Date(day+"T12:00:00Z").toLocaleDateString("ru",{weekday:"short",day:"numeric",month:"short",timeZone:"UTC"});
 calendar.innerHTML=days.length?`<h2>План на неделю</h2>
  <nav class="ch-calendar-nav" aria-label="День публикаций">${days.map(day=>`<button class="ghost" data-calendar-day="${esc(day)}" aria-pressed="${day===CH_DAY}">${esc(dayCaption(day))}</button>`).join("")}</nav>
  <div class="card ch-calendar-list">${d.upcoming.map(p=>
    `<div class="ps-fields ch-queue-post ch-calendar-slot" data-slot="${p.slot}" data-slot-day="${esc(p.day)}" ${p.day!==CH_DAY?"hidden":""}>
      <div class="ch-slot-heading"><time>${esc(p.when.split(" ").at(-1))}</time><div><b>${esc(p.topic||p.title)}</b><small>${p.audience==="bot"?"Только в бот":p.audience==="both"||(dmReady&&!p.channel_only)?"Канал и личка":"Канал"}</small></div></div>
      ${owner?`<div class="ch-slot-actions"><button class="ghost sm" data-op="preview_slot">Смотреть</button>
      <button class="ghost sm" data-op="prepare_slot">Редактировать</button><button class="ghost sm" data-op="cancel_slot">Пропустить</button></div>
      <div class="ch-post-preview" hidden></div><div class="ps-fields" data-editor hidden></div>`:""}</div>`).join("")}</div>`:"";
 calendar.querySelectorAll("[data-calendar-day]").forEach(button=>button.onclick=()=>{
  CH_DAY=button.dataset.calendarDay;
  calendar.querySelectorAll("[data-calendar-day]").forEach(item=>item.setAttribute("aria-pressed",String(item===button)));
  calendar.querySelectorAll("[data-slot-day]").forEach(row=>row.hidden=row.dataset.slotDay!==CH_DAY);
 });
 function reloadQueue(page=current.page,history=current.history){
  CH_QUEUE={page,history};render();
 }
 v.querySelector("#chQueueOpen").onclick=()=>reloadQueue(0,false);
 v.querySelector("#chQueueHistory").onclick=()=>reloadQueue(0,true);
 const pages=Math.max(1,Math.ceil(current.total/current.size));
 v.querySelector("#chPages").hidden=pages===1;
 v.querySelector("#chPageLabel").textContent=`${current.page+1} из ${pages} · ${current.total} публикаций`;
 const prevPage=v.querySelector("#chBack"),nextPage=v.querySelector("#chForward");
 prevPage.disabled=current.page===0;nextPage.disabled=current.page>=pages-1;
 prevPage.onclick=()=>reloadQueue(current.page-1);
 nextPage.onclick=()=>reloadQueue(current.page+1);
 v.querySelector("#ce").onchange=async e=>{const r=await api("channel_toggle",{on:e.target.checked});if(r.error)e.target.checked=!e.target.checked;else if(active())go("chan");refreshAttention()};
 if(!owner)return;
 function showTab(key){
  CH_TAB=key;
  v.querySelectorAll("[data-channel-panel]").forEach(panel=>panel.hidden=panel.dataset.channelPanel!==key);
  v.querySelectorAll("[data-channel-tab]").forEach(button=>button.setAttribute("aria-pressed",String(button.dataset.channelTab===key)));
 }
 v.querySelectorAll("[data-channel-tab]").forEach(button=>button.onclick=()=>showTab(button.dataset.channelTab));
 v.querySelectorAll("[data-library]").forEach(button=>button.onclick=()=>{
  CH_LIBRARY=button.dataset.library;
  v.querySelectorAll("[data-library]").forEach(item=>item.setAttribute("aria-pressed",String(item===button)));
  v.querySelectorAll("[data-library-panel]").forEach(panel=>panel.hidden=panel.dataset.libraryPanel!==CH_LIBRARY);
 });
 v.querySelector("#chZone").value=d.timezone;v.querySelector("#chHours").value=d.hours;
 v.querySelector("#chFunnelLang").value=d.funnel?.language||"ru";
 const flowList=v.querySelector("#chFlow"), flowAdd=v.querySelector("#chFlowAdd"), flowSave=v.querySelector("#chFunnelSave");
 const flowMode=v.querySelector("#chFunnelMode"), contestEnabled=v.querySelector("#chContestEnabled");
 const slotRules=[...v.querySelectorAll("[data-clock]")];
 for(const row of slotRules){
  const rule=program?.slots?.[row.dataset.clock];
  row.querySelector("[data-slot-topic]").value=rule?.topic||"";
  row.querySelector("[data-slot-audience]").value=rule?.audience||(rule?.channel_only?"channel":"default");
 }
 const contestFields=v.querySelector("#chContestFields");
 const contestInputs=[...contestFields.querySelectorAll("[data-contest]")];
 const contest=program?.contest;
 if(contest){
  for(const input of contestInputs){
   const value=contest[input.dataset.contest]||"";
   if(input.dataset.contest==="expires"&&value){
    const date=new Date(value);
    input.value=new Date(date.valueOf()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
   }else input.value=value;
  }
 }
 contestEnabled.onchange=()=>{contestFields.hidden=!contestEnabled.checked};
 flowMode.value=d.funnel?.enabled?(program?.review?"review":"auto"):"off";
 function drawFlow(){
  flowList.innerHTML=flow.map((key,i)=>`<li><span>${esc(topics[key])}</span><div class="ch-flow-actions">
   <button class="sm ghost" type="button" data-move="-1" data-flow-index="${i}" aria-label="Поднять тему ${esc(topics[key])}" ${i===0?"disabled":""}>↑</button>
   <button class="sm ghost" type="button" data-move="1" data-flow-index="${i}" aria-label="Опустить тему ${esc(topics[key])}" ${i===flow.length-1?"disabled":""}>↓</button>
   <button class="sm ghost" type="button" data-flow-remove="${i}" aria-label="Убрать тему ${esc(topics[key])}">×</button>
  </div></li>`).join("");
  const available=Object.entries(topics).filter(([key])=>!flow.includes(key));
  flowAdd.innerHTML='<option value="">Выбрать тему</option>'+available.map(([key,label])=>`<option value="${esc(key)}">${esc(label)}</option>`).join("");
  flowAdd.disabled=!available.length;
  flowSave.disabled=!flow.length;
  flowList.querySelectorAll("[data-move]").forEach(button=>button.onclick=()=>{
   const index=Number(button.dataset.flowIndex), destination=index+Number(button.dataset.move);
   [flow[index],flow[destination]]=[flow[destination],flow[index]];
   drawFlow();
   flowList.querySelector(`[data-flow-index="${destination}"]:not([disabled])`)?.focus();
  });
  flowList.querySelectorAll("[data-flow-remove]").forEach(button=>button.onclick=()=>{
   flow.splice(Number(button.dataset.flowRemove),1);drawFlow();flowAdd.focus();
  });
 }
 drawFlow();
 v.querySelectorAll("[data-channel-plan]").forEach(button=>button.onclick=()=>{
  const plan=CHANNEL_PLANS.find(([key])=>key===button.dataset.channelPlan);
  flow=plan[2].filter(key=>key in topics);
  drawFlow();
 });
 flowAdd.onchange=()=>{if(flowAdd.value){const added=flowAdd.value;flow.push(added);drawFlow()}};
 flowSave.onclick=async()=>{
  const mode=flowMode.value,enabled=mode!=="off";
  if(mode==="auto"&&(!d.funnel?.enabled||program?.review)&&!await ask("Включить автопилот? В расписании будет минимум пять выпусков в день."))return;
  let contestData=null;
  if(contestEnabled.checked){
   contestData=Object.fromEntries(contestInputs.map(input=>[input.dataset.contest,input.value.trim()]));
   const deadline=new Date(contestData.expires);
   if(Number.isNaN(deadline.valueOf())){
    v.querySelector("#chContest").open=true;
    toast("Укажи время окончания турнира");
    return;
   }
   contestData.expires=deadline.toISOString();
  }
  const slots=Object.fromEntries(slotRules.map(row=>{
   const audience=row.querySelector("[data-slot-audience]").value;
   return [row.dataset.clock,{topic:row.querySelector("[data-slot-topic]").value||null,
    channel_only:audience==="channel",...(["bot","both"].includes(audience)?{audience}:{})}];
  }));
  flowSave.disabled=true;
  try{
   const r=await api("channel_funnel",{enabled,language:v.querySelector("#chFunnelLang").value,
    program:{topics:flow,offers:v.querySelector("#chFlowOffers").checked,review:mode==="review",
     contest:contestData,feed:v.querySelector("#chFlowDM").checked,slots}});
   if(r.ok&&active()){toast("Воронка сохранена");go("chan")}
  }catch(err){if(active())toast(err.message)}finally{flowSave.disabled=!flow.length}
 };
 function showChannelPost(out,post){
  if(!post)return;
  const picture=(png,index)=>`<img alt="Карточка ${index+1}" src="data:image/jpeg;base64,${esc(png)}">`;
  const actions=(labels,styles=post.button_styles||[])=>`<div class="ch-preview-actions">${labels.map((text,i)=>`<span data-style="${esc(styles[i]||"success")}">${esc(text)}</span>`).join("")}</div>`;
  const cover=`<div class="ch-preview-images">${picture(post.images[0],0)}</div>`;
  const heading=`<h3>${esc(post.title)}</h3>`, intro=`<p>${esc(post.intro)}</p>`, footer=post.footer?`<blockquote>${esc(post.footer)}</blockquote>`:"";
  if(post.sections&&post.format==="copy_guide"){
   const steps=post.sections.map(([title,detail],i)=>`<section><h4>${String(i+1).padStart(2,"0")}. ${esc(title)}</h4>${picture(post.images[i+1],i+1)}<p>${esc(detail)}</p></section>`).join("");
   out.innerHTML=`<div class="ch-rich-preview">${heading}${cover}${intro}${steps}${footer}${actions(post.buttons)}</div>`;
  }else if(post.sections&&post.format==="market_grid"){
   const slides=`<div class="ch-preview-images ch-preview-slideshow" tabindex="0" role="region" aria-label="Карточки рынков">${post.images.map(picture).join("")}</div>`;
   const markets=post.buttons.length===post.sections.length?post.sections.map(([,detail],i)=>
    `${actions([post.buttons[i]])}<blockquote>${esc(detail)}</blockquote>`).join(""):actions(post.buttons);
   out.innerHTML=`<div class="ch-rich-preview">${heading}${intro}${slides}${markets}${footer}</div>`;
  }else{
   const [headline,...body]=post.caption.split("\n");
   // caption_html is built on the server from escaped text and Telegram formatting tags.
   const copy=`<div class="ps-body ch-post-caption">${post.caption_html||`<strong>${esc(headline)}</strong>${esc("\n"+body.join("\n"))}`}</div>`;
   out.innerHTML=`${post.caption_above_media?copy+cover:cover+copy}${actions(post.buttons)}`;
  }
  if(post.note)out.insertAdjacentHTML("afterbegin",`<p class="mut">${esc(post.note)}</p>`);
  out.hidden=false;
 }
 const quickPanel=v.querySelector("#chQuickPanel"), quickEdit=v.querySelector("#chQuickEdit");
 const quickCaption=v.querySelector("#chQuickCaption"), quickSend=v.querySelector("#chQuickSend"), quickSave=v.querySelector("#chQuickSave");
 const quickStatus=v.querySelector("#chQuickStatus"), quickApprove=v.querySelector("#chQuickApprove");
 const quickAudience=v.querySelector("#chQuickAudience"), quickTest=v.querySelector("#chQuickTest");
 const quickSchedule=v.querySelector("#chQuickSchedule"), quickWhen=v.querySelector("#chQuickWhen");
 let quick=null, quickBusy=false;
 function quickControls(){
  const dirty=quick&&!quickEdit.hidden&&quickCaption.value!==quick.post.caption;
  const quickCanSend=quick?.audience==="bot"?delivery.mode!=="halted":canPublish;
  quickSend.disabled=quickBusy||!quickCanSend||!quick||dirty;
  quickSchedule.disabled=quickBusy||!quick||dirty||!quickWhen.value;
  quickSave.disabled=quickBusy||!quick||dirty;
  quickTest.disabled=quickBusy||!quick||dirty;
  quickAudience.disabled=quickBusy||!quick||dirty;
  v.querySelector("#chQuickVariant").disabled=quickBusy||!quick||dirty;
  quickApprove.disabled=quickBusy||!dirty;
  quickPanel.setAttribute("aria-busy",String(quickBusy));
  v.querySelectorAll("[data-quick-kind]").forEach(button=>{
   const kind=button.dataset.quickKind;
   button.disabled=quickBusy||(["bonus","reminder","contest"].includes(kind)&&!d.funnel?.offers?.[kind]);
   button.setAttribute("aria-pressed",String(quick?.kind===kind));
  });
 }
 async function openQuick(kind, changes={}){
  if(quickBusy)return;
  quickBusy=true;quickControls();quickStatus.textContent="Готовлю предпросмотр…";
  if(!changes.request_id){quick=null;quickPanel.hidden=true;quickEdit.open=false}
  try{
   const r=await api("channel_quick",{op:"preview",kind,...changes});
   if(!active())return;
   if(r.error){if(quick)quickAudience.value=quick.audience;return}
   quick={...r,kind,captionApproved:"caption" in changes};
   quickAudience.value=r.audience;
   quickCaption.value=r.post.caption;
   quickEdit.hidden=!!r.post.sections||["series","daystats","weekstats","promo_bonus","promo_reminder","contest"].includes(r.post.format);
   showChannelPost(v.querySelector("#chQuickPreview"),r.post);
   quickPanel.hidden=false;
   if(!changes.request_id&&window.matchMedia("(max-width: 759px)").matches){
    quickPanel.scrollIntoView({block:"start"});
   }
  }catch(err){if(active())toast(err.message)}finally{quickBusy=false;quickStatus.textContent="";quickControls()}
 }
 v.querySelectorAll("[data-quick-kind]").forEach(button=>button.onclick=()=>openQuick(button.dataset.quickKind));
 v.querySelector("#chQuickVariant").onclick=()=>{if(quick)openQuick(quick.kind,{previous_request_id:quick.request_id,audience:quick.audience})};
 quickAudience.onchange=()=>{if(quick)openQuick(quick.kind,{request_id:quick.request_id,audience:quickAudience.value,
  ...(quick.captionApproved?{caption:quick.post.caption}:{})})};
 quickCaption.oninput=quickControls;
 quickApprove.onclick=()=>{if(quick)openQuick(quick.kind,{request_id:quick.request_id,caption:quickCaption.value,audience:quick.audience})};
 async function finishQuick(op){
  const shown=quick;
  if(!shown||quickBusy)return;
  const when=quickWhen.value;
  if(op==="schedule"&&!when)return;
  quickBusy=true;quickControls();
  try{
   const target=shown.audience==="bot"?"в личку пользователям бота":
    `в «${shown.channel}»${shown.audience==="both"?" и в личку пользователям бота":""}`;
   if(op==="send"&&!await ask(`Отправить этот выпуск ${target}?`))return;
   if(!active())return;
   const data={op:op==="schedule"?"save":op,kind:shown.kind,request_id:shown.request_id,revision:shown.revision,audience:shown.audience};
   if(shown.captionApproved)data.caption=shown.post.caption;
   const r=await api("channel_quick",data);
   if(!active()||!r.ok)return;
   if(op==="test"){toast("Тестовый выпуск отправлен тебе в бот");return}
   if(op==="schedule"){
    const planned=await api("channel_queue_action",{op:"schedule",id:r.id,when});
    if(!active()||!planned.ok)return;
   }
   if(op==="save"||op==="schedule"){CH_TAB="queue";CH_QUEUE={page:0,history:false}}
   else CH_TAB="publish";
   toast(op==="schedule"?"Выпуск запланирован":op==="send"?
    (shown.audience==="bot"?"Выпуск передан в рассылку":"Публикация отправлена"):"Черновик сохранён");
   render();
  }catch(err){if(active())toast(err.message)}finally{quickBusy=false;quickControls()}
 }
 quickSend.onclick=()=>finishQuick("send");
 quickSave.onclick=()=>finishQuick("save");
 quickTest.onclick=()=>finishQuick("test");
 quickWhen.oninput=quickControls;
 quickSchedule.onclick=()=>finishQuick("schedule");
 const panel=v.querySelector("#chNextPanel"), send=v.querySelector("#chPublishNext");
 let next=null;
 v.querySelector("#chPreviewNext").onclick=async e=>{
  const button=e.currentTarget;button.disabled=true;panel.hidden=true;next=null;
  try{
   const r=await api("channel_funnel_next",{preview:true,render:true});
   if(!r.error&&active()){
    next=r;
    showChannelPost(v.querySelector("#chNextPreview"),r.post);
    v.querySelector("#chNextWhen").textContent=`${r.channel} · ${r.when} (${r.zone})`;
    panel.hidden=false;
    button.textContent="Обновить предпросмотр";
   }
  }catch(err){if(active())toast(err.message)}finally{button.disabled=false}
 };
 v.querySelectorAll("[data-funnel-preview]").forEach(button=>button.onclick=async()=>{
  const out=button.nextElementSibling;
  if(!out.hidden){out.hidden=true;return}
  button.disabled=true;
  try{
   const r=await api("channel_funnel_next",{preview:true,id:Number(button.dataset.funnelPreview)});
   if(!r.error&&active())showChannelPost(out,r.post);
  }catch(err){if(active())toast(err.message)}finally{button.disabled=false}
 });
 send.onclick=async()=>{
  if(!next)return;
  const shown=next;
  send.disabled=true;
  try{
   if(!await ask(`Опубликовать сейчас в «${shown.channel}» пост из слота ${shown.when} (${shown.zone})?`)||!active()||shown!==next)return;
   const result=await api("channel_funnel_next",{slot:shown.slot,revision:shown.revision});
   next=null;
   if(result.ok&&active()){toast("Публикация отправлена");go("chan")}
  }catch(e){
   next=null;
   if(active())toast("Не удалось подтвердить отправку. Проверь очередь перед повтором.");
  }finally{send.disabled=!next||!canSend}
 };
 v.querySelector("#chSchedule").onclick=async()=>{const r=await api("channel_schedule",{zone:v.querySelector("#chZone").value,hours:v.querySelector("#chHours").value});if(r.ok)go("chan")};
 async function editPost(row,id){
  const response=await api("channel_queue_action",{op:"edit",id});
  if(!response.edit||!active())return;
  const form=row.querySelector("[data-editor]"),item=response.edit;
  form.innerHTML=item.sections?
   `<label>Заголовок<input data-title maxlength="72"></label><label>Вступление<textarea data-intro maxlength="480"></textarea></label>
    ${item.sections.map(([title])=>`<label>${esc(title)}<textarea data-detail maxlength="140"></textarea></label>`).join("")}
    <label>Заключение<textarea data-footer maxlength="240"></textarea></label>`:
   '<label>Текст публикации<textarea data-caption rows="7"></textarea></label>';
  form.insertAdjacentHTML("beforeend",'<div class="line"><button data-save>Сохранить</button><button class="ghost" data-close>Закрыть</button></div>');
  const field=name=>form.querySelector("[data-"+name+"]");
  if(item.sections){
   field("title").value=item.title;field("intro").value=item.intro;field("footer").value=item.footer;
   form.querySelectorAll("[data-detail]").forEach((input,i)=>input.value=item.sections[i][1]);
  }else field("caption").value=item.caption;
  form.hidden=false;
  field("close").onclick=()=>{if(row.dataset.slot)reloadQueue();else form.hidden=true};
  field("save").onclick=async e=>{
   const button=e.currentTarget;
   const data=item.sections?{title:field("title").value,intro:field("intro").value,footer:field("footer").value,
    details:[...form.querySelectorAll("[data-detail]")].map(input=>input.value)}:{caption:field("caption").value};
   button.disabled=true;
   try{
    const r=await api("channel_queue_action",{op:"save",id,revision:item.revision,...data});
    if(r.ok&&active()){toast("Публикация сохранена");reloadQueue()}
   }catch(err){if(active())toast(err.message)}finally{button.disabled=false}
  };
 }
 const prompts={cancel:"Убрать публикацию из очереди?",cancel_slot:"Пропустить публикацию в этом слоте?",send:"Отправить публикацию сейчас?",
  resolve:"Убрать из очереди после проверки доставки в Telegram?"};
 v.querySelectorAll("[data-op]").forEach(button=>button.onclick=async()=>{
  const op=button.dataset.op,row=button.closest(".ch-queue-post"),id=Number(row.dataset.post),slot=Number(row.dataset.slot);
  button.disabled=true;
  try{
   if(op==="edit"){await editPost(row,id);return}
   if(prompts[op]&&!await ask(prompts[op]))return;
   const r=await api("channel_queue_action",{op,id,slot,when:row.querySelector("[data-when]")?.value||""});
   if(!active()||r.error)return;
   if(op==="preview_slot")showChannelPost(row.querySelector(".ch-post-preview"),r.post);
   else if(op==="prepare_slot"&&r.id)await editPost(row,r.id);
   else if(r.ok){toast(op.startsWith("cancel")?"Публикация убрана из очереди":"Готово");reloadQueue()}
  }catch(err){if(active())toast(err.message)}finally{button.disabled=false}
 });
 const m=await api("channel_metrics");if(active()&&!m.error)v.querySelector("#chMetrics").innerHTML=`<h2>Запуски бота по публикациям</h2><div class="card">${m.items.map(p=>`<div class="row"><span>#${p.id} · ${esc(p.status)}</span><b>${p.visitors} запусков · ${p.registrations||0} регистраций · ${p.first_deposits||0} первых депозитов</b></div>`).join("")||"Нет данных"}</div>`;
}

(async()=>{if(!tg||!tg.initData){$("#view").innerHTML='<div class="alert bad">Открой панель из Telegram: /admin → «Открыть панель».</div>';$("#secL").textContent="Нет доступа";return}
 try{ME=await api("me");head();render()}catch(e){$("#view").innerHTML=`<div class="alert bad">${esc(e.message)}</div>`;$("#secL").textContent="Нет доступа"}})();

async function profitStudio(v,active=()=>true){
 const config=await api("profit_config");if(config.error)throw Error(config.error);
 v.innerHTML=`<div class="ps-workspace ps-compact"><div class="ps-form"><div class="card ps-fields"><div class="ps-top"><strong>Новый визуал</strong><button type="button" class="ghost sm" id="psshowHistory">Черновики</button></div>
 <label>Тип публикации<select id="psmode"><option value="binodex" selected>Карточки Binodex · сделки счёта</option><option value="capture">Снимок платформы · оригинал</option><option value="real">Подтверждённые реальные сделки · свой счёт</option><option value="demo">Подтверждённые DEMO-сделки</option><option value="text">Только текст</option><option value="example">Ручной пример · не Binodex, только себе</option><option value="editorial" disabled>Редакционный материал</option></select></label>
 <div id="psbinodex" class="ps-manual"><label>Карточка<select id="psbkind">${(config.binodex?.kinds||[]).map(k=>`<option value="${esc(k.id)}">${esc(k.title)}</option>`).join("")}</select></label><label>Вид<select id="psbstyle"><option value="app">Приложение binodex.app (как на скриншотах)</option><option value="desk">Терминал Broker Desk (binodex/broker-web)</option></select></label><label>Счёт<select id="psbacct"><option value="real">Реальный (Real Account)</option><option value="demo">Демо (Demo Account, с пометкой)</option></select></label><label>Язык текста<select id="psblang"><option value="ru">Русский</option><option value="en">English</option></select></label><label class="line"><input type="checkbox" id="psbsample" checked> Тестовый предпросмотр (без подключения счёта)</label><label id="psbmanualLabel">Ручные параметры<textarea id="psbmanual" rows="5" maxlength="3000" placeholder="EUR/USD | 100 | 90 | up | 2026-12-17 10:00:00 | 15"></textarea><small class="mut">Одна строка на позицию: пара | ставка USD | результат USD | up/down | закрытие по Киеву | длительность в секундах. Пустое поле — стандартный тестовый набор.</small></label><div id="psbpick" class="ps-pick"><label>Сделки для карточки<select id="psbrange"><option value="auto">Как в канале (окно карточки)</option><option value="today">Выбрать: сегодня</option><option value="yesterday">Выбрать: вчера</option><option value="week">Выбрать: 7 дней</option><option value="period">Выбрать: за период</option></select></label><div class="line" id="psbdates" hidden><input type="date" id="psbfrom" aria-label="С"><input type="date" id="psbto" aria-label="По"></div><button class="ghost" id="psbload" hidden>Показать сделки</button><div id="psblist" hidden></div></div><div class="mut" id="psbstatus">${(config.binodex?.status||[]).map(esc).join("<br>")}</div><div class="mut" id="psbsamplehint" hidden>Образец рисуется с пометкой «ОБРАЗЕЦ» и не берёт сделки счёта; сними галочку, чтобы собрать карточку из своих сделок.</div><div class="mut">Картинка и текст — как посты канала: сделки счёта из CHANNEL_RESULTS_BUIDS, цифры из истории Binodex. Демо-карточка выглядит так же, но с выбранной вкладкой «Demo Account» и пометкой «демо-счёт» в тексте, как в самом Binodex.</div></div>
 <div id="pscapture" hidden class="ps-manual"><button class="ghost" id="psplatform" ${config.platform_url?"":"hidden"}>Открыть торговую платформу</button><label>Снимок торгового интерфейса<input id="pscaptureFile" type="file" accept="image/png,image/jpeg"></label><div class="mut">Открой историю или статистику в торговой платформе, сделай снимок без личных данных и выбери его здесь. Изображение не перерисовывается. Личный просмотр, источник не проверен.</div></div><div id="psreal"><input id="psfilter" placeholder="Поиск торговой пары"><div class="line"><button class="ghost" id="psload">Загрузить сделки</button><span class="mut" id="pscount">Выбрано 0/8</span></div><div id="psitems" class="ps-items"></div></div>
 <div id="psexample" hidden class="ps-manual"><label>Формат<select id="psmanual">${config.manual_formats.map(f=>`<option value="${esc(f.id)}">${esc(f.title)}</option>`).join("")}</select></label><label hidden>Язык<select id="psmanualLang"><option value="ru">Русский</option><option value="en">English</option></select></label><div class="ps-entry-head"><span>Пара</span><span>Сумма, USD</span><span></span></div><datalist id="pspairs">${config.pairs.map(p=>`<option value="${esc(p)}"></option>`).join("")}</datalist><div id="psrows"></div><div class="ps-total"><button class="ghost sm" id="psadd">+ Пара</button><strong id="psmanualTotal">0.00 USD</strong></div><div class="mut">Иллюстрация · личный предпросмотр</div></div>
 <label id="pslayoutlabel">Формат отчёта<select id="pslayout"><option value="history">История сделок</option>${(config.formats||[]).filter(f=>f.id!=="history").map(f=>`<option value="${esc(f.id)}">${esc(f.title)}</option>`).join("")}<option value="classic">Карточка / прежний дизайн</option></select></label><label id="psperiodlabel" hidden>Период UTC<select id="psperiod"><option value="selected">Выбранные сделки</option><option value="today">Сегодня</option><option value="7d">7 дней</option><option value="30d">30 дней</option></select></label><div class="mut" id="psperiodhint" hidden>Итог по закрытым цифровым опционам. При неполной загрузке отчёт не создаётся.</div><details class="ps-advanced" id="psappearance"><summary>Оформление и язык</summary><div class="ps-settings"><label>Палитра<select id="pstheme">${config.themes.map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}</select></label>
 <label id="pslangVisible">Язык<select id="pslangProxy"><option value="ru">RU</option><option value="en">EN</option></select></label></div></details><label id="psarticleLabel">Готовый текст<select id="pstemplate"><option value="">Без шаблона</option>${config.templates.map((t,i)=>`<option value="${i}">${esc(t.title)}</option>`).join("")}</select></label><button id="psgenerate" class="ps-primary">Создать изображение</button></div>
 <div id="pspost" hidden><details class="card ps-fields ps-advanced"><summary>Текст и кнопка</summary><label>Вариант текста<select id="psvariant" disabled></select></label><button class="ghost" id="psalt" hidden>🔄 Другой вариант текста</button><div class="mut" id="psfacts"></div><label id="pscaptionBox" hidden>Текст поста — можно править как угодно<textarea id="pscaption" rows="9"></textarea><span class="mut">Цифры в тексте пишешь ты. Пиши как хочешь. Пометку демо или примера бот допишет сам, если картинка её крупно не показывает.</span></label>
 <label id="psnoteBox">Твой текст<textarea id="psnote" rows="4" placeholder="Добавь авторский текст"></textarea></label>
 <label>Подпись кнопки<input id="psbt" maxlength="64" placeholder="Например: Открыть бота"></label><label>Ссылка кнопки<input id="psbu" type="url" placeholder="https://t.me/…"></label></details>
 <div class="card ps-fields" id="psdelivery"><label id="psreceiverLabel">Получатель</label><select id="pstarget"><option value="self">Себе в бот</option>${config.channel?`<option value="channel">${esc(config.channel)}</option>`:""}${(config.targets||[]).map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}<option value="chat">Другой канал / группа</option></select><input id="pschat" hidden placeholder="@username или -100…"><div class="ps-settings"><button class="ghost" id="pssave" disabled>Сохранить</button><button id="psprepare" disabled>Подготовить отправку</button></div></div></div></div>
 <div class="ps-preview"><div id="psresult" class="card ps-fields" hidden><div class="ps-top"><strong>Предпросмотр</strong><button class="ghost sm" id="psfull">Открыть PNG</button></div><img id="psimage" alt="Карточка" hidden><div id="psbody" class="ps-body mut">Создай материал, чтобы увидеть его здесь.</div><div id="psbutton" class="ps-button" hidden></div><div class="mut" id="psstatus" role="status"></div><button id="pssend" disabled>Подтвердить и отправить</button><details id="psscheduleBox" class="ps-advanced"><summary>Запланировать</summary><input id="pswhen" type="datetime-local" aria-label="Дата и время"><button id="psschedule" class="ghost" disabled>Подтвердить расписание</button></details></div><details id="pshistoryBox" class="card ps-advanced"><summary>Черновики и история</summary><div class="ps-fields" id="pshistory"></div></details></div></div>`;
 const q=s=>v.querySelector(s), val=s=>q(s).value;
 let trades=[], picked=new Set(), draft=null, approved=null, busy=false, loadRun=0;
 const selfOnly=()=>["example","capture"].includes(val("#psmode"))||(val("#psmode")==="binodex"&&q("#psbsample").checked);
 let change=0;function invalidate(){change++;approved=null;q("#pssend").disabled=!(draft&&selfOnly());q("#psschedule").disabled=true;q("#psstatus").textContent=""}
 function resetDraft(){draft=null;q("#pscaptionBox").hidden=true;q("#psnoteBox").hidden=false;q("#psfacts").hidden=false;invalidate();q("#psprepare").disabled=true;q("#pssave").disabled=true;q("#psvariant").disabled=true;q("#psfacts").textContent="";q("#psimage").removeAttribute("src");q("#psimage").hidden=true;q("#psresult").hidden=true;q("#pspost").hidden=true;preview()}
 function plain(h){const t=document.createElement("textarea");t.innerHTML=String(h).replace(/<[^>]+>/g,"");return t.value}
 let bxTrades=[],bxPicked=new Set(),bxRun=0,bxLast=null;
function bxControls(){const smp=q("#psbsample").checked,rng=val("#psbrange");q("#psbpick").hidden=smp;q("#psbsamplehint").hidden=!smp;q("#psbdates").hidden=rng!=="period";q("#psbload").hidden=rng==="auto";q("#psblist").hidden=rng==="auto"||!q("#psblist").innerHTML}
function bxClear(){bxRun++;bxTrades=[];bxPicked.clear();q("#psblist").innerHTML="";bxControls()}
function bxRows(){const l=q("#psblist");if(!bxTrades.length){bxControls();return}const n=bxPicked.size;l.innerHTML=`<div class="line" style="align-items:center;justify-content:space-between;margin:0 0 6px"><span class="mut">Выбрано ${n} из ${bxTrades.length}</span><span class="line" style="margin:0"><button class="ghost sm" id="psball">Все</button><button class="ghost sm" id="psbnone">Снять</button></span></div><div class="ps-trades">${bxTrades.map(t=>`<label class="ps-trade"><input type="checkbox" data-bx="${esc(t.id)}" ${bxPicked.has(t.id)?"checked":""}><span class="tm">${esc(t.time)}</span><span class="pr">${esc(t.pair)} <span class="sd ${t.side==="up"?"up":"dn"}">${t.side==="up"?"▲":"▼"}</span></span><span class="am">${esc(t.amount)}</span><span class="pf ${esc(t.result)}">${esc(t.profit)}</span></label>`).join("")}</div>`;l.querySelectorAll("[data-bx]").forEach(c=>c.onchange=()=>{c.checked?bxPicked.add(c.dataset.bx):bxPicked.delete(c.dataset.bx);resetDraft();l.querySelector(".mut").textContent=`Выбрано ${bxPicked.size} из ${bxTrades.length}`});q("#psball").onclick=()=>{bxTrades.forEach(t=>bxPicked.add(t.id));resetDraft();bxRows()};q("#psbnone").onclick=()=>{bxPicked.clear();resetDraft();bxRows()};bxControls()}
async function bxLoad(){const n=++bxRun,rng=val("#psbrange"),account=val("#psbacct");if(rng==="period"&&!val("#psbfrom"))return toast("Укажи, с какого дня");const d=await api("profit_bx_trades",{account,range:rng,from:val("#psbfrom"),to:val("#psbto")||val("#psbfrom")},true);if(!active()||n!==bxRun)return;const st=q("#psbstatus");if(d.error){st.style.color="var(--bad)";st.textContent=d.error;bxTrades=[];bxPicked.clear();q("#psblist").innerHTML="";bxControls();return toast(d.error.length>160?d.error.slice(0,157)+"…":d.error)}bxTrades=d.items;bxPicked=new Set(d.items.map(t=>t.id));resetDraft();if(!bxTrades.length){st.style.color="var(--bad)";st.textContent=d.empty||"Сделок нет.";q("#psblist").innerHTML="";bxControls();return}st.style.color="";st.textContent=d.more?"Показаны последние 200 сделок за эти дни.":"Отметь сделки, из которых собрать карточку.";bxRows()}
// Every draft's text is editable in full (not only Binodex cards): the generated wording is a start.
function canEdit(){return !!draft}
 function fillCaption(text){const bx=canEdit();q("#psalt").hidden=!(draft&&bxLast&&String(draft.mode).startsWith("binodex"));q("#pscaptionBox").hidden=!bx;q("#psnoteBox").hidden=bx;q("#psfacts").hidden=bx;if(bx){q("#pscaption").value=text!=null?text:plain(draft.captions[Number(val("#psvariant"))]||"");q("#pspost details").open=true}}
 function preview(){const raw=draft?.captions[Number(val("#psvariant"))]||"",bx=canEdit(),facts=bx?val("#pscaption"):raw;q("#psfacts").textContent=bx?"":facts;q("#psbody").textContent=(bx?facts.trim():[val("#psnote").trim(),facts].filter(Boolean).join("\n\n"))||"Предпросмотр текста";q("#psbutton").hidden=!val("#psbt");q("#psbutton").textContent=val("#psbt");q("#psbutton").classList.toggle("ps-campaign-cta",String(draft?.mode||"").startsWith("editorial_campaign"));}
 function rows(){const f=val("#psfilter").trim().toUpperCase();q("#pscount").textContent="Выбрано "+picked.size+"/8";q("#psitems").innerHTML=trades.filter(t=>t.symbol.toUpperCase().includes(f)).map(t=>`<label class="ps-trade"><input type="checkbox" data-id="${esc(t.id)}" ${picked.has(t.id)?"checked":""}><span>${esc(t.symbol)}<small>${esc(t.closed.slice(0,16).replace("T"," "))} UTC</small></span><b>${esc(t.profit)}</b></label>`).join("")||'<div class="mut">Нет сделок</div>';q("#psitems").querySelectorAll("input").forEach(el=>el.onchange=()=>{if(el.checked&&picked.size>=8){el.checked=false;return toast("Максимум 8 сделок")}el.checked?picked.add(el.dataset.id):picked.delete(el.dataset.id);resetDraft();rows()})}
 function manualTotal(){const values=[...q("#psrows").querySelectorAll("input[data-profit]")].map(i=>i.value.trim().replace(",","."));const cents=values.reduce((a,v)=>a+(/^[-+]?\d{1,12}(?:\.\d{1,2})?$/.test(v)?Math.round(Number(v)*100):0),0);q("#psmanualTotal").textContent=(cents/100).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2})+" USD"}
 function addRow(){const box=q("#psrows");if(box.children.length>=(val("#psmanual")==="single"?1:8))return toast("Максимум 8 позиций");const el=document.createElement("div");el.className="ps-entry";el.innerHTML='<input aria-label="Торговая пара" list="pspairs" maxlength="40" placeholder="EUR/USD"><input data-profit aria-label="Сумма USD" inputmode="decimal" maxlength="16" placeholder="+150"><button class="ghost" aria-label="Удалить">×</button>';el.querySelector("button").onclick=()=>{if(box.children.length===1)return;el.remove();resetDraft();manualTotal();reportControls()};el.querySelectorAll("input").forEach(i=>i.oninput=()=>{resetDraft();manualTotal()});box.appendChild(el);resetDraft();manualTotal();reportControls()}
 async function run(fn){if(busy)return;busy=true;const buttons=[...v.querySelectorAll("button,input,select,textarea")],disabled=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);try{await fn()}catch(e){if(active())toast(e.message)}finally{busy=false;buttons.forEach((b,i)=>b.disabled=disabled[i]);q("#psprepare").disabled=!draft;q("#pssave").disabled=!draft;q("#pssend").disabled=!approved&&!(draft&&selfOnly());q("#psschedule").disabled=!approved||selfOnly();q("#psvariant").disabled=!draft||draft.captions.length<2;q("#pstheme").disabled=["text","editorial"].includes(val("#psmode"));q("#psgenerate").disabled=val("#psmode")==="editorial";reportControls()}}
 async function load(){const n=++loadRun,mode=val("#psmode");await run(async()=>{const d=await api("profit_trades",{mode});if(!active()||n!==loadRun||mode!==val("#psmode")||d.error)return;trades=d.items;picked.clear();resetDraft();rows()})}
 q("#psmode").onchange=()=>{loadRun++;trades=[];picked.clear();const m=val("#psmode");q("#psreal").hidden=!["real","demo"].includes(m);q("#pslayoutlabel").hidden=!["real","demo"].includes(m);q("#psexample").hidden=m!=="example";q("#pscapture").hidden=m!=="capture";q("#pstheme").disabled=["text","editorial"].includes(m);q("#psgenerate").disabled=m==="editorial";if(["example","capture"].includes(m))q("#pstarget").value="self";q("#pschat").hidden=val("#pstarget")!=="chat";resetDraft();rows()};
 q("#pstemplate").onchange=()=>{if(val("#pstemplate")==="")return;q("#psmode").value="text";q("#psmode").onchange();q("#psnote").value=config.templates[Number(val("#pstemplate"))].text;preview()};
 function reportControls(){const real=["real","demo"].includes(val("#psmode")),stats=real&&["stats_mobile","stats_desktop"].includes(val("#pslayout"));q("#psperiodlabel").hidden=!stats;if(!stats)q("#psperiod").value="selected";const period=stats&&val("#psperiod")!=="selected";q("#psreal").hidden=!real||period;q("#psperiodhint").hidden=!period;q("#pstheme").disabled=["text","editorial"].includes(val("#psmode"))||(real&&val("#pslayout")!=="classic");const illustrative=selfOnly();q("#psbinodex").hidden=val("#psmode")!=="binodex";q("#psbmanualLabel").hidden=!q("#psbsample").checked;bxControls();q("#psarticleLabel").hidden=val("#psmode")!=="text";q("#pslangVisible").hidden=val("#psmode")!=="example";q("#psappearance").hidden=["capture","binodex"].includes(val("#psmode"));q("#psgenerate").textContent=val("#psmode")==="capture"?"Открыть оригинал":val("#psmode")==="text"?"Создать текст":"Создать изображение";q("#psscheduleBox").hidden=illustrative||val("#psmode")==="binodex";q("#psadd").disabled=val("#psmanual")==="single"||q("#psrows").children.length>=8;q("#psrows").querySelectorAll("button").forEach(b=>b.disabled=q("#psrows").children.length===1);q("#pstarget").disabled=illustrative;q("#pstarget").hidden=illustrative;q("#psreceiverLabel").hidden=illustrative;q("#psprepare").hidden=illustrative;q("#psfull").hidden=!draft?.image;q("#pssend").textContent=illustrative?"Отправить себе в бот":"Подтвердить и отправить";if(illustrative){q("#pstarget").value="self";q("#pschat").hidden=true}}
 const oldMode=q("#psmode").onchange;q("#psmode").onchange=()=>{oldMode();reportControls()};
 q("#psplatform").onclick=()=>{if(!config.platform_url)return;try{tg.openLink(config.platform_url)}catch(e){window.open(config.platform_url,"_blank","noopener,noreferrer")}};q("#pscaptureFile").onchange=resetDraft;q("#psbkind").onchange=q("#psblang").onchange=q("#psbstyle").onchange=resetDraft;q("#psbacct").onchange=()=>{resetDraft();bxClear()};q("#psbrange").onchange=()=>{resetDraft();bxClear();if(!["auto","period"].includes(val("#psbrange")))run(bxLoad)};q("#psbfrom").onchange=q("#psbto").onchange=()=>{resetDraft();bxClear()};q("#psbload").onclick=()=>run(bxLoad);if(config.binodex?.style)q("#psbstyle").value=config.binodex.style;q("#psbmanual").oninput=resetDraft;q("#psbsample").onchange=()=>{resetDraft();reportControls()};q("#psload").onclick=load;q("#psfilter").oninput=rows;q("#psadd").onclick=addRow;q("#pstheme").onchange=resetDraft;q("#psmanual").onchange=()=>{if(val("#psmanual")==="single"&&q("#psrows").children.length>1){q("#psmanual").value="history";toast("Для одиночного формата оставь одну пару");return}resetDraft();reportControls()};q("#pslangProxy").onchange=()=>{q("#psmanualLang").value=val("#pslangProxy");resetDraft()};q("#psmanualLang").onchange=resetDraft;q("#pslayout").onchange=()=>{resetDraft();reportControls()};q("#psperiod").onchange=()=>{resetDraft();reportControls()};
 for(const id of ["#psnote","#psbt","#psbu","#pschat","#pscaption"]){q(id).oninput=()=>{invalidate();preview()}}q("#psvariant").oninput=()=>{invalidate();fillCaption();preview()};q("#psalt").onclick=()=>run(async()=>{if(!draft||!bxLast||!String(draft.mode).startsWith("binodex"))return;const old=draft,d=await api("profit_generate",Object.assign({},bxLast,{fresh:true,replace:old.id,avoid:old.captions}),true);if(!active())return;if(d.error)return toast(d.error);invalidate();draft=d;q("#psvariant").innerHTML=d.captions.map((_,i)=>`<option value="${i}">Вариант ${i+1}</option>`).join("");q("#psvariant").disabled=d.captions.length<2;q("#psimage").src="data:image/png;base64,"+d.image;fillCaption();preview();await history()});
 q("#pstarget").onchange=()=>{q("#pschat").hidden=val("#pstarget")!=="chat";invalidate()};
 q("#psgenerate").onclick=()=>run(async()=>{resetDraft();const mode=val("#psmode"),theme=val("#pstheme"),ids=[...picked];const fields=[...q("#psrows").children].map(e=>[...e.querySelectorAll("input")].map(i=>i.value.trim()));if(mode==="example"&&fields.some(([pair,profit])=>!(/^[A-Za-z0-9 /._-]{1,40}$/.test(pair)&&/^[+-]?\d{1,12}(?:[.,]\d{1,2})?$/.test(profit))))return toast("Укажи пару и сумму в каждой строке");const entries=fields.map(e=>e.join(" ")).join(";");let d;if(mode==="binodex"){const pick=!q("#psbsample").checked&&val("#psbrange")!=="auto";if(pick&&!bxTrades.length)return toast("Сначала покажи сделки и отметь нужные");if(pick&&!bxPicked.size)return toast("Отметь хотя бы одну сделку");const st=q("#psbstatus");st.style.color="";st.textContent=q("#psbsample").checked?"Рисую образец…":"Собираю карточку из сделок счёта…";try{bxLast={mode,kind:val("#psbkind"),language:val("#psblang"),account:val("#psbacct"),style:val("#psbstyle"),sample:q("#psbsample").checked,manual:q("#psbsample").checked?val("#psbmanual").trim():"",trade_ids:pick?bxTrades.filter(t=>bxPicked.has(t.id)).map(t=>t.id):undefined};d=await api("profit_generate",bxLast,true)}catch(e){st.style.color="var(--bad,#e5484d)";st.textContent=e.message;throw e}if(!active())return;if(d.error){st.style.color="var(--bad,#e5484d)";st.textContent=d.error;return toast(d.error.length>160?d.error.slice(0,157)+"…":d.error)}st.textContent="Готово: карточка ниже."}else if(mode==="capture"){const f=q("#pscaptureFile").files[0];if(!f||f.size>3*1024*1024)return toast("Выбери PNG или JPEG до 3 МБ");const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(",")[1]);reader.onerror=()=>reject(Error("Не удалось открыть снимок"));reader.readAsDataURL(f)});if(!active())return;d=await api("profit_capture",{image:encoded})}else{d=await api("profit_generate",{mode,theme,ids,entries,manual_layout:mode==="example"?val("#psmanual"):undefined,language:val("#psmanualLang"),layout:["real","demo"].includes(mode)?val("#pslayout"):"classic",period:["real","demo"].includes(mode)?val("#psperiod"):"selected"})}if(!active()||d.error)return;draft=d;q("#psresult").hidden=false;q("#pspost").hidden=false;q("#psvariant").innerHTML=d.captions.map((_,i)=>`<option value="${i}">Вариант ${i+1}</option>`).join("");q("#psvariant").disabled=d.captions.length<2;q("#psimage").hidden=!d.image;if(d.image)q("#psimage").src="data:image/png;base64,"+d.image;fillCaption();preview();await history();if(active()&&window.innerWidth<760)q("#psresult").scrollIntoView({block:"start",behavior:"smooth"})});
 q("#pssave").onclick=()=>run(async()=>{invalidate();if(!draft)return;const d=await api("profit_save",{id:draft.id,variant:Number(val("#psvariant")),note:canEdit()?"":val("#psnote"),caption:canEdit()?val("#pscaption"):undefined,button_text:val("#psbt"),button_url:val("#psbu")});if(d.ok&&active()){q("#psstatus").textContent="Черновик сохранён";await history()}});
 q("#psprepare").onclick=()=>run(async()=>{invalidate();if(!draft)return;const d=await api("profit_prepare",{id:draft.id,variant:Number(val("#psvariant")),note:canEdit()?"":val("#psnote"),caption:canEdit()?val("#pscaption"):undefined,button_text:val("#psbt"),button_url:val("#psbu"),target:val("#pstarget")==="chat"?val("#pschat"):val("#pstarget")});if(!active()||d.error)return;approved=d;q("#psbody").textContent=d.text;q("#psstatus").textContent="Готово к отправке: "+d.target});
 q("#psschedule").onclick=()=>run(async()=>{if(!draft||!approved)return;const date=new Date(val("#pswhen"));if(Number.isNaN(date.getTime()))return toast("Выбери дату и время");if(!await ask("Запланировать этот пост в "+approved.target+" на "+date.toLocaleString("ru-RU")+"?"))return;const d=await api("content_schedule",{id:draft.id,revision:approved.revision,when:date.toISOString()});if(d.ok&&active()){approved=null;draft=null;q("#psstatus").textContent="Публикация запланирована";q("#pspost").hidden=true;await history()}});
 q("#pssend").onclick=()=>run(async()=>{if(!draft)return;if(selfOnly()){if(!await ask("Отправить материал себе в бот?"))return;const prep=await api("profit_prepare",{id:draft.id,variant:Number(val("#psvariant")),note:canEdit()?"":val("#psnote"),caption:canEdit()?val("#pscaption"):undefined,button_text:val("#psbt"),button_url:val("#psbu"),target:"self"});if(prep.error||!active())return;approved=prep}else{if(!approved)return;if(!await ask("Отправить именно этот пост: "+approved.target+"?"))return;}const d=await api("profit_send",{id:draft.id,revision:approved.revision});if(!active()||d.error)return;approved=null;draft=null;q("#pspost").hidden=true;q("#psstatus").textContent=d.status==="sent"?"Отправлено · сообщение "+d.message_id:d.status==="uncertain"?"Доставка не подтверждена. Проверь чат; не отправляй повторно.":"Telegram отклонил отправку.";await history()});
 async function openDraft(id){bxLast=null;const d=await api("profit_open",{id});if(d.error||!active())return;const bx=String(d.mode).split(":");if(bx[0]==="binodex"){q("#psmode").value="binodex";q("#psbkind").value=bx[1];q("#psblang").value=bx[2];q("#psbacct").value=bx.includes("demo")?"demo":"real";q("#psbsample").checked=bx.includes("sample");q("#psbmanual").value="";q("#psbstyle").value=bx.includes("app")?"app":"desk"}else q("#psmode").value=String(d.mode).startsWith("editorial_campaign")?"editorial":d.mode;q("#psmode").onchange();draft=d;q("#psresult").hidden=false;q("#pspost").hidden=false;q("#psvariant").innerHTML=d.captions.map((_,i)=>`<option value="${i}">Вариант ${i+1}</option>`).join("");q("#psnote").value=d.text||"";for(let i=0;i<d.captions.length;i++){const c=d.captions[i];if(c&&q("#psnote").value.endsWith(c)){q("#psvariant").value=String(i);q("#psnote").value=q("#psnote").value.slice(0,-c.length).trimEnd();break}}q("#psbt").value=d.button_text||"";q("#psbu").value=d.button_url||"";fillCaption(canEdit()&&d.text?plain(d.text):null);if(canEdit())q("#psnote").value="";q("#pstarget").value=(["example","capture"].includes(d.mode)||/^binodex:.*:sample(:|$)/.test(d.mode))?"self":d.target&&String(d.target)!==String(ME.uid)?((config.targets||[]).some(t=>t.id===String(d.target))?String(d.target):"chat"):"self";q("#pschat").value=d.target||"";q("#pschat").hidden=val("#pstarget")!=="chat";q("#psimage").hidden=!d.image;if(d.image)q("#psimage").src="data:image/png;base64,"+d.image;preview()}
 async function history(){const d=await api("profit_history");if(!active()||d.error)return;const h=q("#pshistory");h.innerHTML=d.items.map(x=>`<div class="ps-fields" style="border-bottom:1px solid var(--line)"><div><b>${esc(x.mode)}</b> · ${esc(x.status)} · ${dt(x.created)}</div><div class="mut">${esc(x.preview||"Без текста")} · ${esc(x.target_name||"")}</div>${x.status==="draft"?`<div class="line"><button class="ghost" data-open="${esc(x.id)}">Открыть</button><button class="ghost" data-cancel="${esc(x.id)}">Удалить</button></div>`:""}</div>`).join("")||'<div class="mut">Пока нет публикаций</div>';h.querySelectorAll("[data-open]").forEach(b=>b.onclick=()=>run(()=>openDraft(b.dataset.open)));h.querySelectorAll("[data-cancel]").forEach(b=>b.onclick=()=>run(async()=>{if(!await ask("Удалить черновик?"))return;const d=await api("profit_cancel",{id:b.dataset.cancel});if(d.ok){if(draft?.id===b.dataset.cancel)resetDraft();await history()}}))}
 q("#psmanual").value="history";q("#psshowHistory").onclick=()=>{q("#pshistoryBox").open=true;q("#pshistoryBox").scrollIntoView({block:"start",behavior:"smooth"})};q("#psfull").onclick=()=>{if(!draft?.image)return;const full=v.querySelector("#psfullDialog");full.querySelector("img").src=q("#psimage").src;full.showModal()};const dialog=document.createElement("dialog");dialog.id="psfullDialog";dialog.className="ps-full-dialog";dialog.innerHTML='<button class="ghost" type="button">Закрыть</button><img alt="Полноразмерный предпросмотр">';dialog.querySelector("button").onclick=()=>dialog.close();v.appendChild(dialog);addRow();q("#psmode").onchange();preview();await history();
 if(active()&&PS_OPEN){const id=PS_OPEN;PS_OPEN=null;await openDraft(id)}
}

let CT_QUEUE={page:0,history:false};
async function contentStudio(v,active=()=>true){
 const data=await api("content_config",CT_QUEUE);if(data.error)throw Error(data.error);const p=data.policy;
 v.innerHTML=`<div class="ps-workspace"><div class="ps-form"><h2>Создать материал</h2><div class="card ps-fields">
 <label>Язык<select id="ctLang"><option value="ru">Русский</option><option value="en">English</option></select></label><label>Формат<select id="ctKind">${data.campaigns.map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}${data.topics.map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}<option value="promo">Документированное предложение</option></select></label>
 <label>Дизайн<select id="ctTheme">${data.themes.map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}</select></label>
 <div class="ps-fields" id="ctCampaign" hidden><label>Заголовок (для анонса или турнира)<input id="ctTitle" maxlength="72"></label><label>Куда ведёт кнопка<input id="ctCTA" type="url" placeholder="https://"></label></div>
 <div class="ps-fields" id="ctPromo" hidden><div class="mut" id="ctHelp"></div><label>Промокод<input id="ctCode" maxlength="24"></label><label id="ctDetailsBox">Условия или текст анонса<textarea id="ctTerms" maxlength="480" rows="4"></textarea></label><div id="ctDates" class="ps-fields"><label>Официальный источник<input id="ctSource" type="url"></label><label>Срок действия (местное время)<input id="ctExpires" type="datetime-local"></label></div>
 <div id="ctDeposit" class="ps-fields" hidden><label>Бонус, %<input id="ctPercent" inputmode="decimal"></label><label>Минимальный депозит, USD (необязательно)<input id="ctMinimum" inputmode="decimal"></label><label>Лимит бонуса, USD (необязательно)<input id="ctCap" inputmode="decimal"></label></div>
 <label id="ctPrize" hidden>Призовой фонд, USD<input id="ctPool" inputmode="decimal"></label></div>
 <button id="ctMake">Создать и открыть редактор</button><button class="ghost" id="ctProfit">Карточки подтверждённых сделок</button></div>
 <h2>Автопилот черновиков</h2><div class="card ps-fields"><label class="ps-trade"><input id="ctEnabled" type="checkbox" ${p.enabled?"checked":""}><span>Создавать черновики по расписанию</span></label>
 <label>Язык автопилота<select id="ctAutoLang"><option value="ru">Русский</option><option value="en">English</option></select></label><label>Время (Europe/Kyiv), до 3 слотов<input id="ctHours" placeholder="09:00,12:00,15:00,18:00,21:00"></label>
 <label>Дизайн<select id="ctAutoTheme">${data.themes.map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}</select></label>
 <label>Первый слот дня<select id="ctMode"><option value="off">Редакционный пост</option><option value="real">Последние реальные сделки</option><option value="demo">Последние DEMO-сделки</option></select></label>
 <label>Кнопка по умолчанию<input id="ctBT" maxlength="64"></label><label>Ссылка<input id="ctBU" type="url"></label>
 <div class="mut">Черновики не отправляются сами. Ротация тем, максимум 12 неразобранных черновиков. Финансовые отчёты включают плюсы и минусы.</div>
 <button id="ctSave">Сохранить правила</button><div class="mut" id="ctState">${esc(p.last_error||"")}</div></div></div>
 <div class="ps-preview"><h2>Запланированные публикации</h2><div class="card ps-fields">
 <div class="line"><button class="${data.pagination?.history?"ghost":""}" id="ctQueueOpen">Активные</button><button class="${data.pagination?.history?"":"ghost"}" id="ctQueueHistory">История</button></div>
 ${data.deliveries.map(x=>`<div class="ps-fields ch-queue-post"><div><b>${dt(x.due_at)}</b> · ${esc(x.target_name||"")}<div class="mut">${esc(x.status)} ${esc(x.error||"")}</div></div>
 <div class="ps-body">${esc(x.text||"")}</div>
 ${x.status==="pending"?`<div class="line"><button class="ghost sm" data-studio-edit="${esc(x.draft_id)}">Редактировать</button><button class="ghost sm" data-stop="${esc(x.draft_id)}">Отменить</button></div>`:
 x.status==="uncertain"?`<button class="ghost sm" data-studio-review="${esc(x.draft_id)}">Проверено, убрать из очереди</button>`:""}</div>`).join("")||'<div class="mut">Нет публикаций</div>'}
 <div class="row" id="ctPages" hidden><button class="ghost sm" id="ctBack">Назад</button><span class="mut" id="ctPageLabel"></span><button class="ghost sm" id="ctForward">Далее</button></div>
 <button class="ghost" id="ctDrafts">Открыть черновики и историю</button></div></div></div>`;
 const q=s=>v.querySelector(s),val=s=>q(s).value;
 q("#ctAutoLang").value=p.language||"ru";q("#ctLang").value=p.language||"ru";q("#ctHours").value=p.hours;q("#ctAutoTheme").value=p.theme;q("#ctMode").value=p.results_mode;q("#ctBT").value=p.button_text;q("#ctBU").value=p.button_url;
 const campaigns=new Map(data.campaigns.map(t=>[t.id,t]));
 let suggestedCTA="";
 function syncCampaign(){
  const kind=val("#ctKind"), format=campaigns.get(kind), offer=kind==="promo"||format?.offer;
  const nextCTA=format?.url||"";
  if(!val("#ctCTA")||val("#ctCTA")===suggestedCTA)q("#ctCTA").value=nextCTA;
  suggestedCTA=nextCTA;
  q("#ctCampaign").hidden=!format;
  q("#ctPromo").hidden=!(offer||format);
  q("#ctCode").closest("label").hidden=!offer;
  q("#ctDates").hidden=!offer;
  q("#ctDeposit").hidden=!(kind==="promo_bonus"||kind==="promo_reminder");
  q("#ctPrize").hidden=kind!=="contest";
  q("#ctHelp").textContent=kind==="copy_guide"?"Введите 2–5 шагов, каждый с новой строки.":offer?"Укажите действующие условия и ссылку на источник.":"Укажите факты, которые должны войти в подпись.";
  q("#ctTitle").closest("label").hidden=kind==="promo_bonus"||kind==="promo_reminder";
 }
 q("#ctKind").onchange=syncCampaign;syncCampaign();
 q("#ctProfit").onclick=q("#ctDrafts").onclick=()=>go("profit");
 let busy=false;async function run(fn){if(busy)return;busy=true;const btn=[...v.querySelectorAll("button")];btn.forEach(b=>b.disabled=true);try{await fn()}catch(e){if(active())toast(e.message)}finally{busy=false;btn.forEach(b=>b.disabled=false)}}
 q("#ctMake").onclick=()=>run(async()=>{
  const kind=val("#ctKind"), format=campaigns.get(kind);
  const body={kind,theme:val("#ctTheme"),language:val("#ctLang")};
  if(format)Object.assign(body,{title:val("#ctTitle"),terms:val("#ctTerms"),button_url:val("#ctCTA")});
  if(kind==="promo"||format?.offer){
   const expires=new Date(val("#ctExpires"));
   if(Number.isNaN(expires.getTime()))return toast("Укажи срок действия");
   Object.assign(body,{code:val("#ctCode"),terms:val("#ctTerms"),source:val("#ctSource"),expires:expires.toISOString()});
  }
  if(kind==="contest")body.prize_pool=val("#ctPool");
  if(kind==="promo_bonus"||kind==="promo_reminder"){
   Object.assign(body,{percent:val("#ctPercent"),minimum:val("#ctMinimum"),cap:val("#ctCap")});
  }
  const r=await api("content_create",body);
  if(r.id&&active())go("profit",{draft:r.id});
 });
 q("#ctSave").onclick=()=>run(async()=>{const r=await api("content_policy",{enabled:q("#ctEnabled").checked,hours:val("#ctHours"),theme:val("#ctAutoTheme"),results_mode:val("#ctMode"),language:val("#ctAutoLang"),button_text:val("#ctBT"),button_url:val("#ctBU")});if(r.ok&&active()){q("#ctState").textContent="Правила сохранены";toast("Сохранено")}});
 const current=data.pagination||{page:0,total:data.deliveries.length,size:20,history:false};
 const pages=Math.max(1,Math.ceil(current.total/current.size));
 function reload(page=current.page,history=current.history){CT_QUEUE={page,history};render()}
 q("#ctQueueOpen").onclick=()=>reload(0,false);
 q("#ctQueueHistory").onclick=()=>reload(0,true);
 q("#ctPages").hidden=pages===1;
 q("#ctPageLabel").textContent=`${current.page+1} из ${pages} · ${current.total} публикаций`;
 q("#ctBack").disabled=current.page===0;q("#ctForward").disabled=current.page>=pages-1;
 q("#ctBack").onclick=()=>reload(current.page-1);
 q("#ctForward").onclick=()=>reload(current.page+1);
 v.querySelectorAll("[data-stop],[data-studio-edit],[data-studio-review]").forEach(b=>b.onclick=()=>run(async()=>{
  const edit=b.dataset.studioEdit,review=b.dataset.studioReview,id=edit||review||b.dataset.stop;
  const prompt=edit?"Снять публикацию с расписания и открыть редактор? Сохранённый текст останется в черновике.":
   review?"Убрать из очереди после проверки доставки в Telegram?":"Отменить запланированную отправку?";
  if(!await ask(prompt))return;
  const r=await api("content_unschedule",{id,reviewed:Boolean(review)});
  if(r.ok&&active()){
   if(edit)go("profit",{draft:id});else{toast("Публикация убрана из очереди");reload()}
  }
 }));

}
