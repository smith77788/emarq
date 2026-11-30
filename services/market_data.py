"""Market data and exchange access (async ccxt / Bybit).

* Public data (tickers, candles) always comes from Bybit mainnet USDT linear
  perpetuals, which is what DEMO simulates against.
* Private clients (balance, deposit address, orders) are created per user with
  their decrypted API keys for TESTNET or MAINNET.
* If the public API is unreachable and ALLOW_OFFLINE_FEED is on, a deterministic
  synthetic feed keeps DEMO usable (it is flagged as ``source = "offline"``).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import time
import uuid
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from dataclasses import dataclass, field
from numbers import Real

import numpy as np
import pandas as pd

import ccxt.async_support as ccxt

import config
from services import chain_address

log = logging.getLogger(__name__)

try:  # pandas-ta is optional; native implementations are used as a fallback.
    import pandas_ta as _ta  # type: ignore
except Exception:  # pragma: no cover - depends on installed numpy/pandas versions
    _ta = None

TF_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}


class ExchangeError(Exception):
    """User-facing exchange problem (message is shown in Russian)."""


def to_swap(pair: str) -> str:
    """'BTC/USDT' -> 'BTC/USDT:USDT' (Bybit linear perpetual)."""
    return pair if ":" in pair else f"{pair}:USDT"


def to_pair(symbol: str) -> str:
    return symbol.split(":")[0]


# ------------------------------------------------------------------ indicators
def _rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / length, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / length, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    result = 100 - 100 / (1 + rs)
    result = result.mask((loss == 0) & (gain > 0), 100)
    return result.fillna(50)


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    close = df["close"]
    rsi = macd = signal = hist = None
    if _ta is not None:
        try:
            rsi = _ta.rsi(close, length=14)
            m = _ta.macd(close, fast=12, slow=26, signal=9)
            if m is not None and m.shape[1] >= 3:
                macd, hist, signal = m.iloc[:, 0], m.iloc[:, 1], m.iloc[:, 2]
        except Exception:  # pragma: no cover
            rsi = macd = None
    if rsi is None:
        rsi = _rsi(close)
    if macd is None:
        ema12 = close.ewm(span=12, adjust=False).mean()
        ema26 = close.ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26
        signal = macd.ewm(span=9, adjust=False).mean()
        hist = macd - signal
    df = df.copy()
    df["rsi"] = rsi
    df["macd"] = macd
    df["macd_signal"] = signal
    df["macd_hist"] = hist
    df["ma50"] = close.rolling(50, min_periods=1).mean()
    df["ma200"] = close.rolling(200, min_periods=1).mean()
    prev_close = close.shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()],
                   axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["atr_pct"] = df["atr"] / close * 100
    return df


def ohlcv_to_df(rows: list[list[float]]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["time"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df.set_index("time")


@dataclass
class Signal:
    pair: str
    direction: str            # buy | sell
    score: float              # 0..100 strength
    price: float
    rsi: float
    rsi_state: str
    macd_state: str
    ma50_state: str
    ma200_state: str
    macd_hist: float
    reason: str
    source: str = "bybit"
    qualified: bool = True        # regime-aligned setup that passes all filters
    regime: str = "neutral"       # bull | bear | neutral (4h MA50/MA200)
    atr: float = 0.0              # ATR(14) on the entry timeframe, price units
    atr_rank: float = 0.0         # percentile of current ATR% in its history
    vol_blocked: bool = False     # volatility filter tripped
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "pair", "direction", "score", "price", "rsi", "rsi_state", "macd_state", "ma50_state",
            "ma200_state", "macd_hist", "reason", "source", "qualified", "regime", "atr", "atr_rank",
            "vol_blocked", "extra")}

    def code(self) -> str:
        """Copyable plain-text block used by the bot's "КОПИРОВАТЬ КОД" button."""
        arrow = "UP 🟢" if self.direction == "buy" else "DOWN 🔴"
        return (f"Пара:        {self.pair}\nРежим 4h:    {self.regime}\nRSI 1h:      {self.rsi_state} ({self.rsi:.1f})\n"
                f"MACD:        {self.macd_state}\nMA50:        {self.ma50_state}\n"
                f"MA200:       {self.ma200_state}\nATR rank:    {self.atr_rank:.0f}%\nНаправление: {arrow}")


def _relation(price: float, ma: float) -> str:
    if ma <= 0:
        return "n/a"
    diff = (price - ma) / ma
    if abs(diff) < 0.001:
        return "near price"
    return "price above" if diff > 0 else "price below"


def evaluate_mtf(pair: str, regime_df: pd.DataFrame, entry_df: pd.DataFrame, source: str) -> Signal:
    """
    Trend-following pullback setup on CLOSED candles only:
    * regime (4h): MA50 above MA200 and price above MA200 -> longs only (mirror for shorts);
    * entry (1h): RSI pullback into 35-45 (55-65 for shorts) and/or MACD histogram turning in
      the trend direction;
    * volatility filter: no entries when ATR% is above its 95th percentile.
    """
    r = regime_df.iloc[-2]                       # last closed 4h candle
    c, p1, p2 = entry_df.iloc[-2], entry_df.iloc[-3], entry_df.iloc[-4]   # closed 1h candles
    price = float(entry_df.iloc[-1]["close"])
    r_close, r50, r200 = float(r["close"]), float(r["ma50"]), float(r["ma200"])
    if r50 > r200 and r_close > r200:
        regime, direction = "bull", "buy"
    elif r50 < r200 and r_close < r200:
        regime, direction = "bear", "sell"
    else:
        regime, direction = "neutral", "buy" if r_close >= r200 else "sell"

    rsi = float(c["rsi"])
    h0, h1, h2 = float(c["macd_hist"]), float(p1["macd_hist"]), float(p2["macd_hist"])
    long_ = direction == "buy"
    rsi_ok = 35 <= rsi <= 45 if long_ else 55 <= rsi <= 65
    turn_ok = (h0 > h1 and h1 <= h2) if long_ else (h0 < h1 and h1 >= h2)
    cross = (h1 <= 0 < h0) if long_ else (h1 >= 0 > h0)

    atr_hist = entry_df["atr_pct"].dropna()
    atr_now = float(c["atr_pct"])
    atr_rank = float((atr_hist < atr_now).mean() * 100) if len(atr_hist) > 20 else 50.0
    vol_blocked = atr_rank > config.ATR_PERCENTILE_LIMIT

    score = 0.0
    if regime != "neutral":
        score += 30
        gap = abs(r50 - r200) / r200 * 100 if r200 else 0
        score += min(20.0, gap * 4)
    score += 25 if rsi_ok else max(0.0, 12 - abs(rsi - (40 if long_ else 60)))
    score += 25 if (turn_ok or cross) else 0
    qualified = regime != "neutral" and (rsi_ok or turn_ok or cross) and not vol_blocked
    if vol_blocked:
        score *= 0.3

    rsi_state = "oversold" if rsi < 30 else "overbought" if rsi > 70 else ("pullback" if rsi_ok else "neutral")
    macd_state = ("bullish cross" if cross and long_ else "bearish cross" if cross else
                  ("bullish turn" if h0 > h1 else "bearish turn"))
    reasons = [f"Режим 4h: {'бычий' if regime == 'bull' else 'медвежий' if regime == 'bear' else 'нейтральный'}"]
    if rsi_ok:
        reasons.append(f"откат RSI {rsi:.0f}")
    if turn_ok or cross:
        reasons.append("разворот гистограммы MACD по закрытой свече")
    if vol_blocked:
        reasons.append(f"волатильность экстремальная (ATR выше {config.ATR_PERCENTILE_LIMIT:g} перцентиля) — вход запрещён")
    elif not qualified:
        reasons.append("сетап не подтверждён")
    return Signal(pair, direction, round(min(100.0, score), 1), price, round(rsi, 2), rsi_state, macd_state,
                  _relation(price, float(c["ma50"])), _relation(price, float(c["ma200"])), h0,
                  ", ".join(reasons) + ".", source, qualified=qualified, regime=regime,
                  atr=float(c["atr"]), atr_rank=round(atr_rank, 1), vol_blocked=vol_blocked,
                  extra={"entry_candle": int(entry_df.index[-2].timestamp()), "strategy_version": "mtf-v2"})


# ---------------------------------------------------------------- offline feed
BASE_PRICES = {
    "BTC/USDT": 66800, "ETH/USDT": 3200, "SOL/USDT": 145, "GRAM/USDT": 5.4, "TON/USDT": 5.4, "XRP/USDT": 0.55,
    "DOGE/USDT": 0.14, "AVAX/USDT": 28, "LINK/USDT": 14, "ADA/USDT": 0.42, "NEAR/USDT": 5.1,
    "SUI/USDT": 1.1, "APT/USDT": 8.2, "ARB/USDT": 0.75, "OP/USDT": 1.6, "DOT/USDT": 6.2,
}


class OfflineFeed:
    """Deterministic synthetic prices: identical across calls and timeframes.

    A random-walk look (not a sine wave, DESIGN-SPEC 10#13): multi-octave value noise whose
    amplitude grows with the square root of the octave length, so every zoom level from
    seconds to weeks shows Brownian-like structure. Pure function of (pair, t).
    """

    _OCTAVES = 17          # 8 s … ~6 days
    _BASE_LEN = 8.0        # seconds of the finest octave
    _SIGMA = 0.00011       # per-sqrt-second volatility (≈ 0.5% per hour for BTC)

    @staticmethod
    def _rand(pair: str, octave: int, idx: int):  # unitless noise in [-1, 1), not money
        h = hashlib.blake2b(f"{pair}|{octave}|{idx}".encode(), digest_size=4).digest()
        return int.from_bytes(h, "big") / 0xFFFFFFFF * 2 - 1

    def _vol_scale(self, pair: str):  # unitless multiplier, not money
        h = hashlib.sha256(pair.encode()).digest()
        return 0.8 + h[0] / 255 * 0.9  # alts wiggle more than BTC

    def price_at(self, pair: str, t: float) -> float:
        base = BASE_PRICES.get(pair, 10.0)
        sigma = self._SIGMA * self._vol_scale(pair)
        x = 0.0
        for k in range(self._OCTAVES):
            length = self._BASE_LEN * (2 ** k)
            u = t / length
            i = math.floor(u)
            f = u - i
            f = f * f * (3 - 2 * f)  # smoothstep
            a, b = self._rand(pair, k, i), self._rand(pair, k, i + 1)
            x += (a + (b - a) * f) * sigma * math.sqrt(length) * 0.5
        j = int(hashlib.md5(f"{pair}{int(t)}".encode(), usedforsecurity=False).hexdigest()[:6], 16) / 0xFFFFFF - 0.5
        return base * math.exp(x + j * sigma * 1.5)

    def ohlcv(self, pair: str, timeframe: str, limit: int, end_ts: float | None = None) -> list[list[float]]:
        step = TF_SECONDS.get(timeframe, 60)
        now = time.time()
        anchor = now if end_ts is None else min(end_ts, now)
        last_bucket = int(anchor // step)
        start_bucket = last_bucket - limit + 1
        rows = []
        for b in range(start_bucket, start_bucket + limit):
            t0 = b * step
            t1 = min(now, t0 + step)
            samples = [self.price_at(pair, t0 + (t1 - t0) * k / 11) for k in range(12)]
            rows.append([t0 * 1000, samples[0], max(samples), min(samples), samples[-1],
                         abs(hash((pair, b))) % 1000 + 100.0])
        return rows

    def ticker(self, pair: str) -> dict:
        now = time.time()
        last, day_ago = self.price_at(pair, now), self.price_at(pair, now - 86400)
        return {"symbol": pair, "last": last, "percentage": (last / day_ago - 1) * 100,
                "high": last * 1.02, "low": last * 0.98, "quoteVolume": 0.0, "source": "offline"}


# Operator hook: awaited with (is_up, detail) when the live Bybit feed goes down or recovers.
on_feed_change = None
# Operator hook: awaited with a text when pairs from config.PAIRS are missing on Bybit.
on_market_alert = None
FEED_ALERT_COOLDOWN = 300.0
# A real order is refused when its TP/SL sit on the wrong side of the exchange's own price or
# further than this from it: that only happens when they were derived from a price that is not
# the real market (synthetic feed, stale cache, wrong network).
MAX_TPSL_DISTANCE = Decimal("0.25")


# --------------------------------------------------------------- market service
class MarketData:
    def __init__(self) -> None:
        self._public: ccxt.bybit | None = None
        self._offline = OfflineFeed()
        self._tickers: dict[str, dict] = {}
        self._tickers_ts = 0.0
        self._ohlcv_cache: dict[tuple, tuple[float, list]] = {}
        self._frame_cache: dict[tuple, tuple[list, pd.DataFrame]] = {}
        self._row_source: dict[int, str] = {}
        self._lock = asyncio.Lock()
        self._live_ok: bool | None = None
        self._feed_reported: bool | None = None
        self._feed_alert_at: dict[bool, float] = {}
        self.missing_pairs: list[str] = []      # config pairs Bybit does not list (by name)
        self.last_live_at = 0.0                  # last successful live public response
        self.last_error = ""                     # last public-API error class, for /api/health
        self._last_live_try = 0.0
        self._catalog_at = 0.0

    @property
    def pairs(self) -> list[str]:
        """Configured universe, renamed and filtered by live contract availability.

        The chain called TON remains valid for deposits; only the trading ticker changed.
        Never relabel existing positions or their historical execution prices.
        """
        return [p for p in self.candidates if p not in self.missing_pairs]

    @property
    def candidates(self) -> list[str]:
        return list(dict.fromkeys("GRAM/USDT" if p == "TON/USDT" else p for p in config.PAIRS))

    @staticmethod
    def active_contract(m: dict | None) -> bool:
        if not m:
            return False
        return (m.get("active") is not False and m.get("linear") is True
                and m.get("swap") is True and m.get("settle") == "USDT"
                and (m.get("info") or {}).get("status", "Trading") == "Trading")

    @property
    def public(self) -> ccxt.bybit:
        if self._public is None:
            self._public = ccxt.bybit({"enableRateLimit": True, "options": {"defaultType": "swap"}})
        return self._public

    @property
    def source(self) -> str:
        return "bybit" if self._live_ok is not False else "offline"

    async def close(self) -> None:
        if self._public is not None:
            await self._public.close()
            self._public = None
        await close_private_clients()

    def _should_try_live(self) -> bool:
        # After a failure, retry the live API at most once a minute.
        return self._live_ok is not False or time.time() - self._last_live_try > 60

    async def live_feed_ok(self) -> bool:
        """True only if the real Bybit public feed is reachable right now. Forces a fresh probe
        (bypassing the offline-backoff and the 1s cache) so real-money trading is never gated on
        a stale flag. Used to refuse real trades when prices would otherwise be synthetic."""
        self._live_ok = None
        self._last_live_try = 0.0
        self._tickers_ts = 0.0
        try:
            await self.tickers()
        except ExchangeError:
            return False
        return self._live_ok is True

    def _mark_live(self) -> None:
        self._live_ok = True
        self.last_live_at = time.time()
        self._report_feed(True)

    def status(self) -> dict:
        """Feed state for /api/health: live, degraded (some pairs missing) or offline."""
        live = self._live_ok is not False
        state = "offline" if not live else ("degraded" if self.missing_pairs else "live")
        return {"state": state, "source": self.source, "missing_pairs": list(self.missing_pairs),
                "last_live_at": self.last_live_at or None, "last_error": self.last_error or None}

    async def validate_pairs(self) -> list[str]:
        """Check config.PAIRS against Bybit's linear perpetuals; log and alert missing ones by name.

        One unknown symbol used to make ccxt raise BadSymbol for the whole ticker request, which
        flipped the entire platform to the synthetic feed."""
        try:
            markets = await asyncio.wait_for(self.public.load_markets(reload=True), timeout=20)
            if not markets:
                raise ExchangeError("Empty instrument catalog")
        except Exception as exc:  # noqa: BLE001 - network: the regular fail-over handles it
            self.last_error = type(exc).__name__
            log.warning("cannot load Bybit markets to validate pairs: %s", type(exc).__name__)
            return self.missing_pairs
        markets_cache.put(config.MODE_MAINNET, markets, getattr(self.public, "currencies", None))
        missing = []
        for p in self.candidates:
            m = markets.get(to_swap(p))
            if not self.active_contract(m):
                missing.append(p)
        self.missing_pairs = missing
        self._catalog_at = time.time()
        if missing:
            msg = (f"Пары из config.PAIRS не найдены на Bybit как активные линейные бессрочные контракты: "
                   f"{', '.join(missing)}. Котировок и сигналов по ним не будет; уберите их из списка.")
            log.error(msg)
            if on_market_alert is not None:
                try:
                    task = asyncio.get_running_loop().create_task(on_market_alert(msg))
                    _closing.add(task)
                    task.add_done_callback(_closing.discard)
                except RuntimeError:
                    pass
        else:
            log.info("all %d pairs are listed on Bybit", len(config.PAIRS))
        return missing

    def _report_feed(self, up: bool, detail: str = "") -> None:
        """Tell the operator when the live feed goes down / comes back (audit P1-25).
        Only real transitions are reported, at most once per FEED_ALERT_COOLDOWN per direction."""
        if self._feed_reported is up:
            return
        first = self._feed_reported is None
        self._feed_reported = up
        if first and up:
            return  # normal start, nothing to report
        now = time.time()
        if now - self._feed_alert_at.get(up, 0.0) < FEED_ALERT_COOLDOWN:
            return
        self._feed_alert_at[up] = now
        if on_feed_change is None:
            return
        try:
            task = asyncio.get_running_loop().create_task(on_feed_change(up, detail))
        except RuntimeError:
            return
        _closing.add(task)
        task.add_done_callback(_closing.discard)

    def _fail(self, exc: Exception) -> None:
        self.last_error = type(exc).__name__
        self._report_feed(False, type(exc).__name__)
        if self._live_ok is not False:
            log.warning("Bybit public API unavailable (%s). %s", type(exc).__name__,
                        "Using offline feed for DEMO." if config.ALLOW_OFFLINE_FEED else "")
        self._live_ok = False
        self._last_live_try = time.time()
        if not config.ALLOW_OFFLINE_FEED:
            raise ExchangeError("Биржа Bybit недоступна. Попробуйте позже.") from exc

    async def tickers(self) -> dict[str, dict]:
        """All 15 pairs, cached for 1 second."""
        async with self._lock:
            if time.time() - self._tickers_ts < 1.0 and self._tickers:
                return self._tickers
            result: dict[str, dict] = {}
            if self._should_try_live() and time.time() - self._catalog_at > 300:
                await self.validate_pairs()
            if self._should_try_live():
                try:
                    # Ask for ALL linear tickers and pick ours: passing a symbol list makes ccxt raise
                    # BadSymbol for the whole call when a single pair is unknown, which used to switch
                    # every pair to synthetic prices.
                    raw = await asyncio.wait_for(
                        self.public.fetch_tickers(None, {"category": "linear"}), timeout=8)
                    wanted = {to_swap(p): p for p in self.candidates}
                    for sym, t in raw.items():
                        pair = wanted.get(sym)
                        meta = (getattr(self.public, "markets", None) or {}).get(sym)
                        if pair is None or not t.get("last") or (meta and not self.active_contract(meta)):
                            continue
                        result[pair] = {"symbol": pair, "last": t.get("last"),
                                        "percentage": t.get("percentage"), "high": t.get("high"),
                                        "low": t.get("low"), "quoteVolume": t.get("quoteVolume"),
                                        "source": "bybit"}
                    if not result:
                        raise ccxt.ExchangeError("Bybit returned no tickers for configured pairs")
                    absent = sorted(set(self.candidates) - set(result))
                    if absent != self.missing_pairs and absent:
                        log.error("Bybit returned no ticker for: %s (other pairs stay live)", ", ".join(absent))
                    self.missing_pairs = absent
                    self._mark_live()
                except Exception as exc:  # noqa: BLE001 - any network/exchange failure
                    self._fail(exc)
            if not result:
                result = {p: self._offline.ticker(p) for p in self.pairs}
            self._tickers, self._tickers_ts = result, time.time()
            return result

    async def price(self, pair: str, *, require_live: bool = False) -> float:
        """Last price. With ``require_live`` a synthetic price is refused (for real-money paths)."""
        t = (await self.tickers()).get(pair)
        if not t or not t.get("last"):
            raise ExchangeError(f"Нет котировки для {pair}")
        if require_live and t.get("source") != "bybit":
            raise ExchangeError(f"Нет живой котировки Bybit для {pair}")
        return float(t["last"])

    async def ohlcv(self, pair: str, timeframe: str = "5m", limit: int = 250,
                    end_ts: float | None = None) -> list[list[float]]:
        """Candle series for a pair. With ``end_ts`` (unix seconds) returns ``limit`` bars
        ending at/just before that time — used to page older history on scroll-back."""
        if pair not in self.pairs:
            raise ExchangeError("Неизвестная пара")
        step = TF_SECONDS.get(timeframe, 60)
        end_bucket = None if end_ts is None else int(end_ts // step)
        key = (pair, timeframe, limit, end_bucket)
        # live data for the latest window is short-lived; historical pages are stable.
        ttl = 300.0 if end_bucket is not None else {"1m": 2.0, "5m": 5.0, "15m": 10.0}.get(timeframe, 60.0)
        cached = self._ohlcv_cache.get(key)
        if cached and time.time() - cached[0] < ttl:
            return cached[1]
        rows: list | None = None
        source = "bybit"
        if self._should_try_live():
            try:
                since = None if end_ts is None else int((end_ts - limit * step) * 1000)
                rows = await asyncio.wait_for(
                    self.public.fetch_ohlcv(to_swap(pair), timeframe, since=since, limit=limit), timeout=8)
                self._mark_live()
            except ccxt.BadSymbol as exc:
                # a problem with THIS pair only: never take the whole feed offline for it, and never
                # invent candles for a symbol the exchange does not have
                if pair not in self.missing_pairs:
                    self.missing_pairs = sorted({*self.missing_pairs, pair})
                    log.error("Bybit does not list %s (%s): no candles for it", pair, to_swap(pair))
                raise ExchangeError(f"Bybit не торгует {pair}") from exc
            except Exception as exc:  # noqa: BLE001
                self._fail(exc)
        if not rows:
            rows = self._offline.ohlcv(pair, timeframe, limit, end_ts=end_ts)
            source = "offline"
        self._ohlcv_cache[key] = (time.time(), rows)
        self._row_source[id(rows)] = source
        if len(self._row_source) > 2000:
            live_ids = {id(v[1]) for v in self._ohlcv_cache.values()}
            self._row_source = {k: v for k, v in self._row_source.items() if k in live_ids}
        return rows

    def rows_source(self, rows: list) -> str:
        return self._row_source.get(id(rows), "bybit")

    async def frame(self, pair: str, timeframe: str = "5m", limit: int = 250,
                    end_ts: float | None = None) -> pd.DataFrame:
        """Candles + indicators. Indicators are recomputed only when the candle data changed
        (audit P1-22): a scan of 15 pairs used to redo RSI/MACD/ATR on 1000 bars for every
        session, copy-worker tick and /api/signal call, blocking the event loop each time."""
        rows = await self.ohlcv(pair, timeframe, limit, end_ts=end_ts)
        key = (pair, timeframe, limit, end_ts)
        hit = self._frame_cache.get(key)
        if hit is not None and hit[0] is rows:
            return hit[1]
        if len(rows) >= 500:  # heavy: keep the loop (position monitor, API) responsive
            df = await asyncio.to_thread(lambda: add_indicators(ohlcv_to_df(rows)))
        else:
            df = add_indicators(ohlcv_to_df(rows))
        df.attrs["source"] = self.rows_source(rows)
        if len(self._frame_cache) > 400:
            self._frame_cache.clear()
        self._frame_cache[key] = (rows, df)
        return df

    async def analyze(self, pair: str) -> Signal:
        regime_df, entry_df = await asyncio.gather(
            self.frame(pair, config.REGIME_TIMEFRAME, 250),
            self.frame(pair, config.ENTRY_TIMEFRAME, 1000))
        # the signal's source is the worst of its inputs, not the global flag at this instant:
        # a frame built from synthetic candles must never be labelled "bybit"
        srcs = {regime_df.attrs.get("source", "bybit"), entry_df.attrs.get("source", "bybit"), self.source}
        source = "offline" if "offline" in srcs else "bybit"
        return evaluate_mtf(pair, regime_df, entry_df, source)

    async def scan(self, pairs: list[str] | None = None,
                   min_score: float = 0.0) -> tuple[Signal | None, list[Signal]]:
        """Analyse all pairs concurrently; best = strongest QUALIFIED setup (or None)."""
        pairs = pairs or self.pairs
        results = await asyncio.gather(*(self.analyze(p) for p in pairs), return_exceptions=True)
        signals = [r for r in results if isinstance(r, Signal)]
        for p, r in zip(pairs, results):
            if not isinstance(r, Signal):
                log.debug("scan %s failed: %s", p, r)
        signals.sort(key=lambda s: (s.qualified, s.score), reverse=True)
        best = next((s for s in signals if s.qualified and s.score >= min_score), None)
        return best, signals

    async def correlation(self, a: str, b: str, timeframe: str = "1h", n: int = 200) -> float:
        """Pearson correlation of hourly returns between two pairs."""
        if a == b:
            return 1.0
        ra = ohlcv_to_df(await self.ohlcv(a, timeframe, n))["close"].pct_change()
        rb = ohlcv_to_df(await self.ohlcv(b, timeframe, n))["close"].pct_change()
        joined = pd.concat([ra, rb], axis=1, join="inner").dropna()
        if len(joined) < 30:
            return 0.0
        value = float(joined.iloc[:, 0].corr(joined.iloc[:, 1]))
        return 0.0 if math.isnan(value) else value

    async def funding_rates(self) -> list[dict]:
        """Current funding of the 15 perpetuals (live API only)."""
        if not self._should_try_live():
            raise ExchangeError("Bybit недоступен — данные о фандинге получить нельзя")
        try:
            raw = await asyncio.wait_for(self.public.fetch_funding_rates([to_swap(p) for p in self.pairs]), 10)
            self._mark_live()
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
            raise ExchangeError("Bybit недоступен — данные о фандинге получить нельзя") from exc
        out = []
        for sym, fr in raw.items():
            rate = float(fr.get("fundingRate") or 0)
            interval_h = 8
            info = fr.get("info") or {}
            if info.get("fundingIntervalHour"):
                interval_h = int(info["fundingIntervalHour"])
            per_year = rate * (24 / interval_h) * 365 * 100
            out.append({"pair": to_pair(sym), "rate": rate * 100, "interval_h": interval_h, "apr": per_year,
                        "next": fr.get("fundingTimestamp"), "mark": fr.get("markPrice")})
        out.sort(key=lambda x: abs(x["apr"]), reverse=True)
        return out


market = MarketData()


# ------------------------------------------------------------- private client
# Bybit bans by IP and every user's traffic leaves from the same Railway IP. A fresh ccxt
# client per call re-downloads the whole market list (several requests, megabytes of JSON)
# on every load_markets() — the position monitor did that every 3 s per open real trade
# (audit P1-21). Markets are now loaded once per mode and shared; private clients are pooled.
MARKETS_TTL = 3600.0
CLIENT_IDLE_TTL = 600.0
CLIENT_POOL_MAX = 500


class _MarketsCache:
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, dict, dict | None]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def get(self, mode: str) -> tuple[dict, dict | None] | None:
        hit = self._data.get(mode)
        return (hit[1], hit[2]) if hit else None

    def fresh(self, mode: str) -> bool:
        hit = self._data.get(mode)
        return bool(hit) and time.time() - hit[0] < MARKETS_TTL

    def put(self, mode: str, markets: dict, currencies: dict | None) -> None:
        if markets:
            self._data[mode] = (time.time(), markets, currencies)

    async def ensure(self, mode: str, ex: ccxt.bybit) -> None:
        """Give ``ex`` the shared market list, loading it through ``ex`` only when stale."""
        if not self.fresh(mode):
            lock = self._locks.setdefault(mode, asyncio.Lock())
            async with lock:
                if not self.fresh(mode):
                    await ex.load_markets(reload=True)
                    self.put(mode, ex.markets, getattr(ex, "currencies", None))
                    ex._bb_markets_ts = self._data[mode][0] if mode in self._data else 0
                    return
        hit = self._data.get(mode)
        if hit and getattr(ex, "_bb_markets_ts", None) != hit[0]:
            ex.set_markets(hit[1], hit[2])
            ex._bb_markets_ts = hit[0]

    def clear(self) -> None:
        self._data.clear()


markets_cache = _MarketsCache()


def private_client(mode: str, api_key: str, api_secret: str) -> ccxt.bybit:
    """A NEW client the caller owns (and must close). Prefer _with_client, which pools."""
    ex = ccxt.bybit({
        "apiKey": api_key,
        "secret": api_secret,
        "enableRateLimit": True,
        "options": {"defaultType": "swap", "recvWindow": 10000},
    })
    if mode == config.MODE_TESTNET:
        ex.set_sandbox_mode(True)
    hit = markets_cache._data.get(mode)
    if hit:
        ex.set_markets(hit[1], hit[2])
        ex._bb_markets_ts = hit[0]
    return ex


def _pool_key(mode: str, keys: tuple[str, str]) -> tuple[str, str, str]:
    # the secret is part of the identity (a rotated secret must get a new client) but is
    # only kept as a digest in the key
    return mode, keys[0], hashlib.sha256(keys[1].encode()).hexdigest()


class _ClientPool:
    def __init__(self) -> None:
        self._clients: dict[tuple[str, str, str], tuple[ccxt.bybit, float]] = {}

    def get(self, mode: str, keys: tuple[str, str]) -> ccxt.bybit:
        k = _pool_key(mode, keys)
        hit = self._clients.get(k)
        if hit:
            self._clients[k] = (hit[0], time.time())
            return hit[0]
        self._evict()
        ex = private_client(mode, *keys)
        self._clients[k] = (ex, time.time())
        return ex

    def _evict(self) -> None:
        now = time.time()
        idle = [k for k, (_ex, ts) in self._clients.items() if now - ts > CLIENT_IDLE_TTL]
        if len(self._clients) - len(idle) >= CLIENT_POOL_MAX:
            idle += sorted((k for k in self._clients if k not in idle),
                           key=lambda k: self._clients[k][1])[: len(self._clients) // 4 or 1]
        for k in idle:
            ex, _ = self._clients.pop(k)
            _close_later(ex)

    def drop(self, mode: str, keys: tuple[str, str]) -> None:
        hit = self._clients.pop(_pool_key(mode, keys), None)
        if hit:
            _close_later(hit[0])

    def __len__(self) -> int:
        return len(self._clients)

    async def close(self) -> None:
        clients = [ex for ex, _ in self._clients.values()]
        self._clients.clear()
        await asyncio.gather(*(ex.close() for ex in clients), return_exceptions=True)


_closing: set[asyncio.Task] = set()


def _close_later(ex: ccxt.bybit) -> None:
    try:
        task = asyncio.get_running_loop().create_task(ex.close())
    except RuntimeError:
        return
    _closing.add(task)
    task.add_done_callback(_closing.discard)


client_pool = _ClientPool()


async def close_private_clients() -> None:
    await client_pool.close()


async def _with_client(mode: str, keys: tuple[str, str], fn):
    ex = client_pool.get(mode, keys)
    try:
        await markets_cache.ensure(mode, ex)
        return await fn(ex)
    except ccxt.AuthenticationError as exc:
        client_pool.drop(mode, keys)  # revoked / rotated key: never reuse this client
        raise ExchangeError("Неверный API ключ или секрет (или ключ создан для другой сети).") from exc
    except ccxt.PermissionDenied as exc:
        raise ExchangeError("У ключа недостаточно прав (нужна торговля деривативами / Unified Trading).") from exc
    except ccxt.InsufficientFunds as exc:
        raise ExchangeError("Недостаточно средств на счёте Bybit.") from exc
    except (ccxt.NetworkError, asyncio.TimeoutError) as exc:
        raise ExchangeError("Bybit не отвечает. Проверьте соединение и попробуйте ещё раз.") from exc
    except ccxt.ExchangeError as exc:
        raise ExchangeError(f"Ошибка Bybit: {str(exc)[:180]}") from exc


def _usdt_from_balance(bal: dict) -> float:
    usdt = bal.get("USDT") or {}
    total = usdt.get("total")
    if total is None:
        total = (bal.get("total") or {}).get("USDT", 0)
    return float(total or 0)


async def fetch_key_permissions(mode: str, keys: tuple[str, str]) -> dict:
    """Raw ``/v5/user/query-api`` result for this key (permissions, readOnly, ips, userID)."""
    async def run(ex: ccxt.bybit) -> dict:
        resp = await ex.privateGetV5UserQueryApi()
        return (resp or {}).get("result") or {}
    return await _with_client(mode, keys, run)


async def validate_keys(mode: str, keys: tuple[str, str]) -> dict:
    """Check that keys work and that withdrawals are NOT permitted (see services/key_guard)."""
    from services import key_guard

    async def run(ex: ccxt.bybit) -> dict:
        bal = await ex.fetch_balance({"type": "unified"})
        try:
            resp = await ex.privateGetV5UserQueryApi()
            res = (resp or {}).get("result")
        except Exception as exc:  # noqa: BLE001
            # Fail closed: if we cannot read the key's permissions we must NOT accept it,
            # otherwise a key with Withdraw rights could slip in defaulting to withdraw=False.
            log.info("query-api failed: %s", exc)
            raise ExchangeError(key_guard.UNREADABLE_TEXT) from exc
        check = key_guard.assess(res)
        if check.problem == key_guard.UNREADABLE_TEXT:
            raise ExchangeError(key_guard.UNREADABLE_TEXT)
        return {"balance": _usdt_from_balance(bal), **check.info()}
    return await _with_client(mode, keys, run)


async def fetch_usdt_balance(mode: str, keys: tuple[str, str]) -> float:
    async def run(ex):
        return _usdt_from_balance(await ex.fetch_balance({"type": "unified"}))
    return await _with_client(mode, keys, run)


async def fetch_funding_balance(mode: str, keys: tuple[str, str]) -> float:
    """USDT sitting in the Bybit Funding wallet (where on-chain deposits land by default)."""
    async def run(ex):
        try:
            return _usdt_from_balance(await ex.fetch_balance({"type": "funding"}))
        except ccxt.ExchangeError:
            return 0.0
    return await _with_client(mode, keys, run)


# ------------------------------------------------------------------ deposits & transfers
# Bybit names one chain in several ways (chain code, chainType, display label); ccxt maps
# them through its own table. Match on every alias so a naming change on either side does
# not turn into "network was not found". Matching is exact per alias, never substring.
_CHAIN_ALIASES = {
    "TRC20": {"TRC20", "TRX", "TRON"},
    "BEP20": {"BEP20", "BSC", "BEP20(BSC)", "BSC(BEP20)", "BSC (BEP20)", "BEP20 (BSC)", "BNB SMART CHAIN"},
    "TON": {"TON"},
    "ARBITRUM": {"ARBITRUM", "ARBI", "ARBONE", "ARBITRUM ONE", "ARBITRUMONE"},
}


_CHAIN_CODES = {"TRC20": ("TRX", "TRC20"), "BEP20": ("BSC", "BEP20"), "TON": ("TON",),
                "ARBITRUM": ("ARBI", "ARBITRUM")}


def _chain_names(c: dict) -> set[str]:
    return {str(c.get(k) or "").upper().strip() for k in ("chain", "chainType")} - {""}


def _match_network(c: dict, network: str) -> bool:
    return bool(_chain_names(c) & _CHAIN_ALIASES.get(network, {network}))


def _pick_chain(chains: list[dict], network: str) -> dict | None:
    for c in chains:
        if _match_network(c, network) and c.get("addressDeposit"):
            return c
    return None


async def _usdt_chain_info(ex) -> list[dict] | None:
    """USDT rows of /v5/asset/coin/query-info, or None if Bybit could not be asked."""
    try:
        resp = await ex.privateGetV5AssetCoinQueryInfo({"coin": "USDT"})
    except ccxt.ExchangeError as exc:
        log.info("coin-info USDT failed: %s", exc)
        return None
    rows = ((resp or {}).get("result") or {}).get("rows") or []
    usdt = next((r for r in rows if r.get("coin") == "USDT"), None)
    if usdt is None:
        return None
    return usdt.get("chains") or []


def _chain_terms(c: dict) -> dict:
    return {"min": float(Decimal(str(c.get("depositMin") or 0))),
            "confirmations": c.get("confirmation") or None}


def _require_mainnet_deposit(mode: str) -> None:
    # A testnet account address is not a place for real coins: Bybit TESTNET does not credit
    # on-chain deposits, so anything sent there is lost. Deposits are MAINNET-only.
    if mode != config.MODE_MAINNET:
        raise ExchangeError("Депозит в блокчейне доступен только для счёта Bybit MAINNET. "
                            "На TESTNET используйте тестовые монеты из раздела Bybit Testnet.")


async def available_deposit_networks(mode: str, keys: tuple[str, str]) -> list[dict]:
    """Chains Bybit actually offers for USDT deposits on this account, intersected with ours."""
    _require_mainnet_deposit(mode)

    async def run(ex):
        chains = await _usdt_chain_info(ex)
        if not chains:
            return []
        out = []
        for net_id, net in config.DEPOSIT_NETWORKS.items():
            match = next((c for c in chains if _match_network(c, net_id)
                          and str(c.get("chainDeposit")) == "1"), None)
            if match:
                out.append({"id": net_id, "label": net["label"], **_chain_terms(match)})
        return out
    return await _with_client(mode, keys, run)


async def fetch_deposit_address(mode: str, keys: tuple[str, str], network: str) -> dict:
    net = config.DEPOSIT_NETWORKS.get(network)
    if not net:
        raise ExchangeError("Неизвестная сеть")
    _require_mainnet_deposit(mode)

    async def run(ex):
        # Deposits suspended on this chain (maintenance, delisting) => do not hand out the
        # address at all: coins sent now are stuck or credited days later.
        info = await _usdt_chain_info(ex)
        terms = {"min": None, "confirmations": None}
        if info:
            row = next((c for c in info if _match_network(c, network)), None)
            if row is not None:
                if str(row.get("chainDeposit")) != "1":
                    raise ExchangeError(f"Bybit сейчас не принимает депозиты USDT в сети {net['label']}. "
                                        "Выберите другую сеть.")
                terms = _chain_terms(row)
        # One raw call returns every USDT chain of the account; no dependency on ccxt's
        # currency/network tables (empty when markets came from the shared public cache).
        resp = await ex.privateGetV5AssetDepositQueryAddress({"coin": "USDT"})
        chains = ((resp or {}).get("result") or {}).get("chains") or []
        hit = _pick_chain(chains, network)
        if not hit:
            # Some accounts list only chains whose address was already generated; asking for
            # the chain explicitly (Bybit wants the coin-info "chain" code) creates it.
            for code in _CHAIN_CODES.get(network, ()):
                try:
                    resp = await ex.privateGetV5AssetDepositQueryAddress({"coin": "USDT", "chainType": code})
                except ccxt.ExchangeError as exc:
                    log.info("deposit address %s/%s: %s", network, code, exc)
                    continue
                hit = _pick_chain(((resp or {}).get("result") or {}).get("chains") or [], network)
                if hit:
                    break
        if not hit:
            log.info("deposit chains for %s: %s", network,
                     [(c.get("chain"), c.get("chainType")) for c in chains])
            raise ExchangeError(f"Bybit пока не выдал адрес USDT в сети {net['label']}. "
                                "Выберите другую сеть или создайте адрес в приложении Bybit "
                                "(Активы → Депозит → USDT) и повторите.")
        # Fail closed: never show an address that does not belong to the chosen network.
        try:
            address = chain_address.validate_deposit_address(network, str(hit["addressDeposit"]))
        except chain_address.AddressError as exc:
            log.error("deposit address rejected for %s (%s/%s): %s", network,
                      hit.get("chain"), hit.get("chainType"), exc)
            raise ExchangeError(f"Bybit вернул адрес, не похожий на адрес сети {net['label']}. "
                                "Не отправляйте средства — возьмите адрес в приложении Bybit.") from exc
        tag = str(hit.get("tagDeposit") or "").strip() or None
        return {"address": address, "tag": tag, "network": network, "label": net["label"], **terms}
    return await _with_client(mode, keys, run)


_TRANSFER_STEP = Decimal("0.0001")
_TRANSFER_MIN = Decimal("0.01")
_sweep_locks: dict[tuple[str, str], asyncio.Lock] = {}


async def _fund_transferable(ex) -> Decimal:
    """USDT that can leave the Funding wallet right now (excludes frozen/locked amounts)."""
    resp = await ex.privateGetV5AssetTransferQueryAccountCoinBalance(
        {"accountType": "FUND", "coin": "USDT"})
    bal = ((resp or {}).get("result") or {}).get("balance") or {}
    raw = bal.get("transferBalance")
    if raw in (None, ""):
        raw = bal.get("walletBalance") or "0"
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return Decimal(0)
    return value if value.is_finite() and value > 0 else Decimal(0)


async def _transfer_status(ex, transfer_id: str) -> str | None:
    try:
        resp = await ex.privateGetV5AssetTransferQueryInterTransferList(
            {"transferId": transfer_id, "coin": "USDT"})
    except Exception as exc:  # noqa: BLE001 - status lookup is best effort
        log.info("inter-transfer lookup %s failed: %s", transfer_id, exc)
        return None
    rows = ((resp or {}).get("result") or {}).get("list") or []
    row = next((r for r in rows if r.get("transferId") == transfer_id), None)
    return str(row.get("status")).upper() if row else None


async def sweep_funding_to_unified(mode: str, keys: tuple[str, str]) -> dict:
    """Move all transferable USDT from Funding to Unified Trading, exactly once.

    * amount comes from Bybit's transferBalance as Decimal, floored to 0.0001 (never rounded
      up past what is available);
    * one sweep at a time per key, so a double tap cannot fire two transfers;
    * a client transferId (UUID) makes the request idempotent: if the response is lost we
      ask Bybit for that id instead of guessing, and report "pending" rather than success.
    Returns {"moved": Decimal, "status": "ok"|"pending"|"none", "transfer_id": str|None}.
    """
    lock = _sweep_locks.setdefault((mode, keys[0]), asyncio.Lock())

    async def run(ex):
        amount = (await _fund_transferable(ex)).quantize(_TRANSFER_STEP, rounding=ROUND_DOWN)
        if amount < _TRANSFER_MIN:
            return {"moved": Decimal(0), "status": "none", "transfer_id": None}
        transfer_id = str(uuid.uuid4())
        req = {"transferId": transfer_id, "coin": "USDT", "amount": format(amount, "f"),
               "fromAccountType": "FUND", "toAccountType": "UNIFIED"}
        try:
            resp = await ex.privatePostV5AssetTransferInterTransfer(req)
            status = str(((resp or {}).get("result") or {}).get("status") or "").upper()
            if not status:  # accepted but no status in the reply: ask instead of assuming
                status = await _transfer_status(ex, transfer_id) or "PENDING"
        except (ccxt.NetworkError, asyncio.TimeoutError):
            status = await _transfer_status(ex, transfer_id) or "PENDING"
            log.warning("inter-transfer %s response lost, Bybit status=%s", transfer_id, status)
        if status == "FAILED":
            raise ExchangeError("Bybit отклонил перевод Funding → Unified. Средства остались на Funding.")
        log.info("inter-transfer %s FUND->UNIFIED %s USDT status=%s", transfer_id, amount, status)
        return {"moved": amount, "status": "ok" if status == "SUCCESS" else "pending",
                "transfer_id": transfer_id}

    async with lock:
        return await _with_client(mode, keys, run)


def _round_qty(ex: ccxt.bybit, symbol: str, qty: float) -> float:
    return float(ex.amount_to_precision(symbol, qty))


def check_tpsl(side: str, price: Real, tp: Real, sl: Real) -> None:
    """Last line of defence for real orders, checked against the EXCHANGE's own price.

    Whatever produced tp/sl upstream (a synthetic feed, a stale cache, mainnet prices used on
    testnet), an order whose stop is on the wrong side of the market or absurdly far from it is
    refused here instead of being sent. Compared in Decimal (no float money arithmetic)."""
    p, t, s_ = (Decimal(str(x)) for x in (price, tp, sl))
    if p <= 0 or t <= 0 or s_ <= 0:
        raise ExchangeError("Некорректные цены TP/SL — ордер не отправлен")
    ok_side = (s_ < p < t) if side == "buy" else (t < p < s_)
    far = max(abs(t - p), abs(s_ - p)) / p > MAX_TPSL_DISTANCE
    if not ok_side or far:
        log.error("refusing order: %s price=%s tp=%s sl=%s (TP/SL not consistent with the exchange price)",
                  side, price, tp, sl)
        raise ExchangeError("Цены TP/SL не совпадают с текущей ценой Bybit — ордер не отправлен. "
                            "Похоже, котировки устарели; попробуйте ещё раз.")


async def open_position(mode: str, keys: tuple[str, str], pair: str, side: str, qty_usd: float,
                        leverage: int, tp: float, sl: float, link: str | None = None) -> dict:
    """Market order on the linear perpetual with exchange-side TP/SL.

    `link` is a client order id (Bybit `orderLinkId`). It makes the send idempotent:
    if the response is lost to a timeout, the caller can look the order up by `link`.
    """
    symbol = to_swap(pair)

    async def run(ex: ccxt.bybit) -> dict:
        await ex.load_markets()
        try:
            await ex.set_margin_mode("isolated", symbol, {"leverage": leverage})
        except Exception as exc:  # noqa: BLE001 - unified accounts may manage margin mode account-wide
            log.info("isolated margin not set for %s: %s", symbol, exc)
        try:
            await ex.set_leverage(leverage, symbol)
        except ccxt.ExchangeError as exc:  # "leverage not modified" is fine
            if "not modified" not in str(exc).lower():
                raise
        ticker = await ex.fetch_ticker(symbol)
        price = float(ticker["last"])
        check_tpsl(side, price, tp, sl)
        qty = _round_qty(ex, symbol, qty_usd / price)
        market_info = ex.market(symbol)
        min_qty = (market_info.get("limits", {}).get("amount", {}) or {}).get("min") or 0
        if qty <= 0 or qty < min_qty:
            raise ExchangeError(f"Сумма слишком мала для {pair} (мин. объём {min_qty}).")
        params = {
            "takeProfit": {"triggerPrice": float(ex.price_to_precision(symbol, tp))},
            "stopLoss": {"triggerPrice": float(ex.price_to_precision(symbol, sl))},
            "positionIdx": 0,
        }
        if link:
            params["orderLinkId"] = link
        order = await ex.create_order(symbol, "market", side, qty, None, params)
        avg = order.get("average") or price
        return {"order_id": order.get("id"), "qty": qty, "entry": float(avg)}
    return await _with_client(mode, keys, run)


# Bybit orderStatus values that mean the order reached the book (a position exists or will).
_LIVE_ORDER_STATES = {"New", "PartiallyFilled", "Filled", "Untriggered", "Triggered"}
_DEAD_ORDER_STATES = {"Cancelled", "Rejected", "Deactivated"}


async def order_by_link(mode: str, keys: tuple[str, str], pair: str, link: str) -> dict | None:
    """Look an order up by its client id (orderLinkId) across live + history.

    Returns {"live": bool, "order_id", "entry", "qty", "status"} or None if the
    exchange has never seen it (so it was never placed).
    """
    symbol = to_swap(pair)

    async def run(ex):
        await ex.load_markets()
        mid = ex.market_id(symbol)
        for endpoint in (ex.privateGetV5OrderRealtime, ex.privateGetV5OrderHistory):
            try:
                resp = await endpoint({"category": "linear", "symbol": mid, "orderLinkId": link})
            except Exception as exc:  # noqa: BLE001 - try the next endpoint
                log.warning("order_by_link %s lookup failed: %s", link, exc)
                continue
            items = (resp.get("result", {}) or {}).get("list", []) or []
            if items:
                it = items[0]
                status = it.get("orderStatus")
                return {
                    "status": status,
                    "live": status in _LIVE_ORDER_STATES,
                    "order_id": it.get("orderId"),
                    "entry": float(it.get("avgPrice") or 0) or None,
                    "qty": float(it.get("cumExecQty") or 0) or None,
                }
        return None
    return await _with_client(mode, keys, run)


async def open_position_pairs(mode: str, keys: tuple[str, str]) -> set[str]:
    """All pairs ('BTC/USDT') with a non-zero position on this account (for orphan reconcile)."""
    async def run(ex):
        positions = await ex.fetch_positions()
        out = set()
        for p in positions:
            if abs(float(p.get("contracts") or 0)) > 0:
                out.add(to_pair(p.get("symbol") or ""))
        return out
    return await _with_client(mode, keys, run)


async def position_size(mode: str, keys: tuple[str, str], pair: str) -> float:
    symbol = to_swap(pair)

    async def run(ex):
        positions = await ex.fetch_positions([symbol])
        return sum(abs(float(p.get("contracts") or 0)) for p in positions)
    return await _with_client(mode, keys, run)


async def close_position(mode: str, keys: tuple[str, str], pair: str, side: str, qty: float) -> float:
    """Reduce-only market close; returns the fill price."""
    symbol = to_swap(pair)
    close_side = "sell" if side == "buy" else "buy"

    async def run(ex):
        await ex.load_markets()
        order = await ex.create_order(symbol, "market", close_side, qty, None,
                                      {"reduceOnly": True, "positionIdx": 0})
        if order.get("average"):
            return float(order["average"])
        return float((await ex.fetch_ticker(symbol))["last"])
    return await _with_client(mode, keys, run)


async def last_closed_pnl(mode: str, keys: tuple[str, str], pair: str, since_ms: int) -> dict | None:
    """Exit price and realised PnL of the last position closed on the exchange (TP/SL)."""
    symbol = to_swap(pair)

    async def run(ex):
        await ex.load_markets()
        resp = await ex.privateGetV5PositionClosedPnl({"category": "linear", "symbol": ex.market_id(symbol),
                                                       "startTime": since_ms, "limit": 5})
        items = resp.get("result", {}).get("list", []) or []
        if not items:
            return None
        it = items[0]
        return {"exit": float(it.get("avgExitPrice") or 0), "pnl": float(it.get("closedPnl") or 0)}
    return await _with_client(mode, keys, run)


async def set_position_protection(mode: str, keys: tuple[str, str], pair: str, tp, sl) -> None:
    async def run(ex):
        await ex.load_markets()
        symbol = to_swap(pair)
        last = (await ex.fetch_ticker(symbol))["last"]
        # Direction is verified by the caller and the exchange position itself.
        positions = await ex.fetch_positions([symbol])
        position = next((p for p in positions if p.get("contracts")), None)
        if not position:
            raise ExchangeError("Биржа не вернула открытую позицию")
        check_tpsl("buy" if position["side"] == "long" else "sell", last, tp, sl)
        await ex.private_post_v5_position_trading_stop({"category": "linear", "symbol": ex.market(symbol)["id"],
            "takeProfit": ex.price_to_precision(symbol, tp), "stopLoss": ex.price_to_precision(symbol, sl),
            "tpslMode": "Full", "positionIdx": 0})
    await _with_client(mode, keys, run)


async def set_stop_loss(mode: str, keys: tuple[str, str], pair: str, stop: float) -> None:
    """Move the exchange-side stop of an open position (used for breakeven)."""
    symbol = to_swap(pair)

    async def run(ex):
        await ex.load_markets()
        await ex.privatePostV5PositionTradingStop({
            "category": "linear", "symbol": ex.market_id(symbol), "positionIdx": 0,
            "stopLoss": ex.price_to_precision(symbol, stop), "tpslMode": "Full",
        })
    await _with_client(mode, keys, run)

