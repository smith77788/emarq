"""#5 Фонд взаимной поддержки на Mint-токенах.

ВАЖНО по честности (docs/specs/05-insurance-pool.md):
- Это НЕ страховка и НЕ гарантия компенсации убытков. Это бонусная механика:
  частичный возврат БЕСПЛАТНЫХ циклов (Минтов) из общего фонда, ЕСЛИ фонд не пуст.
- Выплаты только в Минтах (= бесплатные циклы автотрейда), никогда в деньгах/USDT.
- Право на бонус — только при соблюдении правил риск-менеджмента, что поощряет
  безопасное поведение, а не азарт.
- Денежная версия потребовала бы лицензирования и здесь не реализуется.

Чистая стандартная библиотека.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

DISCLAIMER = (
    "Фонд взаимной поддержки — это бонусная механика, а не страховка и не "
    "гарантия компенсации убытков. Возврат начисляется только в Минтах "
    "(бесплатные циклы) и только если в фонде есть средства. Деньги не "
    "компенсируются."
)


@dataclass(frozen=True)
class PoolConfig:
    contribution_rate: float = 0.10     # доля потраченных Минтов в фонд
    min_drawdown_pct: float = 0.10      # порог просадки для права на бонус
    max_compensation_rate: float = 0.25 # до 25% подтверждённого убытка (в Минтах)
    user_monthly_cap_mints: float = 100.0   # лимит на пользователя в месяц
    pool_monthly_payout_rate: float = 0.20   # не больше 20% фонда в месяц суммарно

    def __post_init__(self) -> None:
        for name in ("contribution_rate", "max_compensation_rate", "pool_monthly_payout_rate"):
            v = getattr(self, name)
            if not 0 <= v <= 1:
                raise ValueError(f"{name} должен быть в [0, 1]")


@dataclass(frozen=True)
class PoolState:
    balance_mints: float
    paid_this_month_mints: float = 0.0


@dataclass(frozen=True)
class UserRiskConduct:
    """Соблюдал ли пользователь правила риска в периоде (из guard-логов #2/#7)."""

    guard_respected: bool        # не обходил risk-of-ruin guard
    within_profile_risk: bool    # риск не превышал профиль (#6)
    news_stop_enabled: bool      # авто-стоп на новостях был включён (#7)
    paid_this_month_mints: float = 0.0   # уже получено пользователем в этом месяце


@dataclass(frozen=True)
class ClaimRequest:
    user_id: str
    drawdown_pct: float          # фактическая просадка за период, доля
    loss_usd: float              # подтверждённый убыток, $ (для расчёта объёма в Минтах)


@dataclass(frozen=True)
class ClaimDecision:
    eligible: bool
    payout_mints: float
    reason: str
    rules_failed: tuple[str, ...] = ()
    disclaimer: str = DISCLAIMER

    def to_dict(self) -> dict:
        return asdict(self)


def contribution_from_spend(spent_mints: float, cfg: PoolConfig = PoolConfig()) -> float:
    """Сколько Минтов с потраченных пользователем уходит в фонд."""
    if spent_mints < 0:
        raise ValueError("spent_mints не может быть отрицательным")
    return round(spent_mints * cfg.contribution_rate, 4)


def assess_claim(req: ClaimRequest, conduct: UserRiskConduct, pool: PoolState,
                 cfg: PoolConfig = PoolConfig(), mints_per_usd: float = 1.0) -> ClaimDecision:
    """Оценивает заявку на бонусный возврат. Ничего не списывает — только решение."""
    # 1. Порог просадки
    if req.drawdown_pct < cfg.min_drawdown_pct:
        return ClaimDecision(False, 0.0,
                             f"Просадка {req.drawdown_pct:.0%} ниже порога {cfg.min_drawdown_pct:.0%}")

    # 2. Соблюдение правил риска (поощряем безопасное поведение)
    failed = []
    if not conduct.guard_respected:
        failed.append("Обходился автоматический риск-контроль")
    if not conduct.within_profile_risk:
        failed.append("Риск превышал ваш профиль")
    if not conduct.news_stop_enabled:
        failed.append("Авто-стоп на новостях был выключен")
    if failed:
        return ClaimDecision(False, 0.0,
                             "Бонус положен только при соблюдении правил риск-менеджмента",
                             rules_failed=tuple(failed))

    # 3. Фонд не пуст
    if pool.balance_mints <= 0:
        return ClaimDecision(False, 0.0, "В фонде сейчас нет средств")

    # 4. Расчёт объёма с учётом всех лимитов
    by_loss = req.loss_usd * mints_per_usd * cfg.max_compensation_rate
    user_room = max(0.0, cfg.user_monthly_cap_mints - conduct.paid_this_month_mints)
    pool_month_cap = pool.balance_mints * cfg.pool_monthly_payout_rate
    pool_room = max(0.0, pool_month_cap - pool.paid_this_month_mints)
    payout = round(min(by_loss, user_room, pool_room, pool.balance_mints), 2)

    if payout <= 0:
        if user_room <= 0:
            reason = "Достигнут ваш месячный лимит возврата"
        else:
            reason = "Достигнут месячный лимит выплат фонда"
        return ClaimDecision(False, 0.0, reason)

    return ClaimDecision(
        True, payout,
        f"Начислено {payout:g} Минтов ({cfg.max_compensation_rate:.0%} убытка, "
        "в пределах лимитов фонда)",
    )
