"""Обработчики API #9 без FastAPI. База оборачивает их в роуты:

    GET  /api/shadow/summary?period=7d    -> api_summary(conn, user_id, period)
    GET  /api/shadow/trades               -> api_trades(conn, user_id, period)
    POST /api/shadow/trades/{id}/answer   -> api_answer(conn, user_id, id, body["answer"])

Исполнение тени вызывается хуком сканера: когда база формирует реальный сигнал,
она параллельно зовёт run_shadow() с теми же уровнями и реальными свечами.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Sequence

from features import presentation as p
from features.trade_explainer import OrderPlan, Signal, explain

from . import store
from .engine import Candle, ExecConfig, ShadowResult, ShadowSignal, simulate_shadow
from .summary import UserAction, build_summary

_PERIOD_RE = re.compile(r"^(\d+)d$")


def _since(period: str, now: datetime) -> tuple[str, str | None]:
    m = _PERIOD_RE.match(period or "")
    if period in ("all", "", None):
        return "all", None
    if not m:
        raise ValueError("period должен быть вида '7d' или 'all'")
    days = int(m.group(1))
    return f"{days}d", (now - timedelta(days=days)).isoformat()


def run_shadow(conn: sqlite3.Connection, user_id: int, signal: ShadowSignal, candles: Sequence[Candle],
               size_usd: float, *, cfg: ExecConfig = ExecConfig(), user_action: str = UserAction.SKIPPED.value,
               opened_at: str | None = None, closed_at: str | None = None) -> tuple[int, ShadowResult]:
    """Виртуально исполняет сигнал и пишет результат. Возвращает (trade_id, результат)."""
    result = simulate_shadow(signal, candles, size_usd, cfg)
    trade_id = store.record(conn, user_id, result, signal_id=signal.signal_id,
                            opened_at=opened_at, closed_at=closed_at, user_action=user_action)
    return trade_id, result


def api_summary(conn: sqlite3.Connection, user_id: int, period: str = "7d",
                now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    label, since = _since(period, now)
    rows = store.rows_for_period(conn, user_id, since)
    summary = build_summary(rows, label)
    out = summary.to_dict()
    cur = summary.currency
    # Готовые ячейки для SPA: обе колонки красятся честно, убыток так же заметен, как прибыль.
    out["received"]["pnl"] = p.money_cell(summary.received.pnl_usd, cur)
    out["missed"]["pnl"] = p.money_cell(summary.missed.pnl_usd, cur)
    out["badge"] = {"text": "ДЕМО · ВИРТУАЛЬНО", "role": "demo"}  # SPA красит gold (--gold)
    out["virtual"] = True
    return out


def api_trades(conn: sqlite3.Connection, user_id: int, period: str = "7d",
               now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    label, since = _since(period, now)
    rows = store.rows_for_period(conn, user_id, since)
    return {"period": label, "trades": [
        {"pair": r.pair, "direction": r.direction, "outcome": r.outcome, "pnl_usd": r.pnl_usd,
         "user_action": r.user_action, "profitable": r.profitable} for r in rows]}


def api_answer(conn: sqlite3.Connection, user_id: int, trade_id: int, answer: str) -> dict:
    """ValueError → 422; несуществующая сделка → ok=False (база отвечает 404)."""
    ok = store.set_answer(conn, user_id, trade_id, answer)
    return {"ok": ok, "trade_id": trade_id, "answer": answer}


_OUTCOME_RU = {"tp": "достигнут тейк", "sl": "сработал стоп", "timeout": "вышли по таймауту"}


def api_enroll(conn: sqlite3.Connection, user_id: int, enabled: bool) -> dict:
    """Записать/снять пользователя с «Обучения» (поток упущенных сигналов #9)."""
    from .resolver import enroll
    return {"enrolled": enroll(conn, user_id, bool(enabled))}


def api_enroll_get(conn: sqlite3.Connection, user_id: int) -> dict:
    from .resolver import is_enrolled
    return {"enrolled": is_enrolled(conn, user_id)}


def api_lesson_next(conn: sqlite3.Connection, user_id: int) -> dict:
    """Следующий вопрос режима «урок»: разбор упущенного сигнала и его честный исход.

    Возвращает {"lesson": None}, когда неотвеченных упущенных сигналов нет.
    Ответ сохраняется через существующий POST /api/shadow/trades/{id}/answer.
    """
    row = store.next_for_lesson(conn, user_id)
    if row is None:
        return {"lesson": None}
    pnl = f"{row['pnl_usd']:+,.2f}".replace(",", " ")
    return {"lesson": {
        "trade_id": row["id"],
        "pair": row["pair"],
        "direction": row["direction"],
        "question": "Вы бы вошли в эту сделку?",
        "answers": [
            {"id": UserAction.WOULD_TAKE.value, "text": "Да, вошёл бы"},
            {"id": UserAction.WOULD_SKIP.value, "text": "Нет, пропустил бы"},
        ],
        "actual_outcome": row["outcome"],
        "actual_outcome_text": f"Фактически: {_OUTCOME_RU.get(row['outcome'], row['outcome'])}, результат ${pnl}",
        "disclaimer": "Виртуальная сделка. Реальные деньги не участвуют.",
    }}


def lesson_card(result: ShadowResult, signal: Signal, plan: OrderPlan,
                p_ruin: float | None = None) -> dict:
    """Карточка режима «урок»: разбор из #3 + вопрос «Вы бы вошли?» + фактический исход.

    Исход показывается честно, в т.ч. убыток. Текст разбора уже проходит фильтр
    обещаний прибыли внутри #3.
    """
    outcome_ru = {"tp": "достигнут тейк", "sl": "сработал стоп", "timeout": "вышли по таймауту"}
    pnl = f"{result.pnl_usd:+,.2f}".replace(",", " ")
    return {
        "explanation_html": explain(signal, plan, p_ruin).to_telegram_html(),
        "question": "Вы бы вошли в эту сделку?",
        "answers": [
            {"id": UserAction.WOULD_TAKE.value, "text": "Да, вошёл бы"},
            {"id": UserAction.WOULD_SKIP.value, "text": "Нет, пропустил бы"},
        ],
        "actual_outcome": result.outcome.value,
        "actual_outcome_text": f"Фактически: {outcome_ru[result.outcome.value]}, результат ${pnl}",
        "disclaimer": "Виртуальная сделка. Реальные деньги не участвуют.",
    }
