"""SQLite-хранилище #11 (схема из docs/specs/11-quiet-mode.md). Только stdlib sqlite3.

Таблицы создаются через `init_schema(conn)`; база может перенести DDL в свои миграции.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from .prefs import NotificationPrefs, Severity
from .router import Event

DDL = """
CREATE TABLE IF NOT EXISTS notification_prefs (
  user_id INTEGER PRIMARY KEY,
  mode TEXT DEFAULT 'live',
  digest_time TEXT DEFAULT '21:00',
  timezone TEXT DEFAULT 'Europe/Moscow',
  tilt_lock_hours INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notification_queue (
  id INTEGER PRIMARY KEY, user_id INTEGER, created_at TEXT,
  severity TEXT,
  kind TEXT, payload_json TEXT, delivered_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_notification_queue_pending
  ON notification_queue (user_id, delivered_at);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def get_prefs(conn: sqlite3.Connection, user_id: int) -> NotificationPrefs:
    row = conn.execute(
        "SELECT mode, digest_time, timezone, tilt_lock_hours FROM notification_prefs WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        return NotificationPrefs(user_id=user_id)
    return NotificationPrefs(user_id, row[0], row[1], row[2], row[3])


def save_prefs(conn: sqlite3.Connection, prefs: NotificationPrefs) -> None:
    conn.execute(
        """INSERT INTO notification_prefs (user_id, mode, digest_time, timezone, tilt_lock_hours)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET mode = excluded.mode, digest_time = excluded.digest_time,
             timezone = excluded.timezone, tilt_lock_hours = excluded.tilt_lock_hours""",
        (prefs.user_id, prefs.mode.value, prefs.digest_time, prefs.timezone, prefs.tilt_lock_hours),
    )
    conn.commit()


def enqueue(conn: sqlite3.Connection, user_id: int, event: Event) -> int:
    cur = conn.execute(
        "INSERT INTO notification_queue (user_id, created_at, severity, kind, payload_json) VALUES (?, ?, ?, ?, ?)",
        (user_id, event.created_at.isoformat(), event.severity.value, event.kind,
         json.dumps(event.payload, ensure_ascii=False, default=str)),
    )
    conn.commit()
    return int(cur.lastrowid)


def pending(conn: sqlite3.Connection, user_id: int) -> list[Event]:
    rows = conn.execute(
        """SELECT kind, severity, payload_json, created_at FROM notification_queue
           WHERE user_id = ? AND delivered_at IS NULL ORDER BY id""",
        (user_id,),
    ).fetchall()
    return [Event(kind=r[0], severity=Severity(r[1]), payload=json.loads(r[2] or "{}"),
                  created_at=datetime.fromisoformat(r[3])) for r in rows]


def mark_delivered(conn: sqlite3.Connection, user_id: int, at: datetime | None = None) -> int:
    at = at or datetime.now(timezone.utc)
    cur = conn.execute(
        "UPDATE notification_queue SET delivered_at = ? WHERE user_id = ? AND delivered_at IS NULL",
        (at.isoformat(), user_id),
    )
    conn.commit()
    return cur.rowcount


def last_digest_at(conn: sqlite3.Connection, user_id: int) -> datetime | None:
    """Время последней доставки дайджеста (по отметкам в очереди)."""
    row = conn.execute(
        "SELECT MAX(delivered_at) FROM notification_queue WHERE user_id = ? AND kind = 'digest'",
        (user_id,),
    ).fetchone()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def record_digest_sent(conn: sqlite3.Connection, user_id: int, at: datetime) -> None:
    """Пишет служебную запись 'digest' и помечает отложенные события доставленными."""
    mark_delivered(conn, user_id, at)
    conn.execute(
        "INSERT INTO notification_queue (user_id, created_at, severity, kind, payload_json, delivered_at)"
        " VALUES (?, ?, 'info', 'digest', '{}', ?)",
        (user_id, at.isoformat(), at.isoformat()),
    )
    conn.commit()
