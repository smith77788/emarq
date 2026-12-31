"""Repeatable training scenarios for editorial posts, independent of broker accounts."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from bot.services import channel_cards, channel_copy
from bot.services.result_model import KYIV, Trade, asset_of, dec, summarize

PAIRS = dict(enumerate((
    {"symbol": "EURUSD", "digits": 5},
    {"symbol": "EURCAD", "digits": 5},
    {"symbol": "GBPAUD", "digits": 5},
    {"symbol": "USDCHF", "digits": 5},
    {"symbol": "AUDNZD", "digits": 5},
    {"symbol": "CADJPY", "digits": 3},
    {"symbol": "CHFJPY", "digits": 3, "is_otc": True},
), 1))


def _daily_trades(day: date) -> list[Trade]:
    # Keep this seed independent of publication kind, language, and edition. A closed
    # day must reproduce the same journal when a later report includes it again.
    rng = Random(f"mint:editorial-ledger:v1:{day.isoformat()}")
    asset_id = rng.choice(tuple(PAIRS))
    count = rng.randint(3, 6)
    amount = Decimal(rng.choice((60, 100, 120, 150, 200, 250)))
    direction = rng.choice(("up", "down"))
    duration = rng.choice((15, 30))
    payout = rng.choice((82, 88, 90, 92, 95))
    refund_count = rng.choice((0, 0, 0, 1))
    decided = count - refund_count
    # Require wins * payout > losses * 100 so each closed series grows the
    # simulated balance. Choose and shuffle outcomes before computing any totals.
    max_losses = (decided * payout - 1) // (100 + payout)
    losses = rng.randint(0, max_losses)
    win = dec(amount * payout / 100)
    outcomes = [win] * (decided - losses) + [-amount] * losses + [Decimal(0)] * refund_count
    rng.shuffle(outcomes)
    gap = duration + rng.randint(2, 9)
    end_ts = int(datetime.combine(day, time(8, 59), KYIV).timestamp()) - rng.randint(10, 55)
    first_close = end_ts - (count - 1) * gap
    trades = []
    for i, profit in enumerate(outcomes):
        close = first_close + i * gap
        trades.append(Trade(close, asset_id, direction, amount, profit, close - duration, close, is_demo=True))
    return trades


def make(kind, at, edition, language):
    day = at.astimezone(KYIV).date()
    series = kind == "series"
    week = kind == "weekstats"
    finished_day = day - timedelta(days=1)
    if series:
        trades = _daily_trades(day)
        if trades[-1].close_ts > at.timestamp():
            day = finished_day
            trades = _daily_trades(day)
        asset = asset_of(trades[0].asset_id, PAIRS).label
        summary = summarize(trades, asset=asset, demo=True)
        caption = channel_copy.series_edition(summary, language, channel_cards.MAX_SERIES_CARDS,
                                              edition=edition, include_footer=False)
        caption = f"{caption}\n{channel_copy.day_label(day, language)}"
    else:
        span_days = 7 if week else 1
        start_day = day - timedelta(days=span_days)
        trades = [trade for offset in range(span_days) for trade in _daily_trades(start_day + timedelta(days=offset))]
        period = f"{start_day:%d.%m}–{finished_day:%d.%m}" if week else ""
        summary = summarize(trades, demo=True, day="" if week else finished_day.isoformat(), period=period)
        caption = channel_copy.stats_edition(summary, language, edition=edition, help_line=False, include_footer=False)
    with TemporaryDirectory(prefix="mint-channel-example-") as directory:
        path = Path(directory) / "example.png"
        if series:
            channel_cards.render_series(summary, path, language, pairs=PAIRS, editorial=True)
        else:
            channel_cards.render_day(summary, path, language, now=at, editorial=True,
                                     chart_period=(start_day, finished_day))
        return path.read_bytes(), caption
