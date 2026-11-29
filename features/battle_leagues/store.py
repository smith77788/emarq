"""SQLite-хранилище #4 (схема из docs/specs/04-battle-leagues.md)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .battle import BattleResult
from .ranking import RankedEntry, StrategyResult

DDL = """
CREATE TABLE IF NOT EXISTS seasons (
  id INTEGER PRIMARY KEY, name TEXT, starts_at TEXT, ends_at TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS league_entries (
  id INTEGER PRIMARY KEY, season_id INTEGER, strategy_id INTEGER, league TEXT,
  trades INTEGER, return_pct REAL, max_dd REAL, p_ruin REAL, score REAL, rank INTEGER, updated_at TEXT,
  UNIQUE(season_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS battles (
  id INTEGER PRIMARY KEY, a_strategy_id INTEGER, b_strategy_id INTEGER,
  starts_at TEXT, ends_at TEXT, a_score REAL, b_score REAL, winner_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_league_entries_table ON league_entries (season_id, league, rank);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def create_season(conn: sqlite3.Connection, name: str, starts_at: str, ends_at: str,
                  status: str = "active") -> int:
    cur = conn.execute("INSERT INTO seasons (name, starts_at, ends_at, status) VALUES (?, ?, ?, ?)",
                       (name, starts_at, ends_at, status))
    conn.commit()
    return int(cur.lastrowid)


def current_season(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT id, name, starts_at, ends_at, status FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC LIMIT 1").fetchone()
    cols = ["id", "name", "starts_at", "ends_at", "status"]
    return dict(zip(cols, row)) if row else None


def upsert_entries(conn: sqlite3.Connection, season_id: int, entries: list[RankedEntry],
                   now: datetime | None = None) -> None:
    ts = (now or datetime.now(timezone.utc)).isoformat()
    conn.executemany(
        """INSERT INTO league_entries (season_id, strategy_id, league, trades, return_pct, max_dd,
             p_ruin, score, rank, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(season_id, strategy_id) DO UPDATE SET league=excluded.league,
             trades=excluded.trades, return_pct=excluded.return_pct, max_dd=excluded.max_dd,
             p_ruin=excluded.p_ruin, score=excluded.score, rank=excluded.rank,
             updated_at=excluded.updated_at""",
        [(season_id, e.strategy_id, e.league.value, e.trades, e.return_pct, e.max_dd, e.p_ruin,
          e.score, e.rank, ts) for e in entries],
    )
    conn.commit()


def league_table(conn: sqlite3.Connection, season_id: int, league: str) -> list[dict]:
    cols = ["strategy_id", "trades", "return_pct", "max_dd", "p_ruin", "score", "rank"]
    rows = conn.execute(
        f"SELECT {', '.join(cols)} FROM league_entries WHERE season_id = ? AND league = ? "
        "ORDER BY rank IS NULL, rank, score DESC", (season_id, league)).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def save_battle(conn: sqlite3.Connection, result: BattleResult, starts_at: str, ends_at: str) -> int:
    cur = conn.execute(
        """INSERT INTO battles (a_strategy_id, b_strategy_id, starts_at, ends_at, a_score, b_score, winner_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (result.a_strategy_id, result.b_strategy_id, starts_at, ends_at, result.a_score,
         result.b_score, result.winner_id))
    conn.commit()
    return int(cur.lastrowid)


def get_battle(conn: sqlite3.Connection, battle_id: int) -> dict | None:
    cols = ["id", "a_strategy_id", "b_strategy_id", "starts_at", "ends_at", "a_score", "b_score", "winner_id"]
    row = conn.execute(f"SELECT {', '.join(cols)} FROM battles WHERE id = ?", (battle_id,)).fetchone()  # guard: allow (fixed column list)
    return dict(zip(cols, row)) if row else None
