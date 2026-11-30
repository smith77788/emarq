/* BLACKBOX — chart workspace, UTC data with display timezone, studies and execution levels. */
(function () {
  "use strict";
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  class PriceChart {
    constructor(el, rsiEl) {
      this.el = el; this.rsiEl = rsiEl; this.macdEl = document.querySelector("#macdChart");
      this.type = "candles"; this.data = []; this.priceLines = []; this.positions = []; this.tickets = [];
      this.indicators = { ma50: false, ma200: false, ema20: false, bb: false, rsi: false, volume: false, macd: false };
      this.prefs = { grid: true, positions: true, order_lines: true, log_scale: false };
      this.timezone = "UTC"; this.loadingHistory = false;
      this.build();
      // spec 4.2.3: vertical close-time line of the position on this pair, with label and time
      this.expEl = document.createElement("div"); this.expEl.className = "exp-line"; this.expEl.hidden = true;
      this.expEl.innerHTML = '<span class="exp-tag"><small>Время закрытия</small><b></b></span>';
      el.parentElement.appendChild(this.expEl);
      this.chart.timeScale().subscribeVisibleLogicalRangeChange(() => this.drawExpiry());
      this.observer = new ResizeObserver(() => { this._resize(); this.drawExpiry(); }); this.observer.observe(el);
    }
    time(t) {
      const unix = typeof t === "number" ? t : Date.UTC(t.year, t.month - 1, t.day) / 1000;
      return new Intl.DateTimeFormat("ru", { timeZone: this.timezone, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(unix * 1000));
    }
    theme() {
      const grid = this.prefs.grid ? (css("--chart-grid") || "rgba(128,128,128,.12)") : "transparent";
      return { layout: { background: { type: "solid", color: "transparent" }, textColor: css("--text-2") || "#8899aa", attributionLogo: false },
        grid: { vertLines: { color: grid }, horzLines: { color: grid } },
        rightPriceScale: { borderColor: css("--border"), mode: this.prefs.log_scale ? 1 : 0, scaleMargins: { top: .12, bottom: .2 } },
        timeScale: { borderColor: css("--border"), timeVisible: true, rightOffset: 5, tickMarkFormatter: (t) => this.time(t).split(", ").pop() },
        localization: { timeFormatter: (t) => this.time(t) }, crosshair: { mode: 0 },
        handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
        handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: { time: true, price: true } } };
    }
    build() {
      const LW = window.LightweightCharts, up = css("--up") || "#20b486", down = css("--red") || "#ed596f";
      this.chart = LW.createChart(this.el, { ...this.theme(), width: this.el.clientWidth, height: this.el.clientHeight });
      this.candles = this.chart.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false, priceLineVisible: false });
      this.line = this.chart.addAreaSeries({ lineColor: up, topColor: "rgba(32,180,134,.16)", bottomColor: "transparent", priceLineVisible: false });
      this.bars = this.chart.addBarSeries({ upColor: up, downColor: down, priceLineVisible: false });
      const study = (color) => this.chart.addLineSeries({ color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      this.ma50 = study("#e1cc71"); this.ma200 = study("#6f8bd6"); this.ema20 = study("#bd6de4");
      this.bbTop = study("#4a9ecc"); this.bbBottom = study("#4a9ecc"); this.bbMid = study("#788a99");
      this.volume = this.chart.addHistogramSeries({ priceScaleId: "volume", priceFormat: { type: "volume" }, priceLineVisible: false, lastValueVisible: false });
      this.volume.priceScale().applyOptions({ scaleMargins: { top: .82, bottom: 0 }, visible: false });
      this.rsiChart = LW.createChart(this.rsiEl, { ...this.theme(), width: this.el.clientWidth, height: 100 });
      this.rsi = this.rsiChart.addLineSeries({ color: "#b38bf7", lineWidth: 2, priceLineVisible: false });
      [30, 70].forEach((p) => this.rsi.createPriceLine({ price: p, color: "#788a99", lineWidth: 1, lineStyle: 2, axisLabelVisible: false }));
      this.macdChart = LW.createChart(this.macdEl, { ...this.theme(), width: this.el.clientWidth, height: 100 });
      this.macd = this.macdChart.addLineSeries({ color: "#4a9ecc", lineWidth: 1, priceLineVisible: false });
      this.macdSignal = this.macdChart.addLineSeries({ color: "#e1a464", lineWidth: 1, priceLineVisible: false });
      this.macdHist = this.macdChart.addHistogramSeries({ priceLineVisible: false });
      this.chart.timeScale().subscribeVisibleLogicalRangeChange((r) => {
        if (!r) return;
        if (this.indicators.rsi) this.rsiChart.timeScale().setVisibleLogicalRange(r);
        if (this.indicators.macd) this.macdChart.timeScale().setVisibleLogicalRange(r);
        if (r.from < 8 && this.data.length && !this.loadingHistory && this.onNeedHistory) {
          this.loadingHistory = true;
          Promise.resolve(this.onNeedHistory(this.data[0].time)).finally(() => { this.loadingHistory = false; });
        }
      });
      this.chart.subscribeCrosshairMove((p) => {
        const el = document.querySelector("#chartOHLC");
        if (!el) return;
        const row = p.time ? this.data.find((d) => d.time === p.time) : this.data[this.data.length - 1];
        if (row) el.textContent = `O ${row.open}  H ${row.high}  L ${row.low}  C ${row.close}`;
      });
      this.visibility();
    }
    applyTheme() {
      [this.chart, this.rsiChart, this.macdChart].forEach((c) => c.applyOptions(this.theme()));
      const up = css("--up"), down = css("--red");
      this.candles.applyOptions({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down });
      this.bars.applyOptions({ upColor: up, downColor: down });
      this.drawLines();
    }
    configure(prefs, timezone) {
      this.prefs = { ...this.prefs, ...(prefs || {}) };
      this.timezone = timezone || "UTC";
      if (prefs?.height) this.el.style.height = prefs.height + "px";
      if (prefs?.type) this.type = prefs.type;
      if (prefs?.indicators) Object.keys(this.indicators).forEach((k) => { this.indicators[k] = prefs.indicators.includes(k); });
      this.applyTheme(); this.visibility(); this._resize();
    }
    _resize() {
      this.chart.applyOptions({ width: this.el.clientWidth, height: this.el.clientHeight });
      if (!this.rsiEl.hidden) this.rsiChart.applyOptions({ width: this.el.clientWidth, height: 100 });
      if (!this.macdEl.hidden) this.macdChart.applyOptions({ width: this.el.clientWidth, height: 100 });
    }
    active() { return this.type === "line" ? this.line : this.type === "bars" ? this.bars : this.candles; }
    push() {
      const candles = this.data.map(({ time, open, high, low, close }) => ({ time, open, high, low, close }));
      this.candles.setData(candles); this.bars.setData(candles);
      this.line.setData(this.data.map((d) => ({ time: d.time, value: d.close })));
      let ema = null;
      const derived = this.data.map((d, i) => {
        ema = ema == null ? d.close : d.close * (2 / 21) + ema * (19 / 21);
        const sample = this.data.slice(Math.max(0, i - 19), i + 1).map((x) => x.close);
        const mean = sample.reduce((a, b) => a + b, 0) / sample.length;
        const dev = Math.sqrt(sample.reduce((a, b) => a + (b - mean) ** 2, 0) / sample.length);
        return { ...d, ema20: ema, bbTop: mean + 2 * dev, bbBottom: mean - 2 * dev, bbMid: mean };
      });
      ["ma50", "ma200", "ema20", "bbTop", "bbBottom", "bbMid"].forEach((k) => this[k].setData(derived.filter((d) => Number.isFinite(d[k])).map((d) => ({ time: d.time, value: d[k] }))));
      this.rsi.setData(this.data.filter((d) => Number.isFinite(d.rsi)).map((d) => ({ time: d.time, value: d.rsi })));
      this.macd.setData(this.data.filter((d) => Number.isFinite(d.macd)).map((d) => ({ time: d.time, value: d.macd })));
      this.macdSignal.setData(this.data.filter((d) => Number.isFinite(d.macd_signal)).map((d) => ({ time: d.time, value: d.macd_signal })));
      this.macdHist.setData(this.data.filter((d) => Number.isFinite(d.macd_hist)).map((d) => ({ time: d.time, value: d.macd_hist, color: d.macd_hist >= 0 ? "#20b48688" : "#ed596f88" })));
      this.volume.setData(this.data.map((d) => ({ time: d.time, value: d.volume || 0, color: d.close >= d.open ? "#20b48655" : "#ed596f55" })));
      const last = this.data[this.data.length - 1];
      if (last) {
        const p = last.close >= 1000 ? 2 : last.close >= 10 ? 3 : last.close >= 1 ? 4 : 6;
        [this.candles, this.line, this.bars].forEach((s) => s.applyOptions({ priceFormat: { type: "price", precision: p, minMove: 10 ** -p } }));
      }
      this.drawLines();
    }
    setData(rows) { this.data = (rows || []).map((r) => ({ ...r })); this.push(); this.visibility(); this.drawExpiry(); }
    prependHistory(rows) {
      if (!this.data.length) return;
      const older = (rows || []).filter((r) => r.time < this.data[0].time);
      if (!older.length) return;
      const range = this.chart.timeScale().getVisibleLogicalRange();
      this.data = older.concat(this.data); this.push();
      if (range) this.chart.timeScale().setVisibleLogicalRange({ from: range.from + older.length, to: range.to + older.length });
    }
    clear() { this.data = []; this.push(); }
    tick(price, tfSeconds) {
      if (!this.data.length || !price) return;
      const now = Math.floor(Date.now() / 1000), bucket = now - now % tfSeconds;
      let last = this.data[this.data.length - 1];
      if (bucket > last.time) { last = { time: bucket, open: last.close, high: price, low: price, close: price, volume: 0 }; this.data.push(last); }
      else { last.close = price; last.high = Math.max(last.high, price); last.low = Math.min(last.low, price); }
      const { time, open, high, low, close } = last;
      this.candles.update({ time, open, high, low, close }); this.bars.update({ time, open, high, low, close }); this.line.update({ time, value: close });
      this.drawExpiry();
    }
    setType(type) { this.type = type; this.visibility(); this.drawLines(); }
    toggleIndicator(k) { this.indicators[k] = !this.indicators[k]; this.visibility(); return this.indicators[k]; }
    visibility() {
      this.candles.applyOptions({ visible: this.type === "candles" }); this.line.applyOptions({ visible: this.type === "line" }); this.bars.applyOptions({ visible: this.type === "bars" });
      ["ma50", "ma200", "ema20", "volume"].forEach((k) => this[k].applyOptions({ visible: !!this.indicators[k] }));
      ["bbTop", "bbBottom", "bbMid"].forEach((k) => this[k].applyOptions({ visible: !!this.indicators.bb }));
      this.rsiEl.hidden = !this.indicators.rsi; this.macdEl.hidden = !this.indicators.macd;
      requestAnimationFrame(() => this._resize());
    }
    setPositions(trades) { this.positions = trades; this.drawLines(); this.drawExpiry(); }
    drawExpiry() {
      const el = this.expEl, n = this.data.length;
      const soon = this.prefs.positions ? this.positions.filter((t) => Number(t.expires_at) > 0).sort((a, b) => a.expires_at - b.expires_at)[0] : null;
      if (!el || n < 2 || !soon) { if (el) el.hidden = true; return; }
      const exp = Number(soon.expires_at), ts = this.chart.timeScale();
      const last = this.data[n - 1].time, step = last - this.data[n - 2].time || 60;
      // future times have no bar: place the line by logical index (last bar + elapsed bars).
      // logicalToCoordinate only takes whole indexes, so interpolate between the two neighbours.
      const idx = n - 1 + (exp - last) / step;
      if (this._expFor !== soon.id) {  // once per position: bring its close time into view if it is close enough
        this._expFor = soon.id;
        const r = ts.getVisibleLogicalRange();
        if (r && idx + 3 > r.to && idx + 3 - r.from <= 400) ts.setVisibleLogicalRange({ from: r.from, to: idx + 3 });
      }
      const i0 = Math.floor(idx), x0 = ts.logicalToCoordinate(i0), x1 = ts.logicalToCoordinate(i0 + 1);
      const w = this.el.clientWidth - (this.chart.priceScale("right").width() || 0);
      if (x0 == null || x1 == null) { el.hidden = true; return; }
      const x = x0 + (x1 - x0) * (idx - i0), off = x > w;
      if (x < 0) { el.hidden = true; return; }
      el.hidden = false;
      el.classList.toggle("off", off);  // beyond the visible range: keep the label at the right edge, no line
      el.classList.toggle("flip", off || x > w - 120);
      el.style.transform = `translateX(${Math.round(off ? w : x)}px)`;
      el.style.height = this.el.clientHeight - 28 + "px";
      el.querySelector("b").textContent = new Intl.DateTimeFormat("ru", { timeZone: this.timezone, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(exp * 1000)) + (off ? " →" : "");
    }
    setTickets(orders) { this.tickets = orders; this.drawLines(); }
    drawLines() {
      this.priceLines.forEach(([s, l]) => s.removePriceLine(l)); this.priceLines = [];
      const series = this.active(), add = (price, title, color, lineStyle = 2) => {
        if (Number(price) > 0) this.priceLines.push([series, series.createPriceLine({ price: Number(price), color, lineWidth: 1, lineStyle, axisLabelVisible: true, title })]);
      };
      if (this.prefs.positions) this.positions.forEach((t) => {
        add(t.entry, `#${t.id} ${t.side.toUpperCase()}`, t.side === "buy" ? css("--up") : css("--red"), 0);
        add(t.tp, `TP #${t.id}`, css("--up")); add(t.sl, `SL #${t.id}`, css("--red"));
      });
      if (this.prefs.order_lines) this.tickets.filter((o) => o.status === "waiting").forEach((o) => add(o.trigger_price, `Заявка #${o.id}`, "#e1a464"));
    }
    fit() { const n = this.data.length; if (n > 120) this.chart.timeScale().setVisibleLogicalRange({ from: n - 120, to: n + 4 }); else this.chart.timeScale().fitContent(); }
  }
  window.PriceChart = PriceChart;
})();
