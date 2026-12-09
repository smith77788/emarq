"""Тесты store+service #7 (очередь событий, настройки, решение guard). Движок — в test_news_autostop.py."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from features.news_autostop import service, store
from features.news_autostop.engine import Action

UTC = timezone.utc
NOW = datetime(2026, 11, 29, 16, 0, tzinfo=UTC)


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def test_empty_calendar_is_degraded_and_allows(monkeypatch):
    monkeypatch.delenv("NEWS_CALENDAR_ENABLED", raising=False)
    conn = _conn()
    assert service.calendar_available(conn) is False
    d = service.guard_decision(conn, 1, "BTC/USDT", now=NOW)
    assert d.action is Action.ALLOW and d.calendar_degraded is True
    up = service.api_upcoming(conn, now=NOW)
    assert up["calendar_available"] is False and up["events"] == [] and up["note"]


def test_active_high_impact_event_blocks():
    conn = _conn()
    store.upsert_event(conn, "cpi-us", "calendar", "CPI", "CPI США", "high",
                       NOW + timedelta(minutes=10))
    assert service.calendar_available(conn) is True
    d = service.guard_decision(conn, 1, "BTC/USDT", now=NOW)
    assert d.blocks_new and d.action is Action.BLOCK_NEW and "CPI" in d.reason
    up = service.api_upcoming(conn, now=NOW)
    assert up["calendar_available"] is True and len(up["events"]) == 1
    assert up["events"][0]["active_now"] is True


def test_symbol_scoped_event_only_hits_its_symbol():
    conn = _conn()
    store.upsert_event(conn, "sol-unlock", "unlock", "unlock", "Разблокировка SOL", "high",
                       NOW + timedelta(minutes=5), symbols=("SOL/USDT",))
    assert service.guard_decision(conn, 1, "SOL/USDT", now=NOW).blocks_new
    assert service.guard_decision(conn, 1, "BTC/USDT", now=NOW).action is Action.ALLOW


def test_min_impact_and_disabled_prefs():
    conn = _conn()
    store.upsert_event(conn, "minor", "calendar", "speech", "Выступление", "medium",
                       NOW + timedelta(minutes=5))
    assert service.guard_decision(conn, 1, "BTC/USDT", now=NOW).action is Action.ALLOW
    service.api_put_prefs(conn, 1, {"min_impact": "medium"})
    assert service.guard_decision(conn, 1, "BTC/USDT", now=NOW).blocks_new
    service.api_put_prefs(conn, 1, {"enabled": False})
    assert service.guard_decision(conn, 1, "BTC/USDT", now=NOW).action is Action.ALLOW


def test_prefs_validation_and_roundtrip():
    conn = _conn()
    p = service.api_get_prefs(conn, 7)
    assert p["enabled"] is True and p["action"] == "block_new" and p["min_impact"] == "high"
    with pytest.raises(ValueError):
        service.api_put_prefs(conn, 7, {"action": "nuke"})
    with pytest.raises(ValueError):
        service.api_put_prefs(conn, 7, {"min_impact": "huge"})
    out = service.api_put_prefs(conn, 7, {"action": "flatten"})
    assert out["action"] == "flatten"
    assert service.api_get_prefs(conn, 7)["action"] == "flatten"


def test_upsert_is_idempotent():
    conn = _conn()
    store.upsert_event(conn, "cpi", "calendar", "CPI", "CPI", "high", NOW)
    store.upsert_event(conn, "cpi", "calendar", "CPI", "CPI (обновлено)", "high", NOW)
    evs = store.load_events(conn, now=NOW)
    assert len(evs) == 1 and evs[0].title == "CPI (обновлено)"
