"""Фоновое доигрывание реальных сигналов сканера для демо-тени (#9).

Пайплайн «упущенных» сигналов: сканер базы периодически находит сигналы, мы
кладём их в очередь `shadow_pending` (по одному открытому на пару), а затем по мере
прихода реальных свечей Bybit доигрываем каждый до TP/SL или таймаута и пишем
честный результат в `shadow_trades` всем, кто записан на «Обучение» (user_action
= skipped — пользователь его не торговал; в «уроке» он может ответить would_take/skip).

Модуль — только stdlib sqlite3 + движок демо-тени. Ввод-вывод (сканер, свечи)
даёт база через колбэки в features.integration, автотрейдер не затрагивается.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from .engine import Candle, Outcome, ShadowResult, ShadowSignal, simulate_shadow
from .summary import UserAction

# Горизонт доигрывания: сигнал закрывается по таймауту, если за это время не задет
# ни TP, ни SL. Сканер базы работает на 1h, поэтому горизонт задан в часах.
SHADOW_HORIZON_HOURS = 48

DDL = """
CREATE TABLE IF NOT EXISTS shadow_enroll (
  user_id INTEGER PRIMARY KEY,
  enrolled_at TEXT
);
CREATE TABLE IF NOT EXISTS shadow_pending (
  id INTEGER PRIMARY KEY,
  pair TEXT, direction TEXT, entry REAL, sl REAL, tp REAL, size_usd REAL,
  captured_at TEXT, expires_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_shadow_pending_pair ON shadow_pending (pair);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


# ---------------------------------------------------------------- enrolment
def enroll(conn: sqlite3.Connection, user_id: int, enabled: bool = True) -> bool:
    if enabled:
        conn.execute("INSERT OR IGNORE INTO shadow_enroll (user_id, enrolled_at) VALUES (?, ?)",
                     (user_id, datetime.now(timezone.utc).isoformat()))
    else:
        conn.execute("DELETE FROM shadow_enroll WHERE user_id = ?", (user_id,))
    conn.commit()
    return enabled


def is_enrolled(conn: sqlite3.Connection, user_id: int) -> bool:
    return conn.execute("SELECT 1 FROM shadow_enroll WHERE user_id = ?", (user_id,)).fetchone() is not None


def enrolled_users(conn: sqlite3.Connection) -> list[int]:
    return [int(r[0]) for r in conn.execute("SELECT user_id FROM shadow_enroll").fetchall()]


# ---------------------------------------------------------------- capture queue
def has_open_pending(conn: sqlite3.Connection, pair: str) -> bool:
    return conn.execute("SELECT 1 FROM shadow_pending WHERE pair = ?", (pair,)).fetchone() is not None


def capture(conn: sqlite3.Connection, pair: str, direction: str, entry: float, sl: float, tp: float,
            size_usd: float, now: datetime | None = None, horizon_hours: int = SHADOW_HORIZON_HOURS) -> int | None:
    """Ставит сигнал в очередь доигрывания. Один открытый сигнал на пару (иначе None)."""
    if has_open_pending(conn, pair):
        return None
    now = now or datetime.now(timezone.utc)
    expires = now + timedelta(hours=horizon_hours)
    cur = conn.execute(
        """INSERT INTO shadow_pending (pair, direction, entry, sl, tp, size_usd, captured_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (pair, direction.upper(), entry, sl, tp, size_usd, now.isoformat(), expires.isoformat()),
    )
    conn.commit()
    return int(cur.lastrowid)


def all_pending(conn: sqlite3.Connection) -> list[dict]:
    cols = ["id", "pair", "direction", "entry", "sl", "tp", "size_usd", "captured_at", "expires_at"]
    return [dict(zip(cols, r)) for r in
            conn.execute(f"SELECT {', '.join(cols)} FROM shadow_pending ORDER BY id").fetchall()]  # guard: allow (fixed column list)


# ---------------------------------------------------------------- resolution
# get_candles(pair, since_iso) -> свечи Bybit, пришедшие после захвата сигнала.
CandleFetcher = Callable[[str, str], Sequence[Candle]]


def _finalize(conn: sqlite3.Connection, pending: dict, result: ShadowResult,
              enrolled: Sequence[int], now: datetime) -> int:
    """Пишет результат всем записанным пользователям и убирает сигнал из очереди."""
    from . import store

    closed_at = now.isoformat()
    n = 0
    for uid in enrolled:
        store.record(conn, uid, result, signal_id=pending["id"],
                     opened_at=pending["captured_at"], closed_at=closed_at,
                     user_action=UserAction.SKIPPED.value)
        n += 1
    conn.execute("DELETE FROM shadow_pending WHERE id = ?", (pending["id"],))
    conn.commit()
    return n


def resolve_matured(conn: sqlite3.Connection, get_candles: CandleFetcher,
                    enrolled: Sequence[int], now: datetime | None = None) -> int:
    """Доигрывает созревшие сигналы. Возвращает число закрытых (финализированных) сигналов.

    Сигнал финализируется, если задет TP/SL, либо истёк горизонт. Иначе остаётся в очереди.
    Пустой список записанных пользователей всё равно чистит истёкшие сигналы (без записей).
    """
    now = now or datetime.now(timezone.utc)
    closed = 0
    for pending in all_pending(conn):
        try:
            expires = datetime.fromisoformat(pending["expires_at"])
        except ValueError:
            conn.execute("DELETE FROM shadow_pending WHERE id = ?", (pending["id"],))
            conn.commit()
            continue
        expired = now >= expires
        candles = list(get_candles(pending["pair"], pending["captured_at"]) or [])
        if not candles:
            if expired:  # истёк, данных нет — просто убираем
                conn.execute("DELETE FROM shadow_pending WHERE id = ?", (pending["id"],))
                conn.commit()
            continue
        try:
            signal = ShadowSignal(pending["pair"], pending["direction"], pending["entry"],
                                  pending["sl"], pending["tp"])
            result = simulate_shadow(signal, candles, pending["size_usd"])
        except (ValueError, ZeroDivisionError):
            if expired:
                conn.execute("DELETE FROM shadow_pending WHERE id = ?", (pending["id"],))
                conn.commit()
            continue
        matured = result.outcome in (Outcome.TP, Outcome.SL) or expired
        if not matured:
            continue  # ещё не задел уровни и не истёк — ждём следующих свечей
        if enrolled:
            _finalize(conn, pending, result, enrolled, now)
        else:
            conn.execute("DELETE FROM shadow_pending WHERE id = ?", (pending["id"],))
            conn.commit()
        closed += 1
    return closed
