"""Indicator frames are reused while candles are unchanged (audit P1-22)."""
import pytest

from services import market_data as md
from webapp.api import _candle_rows

pytestmark = pytest.mark.asyncio


async def test_frame_reused_until_candles_change(monkeypatch):
    m = md.MarketData()
    monkeypatch.setattr(m, "_should_try_live", lambda: False)
    calls = {"n": 0}
    real = md.add_indicators

    def counting(df):
        calls["n"] += 1
        return real(df)

    monkeypatch.setattr(md, "add_indicators", counting)
    a = await m.frame("BTC/USDT", "1h", 300)
    b = await m.frame("BTC/USDT", "1h", 300)
    assert a is b and calls["n"] == 1
    m._ohlcv_cache.clear()  # new candle data -> recomputed
    await m.frame("BTC/USDT", "1h", 300)
    assert calls["n"] == 2


async def test_candle_rows_serialisation(monkeypatch):
    m = md.MarketData()
    monkeypatch.setattr(m, "_should_try_live", lambda: False)
    df = await m.frame("ETH/USDT", "1h", 300)
    rows = _candle_rows(df)
    assert len(rows) == 300
    last = rows[-1]
    assert last["time"] == int(df.index[-1].timestamp()) and isinstance(last["time"], int)
    assert set(last) == {"time", "open", "high", "low", "close", "volume", "ma50", "ma200", "rsi", "macd", "macd_signal", "macd_hist"}
    assert all(v is None or isinstance(v, (int, float)) for v in last.values())

