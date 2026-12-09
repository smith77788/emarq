import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from features.demo_shadow import (
    Candle, ExecConfig, Outcome, ShadowSignal, ShadowTradeRow, UserAction, build_summary, simulate_shadow,
)
from features.demo_shadow import service, store
from features.trade_explainer import OrderPlan, Signal
from features.trade_explainer import find_forbidden_claims

UTC = timezone.utc
NOFEE = ExecConfig(fee_pct=0.0, slippage_pct=0.0)


def test_signal_validation():
    with pytest.raises(ValueError):
        ShadowSignal("X", "HOLD", 100, 98, 104)
    with pytest.raises(ValueError):
        ShadowSignal("X", "BUY", 100, 104, 98)   # sl/tp перепутаны
    with pytest.raises(ValueError):
        ShadowSignal("X", "SELL", 100, 96, 102)  # для SELL нужно tp<entry<sl


def test_buy_tp_and_sl_without_costs():
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    tp = simulate_shadow(s, [Candle(101, 99, 100), Candle(105, 100, 104)], 1000, NOFEE)
    assert tp.outcome is Outcome.TP and tp.pnl_usd == pytest.approx(40.0) and tp.bars_held == 2
    sl = simulate_shadow(s, [Candle(101, 97, 98)], 1000, NOFEE)
    assert sl.outcome is Outcome.SL and sl.pnl_usd == pytest.approx(-20.0)


def test_sell_direction():
    s = ShadowSignal("ETH/USDT", "SELL", 100, 102, 96)
    r = simulate_shadow(s, [Candle(101, 95, 96)], 1000, NOFEE)
    assert r.outcome is Outcome.TP and r.pnl_usd == pytest.approx(40.0)


def test_ambiguous_candle_counts_as_sl():
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    r = simulate_shadow(s, [Candle(105, 97, 100)], 1000, NOFEE)
    assert r.outcome is Outcome.SL   # и стоп, и тейк за одну свечу → худший исход


def test_timeout_exits_at_last_close():
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    r = simulate_shadow(s, [Candle(101, 99, 100), Candle(102, 99, 101)], 1000, NOFEE)
    assert r.outcome is Outcome.TIMEOUT and r.pnl_usd == pytest.approx(10.0)


def test_costs_make_result_worse():
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    candles = [Candle(105, 100, 104)]
    clean = simulate_shadow(s, candles, 1000, NOFEE)
    withc = simulate_shadow(s, candles, 1000)  # дефолтные комиссия+проскальзывание
    assert withc.pnl_usd < clean.pnl_usd       # демо не приукрашено
    assert withc.fee_usd > 0 and withc.entry_fill > s.entry


def test_bad_inputs():
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    with pytest.raises(ValueError):
        simulate_shadow(s, [], 1000)
    with pytest.raises(ValueError):
        simulate_shadow(s, [Candle(101, 99, 100)], 0)


def _rows():
    return [
        ShadowTradeRow("BTC", "BUY", "tp", 10.0, UserAction.TAKEN.value),
        ShadowTradeRow("ETH", "SELL", "sl", -8.0, UserAction.SKIPPED.value),
        ShadowTradeRow("SOL", "BUY", "sl", -5.0, UserAction.WOULD_SKIP.value),
        ShadowTradeRow("XRP", "BUY", "tp", 7.0, UserAction.WOULD_TAKE.value),
        ShadowTradeRow("ADA", "BUY", "tp", 3.0, UserAction.WOULD_SKIP.value),  # ошибся: пропустил бы прибыль
    ]


def test_summary_splits_and_match_rate():
    s = build_summary(_rows(), "7d")
    assert s.received.count == 1 and s.received.pnl_usd == pytest.approx(10.0)
    assert s.missed.count == 1 and s.missed.losses == 1
    assert s.missed_losses_avoided == 1
    assert s.answered == 3 and s.match_rate == pytest.approx(2 / 3)
    html = s.to_telegram_html()
    assert "виртуальная торговля" in html.lower()
    assert find_forbidden_claims(html) == []
    assert "упущено (в т.ч. убытки)" in html.lower()   # метка-капслок панели


def test_summary_without_answers():
    s = build_summary([ShadowTradeRow("BTC", "BUY", "tp", 1.0, UserAction.TAKEN.value)])
    assert s.match_rate is None and s.answered == 0


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def test_store_and_api_flow():
    conn = _conn()
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104, signal_id=42)
    tid, res = service.run_shadow(conn, 1, s, [Candle(105, 100, 104)], 1000)
    assert res.outcome is Outcome.TP
    assert store.get_trade(conn, 1, tid)["signal_id"] == 42
    ans = service.api_answer(conn, 1, tid, UserAction.WOULD_TAKE.value)
    assert ans["ok"] is True
    assert store.get_trade(conn, 1, tid)["user_action"] == "would_take"
    assert service.api_answer(conn, 1, 999, UserAction.WOULD_TAKE.value)["ok"] is False
    with pytest.raises(ValueError):
        service.api_answer(conn, 1, tid, "taken")  # реальное действие нельзя задать как ответ
    summ = service.api_summary(conn, 1, "7d")
    assert summ["total"] == 1
    assert service.api_trades(conn, 1, "7d")["trades"][0]["profitable"] is True


def test_period_filtering():
    conn = _conn()
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    _, res = service.run_shadow(conn, 1, s, [Candle(105, 100, 104)], 1000,
                                closed_at=(now - timedelta(days=30)).isoformat())
    assert service.api_summary(conn, 1, "7d", now=now)["total"] == 0
    assert service.api_summary(conn, 1, "all", now=now)["total"] == 1
    with pytest.raises(ValueError):
        service.api_summary(conn, 1, "week", now=now)


def test_lesson_card_is_virtual_and_honest():
    s = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104)
    res = simulate_shadow(s, [Candle(101, 97, 98)], 1000)  # убыток
    signal = Signal("BTC/USDT", "BUY", price=100, rsi=28, macd=12, macd_signal=8, ma50=99, ma200=90)
    plan = OrderPlan(balance=1000, risk_per_trade=0.005, sl_pct=0.02, tp_pct=0.04)
    card = service.lesson_card(res, signal, plan)
    assert card["question"] == "Вы бы вошли в эту сделку?"
    assert card["actual_outcome"] == "sl" and "стоп" in card["actual_outcome_text"]
    assert "Реальные деньги не участвуют" in card["disclaimer"]
    assert find_forbidden_claims(card["explanation_html"]) == []
    assert {a["id"] for a in card["answers"]} == {"would_take", "would_skip"}
