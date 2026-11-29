"""Тесты адаптера к базовой платформе — только чистые части (config + trade_explainer).

Хуки autotrader/handlers проверяются вживую после запуска; здесь — маппинг сигнала.
"""
from dataclasses import dataclass, field

import pytest

from features.integration import signal_explanation
from features.trade_explainer import find_forbidden_claims


@dataclass
class FakeSignal:
    pair: str = "BTC/USDT"
    direction: str = "buy"
    price: float = 97000.0
    rsi: float = 28.0
    rsi_state: str = "oversold"
    macd_state: str = "bullish cross"
    ma50_state: str = "price above"
    ma200_state: str = "price above"
    regime: str = "bull"
    atr: float = 500.0
    score: float = 80.0


PLAN_INFO = {"level": "NEWBIE", "risk_pct": 2.0, "atr": 500.0, "price": 97000.0}


def test_explanation_renders_html_for_bull_signal():
    # NEWBIE — первый уровень базы; имя может отличаться, адаптер берёт fallback.
    import config
    plan_info = dict(PLAN_INFO, level=config.LEVELS[0].name)
    html = signal_explanation(FakeSignal(), plan_info)
    assert "Почему" in html and "Риск" in html
    assert find_forbidden_claims(html) == []


def test_explanation_maps_direction_and_rsi():
    import config
    plan_info = dict(PLAN_INFO, level=config.LEVELS[0].name)
    html = signal_explanation(FakeSignal(direction="sell", rsi=75, macd_state="bearish turn",
                                         regime="bear", ma50_state="price below"), plan_info)
    assert "SELL" in html


def test_explanation_never_raises_on_garbage():
    assert signal_explanation(object(), {}) == ""
    # цена недоступна ни в сигнале, ни в plan_info -> пустая строка, без исключения
    assert signal_explanation(FakeSignal(price=0), {"level": "NEWBIE"}) == ""


def test_unknown_level_uses_fallback_plan():
    html = signal_explanation(FakeSignal(), {"level": "НЕСУЩЕСТВУЕТ", "price": 97000.0})
    assert "Риск" in html
