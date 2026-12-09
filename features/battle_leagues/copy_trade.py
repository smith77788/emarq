"""Копирование лидера лиги (#4) через guard пользователя (#2) и его профиль (#6).

Копирующий не наследует риск лидера: размер считается по его собственному профилю
и ограничивается его guard. Лидер на плече 20x не утащит копирующего за собой.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from features.risk_of_ruin import AccountState, Decision, GuardConfig, OrderRisk, evaluate
from features.risk_profile import RiskProfile, clamp_leverage, effective_risk


@dataclass(frozen=True)
class LeaderOrder:
    """Сделка лидера, которую хочет повторить копирующий."""

    pair: str
    direction: str
    risk_per_trade: float    # риск лидера (может быть выше профиля копирующего)
    reward_risk: float
    leverage: float = 1.0
    fee_r: float = 0.05


@dataclass(frozen=True)
class CopyDecision:
    decision: str            # allow | reduce | halt
    risk_per_trade: float    # разрешённый копирующему риск
    leverage: float          # обрезано под его профиль
    reason: str
    capped_by_profile: bool

    def to_dict(self) -> dict:
        return asdict(self)


def copy_order(order: LeaderOrder, profile: RiskProfile, state: AccountState,
               user_guard: GuardConfig | None = None) -> CopyDecision:
    """Пропускает сделку лидера через профиль и guard копирующего."""
    profile_risk = effective_risk(profile, order.risk_per_trade)   # никогда не выше потолка профиля
    capped = profile_risk < order.risk_per_trade
    leverage = clamp_leverage(profile, order.leverage)
    cfg = profile.to_guard_config(user_guard)

    guard = evaluate(state, OrderRisk(risk_per_trade=profile_risk, reward_risk=order.reward_risk,
                                      fee_r=order.fee_r), cfg)
    reason = guard.reason
    if capped:
        reason = (f"Риск лидера {order.risk_per_trade:.2%} снижен до вашего профиля "
                  f"«{profile.title}» ({profile_risk:.2%}). " + reason)
    return CopyDecision(
        decision=guard.decision.value,
        risk_per_trade=guard.risk_per_trade,
        leverage=leverage,
        reason=reason,
        capped_by_profile=capped,
    )
