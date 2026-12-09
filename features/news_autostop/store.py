"""SQLite-хранилище #7 (схема из docs/specs/07-news-autostop.md). Только stdlib sqlite3.

Таблицы аддитивны; календарь событий наполняет внешний источник (экономкалендарь,
анонсы Bybit) через upsert_event(). Пока источник не подключён, таблица пуста и
движок честно работает в деградированном режиме (только реактивный фильтр базы).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from .engine import Action, AutoStopConfig, MarketEvent

DDL = """
CREATE TABLE IF NOT EXISTS market_events (
  id INTEGER PRIMARY KEY, event_uid TEXT UNIQUE, source TEXT, kind TEXT, title TEXT,
  impact TEXT, symbols TEXT, event_time TEXT,
  window_before_min INTEGER DEFAULT 30, window_after_min INTEGER DEFAULT 60, fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_market_events_time ON market_events (event_time);
CREATE TABLE IF NOT EXISTS news_stop_prefs (
  user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 1,
  action TEXT DEFAULT 'block_new', min_impact TEXT DEFAULT 'high'
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


# ---------------------------------------------------------------- events
def upsert_event(conn: sqlite3.Connection, event_uid: str, source: str, kind: str, title: str,
                 impact: str, event_time: datetime, symbols: tuple[str, ...] = (),
                 window_before_min: int = 30, window_after_min: int = 60) -> None:
    """Добавляет/обновляет событие календаря (идемпотентно по event_uid). Для внешнего фида."""
    conn.execute(
        """INSERT INTO market_events
             (event_uid, source, kind, title, impact, symbols, event_time,
              window_before_min, window_after_min, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(event_uid) DO UPDATE SET
             source=excluded.source, kind=excluded.kind, title=excluded.title, impact=excluded.impact,
             symbols=excluded.symbols, event_time=excluded.event_time,
             window_before_min=excluded.window_before_min, window_after_min=excluded.window_after_min,
             fetched_at=excluded.fetched_at""",
        (event_uid, source, kind, title, impact, ",".join(symbols), event_time.astimezone(timezone.utc).isoformat(),
         int(window_before_min), int(window_after_min), datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()


def _row_to_event(r) -> MarketEvent | None:
    try:
        return MarketEvent(
            event_id=str(r[0]), source=r[1] or "calendar", kind=r[2] or "", title=r[3] or "",
            impact=r[4] or "high", event_time=datetime.fromisoformat(r[6]),
            symbols=tuple(s for s in (r[5] or "").split(",") if s),
            window_before_min=int(r[7] or 30), window_after_min=int(r[8] or 60),
        )
    except (ValueError, TypeError):
        return None


def load_events(conn: sqlite3.Connection, now: datetime | None = None,
                horizon_hours: int = 48) -> list[MarketEvent]:
    """События в окне [now − 6ч, now + horizon]; прошедшие давно не нужны."""
    now = now or datetime.now(timezone.utc)
    lo = (now - timedelta(hours=6)).isoformat()
    hi = (now + timedelta(hours=horizon_hours)).isoformat()
    rows = conn.execute(
        """SELECT event_uid, source, kind, title, impact, symbols, event_time,
                  window_before_min, window_after_min
           FROM market_events WHERE event_time BETWEEN ? AND ? ORDER BY event_time""",
        (lo, hi),
    ).fetchall()
    return [e for e in (_row_to_event(r) for r in rows) if e is not None]


def has_events(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM market_events LIMIT 1").fetchone() is not None


# ---------------------------------------------------------------- prefs
_VALID_ACTIONS = {a.value for a in (Action.BLOCK_NEW, Action.TIGHTEN_SL, Action.FLATTEN)}
_VALID_IMPACT = {"low", "medium", "high"}


def get_config(conn: sqlite3.Connection, user_id: int, *, calendar_available: bool) -> AutoStopConfig:
    row = conn.execute(
        "SELECT enabled, action, min_impact FROM news_stop_prefs WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row is None:
        return AutoStopConfig(calendar_available=calendar_available)
    action = row[1] if row[1] in _VALID_ACTIONS else Action.BLOCK_NEW.value
    impact = row[2] if row[2] in _VALID_IMPACT else "high"
    return AutoStopConfig(enabled=bool(row[0]), action=Action(action), min_impact=impact,
                          calendar_available=calendar_available)


def get_prefs_dict(conn: sqlite3.Connection, user_id: int) -> dict:
    cfg = get_config(conn, user_id, calendar_available=has_events(conn))
    return {"enabled": cfg.enabled, "action": cfg.action.value, "min_impact": cfg.min_impact}


def save_prefs(conn: sqlite3.Connection, user_id: int, *, enabled: bool | None = None,
               action: str | None = None, min_impact: str | None = None) -> dict:
    cur = get_prefs_dict(conn, user_id)
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if action is not None:
        if action not in _VALID_ACTIONS:
            raise ValueError(f"action должен быть одним из {sorted(_VALID_ACTIONS)}")
        cur["action"] = action
    if min_impact is not None:
        if min_impact not in _VALID_IMPACT:
            raise ValueError("min_impact должен быть low/medium/high")
        cur["min_impact"] = min_impact
    conn.execute(
        """INSERT INTO news_stop_prefs (user_id, enabled, action, min_impact) VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled, action=excluded.action,
             min_impact=excluded.min_impact""",
        (user_id, int(cur["enabled"]), cur["action"], cur["min_impact"]),
    )
    conn.commit()
    return cur
