"""Battle 1-на-1 (#4): две стратегии на равном виртуальном капитале за неделю,
на одних и тех же рыночных сигналах. Победитель — по риск-скорректированному счёту,
а не по голой доходности.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .ranking import League, StrategyResult, risk_adjusted_score


@dataclass(frozen=True)
class BattleSide:
    strategy_id: int
    return_pct: float
    max_dd: float
    p_ruin: float = 0.0


@dataclass(frozen=True)
class BattleResult:
    a_strategy_id: int
    b_strategy_id: int
    a_score: float
    b_score: float
    winner_id: int | None   # None — ничья
    a_return_pct: float
    b_return_pct: float

    def to_dict(self) -> dict:
        return asdict(self)


def _score(side: BattleSide) -> float:
    # Порог в 30 сделок к недельному battle не применяется: число сделок на счёт не влияет,
    # важен тот же риск-скорректированный расчёт (доходность на единицу просадки со штрафом).
    return risk_adjusted_score(StrategyResult(
        strategy_id=side.strategy_id, league=League.BALANCED, trades=0,
        return_pct=side.return_pct, max_dd=side.max_dd, p_ruin=side.p_ruin))


def run_battle(a: BattleSide, b: BattleSide) -> BattleResult:
    """Сравнивает две стороны. Равный капитал и одни сигналы обеспечивает база — здесь только счёт."""
    sa, sb = _score(a), _score(b)
    if sa > sb:
        winner = a.strategy_id
    elif sb > sa:
        winner = b.strategy_id
    else:
        winner = None
    return BattleResult(a.strategy_id, b.strategy_id, round(sa, 4), round(sb, 4), winner,
                        a.return_pct, b.return_pct)
