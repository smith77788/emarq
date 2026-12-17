"""Binodex cards in Profit Studio: the same real-account images and captions as the channel posts.

Source is the channel's account(s) from CHANNEL_RESULTS_BUIDS — the ``trades`` table that
trade_sync fills from the Binodex Broker API (real account only, see channel_results). Nothing is
entered by hand: if the account has no trades for the chosen period, nothing is built and the
owner sees why (no login on that account, token expired, no trades that day).

``sample=True`` draws the clearly stamped layout fixture (red «ОБРАЗЕЦ» bar + watermark) for a
look at the design before real trades exist; such drafts go only to the owner's own chat.
"""
from __future__ import annotations

import asyncio
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from bot.services import channel_results as results

KINDS = {
    "series": "Серия сделок · Trade History",
    "today": "Статистика за сегодня",
    "daystats": "Статистика за вчера",
    "daytrades": "Все сделки за вчера · таблица",
    "weekstats": "Статистика за прошлую неделю",
}
NOTHING = {
    "series": "За последние сутки на реальном счёте нет серии сделок.",
    "today": "Сегодня на реальном счёте ещё нет закрытых сделок.",
    "daystats": "Вчера на реальном счёте не было сделок.",
    "daytrades": "Вчера на реальном счёте не было сделок.",
    "weekstats": "На прошлой неделе на реальном счёте не было сделок.",
}
PREFIX = "binodex"


def mode_of(kind: str, lang: str, sample: bool) -> str:
    """Draft ``mode`` column: binodex:<kind>:<lang>[:sample]."""
    return ":".join([PREFIX, kind, lang] + (["sample"] if sample else []))


def parse_mode(mode: str | None) -> tuple[str, str, bool] | None:
    parts = str(mode or "").split(":")
    if len(parts) < 3 or parts[0] != PREFIX or parts[1] not in KINDS or parts[2] not in ("ru", "en"):
        return None
    return parts[1], parts[2], parts[3:] == ["sample"]


def is_sample(mode: str | None) -> bool:
    p = parse_mode(mode)
    return bool(p and p[2])


async def status() -> list[str]:
    """Human lines on the source account(s): is trade_sync able to read new trades right now."""
    if not results.source_buids():
        return ["Счёт-источник не задан: впиши Binodex ID реального счёта в CHANNEL_RESULTS_BUIDS."]
    from bot.services.channel_posts import _source_lines
    return await _source_lines(time.time())


def _sample(kind: str, lang: str, now: float):
    from bot.services.result_model import last_series, summarize
    from bot.services.result_preview import SAMPLE_PAIRS, sample_trades
    day = (datetime.fromtimestamp(now, results.KYIV) - timedelta(days=0 if kind in ("series", "today") else 1))
    trades = sample_trades(day.strftime("%Y-%m-%d"))
    if kind == "series":
        ser = last_series(trades, trades[-1].close_ts, 10 ** 9)
        return summarize(ser, demo=False, asset=results.pretty(ser[0].asset_id, SAMPLE_PAIRS)), SAMPLE_PAIRS
    if kind == "weekstats":
        return summarize(trades, demo=False, period=results._week_label(day - timedelta(days=6), day, lang)), SAMPLE_PAIRS
    return summarize(trades, demo=False, day=day.strftime("%Y-%m-%d")), SAMPLE_PAIRS


async def _summary(kind: str, now: float):
    if kind == "series":
        return await results.series(now)
    if kind == "weekstats":
        return await results.week_stats(now)
    return await results.day_stats(now, days_ago=0 if kind == "today" else 1)


async def build(kind: str, lang: str, sample: bool = False, now: float | None = None) -> tuple[bytes, str]:
    """(PNG bytes, caption in Telegram HTML with ordinary emoji). ValueError → message for the owner."""
    from bot.services import channel_cards, channel_posts
    if kind not in KINDS or lang not in ("ru", "en"):
        raise ValueError("Выбери вид карточки и язык.")
    now = time.time() if now is None else now
    if sample:
        s, pairs = _sample(kind, lang, now)
    else:
        if not results.source_buids():
            raise ValueError((await status())[0])
        s = await _summary(kind, now)
        if s is None:
            raise ValueError(" ".join([NOTHING[kind], *await status()]))
        ids = sorted({t.asset_id for t in s.trades if t.asset_id is not None})
        pairs = await results.asset_names(ids)
    card_lang = channel_posts.card_lang()
    help_line = bool(channel_posts._help_url())
    with tempfile.TemporaryDirectory(prefix="mint-studio-") as tmp:
        out = Path(tmp) / "card.png"
        if kind == "series":
            await asyncio.to_thread(channel_cards.render_series, s, out, card_lang, pairs=pairs, sample=sample)
            caption = results.series_caption(s, lang)
        elif kind == "daytrades":
            await asyncio.to_thread(channel_cards.render_table, s, out, card_lang, pairs=pairs, sample=sample)
            caption = results.table_caption(s, lang)
        else:
            await asyncio.to_thread(channel_cards.render_day, s, out, card_lang, pairs=pairs, sample=sample)
            caption = (results.week_caption if kind == "weekstats" else results.day_caption)(s, lang, help_line)
        png = out.read_bytes()
    if sample:
        mark = "ОБРАЗЕЦ · не настоящие сделки" if lang == "ru" else "SAMPLE · not real trades"
        caption = f"<b>{mark}</b>\n\n{caption}"
    return png, caption


def keyboard(kind: str, lang: str, premium: bool):
    """The channel post's buttons (deposit / demo / help …) with Binodex premium icons."""
    from bot.services import channel_posts
    return channel_posts.keyboard({"today": "daystats"}.get(kind, kind), lang, premium)
