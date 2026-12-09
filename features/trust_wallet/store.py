"""SQLite-хранилище #10 (схема из docs/specs/10-trust-wallet.md).

Чистый адаптер поверх движка trust.py. Денежные величины и рейтинг хранятся в
ЦЕЛЫХ сотых долях (docs/ARCHITECTURE.md#money — без float в деньгах): доллары в
центах, Mints в сантимингах, score в десятых*10. На границе Python-API значения
отдаются/принимаются как обычные числа, конвертация — только здесь.

Revenue-ledger только на добавление и идемпотентен по (copy_relation_id, period):
повторный расчёт за тот же период не начисляет автору дважды. Автор видит только
агрегаты, не личные данные копирующих. Только stdlib sqlite3.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

DDL = """
CREATE TABLE IF NOT EXISTS strategy_trust (
  strategy_id TEXT PRIMARY KEY,
  score_h INTEGER NOT NULL,            -- score * 100
  reliable INTEGER NOT NULL DEFAULT 0,
  components_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS copy_relations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  follower_id TEXT NOT NULL,
  strategy_id TEXT NOT NULL,
  allocation_cents INTEGER NOT NULL,   -- USD * 100
  high_water_cents INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  stopped_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_copy_rel_strategy ON copy_relations (strategy_id, stopped_at);
CREATE INDEX IF NOT EXISTS ix_copy_rel_follower ON copy_relations (follower_id, stopped_at);
CREATE TABLE IF NOT EXISTS revenue_share_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  copy_relation_id INTEGER NOT NULL,
  period TEXT NOT NULL,
  follower_profit_cents INTEGER NOT NULL,   -- USD * 100
  fee_centimints INTEGER NOT NULL,          -- Mints * 100
  created_at TEXT NOT NULL,
  UNIQUE(copy_relation_id, period)
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def _now(now=None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


def _h(x) -> int:
    """Число → целые сотые доли (банковское округление не нужно: суммы уже округлены выше)."""
    return int(round((x or 0) * 100))


def _d(h):
    """Целые сотые доли → число."""
    return (h or 0) / 100


# ---------------------------------------------------------------- trust score
def upsert_trust(conn: sqlite3.Connection, strategy_id: str, result, now=None) -> None:
    """Сохраняет рейтинг доверия стратегии (result — TrustResult из trust.py)."""
    conn.execute(
        """INSERT INTO strategy_trust (strategy_id, score_h, reliable, components_json, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(strategy_id) DO UPDATE SET score_h=excluded.score_h, reliable=excluded.reliable,
             components_json=excluded.components_json, updated_at=excluded.updated_at""",
        (str(strategy_id), _h(result.score), 1 if result.reliable else 0,
         json.dumps(result.to_dict(), ensure_ascii=False), _now(now)),
    )
    conn.commit()


def get_trust(conn: sqlite3.Connection, strategy_id: str) -> dict | None:
    row = conn.execute(
        "SELECT strategy_id, score_h, reliable, components_json, updated_at "
        "FROM strategy_trust WHERE strategy_id = ?", (str(strategy_id),)).fetchone()
    if row is None:
        return None
    data = json.loads(row[3])
    data["score"] = _d(row[1])
    data["updated_at"] = row[4]
    data["reliable"] = bool(row[2])
    return data


# ---------------------------------------------------------------- copy relations
def active_relation(conn: sqlite3.Connection, follower_id: str, strategy_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id, follower_id, strategy_id, allocation_cents, high_water_cents, started_at, stopped_at "
        "FROM copy_relations WHERE follower_id = ? AND strategy_id = ? AND stopped_at IS NULL "
        "ORDER BY id DESC LIMIT 1", (str(follower_id), str(strategy_id))).fetchone()
    return _rel_row(row)


def start_copy(conn: sqlite3.Connection, follower_id: str, strategy_id: str,
               allocation_usd, now=None) -> dict:
    """Открывает копирование (идемпотентно: активная связь возвращается как есть)."""
    existing = active_relation(conn, follower_id, strategy_id)
    if existing is not None:
        return existing
    cur = conn.execute(
        "INSERT INTO copy_relations (follower_id, strategy_id, allocation_cents, high_water_cents, started_at) "
        "VALUES (?, ?, ?, 0, ?)",
        (str(follower_id), str(strategy_id), _h(allocation_usd), _now(now)))
    conn.commit()
    return active_relation(conn, follower_id, strategy_id) or {"id": int(cur.lastrowid)}


def stop_copy(conn: sqlite3.Connection, follower_id: str, strategy_id: str, now=None) -> bool:
    cur = conn.execute(
        "UPDATE copy_relations SET stopped_at = ? WHERE follower_id = ? AND strategy_id = ? "
        "AND stopped_at IS NULL", (_now(now), str(follower_id), str(strategy_id)))
    conn.commit()
    return cur.rowcount > 0


def set_high_water_mark(conn: sqlite3.Connection, relation_id: int, hwm) -> None:
    conn.execute("UPDATE copy_relations SET high_water_cents = ? WHERE id = ?",
                 (_h(hwm), int(relation_id)))
    conn.commit()


def relations_for_strategy(conn: sqlite3.Connection, strategy_id: str, active_only: bool = True) -> list:
    q = ("SELECT id, follower_id, strategy_id, allocation_cents, high_water_cents, started_at, stopped_at "
         "FROM copy_relations WHERE strategy_id = ?")
    if active_only:
        q += " AND stopped_at IS NULL"
    return [_rel_row(r) for r in conn.execute(q, (str(strategy_id),)).fetchall()]


def relations_for_follower(conn: sqlite3.Connection, follower_id: str, active_only: bool = True) -> list:
    q = ("SELECT id, follower_id, strategy_id, allocation_cents, high_water_cents, started_at, stopped_at "
         "FROM copy_relations WHERE follower_id = ?")
    if active_only:
        q += " AND stopped_at IS NULL"
    return [_rel_row(r) for r in conn.execute(q, (str(follower_id),)).fetchall()]


def _rel_row(row) -> dict | None:
    if row is None:
        return None
    return {"id": row[0], "follower_id": row[1], "strategy_id": row[2],
            "allocation_usd": _d(row[3]), "high_water_mark": _d(row[4]),
            "started_at": row[5], "stopped_at": row[6]}


# ---------------------------------------------------------------- revenue ledger
def record_revenue(conn: sqlite3.Connection, copy_relation_id: int, period: str,
                   follower_profit, fee_mints, now=None) -> bool:
    """Начисление автору за период. Идемпотентно по (relation, period) → повтор не дублирует."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO revenue_share_ledger "
        "(copy_relation_id, period, follower_profit_cents, fee_centimints, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (int(copy_relation_id), period, _h(follower_profit), _h(fee_mints), _now(now)))
    conn.commit()
    return cur.rowcount > 0


def earnings_for_strategies(conn: sqlite3.Connection, strategy_ids: list) -> dict:
    """Агрегаты начислений по стратегиям автора (без личных данных копирующих)."""
    if not strategy_ids:
        return {"total_mints": 0.0, "periods": 0, "entries": []}
    marks = ",".join("?" for _ in strategy_ids)
    ids = [str(s) for s in strategy_ids]
    rows = conn.execute(
        f"""SELECT r.strategy_id, COUNT(*) AS periods, COALESCE(SUM(l.fee_centimints), 0) AS mints_h
            FROM revenue_share_ledger l JOIN copy_relations r ON r.id = l.copy_relation_id
            WHERE r.strategy_id IN ({marks}) GROUP BY r.strategy_id""", ids).fetchall()
    entries = [{"strategy_id": r[0], "periods": r[1], "fee_mints": _d(r[2])} for r in rows]
    return {
        "total_mints": _d(sum(r[2] for r in rows)),
        "periods": sum(e["periods"] for e in entries),
        "entries": entries,
    }
