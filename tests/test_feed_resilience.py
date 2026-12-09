"""One bad symbol must not turn the whole feed synthetic; synthetic data never reaches real orders."""
import ccxt.async_support as ccxt
import pytest

import config
from services import market_data as md

pytestmark = pytest.mark.asyncio

GOOD = {md.to_swap(p): {"last": 100.0 + i, "percentage": 1.0} for i, p in enumerate(config.PAIRS)}


class FakePublic:
    def __init__(self, tickers=None, markets=None, ohlcv_exc=None):
        self.tickers_calls = []
        self._tickers = tickers if tickers is not None else dict(GOOD)
        self._markets = markets
        self.ohlcv_exc = ohlcv_exc
        self.currencies = None

    async def fetch_tickers(self, symbols=None, params=None):
        self.tickers_calls.append((symbols, params))
        if symbols:  # what ccxt does when one requested symbol is unknown
            raise ccxt.BadSymbol("bybit does not have market symbol XXX/USDT:USDT")
        return dict(self._tickers)

    async def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):
        if self.ohlcv_exc:
            raise self.ohlcv_exc
        return [[i * 3600_000, 1, 2, 0.5, 1.5, 10] for i in range(limit)]

    async def load_markets(self, reload=False):
        return self._markets or {s: {"active": True, "linear": True, "swap": True, "settle": "USDT", "info": {"status": "Trading"}} for s in GOOD}

    async def close(self):
        pass


def make(fake) -> md.MarketData:
    m = md.MarketData()
    m._public = fake
    return m


async def test_tickers_requested_without_symbol_list_and_filtered():
    fake = FakePublic(tickers={**GOOD, "PEPE/USDT:USDT": {"last": 1.0}})
    m = make(fake)
    t = await m.tickers()
    assert fake.tickers_calls[0][0] is None
    assert set(t) == set(config.PAIRS) and all(v["source"] == "bybit" for v in t.values())
    assert m.source == "bybit" and m.status()["state"] == "live"


async def test_missing_pair_does_not_take_feed_offline_or_get_synthetic_price():
    gone = config.PAIRS[3]
    fake = FakePublic(tickers={k: v for k, v in GOOD.items() if k != md.to_swap(gone)})
    m = make(fake)
    t = await m.tickers()
    assert gone not in t                     # no invented price for it
    assert m.source == "bybit"
    assert m.status() ["state"] == "degraded" and m.status()["missing_pairs"] == [gone]
    with pytest.raises(md.ExchangeError):
        await m.price(gone)
    assert await m.price(config.PAIRS[0], require_live=True) == 100.0


async def test_badsymbol_on_candles_is_per_pair():
    m = make(FakePublic(ohlcv_exc=ccxt.BadSymbol("no such market")))
    await m.tickers()
    with pytest.raises(md.ExchangeError):
        await m.ohlcv(config.PAIRS[0], "1h", 50)
    assert m.source == "bybit"               # the feed stays live for every other pair
    assert config.PAIRS[0] in m.missing_pairs


async def test_network_failure_marks_synthetic_data_as_offline(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_OFFLINE_FEED", True)
    m = make(FakePublic(ohlcv_exc=ccxt.NetworkError("down")))
    sig = await m.analyze(config.PAIRS[0])
    assert sig.source == "offline"
    # even after the feed recovers, a signal built from cached synthetic candles stays "offline"
    m._public.ohlcv_exc = None
    m._last_live_try = 0.0  # skip the 60 s retry back-off
    await m.tickers()
    assert m.source == "bybit"
    assert (await m.analyze(config.PAIRS[0])).source == "offline"
    t = await m.tickers()
    assert all(v["source"] == "bybit" for v in t.values())


async def test_synthetic_price_refused_for_live_only_callers(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_OFFLINE_FEED", True)

    class Down(FakePublic):
        async def fetch_tickers(self, symbols=None, params=None):
            raise ccxt.NetworkError("down")

    m = make(Down())
    assert await m.price(config.PAIRS[0]) > 0           # DEMO may use the synthetic price
    with pytest.raises(md.ExchangeError):
        await m.price(config.PAIRS[0], require_live=True)
    assert m.status()["state"] == "offline" and m.status()["last_error"] == "NetworkError"


async def test_validate_pairs_names_missing_symbols(monkeypatch):
    alerts = []

    async def alert(msg):
        alerts.append(msg)

    monkeypatch.setattr(md, "on_market_alert", alert)
    markets = {s: {"active": True, "linear": True, "swap": True, "settle": "USDT", "info": {"status": "Trading"}} for s in GOOD}
    gone = config.PAIRS[5]
    markets.pop(md.to_swap(gone))
    markets[md.to_swap(config.PAIRS[6])] = {"active": False, "linear": True}
    m = make(FakePublic(markets=markets))
    missing = await m.validate_pairs()
    import asyncio
    await asyncio.sleep(0)
    assert missing == [gone, config.PAIRS[6]]
    assert alerts and gone in alerts[0] and config.PAIRS[6] in alerts[0]


async def test_feed_transitions_alert_once(monkeypatch):
    events = []

    async def on_change(up, detail):
        events.append((up, detail))

    monkeypatch.setattr(md, "on_feed_change", on_change)
    monkeypatch.setattr(config, "ALLOW_OFFLINE_FEED", True)
    m = make(FakePublic())
    await m.tickers()                       # normal start: no alert
    m._fail(ccxt.NetworkError("x"))
    m._fail(ccxt.NetworkError("x"))         # still down: no repeat
    m._mark_live()
    import asyncio
    await asyncio.sleep(0)
    assert events == [(False, "NetworkError"), (True, "")]


@pytest.mark.parametrize("side,price,tp,sl,ok", [
    ("buy", 100, 104, 98, True),
    ("sell", 100, 96, 102, True),
    ("buy", 100, 98, 96, False),      # TP below market for a long: prices from another world
    ("sell", 100, 104, 102, False),
    ("buy", 95000, 69000 * 1.04, 69000 * 0.98, False),  # TP/SL from a synthetic ~69k BTC
    ("buy", 100, 160, 98, False),     # absurdly far
])
async def test_check_tpsl(side, price, tp, sl, ok):
    if ok:
        md.check_tpsl(side, price, tp, sl)
    else:
        with pytest.raises(md.ExchangeError):
            md.check_tpsl(side, price, tp, sl)

