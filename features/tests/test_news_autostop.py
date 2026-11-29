from datetime import datetime, timedelta, timezone

import pytest

from features.news_autostop import (
    Action, AutoStopConfig, MarketEvent, VolatilitySnapshot,
    evaluate_autostop, upcoming_windows,
)

T = datetime(2026, 11, 29, 16, 30, tzinfo=timezone.utc)   # событие
NOW_IN = datetime(2026, 11, 29, 16, 20, tzinfo=timezone.utc)   # внутри окна [16:00, 17:30]
NOW_OUT = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)   # до окна


def cpi(**kw):
    d = dict(event_id="cpi-1", source="calendar", kind="CPI", title="CPI США",
             impact="high", event_time=T)
    d.update(kw)
    return MarketEvent(**d)


def test_event_validation():
    with pytest.raises(ValueError):
        MarketEvent("x", "calendar", "CPI", "t", "huge", T)
    with pytest.raises(ValueError):
        MarketEvent("x", "calendar", "CPI", "t", "high", datetime(2026, 11, 29, 16, 30))  # naive


def test_blocks_inside_event_window():
    d = evaluate_autostop("BTC/USDT", [cpi()], None, now=NOW_IN)
    assert d.action is Action.BLOCK_NEW and d.blocks_new
    assert d.until == datetime(2026, 11, 29, 17, 30, tzinfo=timezone.utc)
    assert "CPI" in d.reason


def test_allows_outside_window():
    d = evaluate_autostop("BTC/USDT", [cpi()], None, now=NOW_OUT)
    assert d.action is Action.ALLOW


def test_low_impact_ignored_when_min_high():
    d = evaluate_autostop("BTC/USDT", [cpi(impact="medium")], None, now=NOW_IN)
    assert d.action is Action.ALLOW


def test_min_impact_medium_catches_medium():
    cfg = AutoStopConfig(min_impact="medium")
    d = evaluate_autostop("BTC/USDT", [cpi(impact="medium")], None, cfg, now=NOW_IN)
    assert d.blocks_new


def test_symbol_scoped_event():
    ev = cpi(kind="listing", title="Листинг XRP", symbols=("XRP/USDT",))
    assert evaluate_autostop("XRP/USDT", [ev], None, now=NOW_IN).blocks_new
    assert evaluate_autostop("BTC/USDT", [ev], None, now=NOW_IN).action is Action.ALLOW


def test_flatten_action_configurable():
    cfg = AutoStopConfig(action=Action.FLATTEN)
    d = evaluate_autostop("BTC/USDT", [cpi()], None, cfg, now=NOW_IN)
    assert d.action is Action.FLATTEN and d.blocks_new


def test_reactive_volatility_blocks_without_event():
    vol = VolatilitySnapshot(atr=3.0, median_atr=1.0)
    d = evaluate_autostop("BTC/USDT", [], vol, now=NOW_OUT)
    assert d.action is Action.BLOCK_NEW and "выше нормы" in d.reason


def test_reactive_sudden_move_blocks():
    vol = VolatilitySnapshot(atr=1.0, median_atr=1.0, move_5m_pct=-0.04)
    d = evaluate_autostop("BTC/USDT", [], vol, now=NOW_OUT)
    assert d.action is Action.BLOCK_NEW and "5 минут" in d.reason


def test_calm_volatility_allows():
    vol = VolatilitySnapshot(atr=1.1, median_atr=1.0, move_5m_pct=0.005)
    assert evaluate_autostop("BTC/USDT", [], vol, now=NOW_OUT).action is Action.ALLOW


def test_disabled_allows_everything():
    cfg = AutoStopConfig(enabled=False)
    d = evaluate_autostop("BTC/USDT", [cpi()], None, cfg, now=NOW_IN)
    assert d.action is Action.ALLOW and "выключен" in d.reason


def test_calendar_unavailable_is_honest():
    cfg = AutoStopConfig(calendar_available=False)
    vol = VolatilitySnapshot(atr=1.0, median_atr=1.0)
    d = evaluate_autostop("BTC/USDT", [cpi()], vol, cfg, now=NOW_IN)
    # событие игнорируется (календарь недоступен), но честно помечено
    assert d.calendar_degraded and d.action is Action.ALLOW
    assert "недоступен" in d.reason


def test_calendar_unavailable_still_uses_volatility():
    cfg = AutoStopConfig(calendar_available=False)
    vol = VolatilitySnapshot(atr=3.0, median_atr=1.0)
    d = evaluate_autostop("BTC/USDT", [], vol, cfg, now=NOW_OUT)
    assert d.action is Action.BLOCK_NEW and d.calendar_degraded


def test_nearest_ending_event_chosen():
    e1 = cpi(event_id="a", event_time=T, window_after_min=60)          # до 17:30
    e2 = cpi(event_id="b", event_time=T + timedelta(minutes=10), window_after_min=60)  # до 17:40
    d = evaluate_autostop("BTC/USDT", [e2, e1], None, now=NOW_IN)
    assert d.event.event_id == "a"


def test_upcoming_windows_lists_and_flags_active():
    future = cpi(event_id="f", event_time=T + timedelta(hours=3))
    rows = upcoming_windows([cpi(), future], now=NOW_IN)
    assert len(rows) == 2
    assert rows[0]["active_now"] is True
    assert rows[1]["active_now"] is False


def test_to_dict_serialisable():
    import json
    d = evaluate_autostop("BTC/USDT", [cpi()], None, now=NOW_IN)
    json.dumps(d.to_dict())
