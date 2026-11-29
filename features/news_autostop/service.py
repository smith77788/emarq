"""Тонкий слой #7 для базы: решение guard'а и обработчики API.

Ничего не импортирует из aiogram/FastAPI. База оборачивает в роуты:

    GET  /api/events/upcoming  -> api_upcoming(conn, symbol)
    GET  /api/events/prefs     -> api_get_prefs(conn, user_id)
    PUT  /api/events/prefs     -> api_put_prefs(conn, user_id, body)
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

from . import store
from .engine import AutoStopDecision, evaluate_autostop, upcoming_windows


def calendar_available(conn: sqlite3.Connection) -> bool:
    """Календарь считается доступным, если фид его наполнил или явно включён через окружение.

    Пока внешний фид не подключён и таблица пуста — движок честно деградирует до
    реактивного фильтра базы и не делает вид, что защищён от новостей.
    """
    return store.has_events(conn) or os.getenv("NEWS_CALENDAR_ENABLED", "") in ("1", "true", "True")


def guard_decision(conn: sqlite3.Connection, user_id: int, symbol: str,
                   now: datetime | None = None) -> AutoStopDecision:
    """Решение авто-стопа для символа прямо сейчас (для pre-order guard и статуса)."""
    now = now or datetime.now(timezone.utc)
    avail = calendar_available(conn)
    cfg = store.get_config(conn, user_id, calendar_available=avail)
    events = store.load_events(conn, now) if avail else []
    return evaluate_autostop(symbol, events, None, cfg, now)


def api_upcoming(conn: sqlite3.Connection, symbol: str | None = None,
                 now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    avail = calendar_available(conn)
    events = store.load_events(conn, now) if avail else []
    return {
        "calendar_available": avail,
        "events": upcoming_windows(events, now=now, symbol=symbol),
        "note": None if avail else "Календарь событий не подключён — защита работает только по волатильности.",
    }


def api_get_prefs(conn: sqlite3.Connection, user_id: int) -> dict:
    out = store.get_prefs_dict(conn, user_id)
    out["calendar_available"] = calendar_available(conn)
    return out


def api_put_prefs(conn: sqlite3.Connection, user_id: int, body: dict) -> dict:
    """ValueError → база отвечает 422."""
    out = store.save_prefs(conn, user_id, enabled=body.get("enabled"),
                           action=body.get("action"), min_impact=body.get("min_impact"))
    out["calendar_available"] = calendar_available(conn)
    return out
