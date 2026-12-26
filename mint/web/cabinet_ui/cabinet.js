(function(){
  "use strict";
  var T = window.__T || {};
  var tg = null, initData = "";
  try { tg = Telegram.WebApp; tg.ready(); tg.expand(); initData = tg.initData || ""; } catch (e) {}
  var app = document.getElementById("app");
  var tabsEl = document.getElementById("tabs");
  var refreshBtn = document.getElementById("refresh");
  document.getElementById("custody").textContent = T.custody || "";
  var entry = new URLSearchParams(location.search);
  var state = { tab: entry.get("tab") === "trade" ? "trade" : "profile", data: null };
  var requestedMode = entry.get("mode");
  var initialMode = state.tab === "trade" && ["options", "forex", "futures", "predict", "copy"].includes(requestedMode)
    ? requestedMode : "options";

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
    stopTimers(); clear(app); tabsEl.hidden = true; refreshBtn.hidden = true;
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


  // ───────────── Trading mode: digital options (Broker API REST) ─────────────
  var TR = { acc: "demo", mode: initialMode, pairs: null, asset: null, duration: null,
             open: [], hist: [], histOffset: 0, histMore: false, timers: [], busy: false };
  var DURATIONS = [15, 30, 60, 120, 180, 300, 600, 900, 1800, 3600];

  function api(action, extra) {
    var body = { tgdata: initData };
    for (var k in (extra || {})) body[k] = extra[k];
    return fetch("/api/cabinet/" + action, { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify(body) })
      .then(function(r){ return r.json().catch(function(){ return { error: "server" }; }); });
  }
  function stopTimers() { TR.timers.forEach(function(t){ clearInterval(t); }); TR.timers = []; }
  function every(ms, fn) { TR.timers.push(setInterval(fn, ms)); }
  function toast(text) {
    var t = el("div", "toast", text); document.body.appendChild(t);
    setTimeout(function(){ if (t.parentNode) t.parentNode.removeChild(t); }, 3500);
  }
  function fmtDur(s) { return s < 60 ? s + " " + T.sec : Math.round(s / 60) + " " + T.min; }
  function nonce() {
    var a = new Uint8Array(12);
    try { crypto.getRandomValues(a); } catch (e) { for (var i = 0; i < a.length; i++) a[i] = Math.floor(Math.random() * 256); }
    return Array.prototype.map.call(a, function(b){ return ("0" + b.toString(16)).slice(-2); }).join("");
  }
  function side() { var a = (state.data && state.data.account) || {}; return a[TR.acc] || null; }
  function pairById(id) { return (TR.pairs || []).filter(function(p){ return p.id === id; })[0] || null; }
  function pairName(p) { return p ? p.symbol + (p.is_otc ? " OTC" : "") : "—"; }
  function isOpen(p) { return p && Number(p.scheduled_until || 0) === 0; }

  function drawChart(box, candles, dig) {
    clear(box);
    if (!candles || candles.length < 2) { box.appendChild(el("div", "note", T.chart_na)); return; }
    var closes = candles.map(function(c){ return Number(c[4]); });
    var lo = Math.min.apply(null, closes), hi = Math.max.apply(null, closes), span = (hi - lo) || 1;
    var W = 300, H = 150, n = closes.length;
    var pts = closes.map(function(v, i){
      return (i * W / (n - 1)).toFixed(1) + "," + (H - 6 - (v - lo) / span * (H - 12)).toFixed(1);
    }).join(" ");
    var NS = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("class", "chart");
    var line = document.createElementNS(NS, "polyline");
    line.setAttribute("points", pts); line.setAttribute("fill", "none");
    line.setAttribute("stroke", "currentColor"); line.setAttribute("stroke-width", "2");
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.appendChild(line); box.appendChild(svg);
    var p = pairById(TR.asset), last = candles[candles.length - 1][4];
    if (dig === undefined) dig = p && p.digits;
    box.appendChild(el("div", "price", T.price + ": " + (dig ? Number(last).toFixed(dig) : last)));
  }

  function loadChart(box) {
    if (!TR.asset) return;
    var asked = TR.asset;
    api("chart", { asset_id: asked, interval: "5s" }).then(function(j){
      if (asked !== TR.asset || state.tab !== "trade") return;
      drawChart(box, j && j.candles);
    }).catch(function(){});
  }

  function tradeLine(t, closed) {
    var r = el("div", "trow"), l1 = el("div", "l1"), l2 = el("div", "l2");
    var p = pairById(t.asset_id);
    l1.appendChild(el("span", null, pairName(p) + " · " + (t.action === "up" ? "▲ " + T.up : "▼ " + T.down)));
    var cur = t.currency || "USD";
    var stake = t.amount_local !== undefined ? t.amount_local : t.amount;
    l1.appendChild(el("span", null, money(stake, t.amount_local !== undefined ? cur : "USD")));
    r.appendChild(l1);
    if (closed) {
      var pr = t.profit_local !== undefined ? t.profit_local : t.profit;
      var pc = t.profit_local !== undefined ? cur : "USD";
      var n = Number(pr), cls = n > 0 ? "pos" : n < 0 ? "neg" : "";
      var label = n > 0 ? T.win : n < 0 ? T.loss : T.refund;
      var v = el("span", cls, label + ": " + money(pr, pc));
      l2.appendChild(v); l2.appendChild(document.createTextNode(" · " + when(t.close_timestamp)));
    } else {
      var pp = t.potential_profit_local !== undefined ? t.potential_profit_local : t.potential_profit;
      if (pp !== undefined) l2.appendChild(document.createTextNode(T.potential + ": " + money(pp, t.potential_profit_local !== undefined ? cur : "USD") + " · "));
      var cd = el("span", "cd"); cd.setAttribute("data-close", String(t.close_timestamp || ""));
      l2.appendChild(cd);
    }
    r.appendChild(l2); return r;
  }
  function tickCountdowns() {
    var now = Date.now();
    Array.prototype.forEach.call(document.querySelectorAll(".cd"), function(n){
      var c = Number(n.getAttribute("data-close") || 0);
      if (!c) { n.textContent = ""; return; }
      var s = Math.max(0, Math.round((c - now) / 1000));
      n.textContent = Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
    });
  }

  function loadTrades(openBox, histBox, moreBtn, append) {
    var isDemo = TR.acc === "demo";
    api("trades", { status: "open", is_demo: isDemo }).then(function(j){
      if (state.tab !== "trade" || (TR.acc === "demo") !== isDemo) return;
      if (j.need === "login") { load(); return; }
      if (j.error) return;
      var had = TR.open.length; TR.open = j.trades || [];
      clear(openBox);
      if (!TR.open.length) openBox.appendChild(el("div", "note", T.no_open));
      TR.open.forEach(function(t){ openBox.appendChild(tradeLine(t, false)); });
      tickCountdowns();
      if (had > TR.open.length && !append) loadHist(histBox, moreBtn, false);
    }).catch(function(){});
    if (append !== undefined) loadHist(histBox, moreBtn, append);
  }
  function loadHist(histBox, moreBtn, append) {
    var isDemo = TR.acc === "demo", offset = append ? TR.histOffset : 0;
    api("trades", { status: "closed", is_demo: isDemo, offset: offset }).then(function(j){
      if (state.tab !== "trade" || (TR.acc === "demo") !== isDemo || j.error || j.need) return;
      var rows = j.trades || [];
      TR.hist = append ? TR.hist.concat(rows) : rows;
      TR.histOffset = offset + rows.length; TR.histMore = rows.length >= 30;
      clear(histBox);
      if (!TR.hist.length) histBox.appendChild(el("div", "note", T.no_history));
      TR.hist.forEach(function(t){ histBox.appendChild(tradeLine(t, true)); });
      moreBtn.hidden = !TR.histMore;
    }).catch(function(){});
  }

  function trError(j) {
    if (j && j.error === "trade") {
      var msg = T[j.reason] || T.e_trade, ex = j.extra || {};
      return msg.replace(/\{(min_balance|max_stop_balance|min|max)\}/g, function(_m, k){
        return ex[k] !== undefined && ex[k] !== null ? String(ex[k]) : "—"; });
    }
    if (j && j.error === "auth") return T.err_auth;
    return T.e_trade;
  }

  function renderTrade(d) {
    var a = d.account || {};
    // Account switch
    var seg = el("div", "seg");
    [["demo", T.acc_demo], ["real", T.acc_real]].forEach(function(x){
      var b = el("button", null, x[1]); b.type = "button";
      b.setAttribute("aria-pressed", TR.acc === x[0] ? "true" : "false");
      b.onclick = function(){ if (TR.acc !== x[0]) { TR.acc = x[0]; TR.hist = []; TR.open = []; PR.book = null; render(); } };
      seg.appendChild(b);
    });
    seg.hidden = TR.mode === "copy";   // copy trading has no demo: it always trades the real balance
    app.appendChild(seg);
    if (TR.mode === "copy") TR.acc = "real";
    var sd = side(), cur = (sd && sd.currency) || "USD";
    var bal = el("section", "card"); bal.hidden = TR.mode === "forex";   // forex has its own margin account
    row(bal, T.balance + " · " + (TR.acc === "demo" ? T.acc_demo : T.acc_real), money(sd && sd.available, cur));
    var balV = bal.querySelector(".v");
    app.appendChild(bal);

    // Mode switcher: only modes the Broker API lets us trade natively are listed.
    var modes = el("div", "seg modes"); modes.setAttribute("aria-label", T.mode);
    [["options", T.mode_options], ["forex", T.mode_forex], ["futures", T.mode_futures], ["predict", T.mode_predict], ["copy", T.mode_copy]].forEach(function(x){
      var b = el("button", null, x[1]); b.type = "button";
      b.setAttribute("aria-pressed", TR.mode === x[0] ? "true" : "false");
      b.onclick = function(){
        // Copy trades the real balance only; leaving it restores the account the lead had picked.
        if (x[0] === "copy" && TR.mode !== "copy") TR.accKeep = TR.acc;
        if (TR.mode === "copy" && x[0] !== "copy" && TR.accKeep && TR.accKeep !== TR.acc) {
          TR.acc = TR.accKeep; TR.hist = []; TR.open = []; PR.book = null;
        }
        TR.mode = x[0]; render(); };
      modes.appendChild(b);
    });
    app.appendChild(modes);
    if (TR.mode === "forex") { renderForex(); return; }
    if (TR.mode === "futures") { renderFutures(balV); return; }
    if (TR.mode === "copy") { renderCopy(); return; }
    if (TR.mode === "predict") { renderPredict(); return; }

    var card = el("section", "card"); app.appendChild(card);
    if (!TR.pairs) {
      card.appendChild(el("div", "center muted", T.loading));
      api("pairs").then(function(j){
        if (!j || j.error || !j.pairs) { clear(card); card.appendChild(el("div", "note", T.err_api)); return; }
        TR.pairs = j.pairs.slice().sort(function(x, y){
          return (isOpen(y) - isOpen(x)) || (Number(y.payout || 0) - Number(x.payout || 0)); });
        if (state.tab === "trade") render();
      }).catch(function(){ clear(card); card.appendChild(el("div", "note", T.err_net)); });
      return;
    }
    if (!TR.asset || !pairById(TR.asset)) { var f = TR.pairs.filter(isOpen)[0] || TR.pairs[0]; TR.asset = f ? f.id : null; }
    var p = pairById(TR.asset);

    card.appendChild(el("label", "f", T.pair));
    var sel = el("select"); 
    TR.pairs.forEach(function(x){
      var o = el("option", null, pairName(x) + (isOpen(x) ? " · " + x.payout + "%" : " · " + T.closed_market));
      o.value = String(x.id); o.disabled = !isOpen(x); if (x.id === TR.asset) o.selected = true; sel.appendChild(o);
    });
    sel.onchange = function(){ TR.asset = Number(sel.value); TR.duration = null; render(); };
    card.appendChild(sel);

    var chartBox = el("div"); chartBox.style.color = "var(--accent)"; card.appendChild(chartBox);
    chartBox.appendChild(el("div", "note", T.loading));

    var two = el("div", "two"), c1 = el("div"), c2 = el("div");
    c1.appendChild(el("label", "f", T.stake + " (" + cur + ")"));
    var amt = el("input"); amt.type = "text"; amt.inputMode = "decimal"; amt.autocomplete = "off";
    amt.value = TR.lastAmount || ""; amt.placeholder = "0";
    amt.oninput = function(){ TR.lastAmount = amt.value; };
    c1.appendChild(amt);
    c2.appendChild(el("label", "f", T.duration));
    var dsel = el("select");
    var lo = Number(p && p.min_timeframe || 0), hi = Number(p && p.max_timeframe || 0);
    var ds = DURATIONS.filter(function(s){ return s >= lo && s <= hi; });
    if (!TR.duration || ds.indexOf(TR.duration) < 0) TR.duration = ds.indexOf(60) >= 0 ? 60 : ds[0];
    ds.forEach(function(s){ var o = el("option", null, fmtDur(s)); o.value = String(s); if (s === TR.duration) o.selected = true; dsel.appendChild(o); });
    dsel.onchange = function(){ TR.duration = Number(dsel.value); };
    c2.appendChild(dsel);
    two.appendChild(c1); two.appendChild(c2); card.appendChild(two);
    if (p) card.appendChild(el("div", "note", T.payout + ": " + p.payout + "% · " + T.min_trade + ": " + money(a.min_trade_amount, "USD")));

    var ud = el("div", "updown");
    var up = el("button", "up", "▲ " + T.up), dn = el("button", "down", "▼ " + T.down);
    up.type = dn.type = "button";
    if (!isOpen(p) || !ds.length) { up.disabled = dn.disabled = true; }
    ud.appendChild(up); ud.appendChild(dn); card.appendChild(ud);
    card.appendChild(el("div", "note", T.risk));

    var ob = el("section", "card"); ob.appendChild(el("h2", null, T.open_trades));
    var openBox = el("div"); ob.appendChild(openBox); app.appendChild(ob);
    var hb = el("section", "card"); hb.appendChild(el("h2", null, T.history));
    var histBox = el("div"); hb.appendChild(histBox);
    var more = el("button", "btn alt", T.more); more.type = "button"; more.hidden = true; more.style.marginTop = "10px";
    hb.appendChild(more); app.appendChild(hb);
    more.onclick = function(){ loadHist(histBox, more, true); };

    function place(action) {
      if (TR.busy) return;
      var v = String(amt.value || "").trim().replace(",", ".");
      if (!/^\d{1,9}(\.\d{1,2})?$/.test(v) || Number(v) <= 0) { toast(T.e_amount); return; }
      var dirText = action === "up" ? T.up : T.down;
      var go = function(){
        TR.busy = true; up.disabled = dn.disabled = true;
        api("open", { asset_id: TR.asset, amount: v, action: action, duration: TR.duration,
                      is_demo: TR.acc === "demo", currency: cur, nonce: nonce() })
          .then(function(j){
            if (j.need === "login") { load(); return; }
            if (j.error) { toast(trError(j)); return; }
            toast(T.opened); loadTrades(openBox, histBox, more);
            api("me").then(function(m){
              if (m && m.account) { state.data.account = m.account; var s2 = side(); if (s2) balV.textContent = money(s2.available, s2.currency || "USD"); }
            }).catch(function(){});
          })
          .catch(function(){ toast(T.err_net); })
          .then(function(){ TR.busy = false; up.disabled = dn.disabled = !isOpen(p); });
      };
      if (TR.acc === "real") {
        var q = (T.confirm_real || "").replace("{amount}", v).replace("{cur}", cur)
                  .replace("{dir}", dirText).replace("{time}", fmtDur(TR.duration));
        try { tg.showConfirm(q, function(ok){ if (ok) go(); }); }
        catch (e) { if (window.confirm(q)) go(); }
      } else { go(); }
    }
    up.onclick = function(){ place("up"); };
    dn.onclick = function(){ place("down"); };

    loadChart(chartBox);
    loadTrades(openBox, histBox, more, false);
    every(5000, function(){ loadChart(chartBox); });
    every(1000, tickCountdowns);
    every(4000, function(){ if (TR.open.length) loadTrades(openBox, histBox, more); });
  }


  // ───────────── Trading mode: Forex (Broker API socket, held by our server) ─────────────
  var FX = { pairs: null, asset: null, state: null, lastVol: "", lastSl: "", lastTp: "" };
  function pick(o, keys) { for (var i = 0; i < keys.length; i++) { if (o && o[keys[i]] !== undefined && o[keys[i]] !== null) return o[keys[i]]; } return undefined; }
  function fxPair(id) { return (FX.pairs || []).filter(function(p){ return p.id === id; })[0] || null; }
  function px(v, p) { if (v === undefined || v === null || v === "") return "—"; var n = Number(v); return isFinite(n) && p && p.digits !== undefined ? n.toFixed(p.digits) : String(v); }

  function renderForex() {
    var accCard = el("section", "card"); app.appendChild(accCard);
    accCard.appendChild(el("div", "note", T.connecting));
    var card = el("section", "card"); app.appendChild(card);
    var posCard = el("section", "card"); posCard.appendChild(el("h2", null, T.positions));
    var posBox = el("div"); posCard.appendChild(posBox); app.appendChild(posCard);
    var dealCard = el("section", "card"); dealCard.appendChild(el("h2", null, T.deals));
    var dealBox = el("div"); dealCard.appendChild(dealBox); app.appendChild(dealCard);

    if (!FX.pairs) {
      card.appendChild(el("div", "center muted", T.loading));
      api("fx_pairs").then(function(j){
        if (!j || j.error || !j.pairs) { clear(card); card.appendChild(el("div", "note", T.err_api)); return; }
        FX.pairs = j.pairs.filter(function(p){ return p.trade_mode !== "disabled"; }).sort(function(a, b){
          return (Number(b.is_open === true) - Number(a.is_open === true)) || String(a.symbol).localeCompare(String(b.symbol)); });
        if (state.tab === "trade" && TR.mode === "forex") render();
      }).catch(function(){ clear(card); card.appendChild(el("div", "note", T.err_net)); });
      return;
    }
    if (!FX.asset || !fxPair(FX.asset)) { var f = FX.pairs.filter(function(p){ return p.is_open === true; })[0] || FX.pairs[0]; FX.asset = f ? f.id : null; }
    var p = fxPair(FX.asset);

    card.appendChild(el("label", "f", T.pair));
    var sel = el("select");
    FX.pairs.forEach(function(x){
      var o = el("option", null, x.symbol + (x.is_open === true ? "" : " · " + T.closed_market));
      o.value = String(x.id); if (x.id === FX.asset) o.selected = true; sel.appendChild(o);
    });
    sel.onchange = function(){ FX.asset = Number(sel.value); FX.lastVol = ""; render(); };
    card.appendChild(sel);

    var quote = el("div", "two"), qb = el("div"), qa = el("div");
    qb.appendChild(el("div", "note", T.bid)); var bidV = el("div", "price", "—"); qb.appendChild(bidV);
    qa.appendChild(el("div", "note", T.ask)); var askV = el("div", "price", "—"); qa.appendChild(askV);
    quote.appendChild(qb); quote.appendChild(qa); card.appendChild(quote);
    var stale = el("div", "note neg", T.quote_stale); stale.hidden = true; card.appendChild(stale);

    card.appendChild(el("label", "f", T.volume));
    var vol = el("input"); vol.type = "text"; vol.inputMode = "decimal"; vol.autocomplete = "off";
    vol.value = FX.lastVol || (p ? String(p.min_volume) : ""); vol.oninput = function(){ FX.lastVol = vol.value; };
    card.appendChild(vol);
    if (p) card.appendChild(el("div", "note", p.min_volume + " – " + p.max_volume + " · " + T.leverage + " ≤ 1:" + p.max_leverage));
    var two = el("div", "two"), c1 = el("div"), c2 = el("div");
    c1.appendChild(el("label", "f", T.sl + " (" + T.optional + ")"));
    var sl = el("input"); sl.type = "text"; sl.inputMode = "decimal"; sl.value = FX.lastSl; sl.oninput = function(){ FX.lastSl = sl.value; }; c1.appendChild(sl);
    c2.appendChild(el("label", "f", T.tp + " (" + T.optional + ")"));
    var tp = el("input"); tp.type = "text"; tp.inputMode = "decimal"; tp.value = FX.lastTp; tp.oninput = function(){ FX.lastTp = tp.value; }; c2.appendChild(tp);
    two.appendChild(c1); two.appendChild(c2); card.appendChild(two);

    var ud = el("div", "updown");
    var buy = el("button", "up", T.buy), sellB = el("button", "down", T.sell);
    buy.type = sellB.type = "button"; buy.disabled = sellB.disabled = true;
    ud.appendChild(sellB); ud.appendChild(buy); card.appendChild(ud);
    card.appendChild(el("div", "note", T.fx_risk));

    var quoteNow = null;
    function paintAccount(a) {
      clear(accCard);
      if (!a) { accCard.appendChild(el("div", "note", T.connecting)); return; }
      var cur = a.currency || "USD";
      accCard.appendChild(el("div", "big", money(a.equity, cur)));
      row(accCard, T.equity, money(a.equity, cur));
      row(accCard, T.free_margin, money(a.free_margin, cur));
      row(accCard, T.margin, money(a.margin, cur));
      row(accCard, T.margin_level, a.margin_level === null || a.margin_level === undefined ? "—" : Number(a.margin_level).toFixed(2) + "%");
      if (a.leverage) row(accCard, T.leverage, "1:" + a.leverage);
    }
    function posLine(x, cur) {
      var r = el("div", "trow"), l1 = el("div", "l1"), l2 = el("div", "l2");
      var pp = fxPair(pick(x, ["asset_id"]));
      var side2 = x.side === "buy" ? "▲ " + T.buy : x.side === "sell" ? "▼ " + T.sell : (x.side || "");
      l1.appendChild(el("span", null, (pp ? pp.symbol : "#" + x.asset_id) + " · " + side2 + " · " + pick(x, ["volume"])));
      var pnl = pick(x, ["profit", "floating_pnl", "pnl"]);
      if (pnl !== undefined) { var n = Number(pnl); l1.appendChild(el("span", n > 0 ? "pos" : n < 0 ? "neg" : "", money(pnl, cur))); }
      r.appendChild(l1);
      var bits = [];
      var op = pick(x, ["open_price", "price"]); if (op !== undefined) bits.push(T.price + " " + px(op, pp));
      if (x.sl) bits.push(T.sl + " " + px(x.sl, pp));
      if (x.tp) bits.push(T.tp + " " + px(x.tp, pp));
      l2.textContent = bits.join(" · "); r.appendChild(l2);
      return r;
    }
    function paint(st) {
      FX.state = st; paintAccount(st.account);
      var cur = (st.account && st.account.currency) || "USD";
      var q = st.quote; quoteNow = q;
      bidV.textContent = q ? px(q.bid, p) : "—"; askV.textContent = q ? px(q.ask, p) : "—";
      stale.hidden = !(q && q.live === false);
      var can = !!(p && p.is_open === true && p.trade_mode === "full" && q && q.live !== false && st.ready);
      buy.disabled = sellB.disabled = !can || FX.busy;
      clear(posBox);
      if (st.margin_call) posBox.appendChild(el("div", "note neg", T.margin_call_warn));
      if (!st.positions || !st.positions.length) posBox.appendChild(el("div", "note", T.no_positions));
      (st.positions || []).forEach(function(x){
        var line = posLine(x, cur);
        var cb = el("button", "btn alt", T.close); cb.type = "button"; cb.style.marginTop = "6px";
        cb.onclick = function(){ closePos(x.id); };
        line.appendChild(cb); posBox.appendChild(line);
      });
      if (st.orders && st.orders.length) {
        posBox.appendChild(el("h2", null, T.pending));
        st.orders.forEach(function(o){ posBox.appendChild(posLine(o, cur)); });
      }
      clear(dealBox);
      if (!st.deals || !st.deals.length) dealBox.appendChild(el("div", "note", T.no_deals));
      (st.deals || []).forEach(function(dl){
        var r = el("div", "trow"), l1 = el("div", "l1");
        var pp = fxPair(dl.asset_id);
        l1.appendChild(el("span", null, (pp ? pp.symbol : (dl.asset_id ? "#" + dl.asset_id : "")) + (dl.volume !== undefined ? " · " + dl.volume : "") + (dl.reason ? " · " + dl.reason : "")));
        var pr = pick(dl, ["profit", "balance_change"]), n = Number(pr);
        l1.appendChild(el("span", n > 0 ? "pos" : n < 0 ? "neg" : "", pr === undefined ? "—" : money(pr, cur)));
        r.appendChild(l1); dealBox.appendChild(r);
      });
    }
    function poll() {
      var isDemo = TR.acc === "demo", asked = FX.asset;
      api("fx_state", { is_demo: isDemo, asset_id: asked }).then(function(j){
        if (state.tab !== "trade" || TR.mode !== "forex" || (TR.acc === "demo") !== isDemo || asked !== FX.asset) return;
        if (j.need === "login") { load(); return; }
        if (j.error) { clear(accCard); accCard.appendChild(el("div", "note", T.err_api)); return; }
        paint(j);
      }).catch(function(){});
    }
    function send(action, extra, okText) {
      FX.busy = true; buy.disabled = sellB.disabled = true;
      var body = { is_demo: TR.acc === "demo", nonce: nonce() };
      for (var k in extra) body[k] = extra[k];
      return api(action, body).then(function(j){
        if (j.need === "login") { load(); return; }
        if (j.error) { toast(trError(j)); return; }
        toast(okText); poll();
      }).catch(function(){ toast(T.err_net); }).then(function(){ FX.busy = false; poll(); });
    }
    function place(side2) {
      if (FX.busy || !p) return;
      var v = String(vol.value || "").trim().replace(",", ".");
      if (!/^\d{1,9}(\.\d{1,8})?$/.test(v) || Number(v) <= 0) { toast(T.e_volume); return; }
      var price = quoteNow ? (side2 === "buy" ? quoteNow.ask : quoteNow.bid) : null;
      var extra = { asset_id: p.id, side: side2, volume: v };
      if (price !== null && price !== undefined) extra.price = String(price);
      var s1 = String(sl.value || "").trim(), t1 = String(tp.value || "").trim();
      if (s1) extra.sl = s1.replace(",", "."); if (t1) extra.tp = t1.replace(",", ".");
      var go = function(){ send("fx_order", extra, T.fx_opened); };
      if (TR.acc === "real") {
        var q = (T.fx_confirm_real || "").replace("{side}", side2 === "buy" ? T.buy : T.sell)
          .replace("{volume}", v).replace("{pair}", p.symbol).replace("{price}", px(price, p));
        try { tg.showConfirm(q, function(ok){ if (ok) go(); }); } catch (e) { if (window.confirm(q)) go(); }
      } else go();
    }
    function closePos(id) {
      if (FX.busy) return;
      var go = function(){ send("fx_close", { position_id: id }, T.fx_closed); };
      try { tg.showConfirm(T.fx_close_confirm, function(ok){ if (ok) go(); }); } catch (e) { if (window.confirm(T.fx_close_confirm)) go(); }
    }
    buy.onclick = function(){ place("buy"); };
    sellB.onclick = function(){ place("sell"); };
    poll();
    every(1500, poll);
  }

  // ───────────── Trading mode: Futures (Broker API socket; price and chart from Bybit linear) ─────────────
  var FU = { pairs: null, asset: null, lev: 1, lastCol: "", busy: false, edit: null };
  var LEVS = [1, 2, 3, 5, 10, 20, 50, 100];
  function fuPair(id) { return (FU.pairs || []).filter(function(p){ return p.id === id; })[0] || null; }
  function fuTrigger(t) { return t ? (T["fu_trig_" + t] || t) : T.fu_trig_manual; }

  function renderFutures(balV) {
    var card = el("section", "card"); app.appendChild(card);
    var posCard = el("section", "card"); posCard.appendChild(el("h2", null, T.positions));
    var posBox = el("div"); posCard.appendChild(posBox); app.appendChild(posCard);
    var histCard = el("section", "card"); histCard.appendChild(el("h2", null, T.deals));
    var histBox = el("div"); histCard.appendChild(histBox); app.appendChild(histCard);
    posBox.appendChild(el("div", "note", T.connecting));

    if (!FU.pairs) {
      card.appendChild(el("div", "center muted", T.loading));
      api("fu_pairs").then(function(j){
        if (!j || j.error || !j.pairs) { clear(card); card.appendChild(el("div", "note", T.err_api)); return; }
        FU.pairs = j.pairs.slice().sort(function(a, b){ return String(a.symbol).localeCompare(String(b.symbol)); });
        if (state.tab === "trade" && TR.mode === "futures") render();
      }).catch(function(){ clear(card); card.appendChild(el("div", "note", T.err_net)); });
      return;
    }
    if (!FU.asset || !fuPair(FU.asset)) { var f0 = FU.pairs.filter(function(x){ return x.symbol === "BTC"; })[0] || FU.pairs[0]; FU.asset = f0 ? f0.id : null; }
    var p = fuPair(FU.asset);
    if (!p) { card.appendChild(el("div", "note", T.err_api)); return; }
    var sd = side(), cur = (sd && sd.currency) || "USD";

    card.appendChild(el("label", "f", T.pair));
    var sel = el("select");
    FU.pairs.forEach(function(x){
      var o = el("option", null, x.symbol + " · ≤ ×" + x.max_leverage);
      o.value = String(x.id); if (x.id === FU.asset) o.selected = true; sel.appendChild(o);
    });
    sel.onchange = function(){ FU.asset = Number(sel.value); render(); };
    card.appendChild(sel);

    var quote = el("div", "two"), q1 = el("div"), q2 = el("div");
    q1.appendChild(el("div", "note", T.fu_last)); var lastV = el("div", "price", "—"); q1.appendChild(lastV);
    q2.appendChild(el("div", "note", T.fu_mark)); var markV = el("div", "price", "—"); q2.appendChild(markV);
    quote.appendChild(q1); quote.appendChild(q2); card.appendChild(quote);
    var chg = el("div", "note"); card.appendChild(chg);
    var chartBox = el("div"); chartBox.style.color = "var(--accent)"; card.appendChild(chartBox);
    var naNote = el("div", "note neg", T.fu_quote_na); naNote.hidden = true; card.appendChild(naNote);
    card.appendChild(el("div", "note", T.fu_source));

    var two = el("div", "two"), c1 = el("div"), c2 = el("div");
    c1.appendChild(el("label", "f", T.fu_collateral + " (" + cur + ")"));
    var col = el("input"); col.type = "text"; col.inputMode = "decimal"; col.autocomplete = "off"; col.placeholder = "0";
    col.value = FU.lastCol; col.oninput = function(){ FU.lastCol = col.value; }; c1.appendChild(col);
    c2.appendChild(el("label", "f", T.leverage));
    var lsel = el("select");
    var levs = LEVS.filter(function(v){ return v <= Number(p.max_leverage || 1); });
    if (levs.indexOf(FU.lev) < 0) FU.lev = 1;
    levs.forEach(function(v){ var o = el("option", null, "×" + v); o.value = String(v); if (v === FU.lev) o.selected = true; lsel.appendChild(o); });
    lsel.onchange = function(){ FU.lev = Number(lsel.value); };
    c2.appendChild(lsel);
    two.appendChild(c1); two.appendChild(c2); card.appendChild(two);

    var ud = el("div", "updown");
    var lng = el("button", "up", "▲ " + T.fu_long), sht = el("button", "down", "▼ " + T.fu_short);
    lng.type = sht.type = "button"; lng.disabled = sht.disabled = true;
    ud.appendChild(lng); ud.appendChild(sht); card.appendChild(ud);
    card.appendChild(el("div", "note", T.fu_risk));

    var ready = false;
    function digits(v) { return px(v, p); }
    function paintQuote(j) {
      var q = j && j.quote;
      naNote.hidden = !!q;
      lastV.textContent = q ? digits(q.last) : "—";
      markV.textContent = q ? digits(q.mark) : "—";
      var c = q ? num(q.change_24h) : null;
      chg.textContent = c === null ? "" : T.fu_change + ": " + (c > 0 ? "+" : "") + (c * 100).toFixed(2) + "%";
      chg.className = "note " + (c > 0 ? "pos" : c < 0 ? "neg" : "");
      if (j && j.candles !== undefined) drawChart(chartBox, j.candles, p.digits);
    }
    function pollQuote(withChart) {
      var asked = FU.asset;
      api("fu_quote", { asset_id: asked, chart: !!withChart }).then(function(j){
        if (state.tab !== "trade" || TR.mode !== "futures" || asked !== FU.asset) return;
        if (j && !j.error) paintQuote(j);
      }).catch(function(){});
    }
    function sideText(s) { return s === "long" ? "▲ " + T.fu_long : s === "short" ? "▼ " + T.fu_short : (s || ""); }
    function posLine(x) {
      var pp = fuPair(x.asset_id);
      var r = el("div", "trow"), l1 = el("div", "l1"), l2 = el("div", "l2");
      l1.appendChild(el("span", null, (pp ? pp.symbol : "#" + x.asset_id) + " · " + sideText(x.side) + " · ×" + x.leverage));
      l1.appendChild(el("span", null, T.margin + " " + money(x.margin, "USD")));
      r.appendChild(l1);
      var bits = [T.fu_entry + " " + px(x.entry_price, pp)];
      if (x.liquidation_price !== null && x.liquidation_price !== undefined) bits.push(T.fu_liq + " " + px(x.liquidation_price, pp));
      if (x.tp) bits.push(T.tp + " " + px(x.tp, pp));
      if (x.sl) bits.push(T.sl + " " + px(x.sl, pp));
      if (num(x.realized_pnl)) bits.push(T.fu_realized + " " + money(x.realized_pnl, "USD"));
      if (num(x.funding_paid)) bits.push(T.funding + " " + money(x.funding_paid, "USD"));
      l2.textContent = bits.join(" · "); r.appendChild(l2);
      return r;
    }
    function tpslForm(x, line) {
      var box = el("div"), two2 = el("div", "two"), a1 = el("div"), a2 = el("div");
      a1.appendChild(el("label", "f", T.tp)); var tpI = el("input"); tpI.type = "text"; tpI.inputMode = "decimal"; tpI.value = x.tp ? String(x.tp) : ""; a1.appendChild(tpI);
      a2.appendChild(el("label", "f", T.sl)); var slI = el("input"); slI.type = "text"; slI.inputMode = "decimal"; slI.value = x.sl ? String(x.sl) : ""; a2.appendChild(slI);
      two2.appendChild(a1); two2.appendChild(a2); box.appendChild(two2);
      box.appendChild(el("div", "note", T.fu_tpsl_hint));
      var save = el("button", "btn", T.cp_save); save.type = "button"; save.style.marginTop = "6px";
      var back = el("button", "btn alt", T.cancel); back.type = "button"; back.style.marginTop = "6px";
      save.onclick = function(){
        send("fu_tpsl", { position_id: x.id, tp: String(tpI.value || "").trim().replace(",", "."),
                          sl: String(slI.value || "").trim().replace(",", ".") }, T.fu_tpsl_saved, function(){ FU.edit = null; });
      };
      back.onclick = function(){ FU.edit = null; poll(); };
      box.appendChild(save); box.appendChild(back); line.appendChild(box);
    }
    function paint(st) {
      ready = !!st.ready;
      lng.disabled = sht.disabled = !ready || FU.busy;
      if (FU.edit !== null) return;   // don't wipe a TP/SL form being typed in
      clear(posBox);
      if (!st.positions || !st.positions.length) posBox.appendChild(el("div", "note", T.no_positions));
      (st.positions || []).forEach(function(x){
        var line = posLine(x), acts = el("div", "two");
        var cb = el("button", "btn alt", T.close); cb.type = "button";
        cb.onclick = function(){ closePos(x.id); };
        var eb = el("button", "btn alt", T.fu_tpsl); eb.type = "button";
        eb.onclick = function(){ FU.edit = x.id; clear(acts); tpslForm(x, line); };
        acts.appendChild(eb); acts.appendChild(cb); acts.style.marginTop = "6px";
        line.appendChild(acts); posBox.appendChild(line);
      });
      if (st.orders && st.orders.length) {
        posBox.appendChild(el("h2", null, T.pending));
        st.orders.forEach(function(o){
          var pp = fuPair(o.asset_id), r = el("div", "trow"), l1 = el("div", "l1");
          l1.appendChild(el("span", null, (pp ? pp.symbol : "#" + o.asset_id) + " · " + sideText(o.side) + " · ×" + o.leverage));
          l1.appendChild(el("span", null, px(o.limit_price, pp)));
          r.appendChild(l1);
          var cb = el("button", "btn alt", T.pr_cancel_order); cb.type = "button"; cb.style.marginTop = "6px";
          cb.onclick = function(){ send("fu_cancel", { order_id: o.id }, T.pr_cancelled); };
          r.appendChild(cb); posBox.appendChild(r);
        });
      }
      clear(histBox);
      if (!st.closed || !st.closed.length) histBox.appendChild(el("div", "note", T.no_deals));
      (st.closed || []).forEach(function(o){
        var pp = fuPair(o.asset_id), r = el("div", "trow"), l1 = el("div", "l1"), l2 = el("div", "l2");
        l1.appendChild(el("span", null, (pp ? pp.symbol : "#" + o.asset_id) + " · " + sideText(o.side) + " · " + fuTrigger(o.trigger)));
        var n = Number(o.profit);
        l1.appendChild(el("span", n > 0 ? "pos" : n < 0 ? "neg" : "", o.profit === undefined || o.profit === null ? "—" : money(o.profit, "USD")));
        r.appendChild(l1);
        l2.textContent = T.price + " " + px(o.price, pp) + (o.timestamp ? " · " + when(o.timestamp) : "");
        r.appendChild(l2); histBox.appendChild(r);
      });
    }
    function poll() {
      var isDemo = TR.acc === "demo";
      api("fu_state", { is_demo: isDemo }).then(function(j){
        if (state.tab !== "trade" || TR.mode !== "futures" || (TR.acc === "demo") !== isDemo) return;
        if (j.need === "login") { load(); return; }
        if (j.error) { clear(posBox); posBox.appendChild(el("div", "note", T.err_api)); return; }
        paint(j);
      }).catch(function(){});
    }
    function refreshBalance() {
      api("me").then(function(m){
        if (m && m.account) { state.data.account = m.account; var s2 = side(); if (s2 && balV) balV.textContent = money(s2.available, s2.currency || "USD"); }
      }).catch(function(){});
    }
    function send(action, extra, okText, after) {
      if (FU.busy) return;
      FU.busy = true; lng.disabled = sht.disabled = true;
      var body = { is_demo: TR.acc === "demo", nonce: nonce() };
      for (var k in extra) body[k] = extra[k];
      api(action, body).then(function(j){
        if (j.need === "login") { load(); return; }
        if (j.error) { toast(trError(j)); return; }
        toast(okText); if (after) after(); refreshBalance();
      }).catch(function(){ toast(T.err_net); }).then(function(){ FU.busy = false; poll(); });
    }
    function open(side2) {
      if (FU.busy || !ready) return;
      var v = String(col.value || "").trim().replace(",", ".");
      if (!/^\d{1,9}(\.\d{1,2})?$/.test(v) || Number(v) <= 0) { toast(T.e_fu_collateral); return; }
      var go = function(){ send("fu_open", { asset_id: p.id, side: side2, collateral: v, leverage: FU.lev }, T.fu_opened); };
      if (TR.acc === "real") {
        var q = (T.fu_confirm_real || "").replace("{side}", side2 === "long" ? T.fu_long : T.fu_short)
          .replace("{pair}", p.symbol).replace("{amount}", v).replace("{cur}", cur).replace("{lev}", String(FU.lev));
        try { tg.showConfirm(q, function(ok){ if (ok) go(); }); } catch (e) { if (window.confirm(q)) go(); }
      } else go();
    }
    function closePos(id) {
      if (FU.busy) return;
      var go = function(){ send("fu_close", { position_id: id }, T.fu_closed); };
      try { tg.showConfirm(T.fu_close_confirm, function(ok){ if (ok) go(); }); } catch (e) { if (window.confirm(T.fu_close_confirm)) go(); }
    }
    lng.onclick = function(){ open("long"); };
    sht.onclick = function(){ open("short"); };
    FU.edit = null;
    pollQuote(true); poll();
    every(2000, function(){ pollQuote(false); });
    every(15000, function(){ pollQuote(true); });
    every(2500, poll);
  }

  // ───────────── Trading mode: prediction markets (catalog REST, live odds, orders over the socket) ─────────────
  var PR = { view: "all", q: "", events: null, ev: null, evData: null, live: false, book: null, busy: false, sel: null };
  function num(v) { var n = Number(v); return v === null || v === undefined || v === "" || !isFinite(n) ? null : n; }
  // outcome 0's book from the feed; outcome 1 is its mirror (bid1 = 1 - ask0, ask1 = 1 - bid0)
  function buyPrice(q, outcome) {
    if (!q) return null;
    if (outcome === 0) return num(q.ask);
    var b = num(q.bid); return b === null ? null : Math.round((1 - b) * 1e6) / 1e6;
  }
  function prob(p) { return p === null ? "—" : (p * 100).toFixed(p * 100 < 10 ? 1 : 0) + "%"; }
  function outcomeLabel(m, i) { var a = (m && (m.outcomes_localized || m.outcomes)) || []; return a[i] || (i === 0 ? T.pr_yes : T.pr_no); }

  function renderPredict() {
    var cur = ((side() || {}).currency) || "USD";
    var top = el("section", "card"); app.appendChild(top);
    var bookCard = el("section", "card"); bookCard.appendChild(el("h2", null, T.pr_my)); 
    var bookBox = el("div"); bookCard.appendChild(bookBox);
    app.appendChild(el("div", "note", T.pr_risk));

    function errText(j) { return j && j.error === "trade" ? trError(j) : T.err_api; }

    function paintBook() {
      clear(bookBox);
      if (PR.book === null) { bookBox.appendChild(el("div", "note", T.loading)); return; }
      var b = PR.book;
      var open = (b.positions || []).filter(function(x){ return x.status === "open"; });
      if (!open.length && !(b.orders || []).length) bookBox.appendChild(el("div", "note", T.pr_none));
      open.forEach(function(x){
        var m = x.market || {}, r = el("div", "trow"), l1 = el("div", "l1");
        l1.appendChild(el("span", null, (m.title || ("#" + x.market_id)) + " · " + outcomeLabel(m, x.outcome)));
        l1.appendChild(el("span", null, x.shares + " " + T.pr_shares));
        r.appendChild(l1);
        if (m.event) r.appendChild(el("div", "l2", m.event));
        r.appendChild(el("div", "l2", T.pr_avg + ": " + prob(num(x.avg_price)) + " · " + T.pr_cost + ": " + money(x.cost_basis, cur)));
        var free = (num(x.shares) || 0) - (num(x.reserved_shares) || 0);
        if (free > 0) {
          var sb = el("button", "btn alt", T.pr_sell); sb.type = "button"; sb.style.marginTop = "6px";
          sb.onclick = function(){ sellAll(x, m, free); };
          r.appendChild(sb);
        }
        bookBox.appendChild(r);
      });
      (b.orders || []).forEach(function(o){
        var m = o.market || {}, r = el("div", "trow"), l1 = el("div", "l1");
        l1.appendChild(el("span", null, T.pr_limit + " · " + (o.side === "sell" ? T.pr_sell_word : T.pr_buy_word) + " " + outcomeLabel(m, o.outcome)));
        l1.appendChild(el("span", null, prob(num(o.limit_price))));
        r.appendChild(l1);
        r.appendChild(el("div", "l2", (m.title || ("#" + o.market_id))));
        var cb = el("button", "btn alt", T.pr_cancel_order); cb.type = "button"; cb.style.marginTop = "6px";
        cb.onclick = function(){ send("pr_cancel", { order_id: o.id }, T.pr_cancelled); };
        r.appendChild(cb);
        bookBox.appendChild(r);
      });
      var recent = b.recent || [];
      if (recent.length) {
        bookBox.appendChild(el("h2", null, T.pr_recent)).style.marginTop = "12px";
        recent.slice(0, 15).forEach(function(o){
          var m = o.market || {}, r = el("div", "trow"), l1 = el("div", "l1");
          var what = o.type === "resolution" ? T.pr_resolved : (o.side === "sell" ? T.pr_sell_word : T.pr_buy_word);
          l1.appendChild(el("span", null, what + " · " + (m.title || ("#" + o.market_id)) + " · " + outcomeLabel(m, o.outcome)));
          var pf = num(o.profit);
          l1.appendChild(el("span", pf === null || pf === 0 ? null : (pf > 0 ? "pos" : "neg"),
            pf === null ? money(o.amount, cur) : money(o.profit, cur)));
          r.appendChild(l1);
          r.appendChild(el("div", "l2", when(o.filled_at || o.timestamp) + " · " + (o.status || "")));
          bookBox.appendChild(r);
        });
      }
    }
    function loadBook() {
      var isDemo = TR.acc === "demo";
      api("pr_book", { is_demo: isDemo }).then(function(j){
        if (state.tab !== "trade" || TR.mode !== "predict" || (TR.acc === "demo") !== isDemo) return;
        if (j.need === "login") { load(); return; }
        if (j.error) { clear(bookBox); bookBox.appendChild(el("div", "note", errText(j))); return; }
        PR.book = j; paintBook();
      }).catch(function(){});
    }
    function send(action, extra, okText) {
      if (PR.busy) return;
      PR.busy = true;
      var body = { is_demo: TR.acc === "demo", nonce: nonce() };
      for (var k in extra) body[k] = extra[k];
      return api(action, body).then(function(j){
        if (j.need === "login") { load(); return; }
        if (j.error) { toast(trError(j)); return; }
        toast(okText); PR.sel = null; loadBook(); if (PR.ev) paintEvent();
      }).catch(function(){ toast(T.err_net); }).then(function(){ PR.busy = false; });
    }
    function confirmThen(q, go) {
      if (TR.acc !== "real") { go(); return; }
      try { tg.showConfirm(q, function(ok){ if (ok) go(); }); } catch (e) { if (window.confirm(q)) go(); }
    }
    function sellAll(x, m, free) {
      var q = T.pr_sell_confirm.replace("{shares}", String(free)).replace("{outcome}", outcomeLabel(m, x.outcome))
        .replace("{market}", m.title || ("#" + x.market_id));
      var go = function(){ send("pr_order", { event_id: x.event_id, market_id: x.market_id, outcome: x.outcome,
                                             side: "sell", shares: String(free) }, T.pr_sold); };
      try { tg.showConfirm(q, function(ok){ if (ok) go(); }); } catch (e) { if (window.confirm(q)) go(); }
    }

    function paintList() {
      clear(top);
      var seg = el("div", "seg");
      [["all", T.pr_v_all], ["live", T.pr_v_live], ["ending", T.pr_v_ending]].forEach(function(x){
        var b = el("button", null, x[1]); b.type = "button";
        b.setAttribute("aria-pressed", PR.view === x[0] ? "true" : "false");
        b.onclick = function(){ if (PR.view !== x[0]) { PR.view = x[0]; PR.events = null; paintList(); fetchEvents(); } };
        seg.appendChild(b);
      });
      top.appendChild(seg);
      var srch = el("input"); srch.type = "search"; srch.placeholder = T.pr_search; srch.value = PR.q;
      srch.onkeydown = function(e){ if (e.key === "Enter") { PR.q = srch.value.trim(); PR.events = null; paintList(); fetchEvents(); } };
      top.appendChild(srch);
      var box = el("div"); box.style.marginTop = "8px"; top.appendChild(box);
      if (PR.events === null) { box.appendChild(el("div", "note", T.loading)); return; }
      if (!PR.events.length) { box.appendChild(el("div", "note", T.pr_no_events)); return; }
      PR.events.forEach(function(ev){
        var r = el("div", "trow"); r.style.cursor = "pointer";
        var l1 = el("div", "l1"); l1.appendChild(el("span", null, ev.title)); 
        if (ev.live) l1.appendChild(el("span", "pos", T.pr_live_badge));
        r.appendChild(l1);
        var names = (ev.markets || []).map(function(m){ return m.title || m.question; }).filter(Boolean).slice(0, 3);
        r.appendChild(el("div", "l2", (names.length ? names.join(" · ") + " · " : "") +
          T.pr_markets + ": " + (ev.markets_count || (ev.markets || []).length) + (ev.end_date ? " · " + T.pr_ends + " " + when(ev.end_date) : "")));
        r.onclick = function(){ PR.ev = ev.id; PR.evData = null; PR.sel = null; render(); };
        box.appendChild(r);
      });
    }
    function fetchEvents() {
      var view = PR.view, q = PR.q;
      api("pr_events", { view: view, q: q }).then(function(j){
        if (state.tab !== "trade" || TR.mode !== "predict" || PR.ev || view !== PR.view || q !== PR.q) return;
        if (j.error) { clear(top); top.appendChild(el("div", "note", errText(j))); return; }
        PR.events = j.events || []; paintList();
      }).catch(function(){ clear(top); top.appendChild(el("div", "note", T.err_net)); });
    }

    function paintEvent() {
      clear(top);
      var back = el("button", "ghost", "← " + T.pr_back); back.type = "button";
      back.onclick = function(){ PR.ev = null; PR.evData = null; PR.sel = null; render(); };
      top.appendChild(back);
      var d = PR.evData;
      if (!d) { top.appendChild(el("div", "note", T.loading)); return; }
      top.appendChild(el("h2", null, d.title || "")).style.marginTop = "10px";
      if (!PR.live) top.appendChild(el("div", "note", T.pr_no_live));
      (d.markets || []).forEach(function(m){
        var r = el("div", "trow");
        r.appendChild(el("div", "l1")).appendChild(el("span", null, m.title || m.question));
        var active = m.status === "active" && m.accepting_orders !== false;
        if (!active) { r.appendChild(el("div", "l2", m.status === "resolved" ? T.pr_resolved : T.closed_market)); top.appendChild(r); return; }
        var two = el("div", "two"); two.style.marginTop = "6px";
        [0, 1].forEach(function(i){
          var price = PR.live ? buyPrice(m.quote, i) : null;
          var b = el("button", PR.sel && PR.sel.m.id === m.id && PR.sel.o === i ? "btn" : "btn alt",
                     outcomeLabel(m, i) + " · " + prob(price));
          b.type = "button"; b.disabled = price === null || price <= 0 || price >= 1;
          b.onclick = function(){ PR.sel = { m: m, o: i }; paintEvent(); };
          two.appendChild(b);
        });
        r.appendChild(two);
        if (PR.sel && PR.sel.m.id === m.id) r.appendChild(orderForm(m, PR.sel.o));
        top.appendChild(r);
      });
      if (d.description) { var ds = el("details"); ds.appendChild(el("summary", "note", T.pr_rules)); ds.appendChild(el("div", "note", d.description)); top.appendChild(ds); }
    }
    function orderForm(m, o) {
      var box = el("div"); box.style.marginTop = "8px";
      box.appendChild(el("label", "f", T.pr_amount + " (" + cur + ")"));
      var amt = el("input"); amt.inputMode = "decimal"; amt.placeholder = "10"; amt.value = PR.amt || "";
      amt.oninput = function(){ PR.amt = amt.value; }; box.appendChild(amt);
      box.appendChild(el("div", "note", T.pr_pays.replace("{cur}", cur)));
      var go = el("button", "btn", T.pr_buy + " · " + outcomeLabel(m, o)); go.type = "button"; go.style.marginTop = "8px";
      go.onclick = function(){
        var v = String(amt.value || "").trim().replace(",", ".");
        if (!/^\d{1,9}(\.\d{1,2})?$/.test(v) || Number(v) <= 0) { toast(T.e_amount); return; }
        var price = buyPrice(m.quote, o);
        var q = T.pr_buy_confirm.replace("{amount}", money(v, cur)).replace("{outcome}", outcomeLabel(m, o))
          .replace("{market}", m.title || m.question).replace("{price}", prob(price));
        confirmThen(q, function(){ send("pr_order", { event_id: PR.ev, market_id: m.id, outcome: o, side: "buy", amount: v }, T.pr_bought); });
      };
      box.appendChild(go);
      return box;
    }
    function pollEvent() {
      var id = PR.ev;
      api("pr_event", { event_id: id }).then(function(j){
        if (state.tab !== "trade" || TR.mode !== "predict" || PR.ev !== id) return;
        if (j.error) { if (!PR.evData) { clear(top); top.appendChild(el("div", "note", errText(j))); } return; }
        PR.evData = j.event; PR.live = !!j.live;
        var focus = document.activeElement && document.activeElement.tagName === "INPUT";
        if (!focus) paintEvent();
      }).catch(function(){});
    }

    app.appendChild(bookCard);
    paintBook(); loadBook(); every(5000, loadBook);
    if (PR.ev) { paintEvent(); pollEvent(); every(2000, pollEvent); }
    else { paintList(); if (PR.events === null) fetchEvents(); }
  }

  // ───────────── Trading mode: copy trading (Broker API REST, real account only) ─────────────
  var CP = { period: "30d", leaders: null, mine: null, form: null, busy: false };
  function pct(v) { if (v === undefined || v === null) return "—"; var n = Number(v); return isFinite(n) ? n.toFixed(1) + "%" : String(v); }
  function copyStatus(sub) {
    if (sub.status === "active" && sub.leader_paused) return T.cp_leader_paused;
    return T["cp_st_" + sub.status] || sub.status;
  }
  function sizingText(sub, cur) {
    if (sub.sizing_mode === "fixed") return T.cp_fixed + ": " + money(sub.fixed_amount, cur);
    if (sub.sizing_mode === "balance_percent") return T.cp_balance_percent + ": " + sub.balance_percent + "%";
    return T.cp_proportion + ": " + sub.proportion_percent + "%";
  }

  function renderCopy() {
    var cur = ((side() || {}).currency) || "USD";
    app.appendChild(el("div", "note", T.cp_real_only));
    var mineCard = el("section", "card"); mineCard.appendChild(el("h2", null, T.cp_mine));
    var mineBox = el("div"); mineCard.appendChild(mineBox); app.appendChild(mineCard);
    var formCard = el("section", "card"); formCard.hidden = !CP.form; app.appendChild(formCard);
    var per = el("div", "seg"); app.appendChild(per);
    var listCard = el("section", "card"); listCard.appendChild(el("h2", null, T.cp_leaders));
    var listBox = el("div"); listCard.appendChild(listBox); app.appendChild(listCard);
    app.appendChild(el("div", "note", T.cp_risk));

    [["7d", T.cp_7d], ["30d", T.cp_30d], ["90d", T.cp_90d]].forEach(function(x){
      var b = el("button", null, x[1]); b.type = "button";
      b.setAttribute("aria-pressed", CP.period === x[0] ? "true" : "false");
      b.onclick = function(){ if (CP.period !== x[0]) { CP.period = x[0]; CP.leaders = null; render(); } };
      per.appendChild(b);
    });

    function paintMine() {
      clear(mineBox);
      if (CP.mine === null) { mineBox.appendChild(el("div", "note", T.loading)); return; }
      if (!CP.mine.length) { mineBox.appendChild(el("div", "note", T.cp_none)); return; }
      CP.mine.forEach(function(sub){
        var r = el("div", "trow"), l1 = el("div", "l1");
        var who = (sub.leader && sub.leader.display_name) || sub.leader_id;
        l1.appendChild(el("span", null, who));
        var pr = Number(sub.profit);
        l1.appendChild(el("span", isFinite(pr) && pr !== 0 ? (pr > 0 ? "pos" : "neg") : null, money(sub.profit, "USD")));
        r.appendChild(l1);
        r.appendChild(el("div", "l2", copyStatus(sub) + " · " + sizingText(sub, cur) + " · " +
          T.cp_copied + ": " + (sub.copied_trades || 0)));
        var acts = el("div", "two"); acts.style.marginTop = "6px";
        var ed = el("button", "btn alt", sub.status === "stopped" ? T.cp_resume : T.cp_edit); ed.type = "button";
        ed.onclick = function(){ openForm(sub.leader_id, who, sub); };
        acts.appendChild(ed);
        if (sub.status !== "stopped") {
          var st = el("button", "btn alt", T.cp_stop); st.type = "button";
          st.onclick = function(){ stopCopy(sub.leader_id, who); };
          acts.appendChild(st);
        }
        r.appendChild(acts);
        mineBox.appendChild(r);
      });
    }

    function paintLeaders() {
      clear(listBox);
      if (CP.leaders === null) { listBox.appendChild(el("div", "note", T.loading)); return; }
      if (!CP.leaders.length) { listBox.appendChild(el("div", "note", T.cp_no_leaders)); return; }
      CP.leaders.forEach(function(ld){
        var st = (ld.stats || {})[CP.period] || {};
        var r = el("div", "trow"), l1 = el("div", "l1");
        l1.appendChild(el("span", null, (ld.display_name || ld.id) + (ld.country_flag ? " · " + ld.country_flag : "")));
        var roi = Number(st.roi);
        l1.appendChild(el("span", isFinite(roi) && roi !== 0 ? (roi > 0 ? "pos" : "neg") : null, "ROI " + pct(st.roi)));
        r.appendChild(l1);
        var prods = [];
        if (ld.products && ld.products.binary) prods.push(T.mode_options);
        if (ld.products && ld.products.futures) prods.push(T.cp_futures);
        r.appendChild(el("div", "l2", T.cp_profit + ": " + money(st.profit, "USD") + " · " + T.cp_trades + ": " +
          (st.trades !== undefined ? st.trades : "—") + " · " + T.cp_winrate + ": " + pct(st.win_rate)));
        r.appendChild(el("div", "l2", T.cp_drawdown + ": " + money(st.max_drawdown, "USD") + " · " +
          T.cp_followers + ": " + (ld.followers !== undefined ? ld.followers : "—") + (prods.length ? " · " + prods.join(", ") : "")));
        var terms = ld.copy_terms || {};
        if (terms.min_balance !== undefined) r.appendChild(el("div", "l2", T.cp_min_balance + ": " + money(terms.min_balance, "USD")));
        var b = el("button", "btn", ld.active === false ? T.cp_inactive : T.cp_copy); b.type = "button";
        b.style.marginTop = "6px"; b.disabled = ld.active === false;
        b.onclick = function(){ openForm(ld.id, ld.display_name || ld.id, null, ld); };
        r.appendChild(b);
        listBox.appendChild(r);
      });
    }

    function openForm(id, name, sub, ld) {
      CP.form = { id: id, name: name, sub: sub, leader: ld || null };
      if (!ld) {   // terms come with the single-leader read
        api("copy_leader", { leader_id: id }).then(function(j){
          if (j && j.leader && CP.form && CP.form.id === id) { CP.form.leader = j.leader; paintForm(); }
        }).catch(function(){});
      }
      paintForm();
      try { formCard.scrollIntoView({ behavior: "smooth" }); } catch (e) {}
    }

    function paintForm() {
      clear(formCard); formCard.hidden = !CP.form;
      if (!CP.form) return;
      var f = CP.form, ld = f.leader || {}, terms = ld.copy_terms || {}, sub = f.sub || {};
      formCard.appendChild(el("h2", null, T.cp_form_title.replace("{name}", f.name)));
      var modes = [];
      if (terms.allow_multiplier !== false) modes.push(["proportion", T.cp_proportion]);
      modes.push(["fixed", T.cp_fixed]);
      if (terms.allow_balance_percent === true) modes.push(["balance_percent", T.cp_balance_percent]);
      var mode = sub.sizing_mode && modes.some(function(m){ return m[0] === sub.sizing_mode; }) ? sub.sizing_mode : modes[0][0];
      formCard.appendChild(el("label", "f", T.cp_sizing));
      var msel = el("select");
      modes.forEach(function(m){ var o = el("option", null, m[1]); o.value = m[0]; if (m[0] === mode) o.selected = true; msel.appendChild(o); });
      formCard.appendChild(msel);
      var valLabel = el("label", "f"); formCard.appendChild(valLabel);
      var val = el("input"); val.inputMode = "decimal"; formCard.appendChild(val);
      var hint = el("div", "note"); formCard.appendChild(hint);
      function syncMode() {
        mode = msel.value;
        if (mode === "fixed") {
          valLabel.textContent = T.cp_fixed + " (" + cur + ")"; val.value = sub.sizing_mode === "fixed" ? String(sub.fixed_amount || "") : "";
          hint.textContent = T.cp_fixed_hint;
        } else if (mode === "balance_percent") {
          valLabel.textContent = T.cp_balance_percent + " (%)"; val.value = sub.balance_percent ? String(sub.balance_percent) : "";
          hint.textContent = T.cp_range + ": " + (terms.min_balance_percent !== undefined ? terms.min_balance_percent : "—") + "–" +
            (terms.max_balance_percent !== undefined ? terms.max_balance_percent : "—") + "%";
        } else {
          valLabel.textContent = T.cp_proportion + " (%)"; val.value = sub.proportion_percent ? String(sub.proportion_percent) : "";
          hint.textContent = T.cp_proportion_hint + " " + T.cp_range + ": " +
            (terms.min_proportion_percent !== undefined ? terms.min_proportion_percent : "—") + "–" +
            (terms.max_proportion_percent !== undefined ? terms.max_proportion_percent : "—") + "%";
        }
      }
      msel.onchange = syncMode; syncMode();
      var two = el("div", "two"), a1 = el("div"), a2 = el("div");
      a1.appendChild(el("label", "f", T.cp_stop_balance + " (" + cur + ")"));
      var stopB = el("input"); stopB.inputMode = "decimal"; stopB.placeholder = "0"; stopB.value = sub.stop_balance ? String(sub.stop_balance) : "";
      a1.appendChild(stopB);
      a2.appendChild(el("label", "f", T.cp_max_trade + " (" + cur + ")"));
      var maxT = el("input"); maxT.inputMode = "decimal"; maxT.placeholder = "0"; maxT.value = sub.max_trade_amount ? String(sub.max_trade_amount) : "";
      a2.appendChild(maxT);
      two.appendChild(a1); two.appendChild(a2); formCard.appendChild(two);
      formCard.appendChild(el("div", "note", T.cp_zero_off));
      var checks = {};
      [["copy_binary", "binary", T.mode_options], ["copy_futures", "futures", T.cp_futures]].forEach(function(x){
        if (ld.products && !ld.products[x[1]]) return;
        var lab = el("label", "f"), cb = el("input"); cb.type = "checkbox";
        cb.checked = sub[x[0]] !== undefined ? !!sub[x[0]] : true;
        lab.appendChild(cb); lab.appendChild(document.createTextNode(" " + T.cp_copy_product.replace("{product}", x[2])));
        formCard.appendChild(lab); checks[x[0]] = cb;
      });
      var acts = el("div", "two"); acts.style.marginTop = "10px";
      var go = el("button", "btn", f.sub && f.sub.status !== "stopped" ? T.cp_save : T.cp_start); go.type = "button";
      var cancel = el("button", "btn alt", T.cancel); cancel.type = "button";
      cancel.onclick = function(){ CP.form = null; paintForm(); };
      acts.appendChild(go); acts.appendChild(cancel); formCard.appendChild(acts);
      go.onclick = function(){
        if (CP.busy) return;
        var v = String(val.value || "").trim().replace(",", ".");
        if (!/^\d{1,9}(\.\d{1,2})?$/.test(v) || Number(v) <= 0) { toast(mode === "fixed" ? T.e_amount : T.e_copy_range); return; }
        var body = { leader_id: f.id, sizing_mode: mode, nonce: nonce() };
        body[mode === "fixed" ? "fixed_amount" : mode === "balance_percent" ? "balance_percent" : "proportion_percent"] = v;
        var sb = String(stopB.value || "").trim().replace(",", "."), mt = String(maxT.value || "").trim().replace(",", ".");
        if (sb) body.stop_balance = sb; if (mt) body.max_trade_amount = mt;
        for (var k in checks) body[k] = checks[k].checked;
        var q = T.cp_confirm.replace("{name}", f.name);
        var run = function(){
          CP.busy = true; go.disabled = true;
          api("copy_start", body).then(function(j){
            if (j.need === "login") { load(); return; }
            if (j.error) { toast(trError(j)); return; }
            toast(T.cp_started); CP.form = null; CP.mine = null; render();
          }).catch(function(){ toast(T.err_net); }).then(function(){ CP.busy = false; go.disabled = false; });
        };
        try { tg.showConfirm(q, function(ok){ if (ok) run(); }); } catch (e) { if (window.confirm(q)) run(); }
      };
    }

    function stopCopy(id, name) {
      if (CP.busy) return;
      var q = T.cp_stop_confirm.replace("{name}", name);
      var run = function(){
        CP.busy = true;
        api("copy_stop", { leader_id: id, nonce: nonce() }).then(function(j){
          if (j.need === "login") { load(); return; }
          if (j.error) { toast(trError(j)); return; }
          toast(T.cp_stopped); CP.mine = null; render();
        }).catch(function(){ toast(T.err_net); }).then(function(){ CP.busy = false; });
      };
      try { tg.showConfirm(q, function(ok){ if (ok) run(); }); } catch (e) { if (window.confirm(q)) run(); }
    }

    paintMine(); paintLeaders(); paintForm();
    if (CP.mine === null) {
      api("copy_mine").then(function(j){
        if (j.need === "login") { load(); return; }
        if (j.error) { clear(mineBox); mineBox.appendChild(el("div", "note", trError(j) === T.e_trade ? T.err_api : trError(j))); return; }
        CP.mine = j.subscriptions || []; paintMine();
      }).catch(function(){ clear(mineBox); mineBox.appendChild(el("div", "note", T.err_net)); });
    }
    if (CP.leaders === null) {
      var asked = CP.period;
      api("copy_leaders", { period: asked }).then(function(j){
        if (asked !== CP.period) return;
        if (j.need === "login") { load(); return; }
        if (j.error) { clear(listBox); listBox.appendChild(el("div", "note", T.err_api)); return; }
        CP.leaders = j.leaders || []; paintLeaders();
      }).catch(function(){ clear(listBox); listBox.appendChild(el("div", "note", T.err_net)); });
    }
  }

  var TABS = [["profile", "tab_profile"], ["trade", "tab_trade"], ["support", "tab_support"]];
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
    stopTimers();
    clear(app); renderTabs(); refreshBtn.hidden = false; refreshBtn.textContent = T.refresh;
    if (state.tab === "support") renderSupport(d);
    else if (state.tab === "trade") renderTrade(d);
    else renderProfile(d);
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
