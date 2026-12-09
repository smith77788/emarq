import pytest

from features.trade_explainer import OrderPlan, Signal, Stance, explain, find_forbidden_claims


def bullish_signal(**kw):
    d = dict(pair="BTC/USDT", direction="BUY", price=97000, rsi=28, macd=12.0,
             macd_signal=8.0, ma50=96000, ma200=90000, timeframe="15m")
    d.update(kw)
    return Signal(**d)


PLAN = OrderPlan(balance=1000, risk_per_trade=0.005, sl_pct=0.01, tp_pct=0.015)


def test_aligned_buy_signal_is_strong():
    e = explain(bullish_signal(), PLAN)
    assert e.agreement == "strong"
    assert all(f.stance is Stance.SUPPORTS for f in e.factors)
    assert len(e.factors) == 5


def test_sell_against_uptrend_lists_contradictions():
    e = explain(bullish_signal(direction="sell", rsi=75), PLAN)
    assert e.direction == "SELL"
    assert e.agreement == "weak"
    assert any("MA50 выше MA200" in w for w in e.warnings)


def test_risk_block_math():
    e = explain(bullish_signal(), PLAN)
    r = e.risk
    assert r.position_usd == pytest.approx(500)        # 5$ риска / 1% стопа
    assert r.fees_usd == pytest.approx(0.55)
    assert r.risk_usd == pytest.approx(5.55)
    assert r.potential_profit_usd == pytest.approx(6.95)
    assert r.reward_risk == pytest.approx(1.5)
    assert r.breakeven_win_rate == pytest.approx((0.01 + 0.0011) / 0.025)


def test_warnings_for_dangerous_plan():
    plan = OrderPlan(balance=1000, position_usd=5000, sl_pct=0.02, tp_pct=0.01, leverage=20)
    e = explain(bullish_signal(atr_pct=0.025), plan, p_ruin=0.31)
    text = " ".join(e.warnings)
    assert "выше рекомендуемых 0.5–1%" in text
    assert "R:R < 1" in text
    assert "стоп может сработать от шума" in text
    assert "Плечо 20x" in text
    assert "разорения" in text


def test_missing_indicators_is_weak_and_flagged():
    e = explain(Signal(pair="TON/USDT", direction="BUY", price=5.1), PLAN)
    assert e.agreement == "weak"
    assert any("Недостаточно данных" in w for w in e.warnings)


def test_plan_validation():
    with pytest.raises(ValueError):
        OrderPlan(balance=1000, sl_pct=0.01, tp_pct=0.02)
    with pytest.raises(ValueError):
        Signal(pair="X", direction="HOLD", price=1)


def test_telegram_html_escapes_and_contains_sections():
    e = explain(bullish_signal(pair="<b>BTC</b>/USDT"), PLAN, p_ruin=0.004)
    out = e.to_telegram_html()
    assert "&lt;b&gt;BTC&lt;/b&gt;" in out
    assert "🛡 Риск" in out and "Прибыль не гарантируется" in out
    assert "0.4%" in out


def test_output_has_no_profit_promises():
    e = explain(bullish_signal(), PLAN)
    assert find_forbidden_claims(e.to_telegram_html()) == []


def test_forbidden_claims_detector():
    assert find_forbidden_claims("Гарантированная прибыль, сделка без риска!")
    assert find_forbidden_claims("100% верный сигнал")
    assert find_forbidden_claims("risk-free profit")
    assert find_forbidden_claims("Прибыль не гарантируется") == []


def test_to_dict_is_json_serialisable():
    import json
    json.dumps(explain(bullish_signal(), PLAN, p_ruin=0.01).to_dict(), ensure_ascii=False)
