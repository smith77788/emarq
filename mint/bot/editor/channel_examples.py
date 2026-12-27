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
), 1))

LABEL = {
    "ru": "Учебный пример · симуляция",
    "en": "Training example · simulation",
}


def make(kind, at, edition, language):
    day = at.astimezone(KYIV).replace(hour=0, minute=0, second=0, microsecond=0)
    rng = Random(f"mint:{kind}:{day.date()}:{edition}")
    series = kind == "series"
    week = kind == "weekstats"
    asset_id = rng.choice(tuple(PAIRS))
    count = rng.randint(3, 6) if series else rng.randint(18, 36) if week else rng.randint(5, 18)
    end = at.replace(second=0, microsecond=0) if series else day - timedelta(seconds=1)
    start = end - (timedelta(minutes=8) if series else timedelta(days=6) if week else timedelta(hours=8))
    since = int(start.timestamp())
    span = int((end - start).total_seconds())
    closes = sorted(rng.sample(range(35, span), count))
    trades = []
    for i, offset in enumerate(closes, 1):
        amount = Decimal(rng.choice((40, 60, 100, 120, 150, 200, 250)))
        decision = rng.randrange(12)
        if decision <= 3:
            profit = -amount
        elif decision == 4:
            profit = Decimal(0)
        else:
            profit = dec(amount * rng.choice((82, 88, 90, 92, 95)) / 100)
        close = since + offset
        trades.append(Trade(i, asset_id if series else rng.choice(tuple(PAIRS)), rng.choice(("up", "down")),
                            amount, profit, close - rng.choice((15, 30)), close, is_demo=True))
    symbol = PAIRS[asset_id]["symbol"]
    if series:
        summary = summarize(trades, asset=f"{symbol[:3]}/{symbol[3:]}", demo=True)
        caption = channel_copy.series_edition(summary, language, channel_cards.MAX_SERIES_CARDS, edition=edition)
        render = channel_cards.render_series
    else:
        period = (f"{start:%d.%m}–{end:%d.%m}" if week else "")
        summary = summarize(trades, demo=True, day="" if week else end.date().isoformat(), period=period)
        caption = channel_copy.stats_edition(summary, language, edition=edition, help_line=False)
        render = channel_cards.render_day
    with TemporaryDirectory(prefix="mint-channel-example-") as directory:
        path = render(summary, Path(directory) / "example.png", language, pairs=PAIRS, sample=True)
        return path.read_bytes(), f"{LABEL[language]}\n\n{caption}"
