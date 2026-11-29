import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from features.demo_shadow import resolver, service, store
from features.demo_shadow.engine import Candle
from features.demo_shadow.summary import UserAction

UTC = timezone.utc


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    resolver.init_schema(conn)
    return conn


def test_enrolment_roundtrip():
    conn = _conn()
    assert resolver.enrolled_users(conn) == []
    assert service.api_enroll(conn, 1, True) == {"enrolled": True}
    assert resolver.is_enrolled(conn, 1) and resolver.enrolled_users(conn) == [1]
    assert service.api_enroll_get(conn, 1) == {"enrolled": True}
    service.api_enroll(conn, 1, False)
    assert not resolver.is_enrolled(conn, 1)


def test_capture_one_open_per_pair():
    conn = _conn()
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    first = resolver.capture(conn, "BTC/USDT", "BUY", 100, 98, 104, 1000, now=now)
    assert first is not None
    # второй захват той же пары, пока первый не закрыт, отклоняется
    assert resolver.capture(conn, "BTC/USDT", "BUY", 101, 99, 105, 1000, now=now) is None
    assert resolver.capture(conn, "ETH/USDT", "SELL", 50, 52, 46, 1000, now=now) is not None
    assert {p["pair"] for p in resolver.all_pending(conn)} == {"BTC/USDT", "ETH/USDT"}


def test_resolve_tp_fans_out_to_enrolled():
    conn = _conn()
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    resolver.enroll(conn, 1)
    resolver.enroll(conn, 2)
    resolver.capture(conn, "BTC/USDT", "BUY", 100, 98, 104, 1000, now=now)

    def candles(pair, since):  # цена доходит до тейка
        return [Candle(105, 100, 104)]

    closed = resolver.resolve_matured(conn, candles, resolver.enrolled_users(conn), now=now + timedelta(hours=1))
    assert closed == 1
    assert resolver.all_pending(conn) == []           # сигнал ушёл из очереди
    for uid in (1, 2):
        rows = store.rows_for_period(conn, uid)
        assert len(rows) == 1 and rows[0].outcome == "tp" and rows[0].user_action == "skipped"


def test_not_matured_waits_then_times_out():
    conn = _conn()
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    resolver.enroll(conn, 1)
    resolver.capture(conn, "BTC/USDT", "BUY", 100, 98, 104, 1000, now=now,
                     horizon_hours=resolver.SHADOW_HORIZON_HOURS)

    flat = [Candle(101, 99, 100)]  # ни TP, ни SL
    # до истечения горизонта сигнал остаётся в очереди
    assert resolver.resolve_matured(conn, lambda p, s: flat, [1], now=now + timedelta(hours=1)) == 0
    assert len(resolver.all_pending(conn)) == 1
    # после истечения — таймаут и запись
    assert resolver.resolve_matured(conn, lambda p, s: flat, [1],
                                    now=now + timedelta(hours=resolver.SHADOW_HORIZON_HOURS + 1)) == 1
    rows = store.rows_for_period(conn, 1)
    assert len(rows) == 1 and rows[0].outcome == "timeout"


def test_expired_without_candles_is_dropped():
    conn = _conn()
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    resolver.enroll(conn, 1)
    resolver.capture(conn, "BTC/USDT", "BUY", 100, 98, 104, 1000, now=now)
    resolver.resolve_matured(conn, lambda p, s: [], [1],
                             now=now + timedelta(hours=resolver.SHADOW_HORIZON_HOURS + 1))
    assert resolver.all_pending(conn) == []
    assert store.rows_for_period(conn, 1) == []   # данных не было — ничего не выдумываем


def test_lesson_next_and_answer_flow():
    conn = _conn()
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    resolver.enroll(conn, 1)
    resolver.capture(conn, "BTC/USDT", "BUY", 100, 98, 104, 1000, now=now)
    resolver.resolve_matured(conn, lambda p, s: [Candle(99, 97, 98)], [1], now=now + timedelta(hours=1))  # SL

    lesson = service.api_lesson_next(conn, 1)["lesson"]
    assert lesson["pair"] == "BTC/USDT" and lesson["actual_outcome"] == "sl"
    assert {a["id"] for a in lesson["answers"]} == {"would_take", "would_skip"}
    # ответ в «уроке» помечает сделку отвеченной — следующего урока больше нет
    assert service.api_answer(conn, 1, lesson["trade_id"], UserAction.WOULD_SKIP.value)["ok"] is True
    assert service.api_lesson_next(conn, 1)["lesson"] is None
