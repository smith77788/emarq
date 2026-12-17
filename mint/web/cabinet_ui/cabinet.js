(function(){
  "use strict";
  var T = window.__T || {};
  var tg = null, initData = "";
  try { tg = Telegram.WebApp; tg.ready(); tg.expand(); initData = tg.initData || ""; } catch (e) {}
  var app = document.getElementById("app");
  var tabsEl = document.getElementById("tabs");
  var refreshBtn = document.getElementById("refresh");
  document.getElementById("custody").textContent = T.custody || "";
  var state = { tab: "profile", data: null };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }

  // Amounts are shown exactly as the API returned them, only formatted (no rounding of meaning).
  function money(v, cur) {
    if (v === null || v === undefined || v === "") return "—";
    var n = Number(v);
    if (!isFinite(n)) return String(v);
    try {
      return new Intl.NumberFormat(document.documentElement.lang || "en",
        { style: "currency", currency: cur || "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
    } catch (e) { return n.toFixed(2) + " " + (cur || "USD"); }
  }
  function when(ms) {
    if (!ms) return "—";
    try { return new Date(Number(ms)).toLocaleString(document.documentElement.lang || "en"); }
    catch (e) { return String(ms); }
  }
  function row(card, k, v) {
    var r = el("div", "row"); r.appendChild(el("span", "k", k)); r.appendChild(el("span", "v", v)); card.appendChild(r);
  }
  function openExternal(url) {
    if (!url) return;
    // Telegram's openLink hands the page to the phone's browser, outside the Telegram webview.
    try { tg.openLink(url, { try_instant_view: false }); } catch (e) { location.href = url; }
  }
  function openTelegram(url) {
    if (!url) return;
    try { tg.openTelegramLink(url); } catch (e) { location.href = url; }
  }
  function isTelegramUrl(u) { return /^https:\/\/(t\.me|telegram\.me)\//i.test(u || ""); }

  function message(text, cls, btnText, onClick) {
    clear(app); tabsEl.hidden = true; refreshBtn.hidden = true;
    var box = el("div", "center " + (cls || "muted"), text);
    app.appendChild(box);
    if (btnText) {
      var b = el("button", "btn", btnText); b.type = "button"; b.style.marginTop = "18px";
      b.onclick = onClick; app.appendChild(b);
    }
  }

  function sideCard(title, side) {
    var c = el("section", "card");
    c.appendChild(el("h2", null, title));
    if (!side) { c.appendChild(el("div", "sub", "—")); return c; }
    var cur = side.currency || "USD";
    c.appendChild(el("div", "big", money(side.available, cur)));
    row(c, T.available, money(side.available, cur));
    row(c, T.held, money(side.held, cur));
    row(c, T.total, money(side.total, cur));
    if (side.usd && side.currency && side.currency !== "USD") row(c, T.total + " (USD)", money(side.usd.total, "USD"));
    return c;
  }

  function renderProfile(d) {
    var a = d.account || {}, L = d.links || {};
    var acts = el("div", "actions");
    var dep = el("a", "btn", T.deposit); dep.href = L.deposit || "#";
    var wd = el("a", "btn alt", T.withdraw); wd.href = L.withdraw || "#";
    acts.appendChild(dep); acts.appendChild(wd); app.appendChild(acts);

    app.appendChild(sideCard(T.real, a.real));
    app.appendChild(sideCard(T.demo, a.demo));

    var info = el("section", "card");
    row(info, T.account_id, a.id === undefined || a.id === null ? "—" : a.id);
    if (a.email) row(info, T.email, a.email);
    if (a.level && a.level.code) row(info, T.level, a.level.code);
    if (a.min_trade_amount !== undefined && a.min_trade_amount !== null) row(info, T.min_trade, money(a.min_trade_amount, "USD"));
    app.appendChild(info);

    var p = d.payments, pc = el("section", "card");
    pc.appendChild(el("h2", null, T.funding));
    if (!p) { pc.appendChild(el("div", "sub", T.payments_na)); }
    else {
      var dp = p.deposits || {}, wp = p.withdrawals || {};
      row(pc, T.deposited, money(dp.total, "USD") + " · " + (dp.count || 0));
      row(pc, T.withdrawn, money(wp.total, "USD") + " · " + (wp.count || 0));
      row(pc, T.last_deposit, p.last_deposit ? money(p.last_deposit.sum, "USD") + " · " + when(p.last_deposit.timestamp) : T.never);
    }
    app.appendChild(pc);
    app.appendChild(el("div", "sub center", T.updated + ": " + new Date().toLocaleTimeString(document.documentElement.lang || "en")));
  }

  function renderSupport(d) {
    var L = d.links || {}, any = false;
    function block(title, text, url, external) {
      if (!url) return;
      any = true;
      var c = el("section", "card support");
      c.appendChild(el("h2", null, title));
      c.appendChild(el("p", null, text));
      var b = el("button", "btn", title); b.type = "button";
      b.onclick = function(){ if (!external && isTelegramUrl(url)) openTelegram(url); else openExternal(url); };
      c.appendChild(b); app.appendChild(c);
    }
    block(T.support_mint, T.support_mint_x, L.mint_support, false);
    block(T.support_binodex, T.support_binodex_x, L.binodex_support, true);
    if (!any) app.appendChild(el("div", "center muted", T.support_none));
  }

  var TABS = [["profile", "tab_profile"], ["support", "tab_support"]];
  function renderTabs() {
    clear(tabsEl); tabsEl.hidden = false;
    TABS.forEach(function(x){
      var b = el("button", null, T[x[1]]); b.type = "button";
      b.setAttribute("role", "tab"); b.setAttribute("aria-selected", state.tab === x[0] ? "true" : "false");
      b.onclick = function(){ state.tab = x[0]; render(); };
      tabsEl.appendChild(b);
    });
  }
  function render() {
    var d = state.data; if (!d) return;
    clear(app); renderTabs(); refreshBtn.hidden = false; refreshBtn.textContent = T.refresh;
    if (state.tab === "support") renderSupport(d); else renderProfile(d);
  }

  function load() {
    if (!initData) { message(T.err_auth, "err"); return; }
    fetch("/api/cabinet/me", { method: "POST", headers: { "Content-Type": "application/json" },
                               body: JSON.stringify({ tgdata: initData }) })
      .then(function(r){ return r.json().catch(function(){ return { error: "server" }; }); })
      .then(function(j){
        if (j.t) { T = j.t; document.getElementById("custody").textContent = T.custody || ""; }
        var L = j.links || {};
        if (j.error === "auth") { message(T.err_auth, "err"); return; }
        if (j.error) { message(T.err_api, "err", T.retry, load); return; }
        if (j.need === "login") { message(T.need_login, "muted", T.sign_in, function(){ location.href = L.login; }); return; }
        if (j.need === "bot") { message(T.need_bot, "muted", T.open_bot, function(){ openTelegram(L.bot); }); return; }
        state.data = j; render();
      })
      .catch(function(){ message(T.err_net, "err", T.retry, load); });
  }
  refreshBtn.onclick = load;
  load();
})();
