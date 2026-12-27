"""Repeatable training scenarios for editorial posts, independent of broker accounts."""
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from bot.services import channel_cards, channel_copy
from bot.services.result_model import KYIV, Trade, dec, summarize

PAIRS = dict(enumerate((
    {"symbol": "EURUSD", "digits": 5},
    {"symbol": "EURCAD", "digits": 5},
    {"symbol": "GBPAUD", "digits": 5},
    {"symbol": "USDCHF", "digits": 5},
    {"symbol": "AUDNZD", "digits": 5},
    {"symbol": "CADJPY", "digits": 3},
    {"symbol": "CHFJPY", "digits": 3, "is_otc": True},
), 1))


def make(kind, at, edition, language):
    day = at.astimezone(KYIV).replace(hour=0, minute=0, second=0, microsecond=0)
    rng = Random(f"mint:{kind}:{day.date()}:{edition}")
    series = kind == "series"
    week = kind == "weekstats"
    asset_id = rng.choice(tuple(PAIRS))
    count = rng.randint(3, 6) if series else rng.randint(18, 36) if week else rng.randint(5, 18)
    end = at.replace(second=0, microsecond=0) if series else day - timedelta(seconds=1)
    stake = rng.choice((60, 100, 120, 150, 200, 250))
    direction = rng.choice(("up", "down"))
    duration = rng.choice((15, 30))
    payout = rng.choice((82, 88, 90, 92, 95))
    if series:
        gap = duration + rng.randint(2, 9)
        end_ts = int(end.timestamp()) - rng.randint(10, 55)
        closes = [end_ts - index * gap for index in reversed(range(count))]
    else:
        start = end - (timedelta(days=6) if week else timedelta(hours=8))
        since = int(start.timestamp())
        span = int((end - start).total_seconds())
        closes = sorted(since + offset for offset in rng.sample(range(35, span), count))
    trades = []
    for i, close in enumerate(closes, 1):
        amount = Decimal(stake if series else rng.choice((40, 60, 100, 120, 150, 200, 250)))
        decision = rng.randrange(12)
        if decision <= 3:
            profit = -amount
        elif decision == 4:
            profit = Decimal(0)
        else:
            profit = dec(amount * (payout if series else rng.choice((82, 88, 90, 92, 95))) / 100)
        trades.append(Trade(i, asset_id if series else rng.choice(tuple(PAIRS)),
                            direction if series else rng.choice(("up", "down")),
                            amount, profit, close - (duration if series else rng.choice((15, 30))), close, is_demo=True))
    symbol = PAIRS[asset_id]["symbol"]
    if series:
        asset = f"{symbol[:3]}/{symbol[3:]}" + (" OTC" if PAIRS[asset_id].get("is_otc") else "")
        summary = summarize(trades, asset=asset, demo=True)
        caption = channel_copy.series_edition(summary, language, channel_cards.MAX_SERIES_CARDS,
                                              edition=edition, include_footer=False)
    else:
        period = (f"{start:%d.%m}–{end:%d.%m}" if week else "")
        summary = summarize(trades, demo=True, day="" if week else end.date().isoformat(), period=period)
        caption = channel_copy.stats_edition(summary, language, edition=edition, help_line=False, include_footer=False)
    with TemporaryDirectory(prefix="mint-channel-example-") as directory:
        path = Path(directory) / "example.png"
        if series:
            channel_cards.render_series(summary, path, language, pairs=PAIRS, editorial=True)
        else:
            channel_cards.render_day(summary, path, language, now=at, editorial=True)
        return path.read_bytes(), caption
