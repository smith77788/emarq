"""Backtester for the MINT AUTOBOT strategy (the same rules as the live engine).

Execution model (deliberately conservative):
* signal on a CLOSED 1h candle -> entry at the NEXT candle's open (+ slippage);
* stop = ATR multiplier x ATR(1h), take-profit = max(level target, RR x risk);
* stop moved to breakeven (+fees) once price reaches +1R;
* if stop and target are touched inside the same candle the stop is assumed first;
* taker fees on both sides, slippage, and a funding charge for every 8h held;
* risk per trade = level risk % of current equity, one position at a time;
* daily stop / volatility filter identical to the live engine.

Reports: trades, win rate, profit factor, Sharpe, max drawdown, average R, plus
walk-forward (parameters chosen on each train window, tested on the next one)
and a Monte Carlo reshuffle of trade results.

Usage:
    python -m services.backtest --pair BTC/USDT --days 365 --level 3
    python -m services.backtest --pair ETH/USDT --days 180 --walk-forward 4 --monte-carlo 2000
"""
from __future__ import annotations

import argparse
import asyncio
import math
import random
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

import config
from services.market_data import TF_SECONDS, add_indicators, market, ohlcv_to_df, to_swap

FEE = 0.00055
FUNDING_8H = 0.0001  # assumed average funding paid per 8h of holding


@dataclass
class Params:
    atr_mult: float = config.ATR_SL_MULT
    rr: float = config.MIN_REWARD_RISK
    max_hold_h: int = 24


async def fetch_history(pair: str, timeframe: str, days: int) -> pd.DataFrame:
    """Paginated OHLCV from Bybit; falls back to the offline feed when the API is unreachable."""
    step = TF_SECONDS[timeframe] * 1000
    since = int((time.time() - days * 86400) * 1000)
    rows: list[list[float]] = []
    try:
        while since < time.time() * 1000 - step:
            batch = await market.public.fetch_ohlcv(to_swap(pair), timeframe, since=since, limit=1000)
            if not batch:
                break
            rows += batch
            since = int(batch[-1][0]) + step
            if len(batch) < 2:
                break
    except Exception as exc:  # noqa: BLE001
        print(f"! Bybit unavailable ({type(exc).__name__}); using the offline synthetic feed")
        rows = market._offline.ohlcv(pair, timeframe, int(days * 86400 / TF_SECONDS[timeframe]))
    df = ohlcv_to_df(rows)
    return df[~df.index.duplicated()].sort_index()


def build_signals(h1: pd.DataFrame, h4: pd.DataFrame) -> pd.DataFrame:
    """Vectorised version of market_data.evaluate_mtf on closed candles."""
    h1 = add_indicators(h1)
    h4 = add_indicators(h4)
    # 4h regime known only after the 4h candle closes -> shift by one 4h bar
    reg = pd.DataFrame(index=h4.index)
    reg["bull"] = (h4["ma50"] > h4["ma200"]) & (h4["close"] > h4["ma200"])
    reg["bear"] = (h4["ma50"] < h4["ma200"]) & (h4["close"] < h4["ma200"])
    reg = reg.shift(1).reindex(h1.index, method="ffill").fillna(False)
    hist = h1["macd_hist"]
    turn_up = (hist > hist.shift(1)) & (hist.shift(1) <= hist.shift(2))
    turn_dn = (hist < hist.shift(1)) & (hist.shift(1) >= hist.shift(2))
    rsi = h1["rsi"]
    atr_rank = h1["atr_pct"].rolling(1000, min_periods=200).apply(lambda x: (x[:-1] < x[-1]).mean() * 100, raw=True)
    vol_ok = ~(atr_rank > config.ATR_PERCENTILE_LIMIT)
    long_ = reg["bull"].astype(bool) & (rsi.between(35, 45) | turn_up) & vol_ok
    short = reg["bear"].astype(bool) & (rsi.between(55, 65) | turn_dn) & vol_ok
    out = h1.copy()
    out["signal"] = np.where(long_, 1, np.where(short, -1, 0))
    out["ma_ready"] = h1["ma200"].notna() & (np.arange(len(h1)) > 200)
    return out


def simulate(df: pd.DataFrame, level: config.Level, params: Params, start_equity: float = 10_000.0) -> dict:
    equity = start_equity
    curve = [(df.index[0], equity)]
    trades: list[dict] = []
    i, n = 0, len(df)
    o, h, l, c, atr = (df[k].to_numpy() for k in ("open", "high", "low", "close", "atr"))
    sig, ready = df["signal"].to_numpy(), df["ma_ready"].to_numpy()
    day_pnl: dict = {}
    slip = config.SLIPPAGE_BPS / 10000
    while i < n - 2:
        day = df.index[i].date()
        if not ready[i] or sig[i] == 0 or day_pnl.get(day, 0) <= -start_equity * config.DAILY_LOSS_LIMIT_PCT / 100:
            i += 1
            continue
        side = int(sig[i])
        entry = o[i + 1] * (1 + slip * side)
        base = level.sl_pct / 100
        sl_d = min(max(params.atr_mult * atr[i] / c[i], base * 0.5), base * 2)
        tp_d = max(level.tp_pct / 100, params.rr * sl_d)
        sl = entry * (1 - sl_d * side)
        tp = entry * (1 + tp_d * side)
        risk_usd = equity * min(level.risk_pct, config.MAX_RISK_PCT) / 100
        notional = min(risk_usd / sl_d, equity * min(level.leverage, config.MAX_LEVERAGE))
        qty = notional / entry
        be_done = False
        exit_price, reason, j = None, "time", i + 1
        last = min(n - 1, i + 1 + params.max_hold_h)
        for j in range(i + 1, last + 1):
            hi, lo = h[j], l[j]
            stop_hit = lo <= sl if side == 1 else hi >= sl
            tp_hit = hi >= tp if side == 1 else lo <= tp
            if stop_hit:  # conservative: stop first when both are inside one candle
                exit_price, reason = sl * (1 - slip * side), "be" if be_done else "sl"
                break
            if tp_hit:
                exit_price, reason = tp, "tp"
                break
            r_now = ((hi - entry) if side == 1 else (entry - lo)) / (entry * sl_d)
            if not be_done and r_now >= config.BREAKEVEN_AT_R:
                be_done = True
                sl = entry * (1 + FEE * 2.2 * side)
        if exit_price is None:
            exit_price = c[last] * (1 - slip * side)
            j = last
        hours = max(1, j - i)
        pnl = (exit_price - entry) * qty * side - (entry + exit_price) * qty * FEE \
            - notional * FUNDING_8H * hours / 8
        equity += pnl
        day_pnl[day] = day_pnl.get(day, 0) + pnl
        trades.append({"time": df.index[i + 1], "side": side, "entry": entry, "exit": exit_price, "pnl": pnl,
                       "r": pnl / risk_usd if risk_usd else 0, "reason": reason, "hours": hours})
        curve.append((df.index[j], equity))
        i = j + 1
    return {"trades": trades, "curve": pd.Series(dict(curve)), "start": start_equity, "end": equity}


def metrics(res: dict) -> dict:
    tr = res["trades"]
    curve = res["curve"].sort_index()
    if not tr:
        return {"trades": 0, "win_rate": 0, "profit_factor": 0, "sharpe": 0, "max_dd": 0, "return": 0, "avg_r": 0}
    pnl = np.array([t["pnl"] for t in tr])
    gains, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    peak = curve.cummax()
    dd = ((peak - curve) / peak).max() * 100
    daily = curve.resample("1D").last().ffill().pct_change().dropna()
    sharpe = float(daily.mean() / daily.std() * math.sqrt(365)) if len(daily) > 2 and daily.std() > 0 else 0.0
    return {
        "trades": len(tr), "win_rate": round((pnl > 0).mean() * 100, 1),
        "profit_factor": round(gains / losses, 2) if losses > 0 else float("inf"),
        "sharpe": round(sharpe, 2), "max_dd": round(float(dd), 2),
        "return": round((res["end"] / res["start"] - 1) * 100, 2),
        "avg_r": round(float(np.mean([t["r"] for t in tr])), 3),
    }


def monte_carlo(trades: list[dict], start: float, risk_pct: float, runs: int = 1000, seed: int = 7) -> dict:
    """Reshuffle trade R-multiples to see the spread of drawdowns and outcomes."""
    if not trades:
        return {}
    rng = random.Random(seed)
    rs = [t["r"] for t in trades]
    dds, finals = [], []
    for _ in range(runs):
        rng.shuffle(rs)
        eq, peak, mdd = start, start, 0.0
        for r in rs:
            eq += eq * risk_pct / 100 * r
            peak = max(peak, eq)
            mdd = max(mdd, (peak - eq) / peak)
        dds.append(mdd * 100)
        finals.append((eq / start - 1) * 100)
    return {"dd_median": round(float(np.median(dds)), 2), "dd_95": round(float(np.percentile(dds, 95)), 2),
            "ret_5": round(float(np.percentile(finals, 5)), 2), "ret_median": round(float(np.median(finals)), 2)}


def walk_forward(df: pd.DataFrame, level: config.Level, folds: int) -> list[dict]:
    """Choose (ATR multiplier, RR) on each train window by profit factor, test on the next window."""
    grid = [Params(a, r) for a in (1.5, 2.0) for r in (2.0, 2.5, 3.0)]
    size = len(df) // (folds + 1)
    out = []
    for k in range(folds):
        train = df.iloc[k * size:(k + 1) * size]
        test = df.iloc[(k + 1) * size:(k + 2) * size]
        if len(train) < 300 or len(test) < 100:
            continue
        scored = []
        for p in grid:
            m = metrics(simulate(train, level, p))
            pf = m["profit_factor"] if m["trades"] >= 5 else 0
            scored.append((pf if pf != float("inf") else 99, p))
        best = max(scored, key=lambda x: x[0])[1]
        m = metrics(simulate(test, level, best))
        out.append({"fold": k + 1, "atr_mult": best.atr_mult, "rr": best.rr, **m})
    return out


async def main() -> None:
    ap = argparse.ArgumentParser(description="MINT AUTOBOT backtester")
    ap.add_argument("--pair", default="BTC/USDT", choices=config.PAIRS)
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--level", type=int, default=3, choices=[lv.id for lv in config.LEVELS])
    ap.add_argument("--walk-forward", type=int, default=0, help="number of folds (0 = off)")
    ap.add_argument("--monte-carlo", type=int, default=1000, help="reshuffle runs (0 = off)")
    args = ap.parse_args()
    level = config.get_level(args.level)
    try:
        h1 = await fetch_history(args.pair, "1h", args.days + 60)
        h4 = await fetch_history(args.pair, "4h", args.days + 120)
    finally:
        await market.close()
    df = build_signals(h1, h4)
    res = simulate(df, level, Params())
    m = metrics(res)
    print(f"\n=== {args.pair} · {args.days}d · level {level.name} (risk {level.risk_pct}%, ≤{level.leverage}x) ===")
    for k, v in m.items():
        print(f"{k:>14}: {v}")
    if args.monte_carlo and res["trades"]:
        print("\nMonte Carlo:", monte_carlo(res["trades"], res["start"], level.risk_pct, args.monte_carlo))
    if args.walk_forward:
        print("\nWalk-forward (out-of-sample):")
        for row in walk_forward(df, level, args.walk_forward):
            print("  ", row)
    print("\nПрошлые результаты не гарантируют будущую доходность.")


if __name__ == "__main__":
    asyncio.run(main())
