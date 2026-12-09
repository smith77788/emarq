"""Minimal technical indicators (EMA / MACD / RSI) on a list of close prices.

Pure Python, no numpy. Inputs are the CLOSED candle closes (drop the in-progress
bucket before calling). Used to derive a real BUY/SELL signal for the engine.
"""
from __future__ import annotations

from dataclasses import dataclass

INVERT_MACD = True   # ШЕФ 27.11.2026 — направление против MACD (см. analyse)


def ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def macd(closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[float, float, float]:
    """Return (macd_line, signal_line, histogram) at the last bar."""
    if len(closes) < slow + signal:
        return 0.0, 0.0, 0.0
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    macd_line = [f - s for f, s in zip(ema_fast, ema_slow)]
    signal_line = ema(macd_line, signal)
    return macd_line[-1], signal_line[-1], macd_line[-1] - signal_line[-1]


def rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gain = diff if diff > 0 else 0.0
        loss = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1 + rs)


def bb_rsi_setup(closes: list[float], *, use_rsi: bool = True, period: int = 20, k: float = 2.0,
                 rsi_lo: float = 30.0, rsi_hi: float = 70.0) -> str | None:
    """Разворот от полос Боллинджера (ШЕФ 27.11; бэктест 15с, 3-шаговый цикл: полный слив
    BB+RSI 11.6%, BB 11.8%, MACD-инверсия 12.3%). Закрытие ниже нижней полосы (и RSI<30
    при use_rsi) → "up"; выше верхней (и RSI>70) → "down"; иначе None — сетапа нет, ждать."""
    closes = [float(c) for c in closes if c is not None]
    if len(closes) < 35:
        return None
    win = closes[-period:]
    mid = sum(win) / period
    sd = (sum((x - mid) ** 2 for x in win) / period) ** 0.5
    c = closes[-1]
    r = rsi(closes) if use_rsi else 50.0
    if c < mid - k * sd and (not use_rsi or r < rsi_lo):
        return "up"
    if c > mid + k * sd and (not use_rsi or r > rsi_hi):
        return "down"
    return None


@dataclass(slots=True)
class Signal:
    direction: str      # "up" / "down"
    bullish: bool
    rsi: float
    macd_hist: float
    zone: str           # RSI-zone CODE (localised by the caller via t())


def analyse(closes: list[float]) -> Signal | None:
    """Derive a BUY/SELL signal from closed candle closes, or None if too few.

    Returns a language-neutral RSI-zone CODE; the human sentence is built by the
    caller through t() so the signal card speaks the lead's language, not Russian.
    The zone clause must match the real RSI — never claim "room to run" at RSI 78.
    """
    closes = [float(c) for c in closes if c is not None]
    if len(closes) < 35:
        return None
    _, _, hist = macd(closes)
    r = rsi(closes)
    if INVERT_MACD:
        # ШЕФ 27.11: торгуем ПРОТИВ MACD — на сделках бота (реал, 397 шт.) по MACD WR 40%,
        # против 60% (30с: 59%, 60с: 60%). Знак гистограммы для карточки берём от направления
        # сделки, чтобы текст «импульс вверх/вниз» не спорил со ставкой. Откат: INVERT_MACD=False.
        hist = -hist
    bullish = hist >= 0
    direction = "up" if bullish else "down"
    if bullish:
        zone = "overbought" if r >= 70 else "bounce" if r <= 45 else "room_up"
    else:
        zone = "oversold" if r <= 30 else "pullback" if r >= 55 else "room_down"
    return Signal(direction=direction, bullish=bullish, rsi=r, macd_hist=hist, zone=zone)
