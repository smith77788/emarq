import asyncio
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from features.quiet_mode import (
    Action, ClosedTrade, DigestInput, Event, Mode, NotificationPrefs, Severity, build_digest,
    find_emotional_words, is_digest_due, is_screen_locked, next_digest_at, push_title, route, tilt_lock_until,
)
from features.quiet_mode import service, store
from features.quiet_mode.router import CYCLE_CARD, EXCHANGE_API_ERROR, GUARD_HALT, PINNED_STATUS, SESSION_SUMMARY
from features.trade_explainer import find_forbidden_claims

UTC = timezone.utc


def prefs(mode="live", **kw):
    return NotificationPrefs(user_id=1, mode=mode, **kw)


def test_prefs_validation():
    with pytest.raises(ValueError):
        prefs(digest_time="25:00")
    with pytest.raises(ValueError):
        prefs(timezone="Mars/Olympus")
    with pytest.raises(ValueError):
        prefs(tilt_lock_hours=100)
    with pytest.raises(ValueError):
        prefs().updated(user_id=2)
    assert prefs().updated(mode="digest").mode is Mode.DIGEST


@pytest.mark.parametrize("mode", ["live", "calm", "digest"])
def test_critical_always_sent_with_sound(mode):
    for kind in (GUARD_HALT, EXCHANGE_API_ERROR):
        d = route(prefs(mode), Event(kind))  # severity поднимается до critical автоматически
        assert d.action is Action.SEND and not d.silent


def test_routing_by_mode():
    card = Event(CYCLE_CARD)
    summary = Event(SESSION_SUMMARY, Severity.IMPORTANT)
    assert route(prefs("live"), card).action is Action.SEND
    assert route(prefs("live"), card).silent
    assert route(prefs("calm"), card).action is Action.QUEUE
    assert route(prefs("calm"), summary).action is Action.SEND
    assert route(prefs("digest"), summary).action is Action.QUEUE
    pinned = route(prefs("digest"), Event(PINNED_STATUS))
    assert pinned.action is Action.SEND and pinned.silent


def test_digest_schedule_respects_timezone():
    p = prefs("digest", digest_time="21:00", timezone="Europe/Moscow")  # UTC+3
    assert next_digest_at(p, datetime(2026, 11, 29, 12, tzinfo=UTC)) == datetime(2026, 11, 29, 18, tzinfo=UTC)
    assert next_digest_at(p, datetime(2026, 11, 29, 19, tzinfo=UTC)) == datetime(2026, 11, 30, 18, tzinfo=UTC)
    assert not is_digest_due(p, datetime(2026, 11, 29, 17, 59, tzinfo=UTC), None)
    assert is_digest_due(p, datetime(2026, 11, 29, 18, 0, tzinfo=UTC), None)
    sent = datetime(2026, 11, 29, 18, 0, 30, tzinfo=UTC)
    assert not is_digest_due(p, datetime(2026, 11, 29, 20, tzinfo=UTC), sent)
    assert is_digest_due(p, datetime(2026, 11, 30, 18, 1, tzinfo=UTC), sent)
    assert not is_digest_due(prefs("calm"), datetime(2026, 11, 29, 18, tzinfo=UTC), None)


def test_digest_matches_spec_example():
    hist = [0.01, -0.018, 0.002] * 10
    d = build_digest(DigestInput(date(2026, 11, 29), 1000, 996,
                                 [ClosedTrade("BTC/USDT", -6), ClosedTrade("ETH/USDT", 2)], hist, p_ruin=0.012))
    assert d.summary == ("День закрыт с −0.4%. Это в пределах обычных колебаний стратегии "
                         "(p95 дневного результата −1.8%).")
    assert d.best.pair == "ETH/USDT" and d.worst.pair == "BTC/USDT"
    title = push_title(d)
    assert "%" not in title and "−" not in title  # без цифр результата в заголовке пуша


@pytest.mark.parametrize("end,hist,trades", [
    (1000, [], []),
    (1012, [], [ClosedTrade("BTC/USDT", 12)]),
    (950, [0.005, -0.01] * 15, [ClosedTrade("BTC/USDT", -50)]),
    (1003, [0.005, -0.01] * 15, [ClosedTrade("BTC/USDT", 3)]),
])
def test_digest_texts_are_calm_and_honest(end, hist, trades):
    d = build_digest(DigestInput(date(2026, 11, 29), 1000, end, trades, hist))
    text = d.to_telegram_html()
    assert find_emotional_words(text) == []
    assert find_forbidden_claims(text) == []


def test_bad_day_is_named_plainly():
    d = build_digest(DigestInput(date(2026, 11, 29), 1000, 950, [ClosedTrade("BTC/USDT", -50)],
                                 [0.005, -0.01] * 15))
    assert "хуже обычных колебаний" in d.summary


def test_short_history_no_band():
    d = build_digest(DigestInput(date(2026, 11, 29), 1000, 990, [ClosedTrade("X", -10)], [0.01] * 5))
    assert d.p95_daily_loss is None and "Истории пока мало" in d.summary


def test_emotional_filter():
    assert find_emotional_words("Профит 🚀🔥 to the moon!")


def test_tilt_lock():
    t = datetime(2026, 11, 29, 10, tzinfo=UTC)
    assert tilt_lock_until(prefs(tilt_lock_hours=0), 5, t) is None
    assert tilt_lock_until(prefs(tilt_lock_hours=4), 2, t) is None
    until = tilt_lock_until(prefs(tilt_lock_hours=4), 3, t)
    assert until == t + timedelta(hours=4)
    assert is_screen_locked(until, t + timedelta(hours=1))
    assert not is_screen_locked(until, t + timedelta(hours=5))


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def test_store_and_api_roundtrip():
    conn = _conn()
    assert service.api_get_prefs(conn, 7)["mode"] == "live"
    service.api_put_prefs(conn, 7, {"mode": "digest", "digest_time": "09:00"})
    got = service.api_get_prefs(conn, 7, now=datetime(2026, 11, 29, 12, tzinfo=UTC))
    assert got["mode"] == "digest" and got["digest_time"] == "09:00"
    assert got["next_digest_at"] == "2026-11-30T06:00:00+00:00"
    with pytest.raises(ValueError):
        service.api_put_prefs(conn, 7, {"mode": "loud"})


def test_notify_and_digest_flow():
    conn = _conn()
    store.save_prefs(conn, NotificationPrefs(1, "digest", "21:00", "Europe/Moscow"))
    sent = []

    async def send(uid, text, silent):
        sent.append((uid, text, silent))

    async def flow():
        await service.notify(conn, 1, Event(CYCLE_CARD), "цикл", send)
        await service.notify(conn, 1, Event(GUARD_HALT), "HALT", send)
        assert [s[1] for s in sent] == ["HALT"]
        assert len(store.pending(conn, 1)) == 1
        inp = DigestInput(date(2026, 11, 29), 1000, 1000)
        early = datetime(2026, 11, 29, 17, tzinfo=UTC)
        assert not await service.send_digest_if_due(conn, 1, inp, send, early)
        at = datetime(2026, 11, 29, 18, 0, 5, tzinfo=UTC)
        assert await service.send_digest_if_due(conn, 1, inp, send, at)
        assert sent[-1][2] is True and "Уведомлений за день: 1" in sent[-1][1]
        assert store.pending(conn, 1) == []
        assert not await service.send_digest_if_due(conn, 1, inp, send, at + timedelta(minutes=1))

    asyncio.run(flow())


def test_quiet_menu_callbacks():
    conn = _conn()
    text, buttons = service.quiet_menu(store.get_prefs(conn, 1))
    assert "приходят всегда" in text and buttons
    p = service.handle_quiet_callback(conn, 1, "quiet:time:09:00")
    assert p.mode is Mode.DIGEST and p.digest_time == "09:00"
    p = service.handle_quiet_callback(conn, 1, "quiet:tilt:cycle")
    assert p.tilt_lock_hours == 4
    p = service.handle_quiet_callback(conn, 1, "quiet:mode:calm")
    assert store.get_prefs(conn, 1).mode is Mode.CALM
