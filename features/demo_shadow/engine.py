"""Виртуальное исполнение сигнала на реальных свечах Bybit (#9 демо-тень).

Модель намеренно не приукрашена: комиссия берётся с обеих сторон, проскальзывание
всегда против трейдера, а если за одну свечу задеты и стоп, и тейк — засчитывается
стоп (худший исход). Это демо для обучения, оно не должно рисовать ложную прибыль.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Sequence

DEFAULT_FEE_PCT = 0.00055       # taker Bybit за одну сторону
DEFAULT_SLIPPAGE_PCT = 0.0002   # проскальзывание на каждом исполнении


class Outcome(str, Enum):
    TP = "tp"
    SL = "sl"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class Candle:
    high: float
    low: float
    close: float
    ts: str | None = None


@dataclass(frozen=True)
class ShadowSignal:
    pair: str
    direction: str            # BUY | SELL
    entry: float
    sl: float
    tp: float
    signal_id: int | None = None

    def __post_init__(self) -> None:
        d = self.direction.upper()
        if d not in ("BUY", "SELL"):
            raise ValueError("direction должен быть BUY или SELL")
        object.__setattr__(self, "direction", d)
        if self.entry <= 0 or self.sl <= 0 or self.tp <= 0:
            raise ValueError("цены должны быть > 0")
        if d == "BUY" and not (self.sl < self.entry < self.tp):
            raise ValueError("для BUY должно быть sl < entry < tp")
        if d == "SELL" and not (self.tp < self.entry < self.sl):
            raise ValueError("для SELL должно быть tp < entry < sl")


@dataclass(frozen=True)
class ExecConfig:
    fee_pct: float = DEFAULT_FEE_PCT
    slippage_pct: float = DEFAULT_SLIPPAGE_PCT


@dataclass(frozen=True)
class ShadowResult:
    pair: str
    direction: str
    entry: float              # запрошенная цена входа
    entry_fill: float         # фактический вход с проскальзыванием
    exit: float               # фактический выход
    sl: float
    tp: float
    size_usd: float
    qty: float
    fee_usd: float
    pnl_usd: float
    pnl_pct: float            # к вложенной сумме
    outcome: Outcome
    bars_held: int            # сколько свечей до закрытия

    def to_dict(self) -> dict:
        d = asdict(self)
        d["outcome"] = self.outcome.value
        return d


def _resolve(signal: ShadowSignal, candles: Sequence[Candle]) -> tuple[Outcome, float, int]:
    """Определяет исход по свечам. Возвращает (outcome, цена уровня выхода, индекс свечи)."""
    buy = signal.direction == "BUY"
    for i, c in enumerate(candles):
        if c.high <= 0 or c.low <= 0 or c.high < c.low:
            raise ValueError("некорректная свеча")
        hit_tp = c.high >= signal.tp if buy else c.low <= signal.tp
        hit_sl = c.low <= signal.sl if buy else c.high >= signal.sl
        if hit_tp and hit_sl:
            return Outcome.SL, signal.sl, i      # неоднозначно за одну свечу → худший исход
        if hit_tp:
            return Outcome.TP, signal.tp, i
        if hit_sl:
            return Outcome.SL, signal.sl, i
    last = candles[-1]
    return Outcome.TIMEOUT, last.close, len(candles) - 1


def simulate_shadow(signal: ShadowSignal, candles: Sequence[Candle], size_usd: float,
                    cfg: ExecConfig = ExecConfig()) -> ShadowResult:
    """Исполняет сигнал виртуально. size_usd — номинал позиции (с учётом плеча)."""
    if not candles:
        raise ValueError("нужна хотя бы одна свеча")
    if size_usd <= 0:
        raise ValueError("size_usd должен быть > 0")
    buy = signal.direction == "BUY"
    slip = cfg.slippage_pct

    # Проскальзывание всегда против трейдера: вход хуже, выход хуже.
    entry_fill = signal.entry * (1 + slip) if buy else signal.entry * (1 - slip)
    outcome, level, idx = _resolve(signal, candles)
    exit_fill = level * (1 - slip) if buy else level * (1 + slip)

    qty = size_usd / entry_fill
    entry_notional = qty * entry_fill
    exit_notional = qty * exit_fill
    fee_usd = (entry_notional + exit_notional) * cfg.fee_pct
    gross = qty * (exit_fill - entry_fill) if buy else qty * (entry_fill - exit_fill)
    pnl = gross - fee_usd

    return ShadowResult(
        pair=signal.pair, direction=signal.direction, entry=signal.entry, entry_fill=entry_fill,
        exit=exit_fill, sl=signal.sl, tp=signal.tp, size_usd=size_usd, qty=qty,
        fee_usd=round(fee_usd, 6), pnl_usd=round(pnl, 6), pnl_pct=pnl / size_usd,
        outcome=outcome, bars_held=idx + 1,
    )
