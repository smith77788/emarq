"""#9 Обучение на демо с реальными сигналами (docs/specs/09-demo-shadow.md).

Виртуальное исполнение реальных сигналов, без приукрашивания и без попадания
в рейтинги/трек-рекорд. Всё помечается как виртуальная торговля.
"""
from .engine import (
    Candle, DEFAULT_FEE_PCT, DEFAULT_SLIPPAGE_PCT, ExecConfig, Outcome, ShadowResult, ShadowSignal,
    simulate_shadow,
)
from .summary import ShadowSummary, ShadowTradeRow, SideStats, UserAction, build_summary

__all__ = [
    "Candle", "DEFAULT_FEE_PCT", "DEFAULT_SLIPPAGE_PCT", "ExecConfig", "Outcome", "ShadowResult",
    "ShadowSignal", "ShadowSummary", "ShadowTradeRow", "SideStats", "UserAction", "build_summary",
    "simulate_shadow",
]
