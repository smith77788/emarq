"""Обработчики API #5 без FastAPI. База/адаптер оборачивают их в роуты:

    GET  /api/pool              -> api_pool(conn)
    GET  /api/pool/eligibility  -> eligibility(conn, user_id, drawdown, loss, conduct)
    POST /api/pool/claims       -> submit_claim(conn, user_id, drawdown, loss, conduct)

Это бонусная механика Orbis, НЕ страховка (см. pool.DISCLAIMER). Выплата — только в
Orbis и только при соблюдении правил риска. Фактическое начисление Orbis база делает
по возвращённому credit_mints (идемпотентно: только для впервые записанной заявки).
"""
from __future__ import annotations

import sqlite3

from . import store
from .pool import (
    DISCLAIMER, ClaimRequest, PoolConfig, PoolState, UserRiskConduct, assess_claim,
)

_CFG = PoolConfig()


def api_pool(conn: sqlite3.Connection) -> dict:
    """Баланс фонда и условия. Числа — текущее состояние, без обещаний."""
    bal = store.balance(conn)
    return {
        "balance_mints": bal,
        "paid_this_month_mints": store.paid_this_month(conn, store.period_of()),
        "verifiable": store.verify_chain(conn),
        "config": {
            "contribution_rate": _CFG.contribution_rate,
            "min_drawdown_pct": _CFG.min_drawdown_pct,
            "max_compensation_rate": _CFG.max_compensation_rate,
            "user_monthly_cap_mints": _CFG.user_monthly_cap_mints,
        },
        "disclaimer": DISCLAIMER,
    }


def _state(conn: sqlite3.Connection, period: str) -> PoolState:
    return PoolState(balance_mints=store.balance(conn),
                     paid_this_month_mints=store.paid_this_month(conn, period))


def _conduct(c: dict, user_id: str, period: str, conn: sqlite3.Connection) -> UserRiskConduct:
    return UserRiskConduct(
        guard_respected=bool(c.get("guard_respected", True)),
        within_profile_risk=bool(c.get("within_profile_risk", True)),
        news_stop_enabled=bool(c.get("news_stop_enabled", False)),
        paid_this_month_mints=store.paid_this_month(conn, period, user_id),
    )


def eligibility(conn: sqlite3.Connection, user_id: str, drawdown_pct, loss_usd,
                conduct: dict, now=None) -> dict:
    """Проверяет право на бонус без записи и начисления."""
    period = store.period_of(now)
    req = ClaimRequest(user_id=str(user_id), drawdown_pct=drawdown_pct, loss_usd=loss_usd)
    decision = assess_claim(req, _conduct(conduct, str(user_id), period, conn), _state(conn, period), _CFG)
    out = decision.to_dict()
    out["period"] = period
    return out


def submit_claim(conn: sqlite3.Connection, user_id: str, drawdown_pct, loss_usd,
                 conduct: dict, now=None) -> dict:
    """Оценивает и фиксирует заявку. Идемпотентно по месяцу: повторная не платит дважды.

    credit_mints > 0 только когда заявка впервые одобрена — база начисляет столько Orbis.
    """
    period = store.period_of(now)
    existing = store.get_claim(conn, str(user_id), period)
    if existing is not None:
        return {"claim": existing, "credit_mints": 0.0, "recorded": False,
                "note": "Заявка за этот месяц уже обработана", "disclaimer": DISCLAIMER}

    req = ClaimRequest(user_id=str(user_id), drawdown_pct=drawdown_pct, loss_usd=loss_usd)
    decision = assess_claim(req, _conduct(conduct, str(user_id), period, conn), _state(conn, period), _CFG)
    status = "approved" if decision.eligible else "rejected"
    recorded = store.insert_claim(conn, str(user_id), period, drawdown_pct, decision.eligible,
                                  None if decision.eligible else decision.reason,
                                  decision.payout_mints, status, now)
    credit = 0.0
    if recorded and decision.eligible and decision.payout_mints > 0:
        store.record_payout(conn, str(user_id), decision.payout_mints, f"claim {period}", now)
        credit = decision.payout_mints
    out = decision.to_dict()
    out.update({"period": period, "credit_mints": credit, "recorded": recorded})
    return out
