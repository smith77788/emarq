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
    assert set(last) == {"time", "open", "high", "low", "close", "volume", "ma50", "ma200", "rsi"}
    assert all(v is None or isinstance(v, (int, float)) for v in last.values())


class _FakePublic:
    """Minimal stand-in for the ccxt public client."""

    def __init__(self, tickers):
        self._tickers = tickers

    async def fetch_tickers(self, symbols=None):  # noqa: D401 - ccxt signature
        return self._tickers


async def test_one_missing_pair_does_not_poison_whole_feed(monkeypatch):
    """A pair absent from the live response must fall back to offline for that pair ONLY —
    every other pair stays live (regression: one BadSymbol used to blank the entire feed)."""
    import config
    from services.market_data import to_swap

    pairs = config.PAIRS
    dropped = pairs[3]
    data = {to_swap(p): {"last": 100.0 + i, "percentage": 0.0, "high": 1.0,
                         "low": 1.0, "quoteVolume": 1.0}
            for i, p in enumerate(pairs) if p != dropped}
    data["UNRELATED/USDT:USDT"] = {"last": 1.0}  # extra symbol we don't track

    m = md.MarketData()
    monkeypatch.setattr(m, "_public", _FakePublic(data))

    t = await m.tickers()
    assert set(t) == set(pairs)                      # no pair is blanked out
    assert t[pairs[0]]["source"] == "bybit"          # present pairs are live
    assert t[dropped]["source"] == "offline"         # the missing one degrades alone
    assert m.source == "bybit"
