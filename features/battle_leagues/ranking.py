"""Риск-скорректированный рейтинг лиг (#4).

Главный принцип: наверх не должен вылезать тот, кто выжил на огромном плече.
Поэтому ранжируем не по доходности, а по доходности на единицу просадки, со
штрафом за высокую вероятность разорения и минимумом сделок для попадания в зачёт.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

RANK_MIN_TRADES = 30        # меньше — выборка ненадёжна, в рейтинг не попадает
MIN_DD = 0.02               # пол просадки: не делим на около-ноль, не раздуваем счёт
RUIN_PENALTY_FROM = 0.05    # выше этой P(разорения) начинается штраф


class League(str, Enum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    GROWTH = "growth"


@dataclass(frozen=True)
class StrategyResult:
    """Итоги стратегии из трек-рекорда #8 (реальные сделки)."""

    strategy_id: int
    league: League
    trades: int
    return_pct: float       # доходность за период, доля (0.12 = +12%)
    max_dd: float           # максимальная просадка, доля (0.08 = 8%)
    p_ruin: float           # из движка #2

    def __post_init__(self) -> None:
        object.__setattr__(self, "league", League(self.league))
        if self.max_dd < 0:
            raise ValueError("max_dd не может быть отрицательной")
        if not 0 <= self.p_ruin <= 1:
            raise ValueError("p_ruin должен быть в [0, 1]")


def ruin_penalty(p_ruin: float) -> float:
    """Множитель штрафа в (0, 1]. 1 до порога, дальше падает: вдвое при 10%, вчетверо при 20%."""
    if p_ruin <= RUIN_PENALTY_FROM:
        return 1.0
    return RUIN_PENALTY_FROM / p_ruin


def risk_adjusted_score(result: StrategyResult) -> float:
    """score = доходность / max(просадка, 2%) × штраф за риск разорения.

    Отрицательная доходность даёт отрицательный счёт — такие стратегии ниже любой прибыльной.
    """
    base = result.return_pct / max(result.max_dd, MIN_DD)
    return base * ruin_penalty(result.p_ruin)


@dataclass(frozen=True)
class RankedEntry:
    strategy_id: int
    league: League
    trades: int
    return_pct: float
    max_dd: float
    p_ruin: float
    score: float
    rank: int | None        # None — не хватает сделок для зачёта
    ranked: bool

    def to_dict(self) -> dict:
        d = asdict(self)
        d["league"] = self.league.value
        return d


def rank_league(results: list[StrategyResult]) -> list[RankedEntry]:
    """Строит таблицу одной лиги. Стратегии с <30 сделок считаются, но вне зачёта (rank=None)."""
    scored = []
    for r in results:
        scored.append((r, risk_adjusted_score(r), r.trades >= RANK_MIN_TRADES))
    # Сначала те, кто в зачёте (по убыванию счёта), затем остальные.
    scored.sort(key=lambda t: (t[2], t[1]), reverse=True)
    out: list[RankedEntry] = []
    rank = 0
    for r, score, ranked in scored:
        if ranked:
            rank += 1
        out.append(RankedEntry(
            strategy_id=r.strategy_id, league=r.league, trades=r.trades, return_pct=r.return_pct,
            max_dd=r.max_dd, p_ruin=r.p_ruin, score=round(score, 4),
            rank=rank if ranked else None, ranked=ranked,
        ))
    return out
