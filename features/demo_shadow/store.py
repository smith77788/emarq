"""SQLite-хранилище #9 (схема из docs/specs/09-demo-shadow.md)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .engine import ShadowResult
from .summary import ShadowTradeRow, UserAction

DDL = """
CREATE TABLE IF NOT EXISTS shadow_trades (
  id INTEGER PRIMARY KEY, user_id INTEGER, signal_id INTEGER,
  pair TEXT, direction TEXT, entry REAL, exit REAL, sl REAL, tp REAL,
  size_usd REAL, fee_usd REAL, pnl_usd REAL, outcome TEXT,
  opened_at TEXT, closed_at TEXT,
  user_action TEXT
);
CREATE INDEX IF NOT EXISTS ix_shadow_trades_user ON shadow_trades (user_id, closed_at);
"""

_ACTIONS = {a.value for a in UserAction}


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def record(conn: sqlite3.Connection, user_id: int, result: ShadowResult, *, signal_id: int | None = None,
           opened_at: str | None = None, closed_at: str | None = None,
           user_action: str = UserAction.SKIPPED.value) -> int:
    if user_action not in _ACTIONS:
        raise ValueError(f"недопустимый user_action: {user_action}")
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO shadow_trades (user_id, signal_id, pair, direction, entry, exit, sl, tp,
             size_usd, fee_usd, pnl_usd, outcome, opened_at, closed_at, user_action)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, signal_id, result.pair, result.direction, result.entry, result.exit, result.sl,
         result.tp, result.size_usd, result.fee_usd, result.pnl_usd, result.outcome.value,
         opened_at or now, closed_at or now, user_action),
    )
    conn.commit()
    return int(cur.lastrowid)


def set_answer(conn: sqlite3.Connection, user_id: int, trade_id: int, answer: str) -> bool:
    """Ответ в «уроке»: would_take | would_skip. Не перезаписывает реальное действие taken/skipped."""
    if answer not in (UserAction.WOULD_TAKE.value, UserAction.WOULD_SKIP.value):
        raise ValueError("answer должен быть would_take или would_skip")
    cur = conn.execute(
        "UPDATE shadow_trades SET user_action = ? WHERE id = ? AND user_id = ?",
        (answer, trade_id, user_id),
    )
    conn.commit()
    return cur.rowcount > 0


def rows_for_period(conn: sqlite3.Connection, user_id: int, since_iso: str | None = None) -> list[ShadowTradeRow]:
    sql = "SELECT pair, direction, outcome, pnl_usd, user_action FROM shadow_trades WHERE user_id = ?"
    params: list = [user_id]
    if since_iso:
        sql += " AND closed_at >= ?"
        params.append(since_iso)
    sql += " ORDER BY closed_at"
    return [ShadowTradeRow(pair=r[0], direction=r[1], outcome=r[2], pnl_usd=r[3], user_action=r[4])
            for r in conn.execute(sql, params).fetchall()]


def next_for_lesson(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """Следующий неотвеченный «упущенный» сигнал для режима «урок» (самый старый)."""
    cols = ["id", "pair", "direction", "outcome", "pnl_usd"]
    row = conn.execute(
        f"""SELECT {', '.join(cols)} FROM shadow_trades
            WHERE user_id = ? AND user_action = ? ORDER BY closed_at LIMIT 1""",
        (user_id, UserAction.SKIPPED.value),
    ).fetchone()
    return dict(zip(cols, row)) if row else None


def get_trade(conn: sqlite3.Connection, user_id: int, trade_id: int) -> dict | None:
    cols = ["id", "signal_id", "pair", "direction", "entry", "exit", "sl", "tp", "size_usd",
            "fee_usd", "pnl_usd", "outcome", "opened_at", "closed_at", "user_action"]
    row = conn.execute(f"SELECT {', '.join(cols)} FROM shadow_trades WHERE id = ? AND user_id = ?",  # guard: allow (fixed column list)
                       (trade_id, user_id)).fetchone()
    return dict(zip(cols, row)) if row else None
