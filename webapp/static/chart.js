/* MINT AUTOBOT — TradingView lightweight-charts integration (candles/line, MA50/MA200, RSI, position lines). */
(function () {
  "use strict";

  function css(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || undefined;
  }

  class MintChart {
    constructor(el, rsiEl) {
      this.el = el;
      this.rsiEl = rsiEl;
      this.type = "candles";
      this.indicators = { ma50: true, ma200: true, rsi: false };
      this.data = [];
      this.priceLines = [];
      this.precision = 2;
      this._build();
      new ResizeObserver(() => this._resize()).observe(el);
    }

    _theme() {
      return {
        layout: { background: { type: "solid", color: css("--bg") }, textColor: css("--muted"), fontFamily: "Manrope, sans-serif" },
        grid: { vertLines: { color: css("--line") + "55" }, horzLines: { color: css("--line") + "55" } },
        rightPriceScale: { borderColor: css("--line") },
        timeScale: { borderColor: css("--line"), timeVisible: true, secondsVisible: false },
        crosshair: { mode: 1 },
      };
    }

    _build() {
      const LW = window.LightweightCharts;
      this.chart = LW.createChart(this.el, Object.assign({ autoSize: false, width: this.el.clientWidth, height: this.el.clientHeight }, this._theme()));
      this.candles = this.chart.addCandlestickSeries({
        upColor: css("--mint"), downColor: css("--red"), borderVisible: false,
        wickUpColor: css("--mint"), wickDownColor: css("--red"),
      });
      this.line = this.chart.addAreaSeries({
        lineColor: css("--mint"), topColor: "rgba(46,229,157,.28)", bottomColor: "rgba(46,229,157,0)", lineWidth: 2, visible: false,
      });
      this.ma50 = this.chart.addLineSeries({ color: "#f5c451", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      this.ma200 = this.chart.addLineSeries({ color: "#4c8dff", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });

      this.rsiChart = LW.createChart(this.rsiEl, Object.assign({ width: this.rsiEl.clientWidth || 300, height: 90 }, this._theme(),
        { timeScale: { visible: false, borderColor: css("--line") } }));
      this.rsi = this.rsiChart.addLineSeries({ color: "#a46bff", lineWidth: 1.5, priceLineVisible: false });
      this.rsi.createPriceLine({ price: 70, color: css("--red"), lineStyle: 2, lineWidth: 1, axisLabelVisible: false });
      this.rsi.createPriceLine({ price: 30, color: css("--mint"), lineStyle: 2, lineWidth: 1, axisLabelVisible: false });
      // keep RSI pane in sync with the main chart
      this.chart.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (r && this.indicators.rsi) this.rsiChart.timeScale().setVisibleLogicalRange(r); });
    }

    applyTheme() {
      this.chart.applyOptions(this._theme());
      this.rsiChart.applyOptions(this._theme());
      this.candles.applyOptions({ upColor: css("--mint"), downColor: css("--red"), wickUpColor: css("--mint"), wickDownColor: css("--red") });
      this.line.applyOptions({ lineColor: css("--mint") });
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

    setData(rows) {
      this.data = rows.map((r) => ({ time: r.time, open: r.open, high: r.high, low: r.low, close: r.close, ma50: r.ma50, ma200: r.ma200, rsi: r.rsi }));
      if (!this.data.length) return;
      const p = this._precisionFor(this.data[this.data.length - 1].close);
      if (p !== this.precision) {
        this.precision = p;
        const fmt = { type: "price", precision: p, minMove: Math.pow(10, -p) };
        this.candles.applyOptions({ priceFormat: fmt });
        this.line.applyOptions({ priceFormat: fmt });
      }
      this.candles.setData(this.data.map(({ time, open, high, low, close }) => ({ time, open, high, low, close })));
      this.line.setData(this.data.map(({ time, close }) => ({ time, value: close })));
      this.ma50.setData(this.data.filter((d) => d.ma50 != null).map((d) => ({ time: d.time, value: d.ma50 })));
      this.ma200.setData(this.data.filter((d) => d.ma200 != null).map((d) => ({ time: d.time, value: d.ma200 })));
      this.rsi.setData(this.data.filter((d) => d.rsi != null).map((d) => ({ time: d.time, value: d.rsi })));
      this._applyVisibility();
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
        const color = t.side === "buy" ? css("--mint") : css("--red");
        this.priceLines.push(this.candles.createPriceLine({ price: t.entry, color, lineWidth: 2, lineStyle: 0, axisLabelVisible: true, title: (t.side === "buy" ? "▲ " : "▼ ") + "$" + t.stake.toFixed(2) }));
        if (t.tp) this.priceLines.push(this.candles.createPriceLine({ price: t.tp, color: css("--mint"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "TP" }));
        if (t.sl) this.priceLines.push(this.candles.createPriceLine({ price: t.sl, color: css("--red"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "SL" }));
      });
    }

    fit() {
      this.chart.timeScale().fitContent();
      const n = this.data.length;
      if (n > 120) this.chart.timeScale().setVisibleLogicalRange({ from: n - 120, to: n + 3 });
    }
  }

  window.MintChart = MintChart;
})();
