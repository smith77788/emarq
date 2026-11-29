"""#4 Battle-режим и копитрейд-лиги (docs/specs/04-battle-leagues.md).

Рейтинг риск-скорректированный: доходность на единицу просадки со штрафом за
вероятность разорения и минимумом сделок. Копирование лидера проходит через
профиль (#6) и guard (#2) копирующего.
"""
from .battle import BattleResult, BattleSide, run_battle
from .copy_trade import CopyDecision, LeaderOrder, copy_order
from .ranking import (
    MIN_DD, RANK_MIN_TRADES, RUIN_PENALTY_FROM, League, RankedEntry, StrategyResult, rank_league,
    risk_adjusted_score, ruin_penalty,
)

__all__ = [
    "BattleResult", "BattleSide", "CopyDecision", "League", "LeaderOrder", "MIN_DD", "RANK_MIN_TRADES",
    "RUIN_PENALTY_FROM", "RankedEntry", "StrategyResult", "copy_order", "rank_league",
    "risk_adjusted_score", "ruin_penalty", "run_battle",
]
