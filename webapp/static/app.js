/* BLACKBOX — Mini App main logic: API client, routing, tabs, sheets, trading, copytrading, support, onboarding. */
(function () {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const TF_SEC = { "3m": 180, "30m": 1800, "2h": 7200, "1d": 86400, "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400 };
  const COIN = { BTC: ["₿", "#f7931a"], ETH: ["Ξ", "#627eea"], SOL: ["◎", "#9945ff"], GRAM: ["◆", "#0098ea"], XRP: ["✕", "#23292f"], DOGE: ["Ð", "#c2a633"], AVAX: ["A", "#e84142"], LINK: ["⬡", "#2a5ada"], ADA: ["₳", "#0033ad"], NEAR: ["N", "#00c08b"], SUI: ["S", "#4da2ff"], APT: ["A", "#2b2b2b"], ARB: ["A", "#28a0f0"], OP: ["O", "#ff0420"], DOT: ["●", "#e6007a"] };

  // ------------------------------------------------------- icon set (monochrome contour, no emoji; DESIGN-SPEC 24-grid)
  const ICON_PATHS = {
    play: '<path d="M8 5v14l11-7z"/>',
    trophy: '<path d="M7 4h10v4a5 5 0 0 1-10 0z"/><path d="M7 6H4v1a3 3 0 0 0 3 3M17 6h3v1a3 3 0 0 1-3 3"/><path d="M12 13v4M9 20h6M10 17h4"/>',
    bank: '<path d="M4 10l8-5 8 5M5 10v8M19 10v8M9 10v8M15 10v8M3 20h18"/>',
    deposit: '<circle cx="12" cy="12" r="8"/><path d="M12 8v6M9 11l3 3 3-3"/>',
    withdraw: '<circle cx="12" cy="12" r="8"/><path d="M12 16V10M9 13l3-3 3 3"/>',
    refresh: '<path d="M20 11a8 8 0 0 0-14-4L4 9M4 4v5h5M4 13a8 8 0 0 0 14 4l2-2M20 20v-5h-5"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/>',
    wallet: '<rect x="3" y="6" width="18" height="13" rx="3"/><path d="M3 10h13a2 2 0 0 1 0 4H3"/><circle cx="16.5" cy="12" r="1"/>',
    bell: '<path d="M6 10a6 6 0 0 1 12 0c0 5 2 6 2 6H4s2-1 2-6M10 20a2 2 0 0 0 4 0"/>',
    sound: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M17 9a4 4 0 0 1 0 6"/>',
    bulb: '<path d="M9 18h6M10 21h4M8 11a4 4 0 1 1 8 0c0 2-2 3-2 5h-4c0-2-2-3-2-5z"/>',
    ruler: '<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M7 7v3M11 7v4M15 7v3M19 7v4"/>',
    shield: '<path d="M12 3l7 3v5c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"/>',
    cap: '<path d="M2 9l10-4 10 4-10 4z"/><path d="M6 11v4c0 1.5 3 3 6 3s6-1.5 6-3v-4"/>',
    gift: '<rect x="4" y="9" width="16" height="11" rx="2"/><path d="M4 13h16M12 9v11M9 9a2.5 2.5 0 1 1 3-3 2.5 2.5 0 1 1 3 3"/>',
    wheel: '<circle cx="12" cy="12" r="8"/><path d="M12 4v16M4 12h16M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    globe: '<circle cx="12" cy="12" r="8"/><path d="M4 12h16M12 4c2.5 2.5 2.5 13 0 16M12 4c-2.5 2.5-2.5 13 0 16"/>',
    check: '<path d="M5 12l4 4 10-10"/>',
    warn: '<path d="M12 4l9 16H3zM12 10v4M12 17h.01"/>',
    stop: '<circle cx="12" cy="12" r="8"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    ban: '<circle cx="12" cy="12" r="8"/><path d="M6 6l12 12"/>',
    pause: '<circle cx="12" cy="12" r="8"/><path d="M10 9v6M14 9v6"/>',
    compass: '<circle cx="12" cy="12" r="8"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
    lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    chat: '<path d="M5 5h14v10H9l-4 4z"/>',
    coin: '<circle cx="12" cy="12" r="8"/><path d="M12 8v8M9.5 9.5h4a1.5 1.5 0 0 1 0 3h-3a1.5 1.5 0 0 0 0 3h4"/>',
    demo: '<rect x="4" y="6" width="16" height="12" rx="2"/><path d="M8 10v4M12 10v4M16 10v4"/>',
    flask: '<path d="M9 3h6M10 3v6l-5 8a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-8V3"/><path d="M7.5 15h9"/>',
  };
  function ic(name) { return `<svg viewBox="0 0 24 24">${ICON_PATHS[name] || ""}</svg>`; }

  // ------------------------------------------------------------------ i18n
  const I18N = {
    en: {
      account: "Account", amount: "Trade amount", expiration: "Expiration", profit: "Profit", history: "History",
      historySub: "Open positions and closed trades", openTrades: "Open trades", closedTrades: "Trade history",
      copy: "Copytrading", copyTab: "Traders", copySub: "Demo practice and public traders.", top20: "Top 20", myTraders: "My traders",
      howHelp: "How can we help?", supportSub: "Describe your question — an operator will reply here", trade: "Trade", support: "Support", modes: "Modes",
    },
  };
  const RU_DEFAULTS = {};
  function applyLang(lang) {
    $$("[data-i18n]").forEach((el) => {
      const k = el.dataset.i18n;
      if (!(k in RU_DEFAULTS)) RU_DEFAULTS[k] = el.textContent;
      el.textContent = lang === "en" && I18N.en[k] ? I18N.en[k] : RU_DEFAULTS[k];
    });
    document.documentElement.lang = lang;
  }

  // ------------------------------------------------------------------ state
  const S = {
    cfg: null, user: null, pair: "BTC/USDT", tf: "1m", tickers: {}, open: [], historyOffset: 0,
    copyTab: "top", histTab: "open", amountPct: false, chart: null, orders: [], history: [], protectionSide: "buy", category: null, product: "futures",
  };

  // ------------------------------------------------------------------ API
  const params = new URLSearchParams(location.search);
  const devUid = params.get("dev_uid") || localStorageGet("dev_uid");
  if (params.get("dev_uid")) localStorageSet("dev_uid", params.get("dev_uid"));
  function localStorageGet(k) { try { return localStorage.getItem(k); } catch (_) { return null; } }
  function localStorageSet(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* private mode */ } }

  async function api(path, opts = {}) {
    const headers = { "Content-Type": "application/json" };
    if (tg && tg.initData) headers["X-Telegram-Init-Data"] = tg.initData;
    else if (devUid) headers["X-Dev-Uid"] = devUid;
    const res = await fetch(path, { method: opts.method || "GET", headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) {
      const d = data && data.detail;
      const msg = Array.isArray(d) ? d.map((x) => x.msg).join("; ") : (d || `Ошибка ${res.status}`);
      throw new Error(msg);
    }
    return data;
  }

  // ------------------------------------------------------------------ UI utils
  let toastTimer;
  function toast(text, kind = "") {
    const t = $("#toast");
    t.textContent = text;
    t.className = "toast " + kind;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), 3200);
    if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred(kind === "err" ? "error" : "success");
  }
  const haptic = (s = "light") => tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(s);
  const selHaptic = () => tg && tg.HapticFeedback && tg.HapticFeedback.selectionChanged();
  const SKELETON = '<div class="skeleton"></div>'.repeat(3);
  const SKELETON_ROWS = '<div class="skeleton row"></div>'.repeat(5);
  function errorBox(e, retry) {
    const msg = /fetch|network/i.test(e && e.message || "") ? "Нет связи с сервером" : (e && e.message) || "Ошибка";
    return `<div class="empty err-state"><p>${esc(msg)}</p><button class="btn ghost" data-retry="${retry}">Повторить</button></div>`;
  }
  function fmtPrice(p) {
    if (p == null) return "—";
    p = Number(p);
    if (p >= 1000) return p.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (p >= 10) return p.toFixed(3);
    if (p >= 1) return p.toFixed(4);
    return p.toFixed(6);
  }
  const money = (v, sign = false) => (sign ? (v >= 0 ? "+" : "-") : v < 0 ? "-" : "") + "$" + Math.abs(Number(v || 0)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtTime = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: tzSafe() }) : "—");
  const fmtDate = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", timeZone: tzSafe() }) : "");
  function tzSafe() { const tz = S.user && S.user.timezone; try { new Date().toLocaleString("en", { timeZone: tz }); return tz; } catch (_) { return undefined; } }
  const base = (pair) => pair.split("/")[0];
  function coinHtml(pair) { const [g, c] = COIN[base(pair)] || ["•", "#555"]; return `<span class="coin" style="background:${c}">${g}</span>`; }
  async function confirmBox(text) {
    if (tg && tg.showConfirm && tg.initData) return new Promise((r) => tg.showConfirm(text, r));
    return window.confirm(text);
  }

  // ------------------------------------------------------------------ sheets
  function openSheet(title, sub, html, onMount) {
    closeMenu();
    $("#sheetTitle").textContent = title;
    $("#sheetSub").textContent = sub || "";
    $("#sheetBody").innerHTML = html;
    $("#sheet").hidden = false;
    $("#scrim").hidden = false;
    $("#sheet").scrollTop = 0;
    if (onMount) onMount($("#sheetBody"));
    if (tg && tg.BackButton) tg.BackButton.show();
  }
  function closeSheet() {
    $("#sheet").hidden = true;
    if ($("#sheet-menu").hidden) $("#scrim").hidden = true;
    if (tg && tg.BackButton) tg.BackButton.hide();
  }
  function openMenu() { closeSheet(); $("#sheet-menu").hidden = false; $("#scrim").hidden = false; document.body.classList.add("menu-open"); $("#menuBtn").innerHTML = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>'; }
  function closeMenu() {
    $("#sheet-menu").hidden = true;
    if ($("#sheet").hidden) $("#scrim").hidden = true;
    document.body.classList.remove("menu-open");
    $("#menuBtn").innerHTML = '<svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></svg>';
  }

  // ------------------------------------------------------------------ routing
  function showTab(tab) {
    if (tab === "menu") { $("#sheet-menu").hidden ? openMenu() : closeMenu(); return; }
    closeMenu(); closeSheet();
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + tab));
    $$("#tabbar button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    $$(".menu-list [data-go]").forEach((li) => li.classList.toggle("on",
      li.dataset.go === tab || (tab === "history" && li.dataset.go === S.histTab)));
    window.scrollTo(0, 0);
    if (tab === "history") loadHistory(true);
    if (tab === "copy") loadCopy();
    if (tab === "support") loadSupport();
    if (tab === "trade") setTimeout(() => S.chart && S.chart._resize(), 30);
  }

  // ------------------------------------------------------------------ header
  function renderHeader() {
    const u = S.user;
    if (!u) return;
    const badge = $("#modeBadge");
    badge.textContent = { demo: "Demo", testnet: "Testnet", mainnet: "Mainnet" }[u.mode];
    badge.className = "badge " + u.mode;
    $(".account-label [data-i18n]").textContent = u.mode === "demo" ? (u.lang === "en" ? "Demo account" : "Демо счёт") : (u.lang === "en" ? "Bybit account" : "Счёт Bybit");
    $("#balance").textContent = u.settings?.hide_balance ? "••••••" : money(u.balance);
    const apiOn = !!(u.api[u.mode] || (u.mode === "demo" && (u.api.mainnet || u.api.testnet)));
    $("#apiDot").classList.toggle("on", apiOn);
    const un = $("#unread");
    un.hidden = !u.unread;
    un.textContent = u.unread > 9 ? "9+" : u.unread;
    $("#feedBadge").hidden = u.feed !== "offline";
    document.documentElement.dataset.theme = u.theme || "dark";
    applyLang(u.lang);
    $(".account-label [data-i18n]").textContent = u.mode === "demo" ? (u.lang === "en" ? "Demo account" : "Демо счёт") : (u.lang === "en" ? "Bybit account" : "Счёт Bybit");
    renderLevelInfo();
  }

  async function refreshUser() {
    try {
      S.user = await api("/api/user");
      renderHeader();
    } catch (e) { console.warn(e); }
  }

  // ------------------------------------------------------------------ trading view
  function currentLevel() {
    const lv = S.cfg.levels.find((l) => l.id === Math.min(S.user.level, S.user.unlocked)) || S.cfg.levels[0];
    return lv;
  }
  function renderLevelInfo() {
    if (!S.cfg || !S.user) return;
    const lv = currentLevel();
    $("#levelInfo").textContent = `${lv.name} · риск ${lv.risk_pct}% · стоп 1,5 ATR · ≤${lv.leverage}x`;
    const lev = $("#leverage");
    const old = Number(lev.value || S.user.settings?.default_leverage || lv.leverage);
    lev.innerHTML = Array.from({ length: lv.leverage }, (_, i) => `<option value="${i + 1}">${i + 1}x</option>`).join("");
    lev.value = Math.min(old, lv.leverage);
    updatePotential();
  }
  // Order-form money is quoted by the server (POST /api/trade/preview): the client never sizes or prices a trade.
  function previewBody(extra) {
    const v = $("#amount").value.trim();
    const custom = $("#customProtection").checked;
    return { pair: S.pair, side: custom ? S.protectionSide || "buy" : "buy", level: currentLevel().id,
      leverage: Number($("#leverage").value) || null,
      ...(S.amountPct ? { amount_pct: v || "0" } : { amount: v || "0" }),
      tp: custom ? $("#takeProfit").value || null : null, sl: custom ? $("#stopLoss").value || null : null, ...extra };
  }
  async function fetchQuote(extra) {
    const seq = (S.quoteSeq = (S.quoteSeq || 0) + 1);
    const q = await api("/api/trade/preview", { method: "POST", body: previewBody(extra) });
    if (seq === S.quoteSeq && !extra) S.quote = q;
    return q;
  }
  function renderQuote() {
    const q = S.quote;
    if (!q) return;
    const pot = $("#potential");
    pot.className = q.ok && Number(q.gain_tp) > 0 ? "up" : "";
    pot.textContent = q.ok ? money(Number(q.gain_tp), true) + " после комиссий" : "—";
    $("#orderRiskNote").textContent = q.ok
      ? `Маржа ${money(Number(q.stake))} · при SL ${money(Number(q.loss_sl), true)} · комиссии ≈ ${money(Number(q.fees_tp))} · доступно ${money(Number(q.available))}. Оценка по текущей цене, точное исполнение — на сервере.`
      : `${q.error || "Не удалось рассчитать сделку"} · доступно ${money(Number(q.available || 0))}`;
  }
  function updatePotential() {
    if (!S.cfg || !S.user) return;
    clearTimeout(S.quoteTimer);
    S.quoteTimer = setTimeout(async () => { try { await fetchQuote(); renderQuote(); } catch (_) { /* keep last quote */ } }, 250);
  }

  function renderPairHeader() {
    const t = S.tickers[S.pair] || {};
    const b = base(S.pair);
    const [g, c] = COIN[b] || ["•", "#555"];
    $("#pairCoin").textContent = g;
    $("#pairCoin").style.background = c;
    $("#pairName").textContent = b;
    const chg = Number(t.percentage || 0);
    $("#pairChg").textContent = (chg >= 0 ? "+" : "") + chg.toFixed(2) + "%";
    $("#pairChg").className = "chg " + (chg >= 0 ? "up" : "down");
    const pp = $("#pairPrice");
    const prev = Number(pp.dataset.v || 0), last = Number(t.last || 0);
    pp.textContent = fmtPrice(t.last);
    if (prev && last && prev !== last) {
      pp.classList.toggle("flash-up", false); pp.classList.toggle("flash-down", false); void pp.offsetWidth;
      pp.classList.add(last > prev ? "flash-up" : "flash-down");
    }
    pp.dataset.v = last;
  }

  let chartToken = 0;
  async function loadCandles(fit = true) {
    const token = ++chartToken;
    const pair = S.pair, tf = S.tf;
    if (fit && S.chart.clear) S.chart.clear(); // drop stale pair/axis while the new series loads
    try {
      const d = await api(`/api/candles?pair=${encodeURIComponent(pair)}&tf=${tf}&limit=500`);
      if (token !== chartToken) return; // a newer pair/timeframe switch superseded this load
      S.chart.setData(d.candles);
      if (fit) S.chart.fit();
      S.chart.setPositions(S.open.filter((t) => t.pair === S.pair));
      await loadOrders();
      if (S.user) { S.user.feed = d.feed; $("#feedBadge").hidden = d.feed !== "offline"; }
    } catch (e) {
      if (token === chartToken) toast(e.message, "err");
    }
  }

  async function loadOlderCandles(oldestTime) {
    const pair = S.pair, tf = S.tf;
    try {
      const d = await api(`/api/candles?pair=${encodeURIComponent(pair)}&tf=${tf}&limit=300&before=${oldestTime}`);
      if (pair !== S.pair || tf !== S.tf || !S.chart.prependHistory) return;
      S.chart.prependHistory(d.candles);
    } catch (_) { /* history page is best-effort */ }
  }

  async function pollTickers() {
    try {
      const d = await api("/api/tickers");
      S.tickers = d.tickers;
      if (d.pairs?.length) {
        S.cfg.pairs = d.pairs;
        if (!d.pairs.includes(S.pair)) {
          const next = S.pair === "TON/USDT" && d.pairs.includes("GRAM/USDT") ? "GRAM/USDT" : d.pairs[0];
          S.pair = next; localStorageSet("pair", next); await loadCandles();
        }
      }
      renderPairHeader();
      const t = S.tickers[S.pair];
      if (t && t.last) S.chart.tick(Number(t.last), TF_SEC[S.tf]);
      if (S.user && S.user.feed !== d.feed) { S.user.feed = d.feed; $("#feedBadge").hidden = d.feed !== "offline"; }
    } catch (_) { /* transient */ }
  }

  async function pollOpen() {
    try {
      const d = await api("/api/trades/open");
      const before = new Set(S.open.map((t) => t.id));
      const closedNow = [...before].filter((id) => !d.trades.find((t) => t.id === id));
      S.open = d.trades;
      S.openTotals = { upnl_total: d.upnl_total, margin_total: d.margin_total };
      S.chart.setPositions(S.open.filter((t) => t.pair === S.pair));
      renderPositionBadge();
      if (closedNow.length) { refreshUser(); if (S.histTab && $("#view-history").classList.contains("active")) loadHistory(true); }
      else if ($("#view-history").classList.contains("active") && S.histTab === "open") renderOpenList();
    } catch (_) { /* ignore */ }
  }

  function renderPositionBadge() {
    const mine = S.open.filter((t) => t.pair === S.pair);
    const el = $("#positionBadge");
    if (!mine.length) { el.hidden = true; return; }
    const t = mine[0];
    const pnl = t.upnl == null ? null : Number(t.upnl);
    const left = Math.max(0, Math.round((t.expires_at || 0) - Date.now() / 1000));
    el.hidden = false;
    el.innerHTML = `${t.side === "buy" ? "▲ BUY" : "▼ SELL"} · <b class="${pnl > 0 ? "up" : pnl < 0 ? "down" : ""}">${pnl == null ? "—" : money(pnl, true)}</b> · ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` + (mine.length > 1 ? ` · +${mine.length - 1}` : "");
  }

  async function placeTrade(side) {
    let amount = Number($("#amount").value) || 0;
    if (S.amountPct) {  // the server converts % of free balance into a stake
      try { const q = await fetchQuote({ side }); if (!q.ok) return toast(q.error, "err"); amount = Number(q.stake); } catch (e) { return toast(e.message, "err"); }
    }
    if (!amount || amount <= 0) return toast("Введите сумму сделки", "err");
    const u = S.user;
    if (u.mode !== "demo" || u.settings?.confirm_orders !== false) {
      const ok = await confirmBox(`Подтвердить ${side.toUpperCase()} ${S.pair}, ${u.mode.toUpperCase()}, маржа ${money(amount)}?`);
      if (!ok) return;
    }
    if ($("#customProtection").checked && S.protectionSide !== side) return toast("TP/SL заданы для другого направления. Выберите BUY или SELL в настройках защиты", "err");
    haptic("light");
    const btns = [$("#buyBtn"), $("#sellBtn")];
    const btn = side === "buy" ? btns[0] : btns[1];
    const label = btn.innerHTML;
    btn.innerHTML = '<span class="spinner"></span>';
    btns.forEach((b) => (b.disabled = true));
    try {
      const d = await api("/api/trade", { method: "POST", body: { pair: S.pair, side, amount: String(amount), expiration: $("#expiration").value,
        leverage: Number($("#leverage").value), order_type: $("#orderType").value,
        trigger_price: $("#orderType").value !== "market" ? $("#triggerPrice").value || null : null,
        tp: $("#customProtection").checked ? $("#takeProfit").value || null : null,
        sl: $("#customProtection").checked ? $("#stopLoss").value || null : null } });
      S.user = d.user;
      renderHeader();
      toast(d.order ? `Заявка #${d.order.id} создана; ожидаем цену` : `${side === "buy" ? "▲ BUY" : "▼ SELL"} ${S.pair} открыта @ ${fmtPrice(d.trade.entry)}`, "good");
      await loadOrders();
      await pollOpen();
    } catch (e) { toast(e.message, "err"); }
    finally { btn.innerHTML = label; btns.forEach((b) => (b.disabled = false)); }
  }

  // ------------------------------------------------------------------ history
  function tradeCard(t, open) {
    const pnl = Number((open ? t.upnl : t.pnl) || 0);
    const pct = Number((open ? t.upnl_pct : t.pnl_pct) || 0);
    const rMul = open ? t.upnl_r : t.r_multiple;
    const dir = t.side === "buy" ? '<span class="dir up">↗ ВВЕРХ</span>' : '<span class="dir down">↘ ВНИЗ</span>';
    const src = { manual: "ручная", auto: "автобот", copy: "копия", synthetic: "синтетика", training: "учебное демо" }[t.source] || t.source;
    const reason = { tp: "TP", sl: "SL", expiry: "экспирация", manual: "вручную", stop: "стоп", exchange: "биржа", error: "ошибка" }[t.close_reason] || "";
    let extra = "";
    if (open) {
      const total = (t.expires_at - t.opened_at) || 1;
      const left = Math.max(0, t.expires_at - Date.now() / 1000);
      extra = `<div class="progress"><i style="width:${100 - left / total * 100}%"></i></div>`;
    }
    return `<div class="card trade-card">
      <div class="tc-top">${coinHtml(t.pair)}<b>${esc(t.pair)}</b><span class="src">${src} · ${t.mode.toUpperCase()}</span>${dir}</div>
      <div class="tc-mid"><div><small>Маржа · ${t.leverage}x</small><b>${money(t.stake)}</b></div>
        <div><small>${open ? "Net PnL ≈" : "Net PnL"}</small><b class="${pnl >= 0 ? "up" : "down"}">${money(pnl, true)}</b>${rMul != null ? `<small>${Number(rMul).toFixed(2)}R${t.be_moved ? " · BE" : ""}${t.parent_id ? " · пирамида" : ""}</small>` : ""}<span class="pct ${pnl >= 0 ? "up" : "down"}">${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%</span></div>
        ${open ? `<div class="position-actions"><button class="btn ghost" data-protect="${t.id}">TP / SL</button><button class="btn red close-btn" data-close="${t.id}">Закрыть</button></div>` : ""}</div>
      <div class="tc-bot"><div>Вход<b>${fmtPrice(t.entry)}</b></div><div>${open ? "TP / SL" : "Выход"}<b>${open ? fmtPrice(t.tp) + " / " + fmtPrice(t.sl) : fmtPrice(t.exit_price)}</b></div>
        <div>${open ? "Открыта" : "Закрыта"}<b>${open ? fmtTime(t.opened_at) : fmtDate(t.closed_at) + " " + fmtTime(t.closed_at)}${!open && reason ? " · " + reason : ""}</b></div></div>${extra}
      <details class="trade-details"><summary>Детали сделки #${t.id}</summary><div class="detail-grid">
        <div>Объём<b>${Number(t.qty).toPrecision(6)} ${base(t.pair)}</b></div><div>Номинал<b>${t.notional != null ? money(Number(t.notional)) : "—"}</b></div>
        <div>Take Profit<b>${fmtPrice(t.tp)}</b></div><div>Stop Loss<b>${fmtPrice(t.sl)}</b></div>
        <div>Открыта<b>${fmtDate(t.opened_at)} ${fmtTime(t.opened_at)}</b></div><div>${open ? "Экспирация" : "Закрыта"}<b>${fmtDate(open ? t.expires_at : t.closed_at)} ${fmtTime(open ? t.expires_at : t.closed_at)}</b></div>
        <div>Комиссии (оценка)<b>${money(Number(t.fees_estimate || 0))}</b></div><div>Риск при входе<b>${money(t.risk_usd || 0)}</b></div>
        ${t.leader_id ? `<div>Копия трейдера<b>#${t.leader_id}</b></div>` : ""}</div>
        ${t.synthetic ? '<p class="muted">Синтетический учебный пример. Это не результат реальной торговли.</p>' : ""}
        <button class="btn ghost" data-chart="${esc(t.pair)}">На график ${esc(t.pair)}</button></details>
    </div>`;
  }

  function renderOpenList() {
    const list = $("#historyList");
    const trades = S.open.filter((t) => (!$("#historyPair").value || t.pair === $("#historyPair").value) && (!$("#historySource").value || t.source === $("#historySource").value));
    if (!trades.length) {
      list.innerHTML = `<div class="empty"><i class="mascot-mini point"></i>У вас нет открытых позиций<button class="btn accent" id="toChart">Открыть график</button></div>`;
      $("#toChart").onclick = () => showTab("trade");
      return;
    }
    const filtered = trades.length !== S.open.length;  // totals come from the server for the unfiltered list only
    const pnl = Number(S.openTotals?.upnl_total || 0);
    $("#historyStats").innerHTML = `<div><small>Позиций</small><b>${trades.length}</b></div><div><small>Маржа</small><b>${filtered ? "—" : money(Number(S.openTotals?.margin_total || 0))}</b></div><div><small>Плавающий net PnL ≈</small><b class="${pnl > 0 ? "up" : pnl < 0 ? "down" : ""}">${filtered ? "—" : money(pnl, true)}</b></div>`;
    list.innerHTML = trades.map((t) => tradeCard(t, true)).join("");
  }

  async function loadHistory(reset) {
    $$("#historyTabs button").forEach((b) => b.classList.toggle("on", b.dataset.h === S.histTab));
    $("#historyMode").disabled = S.histTab !== "closed";
    if (S.histTab !== "closed") $("#historyMode").value = "";
    if (S.histTab === "orders") { await loadOrders(); renderOrders(); return; }
    if (S.histTab === "open") {
      $("#moreHistory").hidden = true;
      $("#historyStats").innerHTML = "";
      await pollOpen();
      renderOpenList();
      return;
    }
    if (reset) S.historyOffset = 0;
    const list = $("#historyList");
    if (reset) list.innerHTML = SKELETON;
    try {
      const d = await api(`/api/trades/history?limit=20&offset=${S.historyOffset}&${historyQuery()}`);
      S.history = reset ? d.trades : S.history.concat(d.trades);
      const st = d.stats;
      $("#historyStats").innerHTML = `<div><small>Сделок</small><b>${st.trades}</b></div><div><small>Винрейт</small><b>${st.winrate}%</b></div><div><small>PnL</small><b class="${st.pnl >= 0 ? "up" : "down"}">${money(st.pnl, true)}</b></div>`;
      const html = d.trades.map((t) => tradeCard(t, false)).join("");
      if (reset) list.innerHTML = html || '<div class="empty">История сделок пуста</div>';
      else list.insertAdjacentHTML("beforeend", html);
      S.historyOffset += d.trades.length;
      $("#moreHistory").hidden = !d.has_more;
    } catch (e) { list.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }

  async function closeTrade(id) {
    const ok = await confirmBox("Закрыть позицию по рынку?");
    if (!ok) return;
    try {
      const d = await api(`/api/trade/${id}/close`, { method: "POST" });
      S.user = d.user;
      renderHeader();
      toast(`Позиция закрыта: ${money(d.trade.pnl, true)}`, d.trade.pnl >= 0 ? "good" : "err");
      await pollOpen();
      renderOpenList();
    } catch (e) { toast(e.message, "err"); }
  }

  // ------------------------------------------------------------------ copytrading
  const COPY_IC = '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>';
  const CHECK_IC = '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  function leaderRow(r) {
    const initials = esc((r.name || "?").replace(/^AI /, "").slice(0, 2).toUpperCase());
    const badge = { AI: '<span class="lb ai">AI</span>', Diamond: '<span class="lb diamond">Diamond</span>', Demo: '<span class="lb demo">Демо</span>' }[r.badge] || '<span class="lb">Pro</span>';
    const rank = r.rank ? `<span class="rank r${r.rank}">${r.rank}</span>` : '<span class="rank">•</span>';
    const locked = r.demo_only && S.user && S.user.mode !== "demo";
    const btn = r.is_me ? '<span class="muted">это вы</span>'
      : `<div class="copy-col"><button class="copy-btn ${r.following ? "on" : ""} ${locked ? "locked" : ""}" data-follow="${r.id}" data-on="${r.following ? 1 : 0}" data-demo="${r.demo_only ? 1 : 0}" aria-label="${r.following ? "Копирую" : "Копировать"}">${r.following ? CHECK_IC : COPY_IC}</button><small>${locked ? "только демо" : r.following ? "копирую" : "копировать"}</small></div>`;
    const av = r.avatar ? `style="background-image:url('/static/img/avatar-${String(r.avatar).padStart(2, "0")}.webp')"` : "";
    return `<div class="leader" data-id="${r.id}" role="button" tabindex="0">${rank}<div class="avatar ${r.avatar ? "img" : ""}" ${av}>${initials}</div>
      <div class="ld-main"><div class="nm"><span>${esc(r.name)}</span>${badge}</div>
      <div class="meta">${r.trades ? `Сделок ${r.trades} · Винрейт ${r.winrate}% · Макс. вин ${money(r.best)}${r.synthetic ? " · синтетическая история" : ""}` : "Нет закрытых сделок за период"}</div></div>
      <div class="ld-pnl"><b class="${r.pnl > 0 ? "up" : r.pnl < 0 ? "down" : ""}">${r.trades ? money(r.pnl, true) : "—"}</b><small>${r.followers ? "копируют " + r.followers : "PnL"}</small></div>${btn}</div>`;
  }
  // Trader card: every number comes from the trader's closed trades (GET /api/copytrade/{id}).
  function curveSvg(curve) {
    if (!curve.length) return '<div class="tr-curve empty-curve">Нет закрытых сделок за период</div>';
    const pts = [{ cum: 0 }, ...curve];
    const vals = pts.map((p) => p.cum), lo = Math.min(...vals, 0), hi = Math.max(...vals, 0), span = hi - lo || 1;
    const W = 320, H = 96, step = W / (pts.length - 1 || 1);
    const xy = pts.map((p, i) => `${(i * step).toFixed(1)},${(H - 6 - ((p.cum - lo) / span) * (H - 12)).toFixed(1)}`);
    const zero = (H - 6 - ((0 - lo) / span) * (H - 12)).toFixed(1);
    const last = vals[vals.length - 1];
    return `<svg class="tr-curve ${last >= 0 ? "up" : "down"}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-label="Накопленный PnL по дням">
      <line x1="0" x2="${W}" y1="${zero}" y2="${zero}" class="zero"/>
      <polyline points="${xy.join(" ")}"/></svg>`;
  }
  async function openTrader(id) {
    const period = $("#copyPeriod").value === "24h" ? "30d" : $("#copyPeriod").value;
    openSheet("Трейдер", "", '<div class="spinner"></div>');
    let r;
    try { r = await api(`/api/copytrade/${id}?period=${period}`); }
    catch (e) { $("#sheetBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    const pname = { "24h": "24 часа", "7d": "7 дней", "30d": "30 дней" }[r.period] || r.period;
    const locked = r.demo_only && S.user && S.user.mode !== "demo";
    const av = r.avatar ? `style="background-image:url('/static/img/avatar-${String(r.avatar).padStart(2, "0")}.webp')"` : "";
    const badge = { AI: '<span class="lb ai">AI</span>', Diamond: '<span class="lb diamond">Diamond</span>', Demo: '<span class="lb demo">Демо</span>' }[r.badge] || '<span class="lb">Pro</span>';
    const note = r.synthetic
      ? '<p class="tr-note">Учебный демо-профиль. История синтетическая: сделки сгенерированы для обучения, в плюс и в минус, а не исполнены на рынке. Новые позиции открываются по текущей цене. Копировать можно только на демо-счёте.</p>'
      : r.badge === "AI" ? '<p class="tr-note">Системная стратегия BLACKBOX на демо-счёте. Статистика по её закрытым сделкам.</p>' : "";
    const stat = (k, v, cls = "") => `<div class="tr-stat"><small>${k}</small><b class="${cls}">${v}</b></div>`;
    const rows = r.recent.map((t) => `<div class="tr-row"><span class="side ${t.side === "buy" ? "up" : "down"}">${t.side === "buy" ? "▲" : "▼"}</span>
      <span class="tr-pair">${esc(t.pair)}<small>${new Date(t.closed_at * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })} · ×${t.leverage}</small></span>
      <b class="${t.pnl >= 0 ? "up" : "down"}">${money(t.pnl, true)}</b></div>`).join("") || '<div class="empty">Сделок за период нет</div>';
    const action = r.is_me ? "" : `<button class="btn ${r.following ? "ghost" : "accent"} block" id="trFollow" data-follow="${r.id}" data-on="${r.following ? 1 : 0}" data-demo="${r.demo_only ? 1 : 0}" ${locked ? "disabled" : ""}>${locked ? "Только на демо-счёте" : r.following ? "Остановить копирование" : "Копировать"}</button>`;
    $("#sheetTitle").textContent = r.name;
    $("#sheetSub").textContent = `За ${pname} · копируют ${r.followers}`;
    $("#sheetBody").innerHTML = `<div class="tr-head"><div class="avatar ${r.avatar ? "img" : ""}" ${av}>${esc(r.name.slice(0, 2).toUpperCase())}</div>
        <div><div class="nm">${badge}</div><div class="tr-pnl ${r.pnl >= 0 ? "up" : "down"}">${money(r.pnl, true)}</div><small class="muted">PnL за ${pname}</small></div></div>
      ${curveSvg(r.curve)}
      <div class="tr-stats">${stat("Сделок", r.trades)}${stat("Винрейт", r.winrate + "%")}${stat("В плюс / в минус", `${r.wins} / ${r.trades - r.wins}`)}
        ${stat("Лучшая", money(r.best, true), "up")}${stat("Худшая", money(r.worst, true), r.worst < 0 ? "down" : "")}${stat("Копируют", r.followers)}</div>
      ${note}<h4 class="tr-h">Последние сделки</h4><div class="tr-list">${rows}</div>${action}`;
    const b = $("#trFollow");
    if (b) b.onclick = async () => { await toggleFollow(b); closeSheet(); };
  }
  let copyTimer;
  async function loadCopy() {
    $$("#copyTabs button").forEach((b) => b.classList.toggle("on", b.dataset.c === S.copyTab));
    $("#publicToggle").checked = !!(S.user && S.user.public_profile);
    const list = $("#copyList");
    list.innerHTML = SKELETON_ROWS;
    try {
      if (S.copyTab === "top") {
        const d = await api(`/api/copytrade?period=${$("#copyPeriod").value}&search=${encodeURIComponent($("#copySearch").value)}`);
        $("#myCount").textContent = d.following_count;
        list.innerHTML = d.leaders.map(leaderRow).join("") || '<div class="empty">Трейдеры не найдены</div>';
      } else {
        const d = await api("/api/copytrade/mine");
        $("#myCount").textContent = d.leaders.length;
        list.innerHTML = d.leaders.map(leaderRow).join("") || '<div class="empty"><i class="mascot-mini wave"></i>Вы пока никого не копируете.<br>Откройте «Топ 20» и нажмите «Копировать».</div>';
      }
    } catch (e) { list.innerHTML = errorBox(e, "copy"); }
  }
  async function toggleFollow(btn) {
    const id = btn.dataset.follow;
    const on = btn.dataset.on === "1";
    if (!on && btn.dataset.demo === "1" && S.user && S.user.mode !== "demo") {
      return toast("Это демо-профиль: копировать его можно только на демо-счёте", "err");
    }
    if (!on) {
      const ok = await confirmBox("Новые сделки трейдера будут повторяться на вашем активном счёте с вашим уровнем риска. 1 Orbis за сделку. Каждая сделка попадёт в ваш журнал, прибыльная или нет. Продолжить?");
      if (!ok) return;
    }
    btn.disabled = true; const label = btn.innerHTML; btn.innerHTML = '<span class="spinner"></span>';
    try {
      const d = await api(`/api/copytrade/${id}/follow`, { method: on ? "DELETE" : "POST" });
      toast(on ? "Копирование остановлено" : d.warning ? `Подписка сохранена. Вход отложен: ${d.warning}` : d.trade ? `Копия открыта: ${d.trade.pair} ${d.trade.side.toUpperCase()}` : d.message, d.warning ? "err" : "good");
      await Promise.all([loadCopy(), pollOpen(), refreshUser()]);
    } catch (e) { toast(e.message, "err"); }
    finally { btn.disabled = false; btn.innerHTML = label; }
  }

  // ------------------------------------------------------------------ support
  const FAQ = [
    ["Что такое Orbis?", "Orbis — внутренняя единица BLACKBOX: 1 Orbis = 1 цикл автотрейда (скан рынка + сделка с TP/SL). Нет сетапа — Orbis возвращается. Копирование одной сделки — тоже 1 Orbis. Orbis выдаются при регистрации, в Колесе Фортуны, за друзей, за новые уровни и продаются пакетами за Telegram Stars. Orbis — не деньги и не криптовалюта: их нельзя вывести, продать или обменять."],
    ["Мои деньги в безопасности?", "Платформа некастодиальная: средства всегда на вашем счёте Bybit. API-ключи хранятся зашифрованными (Fernet/AES). Ключ с правом Withdraw платформа не примет."],
    ["Как подключить Bybit?", "Bybit → API → Создать ключ → Единый торговый аккаунт: чтение и запись + группа Wallet, БЕЗ вывода средств (Withdraw). Затем «Кошелёк и API» → вставьте ключ и секрет → «Проверить и сохранить»."],
    ["Как пополнить счёт?", "В «Кошелёк и API» выберите сеть USDT — платформа получит ваш личный адрес депозита на Bybit и покажет QR. Перевод по сети приходит в кошелёк Funding; после зачисления нажмите «Зачислить депозит (Funding → торговый счёт)» — средства перейдут в Unified Trading, откуда торгует бот. Нужна группа прав Wallet (без Withdraw)."],
    ["Как выводить средства?", "Вывод выполняется на самой бирже Bybit (Активы → Вывести). У платформы нет права вывода."],
    ["Используется ли Мартингейл?", "Нет. Мартингейл — главный путь к сливу депозита. Каждая сделка рискует 0,5–1% депозита и защищена биржевым стопом, объём после убытка не растёт. Вместо догонов — опциональный пирамидинг: добавление только к прибыльной позиции после переноса стопа в безубыток."],
    ["Какая защита депозита?", "Стоп 1,5 ATR, тейк от 2R, безубыток на +1R, плечо не выше 5x, изолированная маржа, общий открытый риск ≤5%, коррелированные пары считаются одной ставкой, дневной стоп −3%, риск ×0,5 при просадке −10% и kill switch при −20% от пика. При экстремальной волатильности новые входы запрещены."],
    ["Какой доход ожидать?", "Гарантий нет. Даже при этих правилах реалистичная максимальная просадка — около 8–15%. Начните с DEMO или TESTNET и оценивайте результат на длинной дистанции."],
    ["Риски", "Торговля с плечом несёт высокий риск. Результаты на демо-счёте не гарантируют прибыль на реальном."],
  ];
  async function loadSupport() {
    $("#faqList").innerHTML = FAQ.map(([q, a]) => `<details><summary>${esc(q)}</summary><p>${esc(a)}</p></details>`).join("");
    try {
      const d = await api("/api/support");
      const on = $("#supportOnline");
      on.textContent = d.online ? "● Онлайн" : "● Ответим в течение дня";
      on.classList.toggle("off", !d.online);
      renderChat(d.messages);
    } catch (e) { $("#supportChat").innerHTML = `<div class="muted">${esc(e.message)}</div>`; }
  }
  function renderChat(msgs) {
    const chat = $("#supportChat");
    const greeting = `<div class="msg support">Здравствуйте! Опишите вопрос — оператор ответит здесь и в чате с ботом.<small>BLACKBOX</small></div>`;
    chat.innerHTML = greeting + msgs.map((m) => `<div class="msg ${m.sender}">${m.category ? `<b>${esc(m.category)}</b>\n` : ""}${esc(m.text)}<small>${fmtDate(m.created_at)} ${fmtTime(m.created_at)}</small></div>`).join("");
    chat.scrollTop = chat.scrollHeight;
  }

  // ------------------------------------------------------------------ sheets: pair / tf / indicators / ai
  function pairSheet() {
    const rows = S.cfg.pairs.map((p) => {
      const t = S.tickers[p] || {};
      const chg = Number(t.percentage || 0);
      return `<div class="pair-item ${p === S.pair ? "on" : ""}" data-pair="${p}">${coinHtml(p)}<div><b>${base(p)}</b><span class="muted">/USDT</span></div>
        <div class="pv"><b>${fmtPrice(t.last)}</b><small class="${chg >= 0 ? "up" : "down"}">${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%</small></div></div>`;
    }).join("");
    openSheet("Активы", `${S.cfg.pairs.length} доступных контрактов Bybit USDT`, `<div class="pair-list">${rows}</div>`, (b) => {
      b.onclick = (e) => {
        const it = e.target.closest("[data-pair]");
        if (!it) return;
        S.pair = it.dataset.pair;
        localStorageSet("pair", S.pair);
        closeSheet();
        renderPairHeader();
        loadCandles();
        renderPositionBadge();
      };
    });
  }
  function tfSheet() {
    const html = `<div class="opt-grid">${S.cfg.timeframes.map((t) => `<button class="opt ${t === S.tf ? "on" : ""}" data-tf="${t}">${t}</button>`).join("")}</div>`;
    openSheet("Таймфрейм", "Интервал одной свечи на графике", html, (b) => {
      b.onclick = (e) => {
        const it = e.target.closest("[data-tf]");
        if (!it) return;
        S.tf = it.dataset.tf;
        $("#tfBtn").textContent = S.tf;
        closeSheet();
        loadCandles();
      };
    });
  }
  function renderIndChips() {
    const on = Object.entries(S.chart.indicators).filter(([, v]) => v).map(([k]) => k.toUpperCase());
    $("#indChips").innerHTML = on.map((k) => `<span>${k}</span>`).join("");
    $("#indBtn").classList.toggle("active", on.length > 0);
  }
  function indSheet() {
    const items = [["ma50", "MA50", "Скользящая средняя 50 периодов"], ["ma200", "MA200", "Скользящая средняя 200 периодов"], ["rsi", "RSI (14)", "Индекс относительной силы, зоны 30/70"], ["ema20", "EMA 20", "Экспоненциальная средняя"], ["bb", "Bollinger Bands", "20 периодов, 2 стандартных отклонения"], ["volume", "Объём", "Объём торгов по свечам"], ["macd", "MACD 12/26/9", "Линии и гистограмма в отдельной панели"]];
    const html = items.map(([k, n, d]) => `<label class="switch-row row-item"><span><b>${n}</b><br><small class="muted">${d}</small></span><input type="checkbox" data-ind="${k}" ${S.chart.indicators[k] ? "checked" : ""}><i class="switch"></i></label>`).join("");
    openSheet("Индикаторы", "Наложение на график", html, (b) => {
      b.onchange = (e) => {
        const k = e.target.dataset.ind;
        if (!k) return;
        S.chart.toggleIndicator(k);
        renderIndChips(); saveChart();
      };
    });
  }
  async function aiSheet() {
    const u = S.user, lv = currentLevel();
    openSheet("AI Trading", `Сканирование ${S.cfg.pairs.length} доступных контрактов`, `
      <div class="card"><b>${esc(lv.name)} · ${u.mode.toUpperCase()}</b>
        <div class="kv"><span>Циклов</span><b>${lv.cycles} · по 1 Orbis</b></div>
        <div class="kv"><span>Риск / плечо</span><b>${lv.risk_pct}% · до ${lv.leverage}x</b></div>
        <div class="kv"><span>Длительность позиции</span><b>${u.mode === "demo" && u.demo_progress < 5 ? "8 с · учебное демо" : "от 4h · сигнал 1h"}</b></div>
        <div class="kv"><span>Доступно Orbis</span><b>${u.mints}</b></div>
        <div id="aiProgress" aria-live="polite">${u.running ? "Получаю прогресс…" : "Готово к запуску"}</div>
        <button class="btn accent wide" id="startAuto" ${u.running ? "disabled" : ""}>Запустить ${u.mode.toUpperCase()}</button>
        <button class="btn red wide" id="stopAuto" ${u.running ? "" : "hidden"}>Остановить сессию</button>
        <button class="btn ghost wide" data-open="levels">Сменить стратегию</button></div>
      <button class="btn ghost wide" id="aiQuality">Качество стратегии и причины остановки</button><div class="card" id="aiSignal"><span class="spinner"></span> Анализ доступного рынка…</div>`);
    $("#startAuto").onclick = startAutotrade;
    $("#aiQuality").onclick = performanceSheet;
    $("#stopAuto").onclick = async () => { try { await api("/api/autotrade/stop", { method: "POST" }); toast("Запрошена остановка; позиция закрывается"); } catch (e) { toast(e.message, "err"); } };
    pollSession();
    try {
      const pair = S.cfg.pairs.includes(S.pair) ? S.pair : S.cfg.pairs[0];
      const sig = await api(`/api/signal?pair=${encodeURIComponent(pair)}`);
      if (!$("#aiSignal")) return;
      $("#aiSignal").innerHTML = `<b>${esc(sig.pair)} · ${sig.direction.toUpperCase()} · ${sig.score}/100</b>
        <div class="kv"><span>RSI · режим</span><b>${sig.rsi} · ${esc(sig.regime)}</b></div>
        <div class="kv"><span>MACD</span><b>${esc(sig.macd_state)}</b></div>
        <p>${esc(sig.reason)}</p><small>${sig.source === "offline" ? "Синтетические котировки · только DEMO" : "Котировки Bybit"}</small>`;
    } catch (e) { if ($("#aiSignal")) $("#aiSignal").innerHTML = `<p class="muted">Предпросмотр сигнала недоступен: ${esc(e.message)}. Сессия самостоятельно проверит доступные пары.</p>`; }
  }
  async function pollSession() {
    if (!$("#aiProgress") || $("#sheet").hidden) return;
    try {
      const p = await api("/api/autotrade/progress");
      if (!$("#aiProgress")) return;
      if (p.running) {
        const names = ["Рынок", "Сигнал и риск", "Открытие", "Контроль TP/SL", "Результат"];
        $("#aiProgress").innerHTML = `<b>Цикл ${p.cycle}/${p.total}</b><div class="progress"><i style="width:${Math.round(((p.cycle - 1) + (p.step - 1) / 5) / p.total * 100)}%"></i></div>` + names.map((n, i) => `<div>${i + 1 < p.step ? "✅" : i + 1 === p.step ? "⏳" : "○"} ${n}</div>`).join("") + `<p>${esc(p.detail)}</p><small>Обновлено ${fmtTime(p.updated_at)}</small>`;
      } else { $("#aiProgress").textContent = "Сессия не запущена. Результаты завершённых сделок доступны в истории."; }
      $("#startAuto").disabled = !!p.running; $("#stopAuto").hidden = !p.running;
    } catch (_) { if ($("#aiProgress")) $("#aiProgress").textContent = "Обновление задерживается; повторяю соединение…"; }
  }
  async function startAutotrade() {
    const btn = $("#startAuto"); btn.disabled = true; btn.textContent = "Запускаю…";
    try {
      const d = await api("/api/autotrade/start", { method: "POST" });
      toast(d.message, "good");
      setTimeout(pollSession, 700);
    } catch (e) { toast(e.message, "err"); btn.disabled = false; }
    finally { if ($("#startAuto")) $("#startAuto").textContent = "Запустить " + S.user.mode.toUpperCase(); }
  }

  // ------------------------------------------------------------------ wallet / API / deposit
  function walletSheet() {
    const u = S.user;
    const modeOpt = (m, title, sub) => `<button class="opt ${u.mode === m ? "on" : ""}" data-mode="${m}">${title}<small>${sub}</small></button>`;
    const keyBlock = (m) => {
      const k = u.api[m];
      return k ? `<div class="ok">${ic('check')} Ключ ${m.toUpperCase()} подключён: <b>${esc(k.key)}</b>${k.info && k.info.uid ? " · UID " + esc(k.info.uid) : ""}</div>
          <button class="btn ghost wide" data-delkey="${m}">Отключить ключ ${m.toUpperCase()}</button>` : "";
    };
    const html = `
      <div class="mascot"><div class="mascot-face img" role="img" aria-label="Штурман"></div><div class="bubble"><b class="t">ШТУРМАН</b>Это пополнение и подключение биржи. Деньги зачисляются <b>на твой личный счёт Bybit</b> — вывод и контроль только у тебя.</div></div>
      <div class="label">Режим счёта</div>
      <div class="opt-grid">${modeOpt("demo", "Demo", "$10,000")}${modeOpt("testnet", "Bybit Testnet", u.api.testnet ? "подключён" : "нужен ключ")}${modeOpt("mainnet", "Bybit Real", u.api.mainnet ? "подключён" : "нужен ключ")}</div>
      ${u.mode === "demo" ? `<button class="btn ghost wide" id="resetDemo">↺ Сбросить демо-баланс до $10,000</button>` : ""}
      <div class="label">Подключение API Bybit</div>
      <div class="seg-tabs" id="keyMode"><button class="on" data-km="mainnet">Mainnet</button><button data-km="testnet">Testnet</button></div>
      <div id="keyState">${keyBlock("mainnet")}</div>
      <input class="input" id="apiKey" placeholder="API Key" autocomplete="off" spellcheck="false">
      <input class="input" id="apiSecret" placeholder="API Secret" type="password" autocomplete="off" spellcheck="false" style="margin-top:8px">
      <div class="warn">${ic('warn')} Права ключа: <b>Единый торговый аккаунт — Чтение и запись</b> + группа <b>Wallet</b> (для адреса депозита и перевода Funding→Unified). Право <b>Withdraw (вывод)</b> отключено — ключ с выводом не принимается.</div>
      <button class="btn accent wide" id="saveKeys">Проверить и сохранить</button>
      <div class="label">Пополнить счёт криптовалютой (Bybit)</div>
      <div class="opt-grid" id="nets">${S.cfg.networks.map((n, i) => `<button class="opt ${i === 0 ? "on" : ""}" data-net="${n.id}">${esc(n.label.replace("USDT ", ""))}</button>`).join("")}</div>
      <div id="depositBox"><p class="muted" style="font-size:13px">Подключите ключ Mainnet (или Testnet), затем нажмите «Получить адрес».</p></div>
      <button class="btn ghost wide" id="getAddr">${ic('bank')} Получить адрес депозита</button>
      <div id="fundingBox"></div>
      <button class="btn ghost wide" id="syncDeposit">${ic('deposit')} Зачислить депозит (Funding → торговый счёт)</button>
      <button class="btn ghost wide" id="refreshBal">${ic('refresh')} Обновить баланс с биржи</button>
      <p class="muted" style="font-size:12px;margin-top:8px">Пополнение по сети приходит в кошелёк <b>Funding</b> на Bybit. Кнопка выше переводит его в <b>Unified Trading</b>, откуда бот торгует.</p>`;
    openSheet("Кошелёк и API", "Demo · Bybit Testnet · Bybit Mainnet", html, (b) => {
      let keyMode = "mainnet";
      let net = S.cfg.networks[0].id;
      b.querySelectorAll("[data-mode]").forEach((el) => (el.onclick = () => setMode(el.dataset.mode)));
      b.querySelectorAll("[data-km]").forEach((el) => (el.onclick = () => {
        keyMode = el.dataset.km;
        b.querySelectorAll("[data-km]").forEach((x) => x.classList.toggle("on", x === el));
        $("#keyState").innerHTML = keyBlock(keyMode);
        bindDel();
      }));
      const bindDel = () => b.querySelectorAll("[data-delkey]").forEach((el) => (el.onclick = async () => {
        if (!(await confirmBox(`Удалить ключ ${el.dataset.delkey.toUpperCase()}?`))) return;
        try { S.user = await api(`/api/keys/${el.dataset.delkey}`, { method: "DELETE" }); renderHeader(); walletSheet(); toast("Ключ удалён", "good"); } catch (e) { toast(e.message, "err"); }
      }));
      bindDel();
      b.querySelectorAll("[data-net]").forEach((el) => (el.onclick = () => { net = el.dataset.net; b.querySelectorAll("[data-net]").forEach((x) => x.classList.toggle("on", x === el)); }));
      // Verify which networks Bybit actually offers for this account; mark the list as confirmed.
      (async () => {
        const mode = S.user.api.mainnet ? "mainnet" : null; // on-chain deposits: MAINNET only
        if (!mode) return;
        try {
          const d = await api(`/api/deposit-networks?mode=${mode}`);
          if (d.verified && d.networks.length) {
            const ids = d.networks.map((n) => n.id);
            b.querySelectorAll("[data-net]").forEach((x) => { x.disabled = !ids.includes(x.dataset.net); x.style.opacity = ids.includes(x.dataset.net) ? "" : ".4"; });
            if (!ids.includes(net)) { net = ids[0]; b.querySelectorAll("[data-net]").forEach((x) => x.classList.toggle("on", x.dataset.net === net)); }
          }
        } catch (_) { /* keep the static list */ }
      })();
      const showFunding = async () => {
        const mode = S.user.api.mainnet ? "mainnet" : S.user.api.testnet ? "testnet" : null;
        const box = $("#fundingBox");
        if (!mode || !box) return;
        try {
          const d = await api(`/api/deposit/funding?mode=${mode}`);
          box.innerHTML = d.funding >= 0.01
            ? `<div class="ok">${ic('wallet')} На Funding найдено <b>${d.funding.toFixed(2)} USDT</b> — нажмите «Зачислить депозит», чтобы перевести на торговый счёт.</div>`
            : `<p class="muted" style="font-size:12.5px">На Funding сейчас пусто. На торговом счёте: <b>${Number(d.unified).toFixed(2)} USDT</b>.</p>`;
        } catch (_) { box.innerHTML = ""; }
      };
      showFunding();
      $("#syncDeposit").onclick = async (ev) => {
        const mode = S.user.api.mainnet ? "mainnet" : S.user.api.testnet ? "testnet" : null;
        if (!mode) return toast("Сначала подключите API-ключ Bybit", "err");
        ev.currentTarget.disabled = true;
        try {
          const d = await api(`/api/deposit/sync?mode=${mode}`, { method: "POST" });
          S.user = d.user;
          renderHeader();
          toast(d.status === "ok" ? `Зачислено ${Number(d.moved).toFixed(2)} USDT на торговый счёт` : d.status === "pending" ? `Перевод ${Number(d.moved).toFixed(2)} USDT обрабатывается Bybit — не повторяйте` : "На Funding нет средств для перевода", d.status === "ok" ? "good" : "");
          walletSheet();
        } catch (e) { toast(e.message, "err"); ev.currentTarget.disabled = false; }
      };
      const rd = $("#resetDemo");
      if (rd) rd.onclick = async () => {
        if (!(await confirmBox("Сбросить демо-баланс до $10,000?"))) return;
        try { S.user = await api("/api/demo/reset", { method: "POST" }); renderHeader(); toast("Демо-баланс восстановлен", "good"); } catch (e) { toast(e.message, "err"); }
      };
      $("#saveKeys").onclick = async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = "Проверяю ключ на Bybit…";
        try {
          const d = await api("/api/keys", { method: "POST", body: { mode: keyMode, api_key: $("#apiKey").value, api_secret: $("#apiSecret").value } });
          S.user = d.user;
          renderHeader();
          toast(`Ключ сохранён. Баланс: ${Number(d.balance).toFixed(2)} USDT`, "good");
          walletSheet();
        } catch (e) { toast(e.message, "err"); btn.disabled = false; btn.textContent = "Проверить и сохранить"; }
      };
      $("#getAddr").onclick = async () => {
        const mode = S.user.api.mainnet ? "mainnet" : null; // testnet accounts do not credit real coins
        if (!mode) return toast("Депозит доступен только для счёта Bybit MAINNET — подключите MAINNET-ключ", "err");
        $("#depositBox").innerHTML = '<div class="spinner"></div>';
        try {
          const a = await api(`/api/deposit-address?network=${net}&mode=${mode}`);
          $("#depositBox").innerHTML = `${a.qr ? `<img class="qr" src="${a.qr}" alt="QR">` : ""}<div class="addr" id="addrText">${esc(a.address)}</div>
            ${a.tag ? `<div class="kv"><span>Memo / Tag</span><b>${esc(a.tag)}</b></div><div class="warn">Обязательно укажите Memo / Tag — без него депозит не будет зачислен.</div>` : ""}
            ${a.min ? `<div class="kv"><span>Минимальный депозит</span><b>${esc(String(a.min))} USDT</b></div>` : ""}
            <button class="btn ghost wide" id="copyAddr">${ic('copy')} Скопировать адрес</button>
            <div class="warn">Отправляйте только USDT в сети ${esc(a.label)}. Адрес принадлежит вашему счёту Bybit ${mode.toUpperCase()}.</div>`;
          $("#copyAddr").onclick = () => { navigator.clipboard && navigator.clipboard.writeText(a.address).then(() => toast("Адрес скопирован", "good")); };
        } catch (e) { $("#depositBox").innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
      };
      $("#refreshBal").onclick = async () => {
        try { const d = await api("/api/balance/refresh", { method: "POST" }); S.user = d.user; renderHeader(); toast("Баланс обновлён", "good"); walletSheet(); } catch (e) { toast(e.message, "err"); }
      };
    });
  }
  async function setMode(mode) {
    if (mode !== "demo" && !S.user.api[mode]) return toast(`Сначала подключите API-ключ Bybit ${mode.toUpperCase()}`, "err");
    if (mode === "mainnet" && !(await confirmBox("Переключиться на РЕАЛЬНЫЙ счёт Bybit? Все сделки будут исполняться реальными ордерами."))) return;
    try {
      S.user = await api("/api/user/mode", { method: "POST", body: { mode } });
      renderHeader();
      toast(`Активный счёт: ${mode.toUpperCase()}`, "good");
      if (!$("#sheet").hidden && $("#sheetTitle").textContent === "Кошелёк и API") walletSheet();
      else closeSheet();
    } catch (e) { toast(e.message, "err"); }
  }
  function accountSwitcher() {
    const u = S.user;
    const row = (m, title, sub) => `<div class="row-item" data-mode="${m}"><span class="ri-icon">${m === "demo" ? ic('demo') : m === "testnet" ? ic('flask') : ic('bank')}</span><div><b>${title}</b><br><small class="muted">${sub}</small></div><span class="ri-val">${u.mode === m ? "●" : ""}</span></div>`;
    const rb = u.real_balance || {};
    openSheet("Выбор счёта", "Переключатель Demo / Testnet / Mainnet", row("demo", "DEMO", money(u.demo_balance)) + row("testnet", "BYBIT TESTNET", u.api.testnet ? (rb.testnet || 0).toFixed(2) + " USDT" : "ключ не подключён") + row("mainnet", "BYBIT MAINNET", u.api.mainnet ? (rb.mainnet || 0).toFixed(2) + " USDT" : "ключ не подключён") + `<button class="btn accent wide" data-open="wallet">${ic('wallet')} Пополнить / API</button>`, (b) => {
      b.querySelectorAll("[data-mode]").forEach((el) => (el.onclick = () => setMode(el.dataset.mode)));
    });
  }

  // ------------------------------------------------------------------ settings
  const TZ = ["UTC", "Europe/Moscow", "Europe/Kyiv", "Europe/Berlin", "Asia/Almaty", "Asia/Tashkent", "Asia/Dubai", "Asia/Bangkok", "America/New_York"];
  function settingsSheet() {
    const u = S.user;
    const s = u.settings || {};
    const html = `
      <div class="label">Язык</div><div class="opt-grid">${[["ru", "Русский"], ["en", "English"]].map(([k, n]) => `<button class="opt ${u.lang === k ? "on" : ""}" data-set="lang" data-val="${k}">${n}</button>`).join("")}</div>
      <div class="label">Часовой пояс</div><select class="input" id="tzSel">${TZ.map((z) => `<option ${u.timezone === z ? "selected" : ""}>${z}</option>`).join("")}</select>
      <div class="label">Тема</div><div class="opt-grid">${[["dark", "Тёмная"], ["oled", "Чёрная OLED"], ["light", "Светлая"]].map(([k, n]) => `<button class="opt ${u.theme === k ? "on" : ""}" data-set="theme" data-val="${k}">${n}</button>`).join("")}</div>
      <div class="label">Экспирация автотрейда</div><div class="opt-grid">${S.cfg.expirations.map((k) => `<button class="opt ${u.expiration === k ? "on" : ""}" data-set="expiration" data-val="${k}">${k}</button>`).join("")}</div>
      <div class="label">Помощники и уведомления</div>
      <label class="switch-row row-item"><span>${ic('bell')} Итог сделки (уведомления в боте)</span><input type="checkbox" data-flag="notifications" ${s.notifications !== false ? "checked" : ""}><i class="switch"></i></label>
      <label class="switch-row row-item"><span>${ic('sound')} Звук уведомлений</span><input type="checkbox" data-flag="sound" ${s.sound !== false ? "checked" : ""}><i class="switch"></i></label>
      <label class="switch-row row-item"><span>${ic('bulb')} Подсказки (помощники)</span><input type="checkbox" data-flag="assistants" ${s.assistants !== false ? "checked" : ""}><i class="switch"></i></label>
      <div class="label">${ic('shield')} Защита депозита · ${u.mode.toUpperCase()}</div>
      ${riskBlock(u.risk)}
      <label class="switch-row row-item"><span>${ic('ruler')} Пирамидинг (DEMO): добавлять к прибыльной позиции после безубытка<br><small class="muted">Общий риск не растёт. Мартингейл не используется никогда.</small></span><input type="checkbox" data-flag="pyramiding" ${s.pyramiding ? "checked" : ""}><i class="switch"></i></label>
      ${u.risk && u.risk.killed ? '<button class="btn red wide" id="resetKill">Сбросить kill switch</button>' : ""}
      <button class="btn ghost wide" id="replayTour">${ic('cap')} Показать обучение снова</button>`;
    openSheet("Настройки", "Язык, часовой пояс, тема, помощники", html, (b) => {
      b.querySelectorAll("[data-set]").forEach((el) => (el.onclick = () => saveSettings({ [el.dataset.set]: el.dataset.val }).then(settingsSheet)));
      $("#tzSel").onchange = (e) => saveSettings({ timezone: e.target.value });
      b.querySelectorAll("[data-flag]").forEach((el) => (el.onchange = () => saveSettings({ [el.dataset.flag]: el.checked })));
      $("#replayTour").onclick = () => { closeSheet(); startTour(); };
      const rk = $("#resetKill");
      if (rk) rk.onclick = async () => {
        if (!(await confirmBox("Kill switch сработал из-за глубокой просадки. Сбросить блокировку и разрешить торговлю?"))) return;
        try { S.user = await api("/api/risk/reset-kill", { method: "POST" }); renderHeader(); toast("Блокировка снята", "good"); settingsSheet(); } catch (e) { toast(e.message, "err"); }
      };
    });
  }
  function riskBlock(r) {
    if (!r) return "";
    const L = S.cfg;
    return `<div class="card">
      <div class="kv"><span>Просадка от пика</span><b class="${r.drawdown >= 10 ? "down" : ""}">${r.drawdown.toFixed(1)}%</b></div>
      <div class="kv"><span>PnL за 24ч / дневной стоп</span><b>${money(r.daily_pnl, true)} / ${money(r.daily_limit)}</b></div>
      <div class="kv"><span>Множитель риска</span><b>${r.risk_mult === 1 ? "×1 (норма)" : "×0.5 (просадка ≥10%)"}</b></div>
      <div class="kv"><span>Статус</span><b class="${r.killed || r.daily_stop ? "down" : "up"}">${r.killed ? "Kill switch" : r.daily_stop ? "⏸ Дневной стоп" : "Торговля разрешена"}</b></div>
      <p class="muted" style="font-size:12.5px;margin:8px 0 0">Риск на сделку 0,5–1% · плечо ≤5x · стоп 1,5 ATR · тейк ≥2R · безубыток на +1R · общий риск ≤5% · дневной стоп −3% · риск ×0,5 при −10% · kill switch при −20% · без входов при экстремальной волатильности.</p></div>`;
  }
  async function fundingSheet() {
    openSheet("Market-neutral: фандинг", "Арбитраж ставки финансирования — без ставки на направление", '<div class="spinner"></div>');
    try {
      const d = await api("/api/funding");
      const rows = d.rates.map((r) => `<div class="kv"><span>${esc(r.pair)} <small class="muted">${r.rate >= 0 ? "+" : ""}${r.rate.toFixed(4)}% / ${r.interval_h}ч</small></span><b class="${r.net_apr > 0 ? "up" : "muted"}">${r.apr.toFixed(1)}% год.</b></div>`).join("");
      const u = S.user;
      const capital = u.balance || 0;
      $("#sheetBody").innerHTML = `
        <div class="card"><b>Как это работает</b><p class="muted" style="font-size:13px">Когда фандинг положительный, держат <b>лонг на споте</b> и <b>шорт перпетуала</b> на ту же сумму: цена взаимно компенсируется, а шорт получает выплаты фандинга. Рекомендация исследования: 50–70% капитала в нейтральном модуле стабилизирует результат независимо от направления рынка.</p>
          <div class="kv"><span>Ваш капитал</span><b>${money(capital)}</b></div>
          <div class="kv"><span>Нейтральный модуль</span><b>50–70% капитала</b></div>
          <div class="kv"><span>Направленный автобот</span><b>30–50% капитала</b></div></div>
        <div class="label">Текущие ставки (Bybit, годовых до комиссий)</div>${rows}
        <div class="warn">${esc(d.note)} Комиссии 4 ног (~0,22% за цикл), риск ликвидации шорта при резком росте (держите плечо 1–2x) и смена знака фандинга снижают доходность. Исполнение этой связки — вручную на Bybit; автоматизация модуля — следующий этап.</div>`;
    } catch (e) { $("#sheetBody").innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
  }
  let settingsQueue = Promise.resolve(), settingsRevision = 0;
  function saveSettings(body) {
    const revision = ++settingsRevision;
    settingsQueue = settingsQueue.then(async () => {
      try {
        S.user = await api("/api/user/settings", { method: "POST", body });
        renderHeader();
        if (S.chart && revision === settingsRevision) { S.chart.applyTheme(); applyChartPrefs(); }
        if (body.expiration) $("#expiration").value = body.expiration;
        return true;
      } catch (e) { toast(e.message, "err"); return false; }
    });
    return settingsQueue;
  }


  // ------------------------------------------------------------------ notifications / profile / levels / withdraw
  async function notificationsSheet() {
    openSheet("Все уведомления", "События и статусы вашего аккаунта", '<div class="spinner"></div>');
    try {
      const d = await api("/api/notifications");
      $("#sheetBody").innerHTML = d.items.length ? d.items.map((n) => `<div class="row-item" style="cursor:default"><div><div style="white-space:pre-line">${esc(n.text)}</div><small class="muted">${fmtDate(n.created_at)} ${fmtTime(n.created_at)}</small></div></div>`).join("")
        : `<div class="empty">${ic('chat')}<br>Уведомления отсутствуют</div>`;
      await api("/api/notifications/read", { method: "POST" });
      S.user.unread = 0;
      renderHeader();
    } catch (e) { $("#sheetBody").innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
  }
  function profileSheet() {
    const u = S.user;
    const wheelReady = u.wheel_wait <= 0;
    const h = Math.floor(u.wheel_wait / 3600), m = Math.floor((u.wheel_wait % 3600) / 60);
    const html = `
      <div class="kv"><span>Логин</span><b>${esc(u.username ? "@" + u.username : u.first_name || "—")}</b></div>
      <div class="kv"><span>UID</span><b>${u.id}</b></div>
      <div class="kv"><span>Активный счёт</span><b>${u.mode.toUpperCase()}</b></div>
      <div class="kv"><span>Демо баланс</span><b>${money(u.demo_balance)}</b></div>
      <div class="kv"><span>Bybit Testnet</span><b>${u.api.testnet ? (u.real_balance.testnet || 0).toFixed(2) + " USDT" : "—"}</b></div>
      <div class="kv"><span>Bybit Mainnet</span><b>${u.api.mainnet ? (u.real_balance.mainnet || 0).toFixed(2) + " USDT" : "—"}</b></div>
      <div class="kv"><span>Доступно Orbis</span><b>${u.mints}</b></div>
      <div class="kv"><span>Сделок · винрейт</span><b>${u.stats.trades} · ${u.stats.winrate}%</b></div>
      <div class="kv"><span>PnL (${u.mode})</span><b class="${u.stats.pnl >= 0 ? "up" : "down"}">${money(u.stats.pnl, true)}</b></div>
      <div class="kv"><span>Друзей приглашено</span><b>${u.referrals}</b></div>
      <div class="label">Ник в рейтинге копитрейдинга</div>
      <input class="input" id="nick" maxlength="24" value="${esc(u.nickname || "")}" placeholder="${esc(u.first_name || "trader")}">
      <button class="btn ghost wide" id="saveNick">Сохранить ник</button>
      <div class="label">${ic('wheel')} Колесо Фортуны</div>
      <button class="btn accent wide" id="spin" ${wheelReady ? "" : "disabled"}>${wheelReady ? "Крутить колесо" : `Через ${h} ч ${m} мин`}</button>
      ${u.ref_link ? `<div class="label">${ic('gift')} Реферальная ссылка</div><div class="addr">${esc(u.ref_link)}</div><button class="btn ghost wide" id="copyRef">${ic('copy')} Скопировать</button>` : ""}
      <button class="btn ghost wide" data-open="levels">${ic('trophy')} Уровни и стратегии</button>
      <div class="label">Настройки аккаунта и торговли</div>
      <label class="switch-row row-item"><span>Скрывать баланс на главном экране</span><input type="checkbox" id="hideBalance" ${u.settings?.hide_balance ? "checked" : ""}><i class="switch"></i></label>
      <label class="switch-row row-item"><span>Подтверждать демо-ордера</span><input type="checkbox" id="confirmOrders" ${u.settings?.confirm_orders !== false ? "checked" : ""}><i class="switch"></i></label>
      <label class="row-item">Плечо по умолчанию<select class="input" id="defaultLeverage">${[1,2,3,4,5].map((v) => `<option ${v === (u.settings?.default_leverage || 2) ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <button class="btn ghost wide" id="profileChart">График, индикаторы и интерфейс</button>
      <button class="btn ghost wide" data-open="settings">Язык, часовой пояс, уведомления и риск</button>
      <button class="btn ghost wide" data-open="wallet">Безопасность и API Bybit</button>
      <div class="kv"><span>Bybit Mainnet API</span><b>${esc(u.api.mainnet?.key || "не подключён")}</b></div>
      <div class="kv"><span>Bybit Testnet API</span><b>${esc(u.api.testnet?.key || "не подключён")}</b></div>
      <p class="muted">Вход через Telegram. Управление паролем и 2FA биржи доступно в аккаунте Bybit.</p>
      <button class="btn ghost wide" id="profileActivity">Журнал действий аккаунта</button>
      <button class="btn ghost wide" id="profilePerformance">Качество автоторговли</button>`;
    openSheet("Профиль", "Аккаунт, Orbis и бонусы", html, () => {
      $("#saveNick").onclick = async () => { if (await saveSettings({ nickname: $("#nick").value })) toast("Сохранено", "good"); };
      $("#hideBalance").onchange = (e) => saveSettings({ hide_balance: e.target.checked });
      $("#confirmOrders").onchange = (e) => saveSettings({ confirm_orders: e.target.checked });
      $("#defaultLeverage").onchange = (e) => saveSettings({ default_leverage: Number(e.target.value) });
      $("#profileChart").onclick = chartSettingsSheet;
      $("#profileActivity").onclick = activitySheet;
      $("#profilePerformance").onclick = performanceSheet;
      $("#spin").onclick = wheelSheet;
      const cr = $("#copyRef");
      if (cr) cr.onclick = () => navigator.clipboard && navigator.clipboard.writeText(u.ref_link).then(() => toast("Ссылка скопирована", "good"));
    });
  }
  function wheelSheet() {
    const sectors = S.cfg.wheel;
    const n = sectors.length;
    const colors = ["#5a2c0b", "#2a1a0e"];
    const grad = sectors.map((_, i) => `${colors[i % 2]} ${i * 360 / n}deg ${(i + 1) * 360 / n}deg`).join(",");
    const labels = sectors.map((s, i) => { const a = (i + .5) * 360 / n - 90; return `<span style="transform:rotate(${a}deg) translate(88px,-10px) rotate(90deg)">${s}</span>`; }).join("");
    openSheet("Колесо Фортуны", "Бонусные Orbis раз в 24 часа", `<div class="wheel-wrap"><div class="wheel-pin"></div><div class="wheel" id="wheel" style="background:conic-gradient(${grad})">${labels}</div></div><button class="btn accent wide" id="doSpin">${ic('wheel')} Крутить!</button><p class="muted" id="wheelRes" style="text-align:center"></p>`, () => {
      $("#doSpin").onclick = async (ev) => {
        ev.currentTarget.disabled = true;
        try {
          const r = await api("/api/wheel/spin", { method: "POST" });
          const target = 360 * 6 + (360 - (r.sector + .5) * 360 / n);
          $("#wheel").style.transform = `rotate(${target}deg)`;
          haptic("heavy");
          setTimeout(() => { $("#wheelRes").innerHTML = `<b class="up" style="font-size:22px">+${r.prize} Orbis!</b><br>Теперь у вас ${r.mints} Orbis`; toast(`+${r.prize} Orbis`, "good"); refreshUser(); }, 4100);
        } catch (e) { toast(e.message, "err"); }
      };
    });
  }
  function levelsSheet() {
    const u = S.user;
    const html = S.cfg.levels.map((l) => {
      const locked = l.id > u.unlocked;
      return `<div class="level-card ${locked ? "locked" : ""} ${u.level === l.id ? "on" : ""}" data-level="${l.id}">
        <h4>${locked ? ic('lock') : ""} ${l.id}. ${l.name}</h4>
        <p>Риск ${l.risk_pct}% депозита · цель от +${l.tp_pct}% (≥2R) · плечо до ${l.leverage}x · ${l.cycles} цикла</p>
        <p>${l.tier} — Mainnet от $${l.min_deposit.toLocaleString("en-US")} · бонус +${l.tier_bonus} Orbis</p></div>`;
    }).join("") + `<p class="muted" style="font-size:13px">${u.mode === "demo" ? "На DEMO уровни открываются по очереди после завершения автотрейд-сессии на предыдущем уровне." : u.mode === "mainnet" ? "На MAINNET уровни открываются по балансу вашего счёта Bybit." : "На TESTNET доступны все уровни."}</p>`;
    openSheet("Уровни BLACKBOX", "5 риск-профилей автотрейдинга", html, (b) => {
      b.onclick = async (e) => {
        const it = e.target.closest("[data-level]");
        if (!it) return;
        const id = Number(it.dataset.level);
        if (id > u.unlocked) return toast("Этот уровень ещё не открыт", "err");
        await saveSettings({ level: id });
        toast("Стратегия выбрана", "good");
        levelsSheet();
      };
    });
  }
  function withdrawSheet() {
    openSheet("Вывод средств", "Выполняется на бирже Bybit", `
      <div class="mascot"><div class="mascot-face img" role="img" aria-label="Штурман"></div><div class="bubble"><b class="t">ШТУРМАН</b>Вывод выполняется <b>только на Bybit</b>. У платформы нет права Withdraw и нет доступа к вашим средствам.</div></div>
      <div class="kv"><span>Шаг 1</span><b>Откройте Bybit → Активы</b></div>
      <div class="kv"><span>Шаг 2</span><b>Вывести → USDT → сеть</b></div>
      <div class="kv"><span>Шаг 3</span><b>Подтвердите 2FA на Bybit</b></div>
      <button class="btn accent wide" id="goBybit">${ic('globe')} Открыть Bybit</button>`, () => {
      $("#goBybit").onclick = () => { const url = "https://www.bybit.com/user/assets/withdraw"; tg && tg.openLink ? tg.openLink(url) : window.open(url, "_blank"); };
    });
  }

  function openByName(name) {
    ({ funding: fundingSheet, wallet: walletSheet, settings: settingsSheet, notifications: notificationsSheet, profile: profileSheet, levels: levelsSheet, withdraw: withdrawSheet, ai: aiSheet, wheel: wheelSheet }[name] || (() => {}))();
  }

  // ------------------------------------------------------------------ onboarding tour (11 steps)
  const TOUR = [
    ["[data-tour=charttype]", "Тип графика", "Внешний вид графика зависит от метода построения. Выберите удобный: свечной или линейный."],
    ["[data-tour=timeframe]", "Таймфрейм", "Интервал одной свечи: от 1 минуты до 1 часа. Важный параметр для анализа тренда."],
    ["[data-tour=indicators]", "Индикаторы", "MA50, MA200 и RSI прямо на графике — те же индикаторы, по которым работает автобот."],
    ["[data-tour=account]", "Переключатель счёта", "Demo ($10,000 виртуальных), Bybit Testnet или реальный Bybit Mainnet. Нажмите, чтобы сменить счёт."],
    ["[data-tour=assets]", "Активы", "15 ликвидных пар Bybit: BTC, ETH, SOL, GRAM и другие. Котировки обновляются каждую секунду."],
    ["[data-tour=wallet]", "Пополнение и API", "Подключите API-ключ Bybit без права вывода и получите личный адрес депозита USDT с QR-кодом."],
    ["[data-tour=amount]", "Сумма сделки", "Маржа позиции в $ или в % от свободного баланса. Ниже — потенциальный доход при достижении TP."],
    ["[data-tour=direction]", "Направление сделки", "BUY — ставка на рост, SELL — на падение. Позиция сразу получает TakeProfit и StopLoss вашего уровня."],
    ["[data-tour=expiration]", "Экспирация", "Максимальное время позиции. Если TP/SL не сработали — сделка закроется по рынку."],
    ["[data-tour=modes]", "Режимы: копитрейдинг и AI", "Центральная кнопка открывает меню режимов: AI-автобот, копитрейдинг, профиль, пополнение и вывод."],
    ["[data-tour=settings]", "Настройки", "Язык, часовой пояс, тема (тёмная, OLED, светлая), звук и помощники. Тур можно пройти снова здесь."],
  ];
  let tourStep = 0;
  function startTour() {
    showTab("trade");
    tourStep = 0;
    $("#tour").hidden = false;
    $("#tourDots").innerHTML = TOUR.map(() => "<i></i>").join("");
    renderTour();
  }
  function renderTour() {
    const [sel, title, text] = TOUR[tourStep];
    const el = $(sel);
    const hole = $("#tourHole");
    const tip = $("#tourTip");
    if (el) {
      el.scrollIntoView({ block: "center", behavior: "instant" });
      const r = el.getBoundingClientRect();
      Object.assign(hole.style, { left: r.left - 6 + "px", top: r.top - 6 + "px", width: r.width + 12 + "px", height: r.height + 12 + "px" });
      const below = r.top < window.innerHeight / 2;
      tip.style.top = below ? Math.min(r.bottom + 14, window.innerHeight - 260) + "px" : "auto";
      tip.style.bottom = below ? "auto" : window.innerHeight - r.top + 14 + "px";
    }
    $("#tourTitle").textContent = title;
    $("#tourText").textContent = text;
    $("#tourCount").textContent = `${tourStep + 1} / ${TOUR.length}`;
    $$("#tourDots i").forEach((d, i) => d.classList.toggle("on", i === tourStep));
    $("#tourPrev").disabled = tourStep === 0;
    $("#tourNext").textContent = tourStep === TOUR.length - 1 ? "Понятно" : "Вперёд";
  }
  function endTour() {
    $("#tour").hidden = true;
    saveSettings({ onboarding_done: true });
  }

  // ------------------------------------------------------------------ onboarding cards (spec 4.10)
  // Art: /static/img/onboarding-NN.webp (text is never baked into the raster; we overlay it here).
  const ONB = [
    ["Записывает всё.", "Не врёт никогда.", "Добро пожаловать в BLACKBOX", "Автотрейдинг на Bybit, где каждая сделка — прибыльная или убыточная — остаётся в журнале."],
    ["Демо-счёт", "$10 000", "Начните без риска", "Виртуальные деньги на реальных котировках Bybit. Смотрите, как работает бот, прежде чем подключать свой счёт."],
    ["Теперь", "в Telegram", "Всё в одном окне", "График, сделки, история и поддержка — прямо в Telegram, без отдельных приложений."],
    ["5 уровней", "5 стратегий", "Растите постепенно", "От NEWBIE до HIGH-PROFIT: с каждым уровнем меняются риск на сделку, плечо и строгость входа."],
    ["Защита", "депозита", "Риск под контролем", "0,5–1% риска на сделку, биржевые стоп-лоссы, дневной стоп и kill switch. Без мартингейла."],
    ["Копитрейдинг", "и AI-бот", "Следуйте за лучшими", "Копируйте сделки трейдеров с реальной статистикой или включите автобота."],
    ["Ваши деньги", "у вас", "Вывод — только на Bybit", "API-ключ без права вывода: у платформы нет доступа к вашим средствам."],
    ["Три темы", "интерфейса", "Тёмная, OLED, светлая", "Выберите тему в настройках — график и цвета подстроятся автоматически."],
    ["RSI · MACD", "MA50 · MA200", "Индикаторы на графике", "Те же индикаторы, по которым принимает решения автобот, включаются одной кнопкой."],
    ["Прозрачность", "каждой сделки", "Ничего не прячем", "Вход, выход, стоп, причина закрытия и результат — для каждой сделки в истории."],
    ["Готово.", "Поехали", "Короткий тур по экрану", "Покажем, где что находится. Тур можно пройти снова в меню."],
  ];
  let onbStep = 0;
  function startOnboarding() {
    onbStep = 0;
    $("#onbDots").innerHTML = ONB.map(() => "<i></i>").join("");
    $("#onb").hidden = false;
    renderOnb();
  }
  function renderOnb() {
    const [cap1, cap2, title, text] = ONB[onbStep];
    const n = String(onbStep + 1).padStart(2, "0");
    $("#onbArt").style.backgroundImage = `url("/static/img/onboarding-${n}.webp")`;
    $("#onbCap").innerHTML = `<span>${esc(cap1)}</span>${esc(cap2)}`;
    $("#onbTitle").textContent = title;
    $("#onbText").textContent = text;
    $$("#onbDots i").forEach((d, i) => d.classList.toggle("on", i === onbStep));
    $("#onbPrev").disabled = onbStep === 0;
    $("#onbNext").textContent = onbStep === ONB.length - 1 ? "Понятно" : "Далее";
  }
  function endOnboarding(thenTour) { $("#onb").hidden = true; if (thenTour) startTour(); else saveSettings({ onboarding_done: true }); }
  function probeArt() {
    const img = new Image();
    img.onload = () => $("#supportArt").classList.toggle("no-img", false);
    img.src = "/static/img/support-hero.webp";
    // bull/bear chart backdrop (spec 12.5) is optional: shown only once the file exists
    const bg = new Image();
    bg.onload = () => { $("#chartBg").style.backgroundImage = `url("${bg.src}")`; $("#chartBg").classList.add("on"); };
    bg.src = "/static/img/chart-backdrop.webp";
  }

  // ------------------------------------------------------------------ events
  function chartPrefs() { return S.user?.settings?.chart || { height: 360, grid: true, positions: true, order_lines: true, log_scale: false, type: "candles", indicators: [] }; }
  function applyChartPrefs() { S.chart.configure?.(chartPrefs(), S.user.timezone); renderIndChips(); }
  async function saveChart(patch = {}) {
    const chart = { ...chartPrefs(), ...patch, type: S.chart.type, indicators: Object.entries(S.chart.indicators).filter(([, on]) => on).map(([k]) => k) };
    await saveSettings({ chart });
  }
  function chartSettingsSheet() {
    const p = chartPrefs();
    openSheet("График и рабочее место", "Настройки сохраняются в вашем профиле", `
      <div class="label">Вид графика</div><div class="opt-grid">${[["candles", "Свечи"], ["line", "Линия"], ["bars", "Бары OHLC"]].map(([k, n]) => `<button class="opt ${S.chart.type === k ? "on" : ""}" data-chart-type="${k}">${n}</button>`).join("")}</div>
      <label class="row-item">Высота графика <b id="heightValue">${p.height || 360}px</b><input class="input" id="chartHeight" type="range" min="220" max="800" step="20" value="${p.height || 360}"></label>
      <div class="label">Часовой пояс графика</div><select class="input" id="chartTimezone">${TZ.map((z) => `<option ${z === S.user.timezone ? "selected" : ""}>${z}</option>`).join("")}</select>
      ${[["grid", "Сетка"], ["positions", "Вход, TP и SL позиций"], ["order_lines", "Линии ожидающих заявок"], ["log_scale", "Логарифмическая шкала"]].map(([k, n]) => `<label class="switch-row row-item"><span>${n}</span><input type="checkbox" data-chart-flag="${k}" ${p[k] ? "checked" : ""}><i class="switch"></i></label>`).join("")}
      <button class="btn ghost wide" id="resetChart">Сбросить масштаб</button><button class="btn ghost wide" id="studies">Индикаторы</button>`, (b) => {
      b.querySelectorAll("[data-chart-type]").forEach((el) => el.onclick = async () => { S.chart.setType(el.dataset.chartType); await saveChart(); chartSettingsSheet(); });
      $("#chartHeight").oninput = (e) => { $("#heightValue").textContent = e.target.value + "px"; $("#chart").style.height = e.target.value + "px"; S.chart._resize(); };
      $("#chartHeight").onchange = (e) => saveChart({ height: Number(e.target.value) });
      $("#chartTimezone").onchange = (e) => saveSettings({ timezone: e.target.value });
      b.querySelectorAll("[data-chart-flag]").forEach((el) => el.onchange = () => saveChart({ [el.dataset.chartFlag]: el.checked }));
      $("#resetChart").onclick = () => { closeSheet(); S.chart.fit(); };
      $("#studies").onclick = indSheet;
    });
  }
  function seedProtection() {
    const entry = Number($("#triggerPrice").value || S.tickers[S.pair]?.last);
    if (!entry) return;
    const lv = currentLevel(), sign = S.protectionSide === "buy" ? 1 : -1;
    $("#takeProfit").value = (entry * (1 + sign * Math.max(lv.tp_pct, lv.sl_pct * 2) / 100)).toPrecision(8);
    $("#stopLoss").value = (entry * (1 - sign * lv.sl_pct / 100)).toPrecision(8);
  }
  function historyQuery() {
    return new URLSearchParams({ mode: $("#historyMode").value, pair: $("#historyPair").value, source: $("#historySource").value, days: $("#historyDays").value }).toString();
  }
  async function loadOrders() {
    if (!S.user) return;
    try {
      const d = await api("/api/orders"); S.orders = d.orders;
      S.chart.setTickets?.(S.orders.filter((o) => o.pair === S.pair));
      if (S.histTab === "orders" && $("#view-history").classList.contains("active")) renderOrders();
    } catch (_) { /* next poll retries without replacing visible data */ }
  }
  function renderOrders() {
    $("#moreHistory").hidden = true; $("#historyStats").innerHTML = "";
    const names = { waiting: "Ожидает цены", executing: "Исполняется", filled: "Исполнена", cancelled: "Отменена", failed: "Ошибка исполнения", expired: "Истекла", review: "Требуется сверка" };
    $("#historyList").innerHTML = S.orders.map((o) => `<div class="card"><b>#${o.id} · ${esc(o.pair)} · ${o.side.toUpperCase()}</b>
      <div class="kv"><span>${o.kind === "above" ? "Цена ≥" : "Цена ≤"}</span><b>${fmtPrice(Number(o.trigger_price))}</b></div>
      <div class="kv"><span>Статус</span><b>${names[o.status] || esc(o.status)}</b></div>
      <small>${fmtDate(o.created_at)} ${fmtTime(o.created_at)} · ${o.mode.toUpperCase()}</small>
      ${o.error ? `<p class="warn">${esc(o.error)}</p>` : ""}${o.status === "waiting" ? `<button class="btn ghost wide" data-cancel-order="${o.id}">Отменить заявку</button>` : ""}</div>`).join("") || '<div class="empty">Заявок пока нет. Выберите условие входа на торговом экране.</div>';
  }
  async function cancelOrder(id) {
    try { await api(`/api/orders/${id}`, { method: "DELETE" }); await loadOrders(); toast("Заявка отменена", "good"); } catch (e) { toast(e.message, "err"); }
  }
  function protectionSheet(id) {
    const t = S.open.find((x) => x.id === id); if (!t) return;
    openSheet(`TP / SL · ${t.pair}`, `Позиция #${id} · ${t.side.toUpperCase()} · ${t.mode.toUpperCase()}`, `
      <label>Take Profit<input class="input" id="editTP" type="number" step="any" value="${t.tp}"></label><label>Stop Loss<input class="input" id="editSL" type="number" step="any" value="${t.sl}"></label>
      <p class="muted">Защита проверяется сервером. Увеличение первоначального риска запрещено.</p><button class="btn accent wide" id="saveProtection">Сохранить TP / SL</button>`, () => {
      $("#saveProtection").onclick = async (e) => { e.target.disabled = true; try {
        await api(`/api/trade/${id}/protection`, { method: "POST", body: { tp: $("#editTP").value, sl: $("#editSL").value } });
        closeSheet(); await pollOpen(); toast("Защита обновлена", "good");
      } catch (err) { toast(err.message, "err"); e.target.disabled = false; } };
    });
  }
  async function exportHistory() {
    const btn = $("#exportHistory"); btn.disabled = true;
    try {
      let rows = [], more = true;
      while (more && rows.length < 10000) {
        const d = await api(`/api/trades/history?limit=200&offset=${rows.length}&${historyQuery()}`);
        rows = rows.concat(d.trades); more = d.has_more;
      }
      const keys = ["id", "mode", "pair", "side", "source", "stake", "leverage", "qty", "entry", "tp", "sl", "exit_price", "pnl", "fees_estimate", "close_reason", "opened_at", "closed_at"];
      const cell = (v) => '"' + String(v ?? "").replace(/"/g, '""') + '"';
      const csv = "\ufeff" + [keys.join(","), ...rows.map((r) => keys.map((k) => cell(r[k])).join(","))].join("\r\n");
      const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
      const a = document.createElement("a"); a.href = url; a.download = "blackbox-trades.csv"; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast(`Экспортировано ${rows.length} сделок`, "good");
    } catch (e) { toast(e.message, "err"); } finally { btn.disabled = false; }
  }
  async function performanceSheet() {
    openSheet("Качество автоторговли", "Фактические закрытые auto/copy на активном счёте", '<span class="spinner"></span>');
    try {
      const d = await api("/api/strategy/health");
      $("#sheetBody").innerHTML = `<div class="card"><div class="kv"><span>Последние сделки</span><b>${d.trades}</b></div><div class="kv"><span>Винрейт</span><b>${d.winrate}%</b></div><div class="kv"><span>Net PnL</span><b>${money(Number(d.net_pnl), true)}</b></div><div class="kv"><span>Profit factor</span><b>${d.profit_factor || "—"}</b></div><div class="kv"><span>Убытков подряд</span><b>${d.losing_streak}</b></div><div class="kv"><span>Закрыты раньше 1h</span><b>${d.short_hold_count}</b></div></div>
        ${d.blocked ? `<p class="warn">${esc(d.reason)}. Пауза до ${fmtDate(d.cooldown_until)} ${fmtTime(d.cooldown_until)}.</p>` : ""}<p>${esc(d.note)}</p><p class="muted">Синтетические примеры и быстрые учебные сделки исключены. Результаты здесь не являются обещанием доходности.</p>`;
    } catch (e) { $("#sheetBody").textContent = e.message; }
  }
  async function activitySheet() {
    openSheet("Действия аккаунта", "Последние операции вашего UID", '<span class="spinner"></span>');
    try { const d = await api("/api/user/activity"); $("#sheetBody").innerHTML = d.items.map((r) => `<div class="row-item"><b>${esc(r.action)}</b><br><small>${fmtDate(r.created_at)} ${fmtTime(r.created_at)}</small></div>`).join("") || '<div class="empty">Записей пока нет</div>'; }
    catch (e) { $("#sheetBody").textContent = e.message; }
  }

  function bind() {
    $("#onbPrev").onclick = () => { if (onbStep > 0) { onbStep--; selHaptic(); renderOnb(); } };
    $("#onbNext").onclick = () => { selHaptic(); if (onbStep >= ONB.length - 1) endOnboarding(true); else { onbStep++; renderOnb(); } };
    $("#onbClose").onclick = () => endOnboarding(false);
    probeArt();
    $("#tabbar").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) { selHaptic(); showTab(b.dataset.tab); } };
    $("#menuBtn").onclick = () => ($("#sheet-menu").hidden ? openMenu() : closeMenu());
    $("#scrim").onclick = () => { closeSheet(); closeMenu(); };
    $("#sheetClose").onclick = closeSheet;
    $("#accountBtn").onclick = (e) => (e.target.closest("#plusBtn") ? walletSheet() : accountSwitcher());
    $("#walletBtn").onclick = walletSheet;
    $("#bellBtn").onclick = notificationsSheet;
    $("#gearBtn").onclick = settingsSheet;
    $("#pairSelect").onclick = pairSheet;
    $("#pairGridBtn").onclick = pairSheet;
    $("#tfBtn").onclick = tfSheet;
    $("#typeBtn").onclick = chartSettingsSheet;
    $("#indBtn").onclick = indSheet;
    $("#chartSettingsBtn").onclick = chartSettingsSheet;
    $("#fitChartBtn").onclick = () => S.chart.fit();
    $("#expandChartBtn").onclick = () => { document.body.classList.toggle("chart-expanded"); S.chart._resize(); };
    $("#orderType").onchange = () => { $("#triggerEntry").hidden = $("#orderType").value === "market"; };
    $("#leverage").onchange = updatePotential;
    ["#takeProfit", "#stopLoss"].forEach((id) => $(id).oninput = updatePotential);
    $("#amountShortcuts").onclick = (e) => { const b = e.target.closest("[data-size]"); if (!b) return;
      if (S.amountPct) { $("#amount").value = Number(b.dataset.size); updatePotential(); return; }
      fetchQuote({ amount: undefined, amount_pct: b.dataset.size }).then((q) => { $("#amount").value = q.stake; updatePotential(); }).catch((err) => toast(err.message, "err")); };
    $("#customProtection").onchange = () => { ["#takeProfit", "#stopLoss"].forEach((id) => $(id).disabled = !$("#customProtection").checked); seedProtection(); };
    $("#protectionSide").onclick = (e) => { const b = e.target.closest("[data-side]"); if (!b) return; S.protectionSide = b.dataset.side; $$("#protectionSide button").forEach((el) => el.classList.toggle("on", el === b)); seedProtection(); };
    $("#historyFilters").onchange = () => loadHistory(true);
    $("#exportHistory").onclick = exportHistory;
    $("#buyBtn").onclick = () => placeTrade("buy");
    $("#sellBtn").onclick = () => placeTrade("sell");
    $("#amount").oninput = updatePotential;
    $("#pctToggle").onclick = (e) => {
      S.amountPct = !S.amountPct;
      e.target.classList.toggle("on", S.amountPct);
      e.target.previousElementSibling.classList.toggle("on", !S.amountPct);
      $(".order-panel .cur").textContent = S.amountPct ? "%" : "$";
      $("#amount").value = S.amountPct ? 5 : 10;
      updatePotential();
    };
    $("#historyTabs").onclick = (e) => { const b = e.target.closest("[data-h]"); if (b) { S.histTab = b.dataset.h; loadHistory(true); } };
    $("#historyList").onclick = (e) => {
      const b = e.target.closest("[data-close]"); if (b) return closeTrade(Number(b.dataset.close));
      const protect = e.target.closest("[data-protect]"); if (protect) return protectionSheet(Number(protect.dataset.protect));
      const cancel = e.target.closest("[data-cancel-order]"); if (cancel) return cancelOrder(Number(cancel.dataset.cancelOrder));
      const chart = e.target.closest("[data-chart]"); if (chart) { if (!S.cfg.pairs.includes(chart.dataset.chart)) return toast("Контракт больше не доступен"); S.pair = chart.dataset.chart; showTab("trade"); renderPairHeader(); loadCandles(); }
    };
    $("#moreHistory").onclick = () => loadHistory(false);
    $("#copyTabs").onclick = (e) => { const b = e.target.closest("[data-c]"); if (b) { S.copyTab = b.dataset.c; loadCopy(); } };
    $("#copyList").onclick = (e) => {
      const b = e.target.closest("[data-follow]");
      if (b) return toggleFollow(b);
      const row = e.target.closest(".leader[data-id]");
      if (row) openTrader(row.dataset.id);
    };
    $("#copyList").onkeydown = (e) => { const row = e.target.closest(".leader[data-id]"); if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openTrader(row.dataset.id); } };
    $("#copyPeriod").onchange = loadCopy;
    $("#copySearch").oninput = () => { clearTimeout(copyTimer); copyTimer = setTimeout(loadCopy, 350); };
    $("#publicToggle").onchange = (e) => saveSettings({ public_profile: e.target.checked }).then(() => { toast(e.target.checked ? "Вы в рейтинге копитрейдинга" : "Профиль скрыт", "good"); loadCopy(); });
    $("#quickCats").onclick = (e) => {
      const b = e.target.closest("[data-cat]");
      if (!b) return;
      S.category = S.category === b.dataset.cat ? null : b.dataset.cat;
      $$("#quickCats button").forEach((x) => x.classList.toggle("on", x.dataset.cat === S.category));
      $("#catChip").hidden = !S.category;
      $("#catChip").textContent = S.category || "";
      $("#supportText").focus();
    };
    $("#supportForm").onsubmit = async (e) => {
      e.preventDefault();
      const text = $("#supportText").value.trim();
      if (!text) return;
      try {
        const d = await api("/api/support", { method: "POST", body: { text, category: S.category } });
        $("#supportText").value = "";
        renderChat(d.messages);
        toast("Сообщение отправлено", "good");
      } catch (err) { toast(err.message, "err"); }
    };
    document.body.addEventListener("click", (e) => {
      const b = e.target.closest("[data-open]"); if (b) openByName(b.dataset.open);
      const chart = e.target.closest("#sheetBody [data-chart]");
      if (chart && S.cfg.pairs.includes(chart.dataset.chart)) { S.pair = chart.dataset.chart; closeSheet(); showTab("trade"); renderPairHeader(); loadCandles(); }
    });
    $("#productHead").onclick = () => ($("#productList").hidden = !$("#productList").hidden);
    $("#productList").onclick = (e) => {
      const b = e.target.closest("[data-product]");
      if (!b) return;
      $$("#productList button").forEach((x) => x.classList.toggle("on", x === b));
      $("#productName").textContent = { futures: "FUTURES", spot: "SPOT & MARGIN", ai: "AI TRADING", neutral: "MARKET-NEUTRAL" }[b.dataset.product];
      $("#productList").hidden = true;
      if (b.dataset.product === "ai") aiSheet();
      if (b.dataset.product === "neutral") fundingSheet();
      if (b.dataset.product === "spot") toast("Spot & Margin: сделки исполняются как USDT-перпетуалы с плечом 1–7x вашего уровня");
    };
    $("#feedBadge").onclick = () => toast("SIM: Bybit сейчас недоступен, котировки синтетические. Реальные сделки в это время не открываются.", "err");
    document.body.addEventListener("click", (e) => { const b = e.target.closest("[data-retry]"); if (b && b.dataset.retry === "copy") loadCopy(); });
    $(".menu-list").onclick = (e) => {
      const li = e.target.closest("[data-go]");
      if (!li) return;
      const go = li.dataset.go;
      if (go === "open" || go === "closed") { S.histTab = go; showTab("history"); }
      else if (go === "copy" || go === "support") showTab(go);
      else if (go === "tour") { closeMenu(); startTour(); }
      else openByName(go);
    };
    $("#tourNext").onclick = () => { if (tourStep >= TOUR.length - 1) endTour(); else { tourStep++; renderTour(); } };
    $("#tourPrev").onclick = () => { if (tourStep > 0) { tourStep--; renderTour(); } };
    $("#tourClose").onclick = endTour;
    if (tg && tg.BackButton) tg.BackButton.onClick(() => { closeSheet(); closeMenu(); });
    window.addEventListener("resize", () => { if (!$("#tour").hidden) renderTour(); });
  }

  setInterval(() => { $("#clock").textContent = new Date().toLocaleTimeString("ru-RU", { timeZone: tzSafe() }); if (S.open.length) renderPositionBadge(); }, 1000);

  // ------------------------------------------------------------------ boot
  async function boot() {
    if (tg) {
      tg.ready();
      tg.expand();
      try { tg.setHeaderColor("#131a26"); tg.setBackgroundColor("#0f141d"); } catch (_) { /* older clients */ }
    }
    bind();
    if (window.LightweightCharts) {
      S.chart = new window.PriceChart($("#chart"), $("#rsiChart"));
      S.chart.onNeedHistory = loadOlderCandles;
    } else {
      // graceful fallback: keep the app usable without the chart library
      $("#chart").innerHTML = '<div class="empty" style="height:100%">График недоступен: не загрузилась библиотека графиков</div>';
      S.chart = { indicators: { ma50: false, ma200: false, rsi: false }, type: "candles", setData() {}, clear() {}, prependHistory() {}, tick() {}, fit() {}, setPositions() {}, setType(t) { this.type = t; }, toggleIndicator(k) { this.indicators[k] = !this.indicators[k]; }, applyTheme() {}, _resize() {} };
    }
    renderIndChips();
    try {
      S.cfg = await api("/api/config");
      S.user = await api("/api/user");
    } catch (e) {
      document.body.insertAdjacentHTML("afterbegin", `<div class="warn" style="margin:12px">${esc(e.message)}. Откройте платформу через кнопку «Платформа» в боте.</div>`);
      return;
    }
    const saved = localStorageGet("pair");
    $("#historyPair").insertAdjacentHTML("beforeend", S.cfg.pairs.map((p) => `<option>${esc(p)}</option>`).join(""));
    if (saved && S.cfg.pairs.includes(saved)) S.pair = saved;
    $("#expiration").innerHTML = S.cfg.expirations.map((x) => `<option value="${x}">${x}</option>`).join("");
    $("#expiration").value = S.user.expiration;
    renderHeader();
    if (S.chart) { S.chart.applyTheme(); applyChartPrefs(); }
    await pollTickers();
    await loadCandles();
    await pollOpen();
    setInterval(pollTickers, 1000);
    setInterval(pollOpen, 2500);
    setInterval(refreshUser, 15000);
    setInterval(pollSession, 2000);
    setInterval(loadOrders, 5000);
    setInterval(() => loadCandles(false), 30000);
    const tab = params.get("tab") || (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param);
    if (["history", "copy", "support", "trade"].includes(tab)) showTab(tab);
    else if (["wallet", "settings", "profile", "levels", "withdraw", "ai", "wheel", "notifications", "funding"].includes(tab)) openByName(tab);
    if (!(S.user.settings || {}).onboarding_done && !tab) setTimeout(startOnboarding, 600);
  }
  boot();
})();

