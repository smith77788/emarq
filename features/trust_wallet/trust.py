"""#10 Социальный «кошелёк доверия».

Рейтинг доверия стратегии растёт от стабильности и контроля риска, а НЕ от
разовой доходности. Автор получает долю от РЕАЛИЗОВАННОЙ прибыли копирующих
по принципу high-water mark (за отыгрыш убытков не платится).

Чистая стандартная библиотека. Источник истории — трек-рекорд (#8).
См. docs/specs/10-trust-wallet.md.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Sequence

MIN_DAYS_TO_COPY = 60
MIN_TRADES_TO_COPY = 50
DEFAULT_FEE_RATE = 0.10          # 10% от реализованной прибыли копирующего
MINTS_PER_USD = 1.0              # 1 Mint = $1 (экономика базы)


@dataclass(frozen=True)
class StrategyHistory:
    """Агрегаты из трек-рекорда (#8). Только реальные сделки."""

    strategy_id: str
    age_days: int
    trades: int
    monthly_returns: Sequence[float]   # доходность по месяцам, доля (может быть отрицательной)
    max_drawdown_pct: float            # 0..1
    p_ruin: float                      # из risk_of_ruin, 0..1
    declared_profile: str              # conservative | balanced | growth
    realized_max_risk_per_trade: float # фактический макс. риск на сделку, доля
    is_demo: bool = False


@dataclass(frozen=True)
class TrustComponents:
    tenure: float          # 0..1
    sample: float          # 0..1
    consistency: float     # доля прибыльных месяцев, 0..1
    drawdown: float        # 0..1 (выше = меньше просадка)
    ruin_safety: float     # 0..1 (выше = ниже вероятность разорения)
    profile_fit: float     # 0..1 (соответствие заявленному риску)

    def to_dict(self) -> dict:
        return asdict(self)


# Веса компонентов (сумма = 1). Доходность осознанно НЕ входит напрямую:
# её роль — только через «доля прибыльных месяцев» (consistency).
_WEIGHTS = {
    "tenure": 0.15,
    "sample": 0.15,
    "consistency": 0.25,
    "drawdown": 0.20,
    "ruin_safety": 0.15,
    "profile_fit": 0.10,
}

_PROFILE_RISK_CEIL = {
    "conservative": 0.005,
    "balanced": 0.0075,
    "growth": 0.01,
}


@dataclass(frozen=True)
class TrustResult:
    strategy_id: str
    score: float                 # 0..100
    components: TrustComponents
    reliable: bool
    explanation: list[str]       # человекочитаемые пояснения компонентов

    def to_dict(self) -> dict:
        d = asdict(self)
        d["components"] = self.components.to_dict()
        return d


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def compute_trust(h: StrategyHistory) -> TrustResult:
    # Стаж: насыщается к году (лог-шкала).
    tenure = _clamp(math.log1p(max(h.age_days, 0)) / math.log1p(365))
    # Выборка: насыщается к ~200 сделкам.
    sample = _clamp(math.log1p(max(h.trades, 0)) / math.log1p(200))
    # Стабильность: доля прибыльных месяцев.
    months = list(h.monthly_returns)
    consistency = (sum(1 for r in months if r > 0) / len(months)) if months else 0.0
    # Просадка: 0% -> 1.0, 30%+ -> 0.0.
    drawdown = _clamp(1 - h.max_drawdown_pct / 0.30)
    # Безопасность от разорения: p_ruin 0 -> 1.0, >=20% -> 0.0.
    ruin_safety = _clamp(1 - h.p_ruin / 0.20)
    # Соответствие профилю: не превышал ли заявленный риск.
    ceil = _PROFILE_RISK_CEIL.get(h.declared_profile, 0.01)
    profile_fit = 1.0 if h.realized_max_risk_per_trade <= ceil else _clamp(
        ceil / h.realized_max_risk_per_trade)

    comp = TrustComponents(tenure, sample, consistency, drawdown, ruin_safety, profile_fit)

    raw = (
        _WEIGHTS["tenure"] * tenure
        + _WEIGHTS["sample"] * sample
        + _WEIGHTS["consistency"] * consistency
        + _WEIGHTS["drawdown"] * drawdown
        + _WEIGHTS["ruin_safety"] * ruin_safety
        + _WEIGHTS["profile_fit"] * profile_fit
    )
    score = round(raw * 100, 1)

    explanation = [
        f"Стаж: {h.age_days} дн.",
        f"Сделок: {h.trades}",
        f"Прибыльных месяцев: {sum(1 for r in months if r > 0)} из {len(months)}",
        f"Макс. просадка: {h.max_drawdown_pct:.0%}",
        f"Вероятность разорения: {h.p_ruin:.1%}",
        ("Риск в пределах заявленного профиля"
         if profile_fit >= 1.0 else
         f"Фактический риск {h.realized_max_risk_per_trade:.2%} выше заявленного ({ceil:.2%})"),
    ]
    if h.is_demo:
        explanation.insert(0, "ДЕМО-стратегия: не участвует в рейтингах с реальными деньгами")

    return TrustResult(
        strategy_id=h.strategy_id,
        score=0.0 if h.is_demo else score,
        components=comp,
        reliable=h.trades >= MIN_TRADES_TO_COPY and h.age_days >= MIN_DAYS_TO_COPY,
        explanation=explanation,
    )


def eligible_to_copy(h: StrategyHistory) -> tuple[bool, str | None]:
    """Можно ли копировать стратегию. Возвращает (можно, причина отказа)."""
    if h.is_demo:
        return False, "Демо-стратегию нельзя копировать на реальный счёт"
    if h.age_days < MIN_DAYS_TO_COPY:
        return False, f"Нужно минимум {MIN_DAYS_TO_COPY} дней истории (сейчас {h.age_days})"
    if h.trades < MIN_TRADES_TO_COPY:
        return False, f"Нужно минимум {MIN_TRADES_TO_COPY} сделок (сейчас {h.trades})"
    return True, None


@dataclass(frozen=True)
class CopyRelation:
    follower_id: str
    strategy_id: str
    high_water_mark: float = 0.0   # максимум накопленной прибыли копирующего, $


def revenue_share(relation: CopyRelation, follower_cumulative_profit: float,
                  fee_rate: float = DEFAULT_FEE_RATE) -> dict:
    """Начисление автору по high-water mark.

    Платится только с прироста НАД предыдущим максимумом прибыли. За отыгрыш
    убытков автор не получает ничего. Возвращает начисление и новый HWM.
    """
    if not 0 <= fee_rate < 1:
        raise ValueError("fee_rate должен быть в [0, 1)")
    gain_over_hwm = follower_cumulative_profit - relation.high_water_mark
    if gain_over_hwm <= 0:
        return {
            "fee_usd": 0.0, "fee_mints": 0.0,
            "new_high_water_mark": relation.high_water_mark,
            "reason": "Нет новой прибыли над предыдущим максимумом",
        }
    fee_usd = gain_over_hwm * fee_rate
    return {
        "fee_usd": round(fee_usd, 2),
        "fee_mints": round(fee_usd * MINTS_PER_USD, 2),
        "new_high_water_mark": round(follower_cumulative_profit, 2),
        "reason": f"С прироста ${gain_over_hwm:.2f} над HWM",
    }
