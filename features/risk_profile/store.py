"""SQLite-хранилище #6 (схема из docs/specs/06-risk-profile.md)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from .scoring import LIMITS, Profile, RiskProfile, score_answers

DDL = """
CREATE TABLE IF NOT EXISTS risk_profiles (
  user_id INTEGER PRIMARY KEY, version INTEGER, answers_json TEXT,
  score INTEGER, profile TEXT, max_risk_per_trade REAL,
  max_leverage REAL, kill_switch REAL, created_at TEXT, updated_at TEXT
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def load(conn: sqlite3.Connection, user_id: int) -> tuple[RiskProfile, datetime] | None:
    row = conn.execute("SELECT answers_json, updated_at FROM risk_profiles WHERE user_id = ?",
                       (user_id,)).fetchone()
    if row is None:
        return None
    # Пересчитываем по ответам: если пороги ужесточатся, старые записи не сохранят слабые лимиты.
    return score_answers(json.loads(row[0])), datetime.fromisoformat(row[1])


def save(conn: sqlite3.Connection, user_id: int, p: RiskProfile, now: datetime | None = None) -> None:
    now = (now or datetime.now(timezone.utc)).isoformat()
    lim = p.limits
    conn.execute(
        """INSERT INTO risk_profiles (user_id, version, answers_json, score, profile, max_risk_per_trade,
                                      max_leverage, kill_switch, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET version = excluded.version, answers_json = excluded.answers_json,
             score = excluded.score, profile = excluded.profile,
             max_risk_per_trade = excluded.max_risk_per_trade, max_leverage = excluded.max_leverage,
             kill_switch = excluded.kill_switch, updated_at = excluded.updated_at""",
        (user_id, p.version, json.dumps(dict(p.answers), ensure_ascii=False), p.score, p.profile.value,
         lim.max_risk_per_trade, lim.max_leverage, lim.kill_switch, now, now),
    )
    conn.commit()
