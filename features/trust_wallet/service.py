"""Обработчики API #10 без FastAPI. База/адаптер оборачивают их в роуты:

    GET    /api/strategies/{id}/trust  -> api_trust(conn, strategy_id)
    POST   /api/copy/{strategy_id}      -> api_copy_start(conn, follower_id, strategy_id, allocation, history)
    DELETE /api/copy/{strategy_id}      -> api_copy_stop(conn, follower_id, strategy_id)
    GET    /api/author/earnings         -> api_author_earnings(conn, strategy_ids)

Начисление автору (revenue share по high-water mark) — settle_period(); источник
истории и расчёт прибыли копирующего даёт адаптер поверх трек-рекорда #8.
"""
from __future__ import annotations

import sqlite3

from . import store
from .trust import DEFAULT_FEE_RATE, CopyRelation, compute_trust, eligible_to_copy, revenue_share


class CopyNotAllowed(Exception):
    """Стратегию нельзя копировать (мало истории/сделок или демо). База отвечает 409."""


def api_trust(conn: sqlite3.Connection, strategy_id: str) -> dict:
    """Сохранённый рейтинг доверия стратегии. Нет расчёта — честный «ещё не оценена»."""
    rated = store.get_trust(conn, strategy_id)
    if rated is None:
        return {"strategy_id": str(strategy_id), "rated": False,
                "note": "Рейтинг пока не рассчитан — недостаточно истории."}
    return {"rated": True, **rated}


def compute_and_store_trust(conn: sqlite3.Connection, history, now=None) -> dict:
    """Считает рейтинг доверия из агрегатов #8 и сохраняет. Возвращает результат."""
    result = compute_trust(history)
    store.upsert_trust(conn, history.strategy_id, result, now)
    return result.to_dict()


def api_copy_start(conn: sqlite3.Connection, follower_id: str, strategy_id: str,
                   allocation_usd, history, now=None) -> dict:
    """Открывает копирование после проверки порога (≥60 дней, ≥50 сделок, не демо)."""
    ok, reason = eligible_to_copy(history)
    if not ok:
        raise CopyNotAllowed(reason)
    if allocation_usd is None or allocation_usd <= 0:
        raise CopyNotAllowed("Сумма на копирование должна быть больше нуля")
    relation = store.start_copy(conn, follower_id, strategy_id, allocation_usd, now)
    return {"ok": True, "relation": relation}


def api_copy_stop(conn: sqlite3.Connection, follower_id: str, strategy_id: str, now=None) -> dict:
    stopped = store.stop_copy(conn, follower_id, strategy_id, now)
    return {"ok": stopped, "strategy_id": str(strategy_id)}


def api_author_earnings(conn: sqlite3.Connection, strategy_ids: list) -> dict:
    """Агрегаты начислений автора: только суммы и число периодов, без личных данных."""
    agg = store.earnings_for_strategies(conn, strategy_ids)
    agg["fee_rate"] = DEFAULT_FEE_RATE
    agg["note"] = ("Начисления в Mints с реализованной прибыли копирующих по high-water mark. "
                   "Вывод — только после юридической проверки.")
    return agg


def settle_period(conn: sqlite3.Connection, relation: dict, follower_cumulative_profit,
                  period: str, fee_rate=DEFAULT_FEE_RATE, now=None) -> dict:
    """Начисляет автору за период по high-water mark. Идемпотентно по (relation, period).

    relation — словарь из store (id, follower_id, strategy_id, high_water_mark).
    follower_cumulative_profit — накопленная РЕАЛИЗОВАННАЯ прибыль копирующего, $.
    """
    cr = CopyRelation(follower_id=str(relation["follower_id"]),
                      strategy_id=str(relation["strategy_id"]),
                      high_water_mark=relation.get("high_water_mark", 0.0) or 0.0)
    calc = revenue_share(cr, follower_cumulative_profit, fee_rate)
    recorded = False
    if calc["fee_mints"] > 0:
        gain = follower_cumulative_profit - cr.high_water_mark
        recorded = store.record_revenue(conn, relation["id"], period, gain, calc["fee_mints"], now)
        if recorded:
            store.set_high_water_mark(conn, relation["id"], calc["new_high_water_mark"])
    return {**calc, "recorded": recorded, "period": period}
