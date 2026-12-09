"""SQLite-хранилище #5 (схема из docs/specs/05-insurance-pool.md).

Чистый адаптер поверх движка pool.py. Orbis (Mints) хранятся в ЦЕЛЫХ сотых долях
(сантиминги), просадка — в сотых долях процента; без float в деньгах
(docs/ARCHITECTURE.md#money). Записи фонда образуют hash-chain для прозрачности
(как #8): баланс, взносы и выплаты нельзя переписать задним числом.
Заявки идемпотентны по (user_id, period) — повторная за тот же месяц не платит дважды.
Только stdlib sqlite3 + hashlib.
"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone

GENESIS = "0" * 64

DDL = """
CREATE TABLE IF NOT EXISTS pool_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,                 -- contribution | payout
  user_id TEXT NOT NULL,
  mints_cm INTEGER NOT NULL,          -- Mints * 100
  reason TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  ledger_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pool_claims (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  period TEXT NOT NULL,
  drawdown_bp INTEGER NOT NULL,       -- доля * 10000
  eligible INTEGER NOT NULL,
  rejection_reason TEXT,
  payout_cm INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(user_id, period)
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def _now(now=None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


def _cm(mints) -> int:
    return int(round((mints or 0) * 100))


def _m(cm):
    return (cm or 0) / 100


def period_of(now=None) -> str:
    """Месяц-период YYYY-MM по UTC."""
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m")


def last_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT ledger_hash FROM pool_ledger ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else GENESIS


def _append(conn: sqlite3.Connection, kind: str, user_id: str, mints, reason: str, now=None) -> dict:
    prev = last_hash(conn)
    created = _now(now)
    cm = _cm(mints)
    payload = f"{kind}|{user_id}|{cm}|{reason}|{created}"
    h = hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO pool_ledger (kind, user_id, mints_cm, reason, prev_hash, ledger_hash, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)", (kind, str(user_id), cm, reason, prev, h, created))
    conn.commit()
    return {"kind": kind, "user_id": str(user_id), "mints": _m(cm), "ledger_hash": h, "created_at": created}


def record_contribution(conn: sqlite3.Connection, user_id: str, mints, reason: str = "cycle", now=None) -> dict:
    return _append(conn, "contribution", user_id, mints, reason, now)


def record_payout(conn: sqlite3.Connection, user_id: str, mints, reason: str = "claim", now=None) -> dict:
    return _append(conn, "payout", user_id, mints, reason, now)


def balance(conn: sqlite3.Connection):
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind='contribution' THEN mints_cm ELSE -mints_cm END), 0) "
        "FROM pool_ledger").fetchone()
    return _m(row[0])


def paid_this_month(conn: sqlite3.Connection, period: str, user_id: str | None = None):
    q = ("SELECT COALESCE(SUM(payout_cm), 0) FROM pool_claims "
         "WHERE period = ? AND status = 'approved'")
    args = [period]
    if user_id is not None:
        q += " AND user_id = ?"
        args.append(str(user_id))
    return _m(conn.execute(q, args).fetchone()[0])


def get_claim(conn: sqlite3.Connection, user_id: str, period: str) -> dict | None:
    row = conn.execute(
        "SELECT user_id, period, drawdown_bp, eligible, rejection_reason, payout_cm, status, created_at "
        "FROM pool_claims WHERE user_id = ? AND period = ?", (str(user_id), period)).fetchone()
    if row is None:
        return None
    return {"user_id": row[0], "period": row[1], "drawdown_pct": row[2] / 10000,
            "eligible": bool(row[3]), "rejection_reason": row[4], "payout_mints": _m(row[5]),
            "status": row[6], "created_at": row[7]}


def insert_claim(conn: sqlite3.Connection, user_id: str, period: str, drawdown_pct,
                 eligible: bool, rejection_reason, payout_mints, status: str, now=None) -> bool:
    """Записывает заявку. Идемпотентно по (user_id, period): повтор → False (не перезаписывает)."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO pool_claims "
        "(user_id, period, drawdown_bp, eligible, rejection_reason, payout_cm, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (str(user_id), period, int(round((drawdown_pct or 0) * 10000)), 1 if eligible else 0,
         rejection_reason, _cm(payout_mints), status, _now(now)))
    conn.commit()
    return cur.rowcount > 0


def verify_chain(conn: sqlite3.Connection) -> bool:
    """Пересчитывает hash-chain фонда. True если цела, иначе False."""
    prev = GENESIS
    for row in conn.execute(
            "SELECT kind, user_id, mints_cm, reason, prev_hash, ledger_hash, created_at "
            "FROM pool_ledger ORDER BY id").fetchall():
        kind, user_id, cm, reason, row_prev, row_hash, created = row
        if row_prev != prev:
            return False
        payload = f"{kind}|{user_id}|{cm}|{reason}|{created}"
        if hashlib.sha256((prev + payload).encode("utf-8")).hexdigest() != row_hash:
            return False
        prev = row_hash
    return True
