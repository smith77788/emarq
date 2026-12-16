"""Render result cards to PNG files: from the Broker API, from the bot DB, or a SAMPLE fixture.

    # look only (no credentials): fixture, every image stamped SAMPLE
    python -m bot.services.result_preview --sample --out previews/

    # one real account straight from the Broker API (GET /v1/broker/user/trades, is_demo=false)
    BINODEX_ACCESS_TOKEN=... python -m bot.services.result_preview --api --day 2026-12-16 --out previews/

    # what the channel would post, from the synced ``trades`` table (CHANNEL_RESULTS_BUIDS)
    python -m bot.services.result_preview --db --day 2026-12-16 --out previews/

    # add --posts: whole posts (card + caption + buttons) as Telegram would show them,
    # plus captions-<lang>.html with every caption text

Run from ``mint/`` (or with ``PYTHONPATH=mint``). The access token is read from the
environment only; it is never printed, written or logged. Real-account mode refuses any demo
row (``AccountMismatch``) and skips trades that are still pending.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from bot.services import channel_cards as cards
from bot.services.result_model import (KYIV, Summary, Trade, asset_of, last_series, summarize, trades_from_api)

# ─────────────────────────── SAMPLE fixture (look only) ───────────────────────────

SAMPLE_PAIRS: dict[int, dict[str, Any]] = {
    66: {"id": 66, "symbol": "EURUSD", "is_otc": True, "digits": 5},
    12: {"id": 12, "symbol": "USDJPY", "is_otc": False, "digits": 3},
    31: {"id": 31, "symbol": "AUDNZD", "is_otc": True, "digits": 5},
    40: {"id": 40, "symbol": "GBPUSD", "is_otc": False, "digits": 5},
}
_BASE_PRICE = {66: Decimal("1.07753"), 12: Decimal("155.214"), 31: Decimal("1.09412"), 40: Decimal("1.26845")}


def sample_trades(day: str, seed: int = 7) -> list[Trade]:
    """A fixed, plausible day of binary trades INCLUDING losses and a refund.

    It exists only to show the layout before credentials are configured; every card drawn
    from it is stamped SAMPLE. Results follow the binary rule: win = stake × payout / 100,
    loss = −stake, refund = 0.
    """
    rnd = random.Random(seed)
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=KYIV)
    plan = [  # (hh:mm, asset, action, stake, payout, outcome W/L/R, seconds)
        ("08:12", 12, "up", 150, 90, "W", 15), ("08:13", 12, "up", 150, 90, "L", 15),
        ("08:14", 12, "down", 150, 90, "W", 15), ("10:41", 40, "down", 200, 92, "W", 60),
        ("10:43", 40, "down", 200, 92, "L", 60), ("13:05", 66, "up", 100, 90, "R", 30),
        ("13:07", 66, "up", 250, 90, "W", 30), ("16:30", 40, "up", 200, 92, "W", 60),
        ("20:32", 31, "up", 300, 90, "L", 15), ("20:33", 31, "up", 300, 90, "W", 15),
        ("20:33", 31, "up", 300, 90, "W", 15), ("20:34", 31, "down", 300, 90, "W", 15),
        ("20:34", 31, "up", 300, 90, "W", 15),
    ]
    out: list[Trade] = []
    tid = 4521900
    last_close = None
    for hm, asset, action, stake, payout, res, dur in plan:
        h, m = map(int, hm.split(":"))
        op = start + timedelta(hours=h, minutes=m, seconds=rnd.randint(1, 40))
        if last_close and op <= last_close:          # one trade at a time, like the autotrader
            op = last_close + timedelta(seconds=rnd.randint(2, 6))
        last_close = op + timedelta(seconds=dur)
        amt = Decimal(stake)
        profit = (amt * payout / 100).quantize(Decimal("0.01")) if res == "W" else (-amt if res == "L" else Decimal(0))
        base = _BASE_PRICE[asset]
        tick = Decimal(1).scaleb(-SAMPLE_PAIRS[asset]["digits"])
        move = tick * rnd.randint(2, 40)
        went_up = (res == "W") == (action == "up") if res != "R" else None
        close_p = base if went_up is None else (base + move if went_up else base - move)
        tid += rnd.randint(3, 40)
        out.append(Trade(tid, asset, action, amt, profit, int(op.timestamp()),
                         int(op.timestamp()) + dur, base, close_p, False))
        _BASE_PRICE[asset] = close_p
    return out


# ─────────────────────────── real sources ───────────────────────────

def _day_bounds(day: str) -> tuple[int, int]:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=KYIV)
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


async def from_api(token: str, day: str) -> tuple[list[Trade], dict[int, dict[str, Any]]]:
    """Closed REAL-account trades of the token's user that closed on the Kyiv ``day``."""
    from bot.services.broker_api import BrokerApi
    since, until = _day_bounds(day)
    async with BrokerApi() as api:
        rows = await api.closed_trades_since(token, is_demo=False, since_ts=since)
        pairs = {int(p["id"]): p for p in await api.pairs_binary() if str(p.get("id", "")).isdigit()}
    trades = [t for t in trades_from_api(rows, demo=False) if since <= t.close_ts < until]
    return trades, pairs


async def from_db(day: str) -> tuple[list[Trade], dict[int, dict[str, Any]], bool]:
    from bot.services import channel_results as res
    buids = res.source_buids()
    if not buids:
        raise SystemExit("CHANNEL_RESULTS_BUIDS is empty: no account to read")
    since, until = _day_bounds(day)
    demo = res.source_demo()
    return await res.rows(buids, demo, since, until), await res.asset_names(), demo


# ─────────────────────────── render ───────────────────────────

def render_all(trades: list[Trade], day: str, out: Path, *, pairs: dict[int, dict[str, Any]] | None,
               lang: str, demo: bool = False, sample: bool = False, card_lang: str | None = None) -> list[Path]:
    if not trades:
        return []
    out.mkdir(parents=True, exist_ok=True)
    tag = "sample-" if sample else ""
    lang = card_lang or lang
    stats = summarize(trades, day=day, demo=demo)
    series = summarize(last_series(trades, trades[-1].close_ts), demo=demo)
    return [
        cards.render_series(series, out / f"{tag}series-{lang}.png", lang, pairs=pairs, sample=sample),
        cards.render_day(stats, out / f"{tag}statistics-{lang}.png", lang, pairs=pairs, sample=sample),
        cards.render_table(stats, out / f"{tag}trades-{lang}.png", lang, pairs=pairs, sample=sample),
    ]


SAMPLE_PROMO_TERMS = {
    "en": "[SAMPLE] The real terms from CHANNEL_PROMO_TERMS go here, word for word.",
    "ru": "[ОБРАЗЕЦ] Здесь будут реальные условия из CHANNEL_PROMO_TERMS, слово в слово.",
}


def render_posts(trades: list[Trade], day: str, out: Path, *, pairs: dict[int, dict[str, Any]] | None,
                 lang: str, demo: bool = False, sample: bool = False, card_lang: str = "en") -> list[Path]:
    """Whole posts as they would look in the channel, for comparing with the reference screenshots."""
    from bot.services import channel_copy as copy
    from bot.services.result_post_mock import Button, render_post
    cards_ = render_all(trades, day, out / "cards", pairs=pairs, lang=lang, demo=demo, sample=sample,
                        card_lang=card_lang)
    if not cards_:
        return []
    series_png, stats_png, table_png = cards_
    tag = "sample-" if sample else ""
    stats = summarize(trades, day=day, demo=demo)
    ser = summarize(last_series(trades, trades[-1].close_ts), demo=demo,
                    asset=asset_of(trades[-1].asset_id, pairs).label)
    have = {"demo", "deposit", "help", "bonus"}

    def btns(kind: str) -> list[Button]:
        return [Button(label, style) for _, label, style in copy.buttons_for(kind, lang, have)]
    promo = copy.Promo(code="PROMO50", percent=50, terms=SAMPLE_PROMO_TERMS[lang],
                       until=datetime.strptime(day, "%Y-%m-%d").date() + timedelta(days=2),
                       min_deposit=Decimal(20), max_bonus=Decimal(20000))
    links = copy.Links(website="https://example.com/", ios="https://example.com/ios",
                       android="https://example.com/android")
    posts = [
        ("series", series_png, copy.series_caption(ser, lang, cards.MAX_SERIES_CARDS)),
        ("daystats", stats_png, copy.stats_caption(stats, lang, help_line=True)),
        ("daytrades", table_png, copy.table_caption(stats, lang, cards.MAX_TABLE_ROWS)),
        ("promo", None, copy.promo_caption(promo, lang, links, "community")),
        ("promo-official", None, copy.promo_caption(promo, lang, links, "official")),
    ]
    paths = []
    log = [f"<h2>Captions ({lang}){' — SAMPLE data' if sample else ''}</h2>"]
    for name, png, caption in posts:
        kind = "promo" if name.startswith("promo") else name
        paths.append(render_post(png, caption, btns(kind), out / f"{tag}post-{name}-{lang}.png",
                                 channel="MINT · preview" + (" · SAMPLE" if sample else "")))
        log.append(f"<h3>{name}</h3><pre>{caption.replace('&', '&amp;').replace('<', '&lt;')}</pre>")
        sent = copy.premium(caption)   # what Telegram gets: Binodex premium emoji, glyph as fallback
        log.append(f"<h4>{name}, as sent (premium emoji)</h4><pre>{sent.replace('&', '&amp;').replace('<', '&lt;')}</pre>")
    (out / f"{tag}captions-{lang}.html").write_text("\n".join(log), encoding="utf-8")
    return paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sample", action="store_true", help="fixture, stamped SAMPLE")
    src.add_argument("--api", action="store_true", help="Broker API, token from $BINODEX_ACCESS_TOKEN")
    src.add_argument("--db", action="store_true", help="synced trades table, CHANNEL_RESULTS_BUIDS")
    ap.add_argument("--day", default=(datetime.now(KYIV) - timedelta(days=1)).strftime("%Y-%m-%d"),
                    help="Kyiv day YYYY-MM-DD (default: yesterday)")
    ap.add_argument("--lang", default="en", choices=("en", "ru"))
    ap.add_argument("--out", default="previews")
    ap.add_argument("--posts", action="store_true", help="also draw whole posts (card + caption + buttons)")
    ap.add_argument("--card-lang", default=None, choices=("en", "ru"),
                    help="language of the cards themselves (default: --lang; with --posts: en, like the platform)")
    a = ap.parse_args(argv)
    out = Path(a.out)
    demo = False
    if a.sample:
        trades, pairs = sample_trades(a.day), SAMPLE_PAIRS
    elif a.api:
        token = os.environ.get("BINODEX_ACCESS_TOKEN", "").strip()
        if not token:
            print("BINODEX_ACCESS_TOKEN is not set", file=sys.stderr)
            return 2
        trades, pairs = asyncio.run(from_api(token, a.day))
    else:
        trades, pairs, demo = asyncio.run(from_db(a.day))
    if a.posts:
        paths = render_posts(trades, a.day, out, pairs=pairs, lang=a.lang, demo=demo, sample=a.sample,
                             card_lang=a.card_lang or "en")
    else:
        paths = render_all(trades, a.day, out, pairs=pairs, lang=a.lang, demo=demo, sample=a.sample,
                           card_lang=a.card_lang)
    if not paths:
        print(f"no closed trades on {a.day}: nothing to draw")
        return 1
    for p in paths:
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
