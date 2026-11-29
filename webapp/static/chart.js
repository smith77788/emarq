/* BLACKBOX — TradingView lightweight-charts integration (candles/line, MA50/MA200, RSI, position lines). */
(function () {
  "use strict";

  function css(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || undefined;
  }
  function rgbaLine(a) {
    // hairline grid colour, independent of theme (spec 4.2: rgba(255,255,255,.04))
    return css("--chart-grid") || "rgba(255,255,255,.04)";
  }

  class PriceChart {
    constructor(el, rsiEl) {
      this.el = el;
      this.rsiEl = rsiEl;
      this.type = "candles";
      this.indicators = { ma50: false, ma200: false, rsi: false }; // spec 10#13: MA off by default
      this.data = [];
      this.priceLines = [];
      this.precision = 2;
      this.loadingHistory = false;
      this.onNeedHistory = null; // set by app: (oldestTime) => Promise
      this._build();
      this._applyVisibility();
      new ResizeObserver(() => this._resize()).observe(el);
    }

    _theme() {
      return {
        layout: {
          background: { type: "solid", color: "rgba(0,0,0,0)" }, // transparent: lets the bull/bear slot show behind
          textColor: css("--text-2") || css("--muted"),
          fontFamily: css("--font") || "Onest, sans-serif",
          attributionLogo: false,
        },
        grid: { vertLines: { color: rgbaLine() }, horzLines: { color: rgbaLine() } },
        rightPriceScale: { borderColor: css("--border") || css("--line"), scaleMargins: { top: 0.12, bottom: 0.12 } },
        timeScale: { borderColor: css("--border") || css("--line"), timeVisible: true, secondsVisible: false, rightOffset: 4, barSpacing: 7 },
        crosshair: { mode: 1 },
        handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
        handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: { time: true, price: false } },
      };
    }

    _build() {
      const LW = window.LightweightCharts;
      this.chart = LW.createChart(this.el, Object.assign({ autoSize: false, width: this.el.clientWidth, height: this.el.clientHeight }, this._theme()));
      const cUp = css("--candle-up") || css("--up"), cDown = css("--candle-down") || css("--red");
      this.candles = this.chart.addCandlestickSeries({
        upColor: cUp, downColor: cDown, borderVisible: false,
        wickUpColor: cUp, wickDownColor: cDown,
        priceLineVisible: false, lastValueVisible: false, // replaced by a neutral custom pill (spec §4.2.3)
      });
      this.lastLine = null;
      this.line = this.chart.addAreaSeries({
        lineColor: css("--up"), topColor: "rgba(143,217,180,.20)", bottomColor: "rgba(143,217,180,0)", lineWidth: 2, visible: false,
      });
      this.ma50 = this.chart.addLineSeries({ color: css("--ma50") || "#e1cc71", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      this.ma200 = this.chart.addLineSeries({ color: css("--ma200") || "#6f8bd6", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });

      this.rsiChart = LW.createChart(this.rsiEl, Object.assign({ width: this.rsiEl.clientWidth || 300, height: 90 }, this._theme(),
        { timeScale: { visible: false, borderColor: css("--border") || css("--line") } }));
      this.rsi = this.rsiChart.addLineSeries({ color: "#a46bff", lineWidth: 1.5, priceLineVisible: false });
      this.rsi.createPriceLine({ price: 70, color: css("--red"), lineStyle: 2, lineWidth: 1, axisLabelVisible: false });
      this.rsi.createPriceLine({ price: 30, color: css("--up"), lineStyle: 2, lineWidth: 1, axisLabelVisible: false });

      // keep RSI pane in sync, and lazy-load older history when the user scrolls to the left edge
      this.chart.timeScale().subscribeVisibleLogicalRangeChange((r) => {
        if (!r) return;
        if (this.indicators.rsi) this.rsiChart.timeScale().setVisibleLogicalRange(r);
        if (r.from < 8 && this.data.length && !this.loadingHistory && this.onNeedHistory) {
          this.loadingHistory = true;
          Promise.resolve(this.onNeedHistory(this.data[0].time)).finally(() => { this.loadingHistory = false; });
        }
      });
    }

    applyTheme() {
      this.chart.applyOptions(this._theme());
      this.rsiChart.applyOptions(this._theme());
      const cUp = css("--candle-up") || css("--up"), cDown = css("--candle-down") || css("--red");
      this.candles.applyOptions({ upColor: cUp, downColor: cDown, wickUpColor: cUp, wickDownColor: cDown });
      this.line.applyOptions({ lineColor: cUp });
      this._updateLastPrice();
      this.ma50.applyOptions({ color: css("--ma50") || "#e1cc71" });
      this.ma200.applyOptions({ color: css("--ma200") || "#6f8bd6" });
    }

    _resize() {
      this.chart.applyOptions({ width: this.el.clientWidth, height: this.el.clientHeight });
      if (!this.rsiEl.hidden) this.rsiChart.applyOptions({ width: this.rsiEl.clientWidth, height: 90 });
    }

    _precisionFor(price) {
      if (price >= 1000) return 2;
      if (price >= 10) return 3;
      if (price >= 1) return 4;
      return 6;
    }

    _applyPrecision() {
      const last = this.data[this.data.length - 1];
      if (!last) return;
      const p = this._precisionFor(last.close);
      if (p !== this.precision) {
        this.precision = p;
        const fmt = { type: "price", precision: p, minMove: Math.pow(10, -p) };
        this.candles.applyOptions({ priceFormat: fmt });
        this.line.applyOptions({ priceFormat: fmt });
      }
    }

    _push() {
      this.candles.setData(this.data.map(({ time, open, high, low, close }) => ({ time, open, high, low, close })));
      this.line.setData(this.data.map(({ time, close }) => ({ time, value: close })));
      this.ma50.setData(this.data.filter((d) => d.ma50 != null).map((d) => ({ time: d.time, value: d.ma50 })));
      this.ma200.setData(this.data.filter((d) => d.ma200 != null).map((d) => ({ time: d.time, value: d.ma200 })));
      this.rsi.setData(this.data.filter((d) => d.rsi != null).map((d) => ({ time: d.time, value: d.rsi })));
      this._updateLastPrice();
    }

    /** Neutral last-price pill (spec §4.2.3): dotted white line + dark label, not candle-coloured. */
    _updateLastPrice() {
      const last = this.data[this.data.length - 1];
      if (this.lastLine) { this.candles.removePriceLine(this.lastLine); this.lastLine = null; }
      if (!last) return;
      this.lastLine = this.candles.createPriceLine({
        price: last.close, color: "rgba(255,255,255,.5)", lineWidth: 1, lineStyle: 2,
        axisLabelVisible: true, axisLabelColor: css("--bg"), axisLabelTextColor: css("--text"),
      });
    }

    /** Replace the whole series (pair / timeframe change). */
    setData(rows) {
      this.data = (rows || []).map((r) => ({ time: r.time, open: r.open, high: r.high, low: r.low, close: r.close, ma50: r.ma50, ma200: r.ma200, rsi: r.rsi }));
      this._applyPrecision();
      this._push();
      this._applyVisibility();
    }

    /** Prepend an older page of history, keeping the viewport stable. */
    prependHistory(rows) {
      if (!rows || !rows.length || !this.data.length) return;
      const firstTime = this.data[0].time;
      const older = rows
        .map((r) => ({ time: r.time, open: r.open, high: r.high, low: r.low, close: r.close, ma50: r.ma50, ma200: r.ma200, rsi: r.rsi }))
        .filter((r) => r.time < firstTime);
      if (!older.length) return;
      const range = this.chart.timeScale().getVisibleLogicalRange();
      this.data = older.concat(this.data);
      this._push();
      // shift the visible range so the content under the user's finger does not jump
      if (range) this.chart.timeScale().setVisibleLogicalRange({ from: range.from + older.length, to: range.to + older.length });
    }

    /** Empty every series (e.g. while a new pair loads, or on load failure). */
    clear() {
      this.data = [];
      this.priceLines = [];
      if (this.lastLine) { this.candles.removePriceLine(this.lastLine); this.lastLine = null; }
      [this.candles, this.line, this.ma50, this.ma200, this.rsi].forEach((s) => s.setData([]));
    }

    /** Live tick: update (or append) the last bar with the latest price. */
    tick(price, tfSeconds) {
      if (!this.data.length || !price) return;
      const now = Math.floor(Date.now() / 1000);
      const bucket = now - (now % tfSeconds);
      let last = this.data[this.data.length - 1];
      if (bucket > last.time) {
        last = { time: bucket, open: last.close, high: price, low: price, close: price };
        this.data.push(last);
      } else {
        last.close = price;
        last.high = Math.max(last.high, price);
        last.low = Math.min(last.low, price);
      }
      this.candles.update({ time: last.time, open: last.open, high: last.high, low: last.low, close: last.close });
      this.line.update({ time: last.time, value: last.close });
      this._updateLastPrice();
    }

    setType(type) {
      this.type = type;
      this._applyVisibility();
    }

    toggleIndicator(name) {
      this.indicators[name] = !this.indicators[name];
      this._applyVisibility();
      return this.indicators[name];
    }

    _applyVisibility() {
      this.candles.applyOptions({ visible: this.type === "candles" });
      this.line.applyOptions({ visible: this.type === "line" });
      this.ma50.applyOptions({ visible: this.indicators.ma50 });
      this.ma200.applyOptions({ visible: this.indicators.ma200 });
      const showRsi = this.indicators.rsi;
      if (this.rsiEl.hidden === showRsi) {
        this.rsiEl.hidden = !showRsi;
        requestAnimationFrame(() => this._resize());
      }
    }

    /** Draw entry / TP / SL lines of open positions for the current pair. */
    setPositions(trades) {
      this.priceLines.forEach((l) => this.candles.removePriceLine(l));
      this.priceLines = [];
      trades.forEach((t) => {
        const color = t.side === "buy" ? css("--up") : css("--red");
        this.priceLines.push(this.candles.createPriceLine({ price: t.entry, color, lineWidth: 2, lineStyle: 0, axisLabelVisible: true, title: (t.side === "buy" ? "▲ " : "▼ ") + "$" + t.stake.toFixed(2) }));
        if (t.tp) this.priceLines.push(this.candles.createPriceLine({ price: t.tp, color: css("--up"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "TP" }));
        if (t.sl) this.priceLines.push(this.candles.createPriceLine({ price: t.sl, color: css("--red"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "SL" }));
      });
    }

    fit() {
      const n = this.data.length;
      if (n > 120) this.chart.timeScale().setVisibleLogicalRange({ from: n - 120, to: n + 4 });
      else this.chart.timeScale().fitContent();
    }
  }

  window.PriceChart = PriceChart;
})();
