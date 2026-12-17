"""Binodex cards in Profit Studio: the same images and captions as the channel posts.

Source is the channel's account(s) from CHANNEL_RESULTS_BUIDS — the ``trades`` table that
trade_sync fills from the Binodex Broker API, real or demo trades. Nothing is entered by hand:
if the account has no trades for the chosen period, nothing is built and the owner sees why
(no login on that account, token expired, no trades that day).

Demo cards use the identical layout with the account switch on «Demo Account», exactly as the
Binodex interface shows a demo account, plus «demo account, virtual money» in the caption. That
mark is part of the card and of the fixed caption: the owner's own text can't remove it.

``sample=True`` draws the clearly stamped layout fixture (compact «ОБРАЗЕЦ» header) for a
look at the design before real trades exist; such drafts go only to the owner's own chat.
"""
from __future__ import annotations

import asyncio
import re
from decimal import Decimal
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
    "series": "За последние сутки на {acc} счёте нет серии сделок.",
    "today": "Сегодня на {acc} счёте ещё нет закрытых сделок.",
    "daystats": "Вчера на {acc} счёте не было сделок.",
    "daytrades": "Вчера на {acc} счёте не было сделок.",
    "weekstats": "На прошлой неделе на {acc} счёте не было сделок.",
}
PREFIX = "binodex"


def mode_of(kind: str, lang: str, sample: bool, demo: bool = False, style: str = "desk") -> str:
    """Draft ``mode`` column: binodex:<kind>:<lang>[:demo][:sample][:app]."""
    return ":".join([PREFIX, kind, lang] + (["demo"] if demo else []) + (["sample"] if sample else [])
                    + (["app"] if style == "app" else []))


def parse_mode(mode: str | None) -> tuple[str, str, bool, bool] | None:
    """(kind, lang, sample, demo) or None for any other draft."""
    parts = str(mode or "").split(":")
    if len(parts) < 3 or parts[0] != PREFIX or parts[1] not in KINDS or parts[2] not in ("ru", "en"):
        return None
    flags = parts[3:]
    if any(f not in ("demo", "sample", "app") for f in flags):
        return None
    return parts[1], parts[2], "sample" in flags, "demo" in flags


def is_sample(mode: str | None) -> bool:
    p = parse_mode(mode)
    return bool(p and p[2])


async def status() -> list[str]:
    """Human lines on the source account(s): is trade_sync able to read new trades right now."""
    if not results.source_buids():
        return ["Счёт-источник не задан: впиши Binodex ID реального счёта в CHANNEL_RESULTS_BUIDS."]
    from bot.services.channel_posts import _source_lines
    return await _source_lines(time.time())


def _sample(kind: str, lang: str, now: float, demo: bool = False):
    from bot.services.result_model import last_series, summarize
    from bot.services.result_preview import SAMPLE_PAIRS, sample_trades
    day = (datetime.fromtimestamp(now, results.KYIV) - timedelta(days=0 if kind in ("series", "today") else 1))
    trades = sample_trades(day.strftime("%Y-%m-%d"))
    if demo:
        from dataclasses import replace
        trades = [replace(t, is_demo=True) for t in trades]
    if kind == "series":
        ser = last_series(trades, trades[-1].close_ts, 10 ** 9)
        return summarize(ser, demo=demo, asset=results.pretty(ser[0].asset_id, SAMPLE_PAIRS)), SAMPLE_PAIRS
    if kind == "weekstats":
        return summarize(trades, demo=demo, period=results._week_label(day - timedelta(days=6), day, lang)), SAMPLE_PAIRS
    return summarize(trades, demo=demo, day=day.strftime("%Y-%m-%d")), SAMPLE_PAIRS


def manual_summary(kind: str, lang: str, raw: str, demo: bool = False):
    """Explicit hypothetical inputs; no invented timestamps, prices or broker lookups."""
    from bot.services.result_model import Trade, summarize

    if not isinstance(raw, str) or len(raw) > 3000:
        raise ValueError("Слишком длинный список.")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not 1 <= len(lines) <= 8:
        raise ValueError("Введи от 1 до 8 строк.")
    pairs = {}
    trades = []
    for i, line in enumerate(lines, 1):
        fields = [v.strip() for v in line.split("|")]
        if len(fields) != 6:
            raise ValueError(f"Строка {i}: пара | ставка | результат | up/down | время закрытия | секунды.")
        pair, stake, profit, action, closed, duration = fields
        m = re.fullmatch(r"([A-Z]{3})/([A-Z]{3})( OTC)?", pair.upper())
        if not m or m[1] == m[2] or action.lower() not in ("up", "down"):
            raise ValueError(f"Строка {i}: проверь пару и направление.")
        if not re.fullmatch(r"\d{1,7}(?:\.\d{1,2})?", stake) or not re.fullmatch(r"[+-]?\d{1,7}(?:\.\d{1,2})?", profit):
            raise ValueError(f"Строка {i}: суммы в USD, не более двух знаков после точки.")
        amount, net = Decimal(stake), Decimal(profit)
        if amount <= 0 or not -amount <= net <= amount:
            raise ValueError(f"Строка {i}: ставка должна быть положительной, результат в пределах ставки.")
        if not re.fullmatch(r"\d{1,5}", duration) or not 1 <= int(duration) <= 86400:
            raise ValueError(f"Строка {i}: длительность от 1 до 86400 секунд.")
        try:
            dt = datetime.strptime(closed, "%Y-%m-%d %H:%M:%S").replace(tzinfo=results.KYIV)
        except ValueError as exc:
            raise ValueError(f"Строка {i}: дата ГГГГ-ММ-ДД ЧЧ:ММ:СС (Киев).") from exc
        aid = next((key for key, v in pairs.items() if v["symbol"] == m[1]+m[2] and v["is_otc"] == bool(m[3])), i)
        pairs[aid] = {"id": aid, "symbol": m[1]+m[2], "is_otc": bool(m[3])}
        end = int(dt.timestamp())
        trades.append(Trade(i, aid, action.lower(), amount, net, end-int(duration), end, is_demo=demo))
    trades.sort(key=lambda t: (t.close_ts, t.id))
    first = datetime.fromtimestamp(trades[0].close_ts, results.KYIV)
    last = datetime.fromtimestamp(trades[-1].close_ts, results.KYIV)
    if kind == "series" and len(pairs) != 1:
        raise ValueError("Для серии выбери одну пару; для разных пар используй таблицу.")
    if kind in ("today", "daystats", "daytrades") and first.date() != last.date():
        raise ValueError("Для дневного отчёта выбери один календарный день.")
    if kind == "weekstats" and (last.date()-first.date()).days > 6:
        raise ValueError("Для недельного отчёта выбери период до семи дней.")
    kw = {"demo": demo}
    if kind == "series":
        kw["asset"] = results.pretty(trades[0].asset_id, pairs)
    elif kind == "weekstats":
        kw["period"] = results._week_label(first, last, lang)
    else:
        kw["day"] = last.strftime("%Y-%m-%d")
    return summarize(trades, **kw), pairs


async def _summary(kind: str, now: float, demo: bool = False):
    if kind == "series":
        return await results.series(now, demo=demo)
    if kind == "weekstats":
        return await results.week_stats(now, demo=demo)
    return await results.day_stats(now, days_ago=0 if kind == "today" else 1, demo=demo)


async def build(kind: str, lang: str, sample: bool = False, now: float | None = None,
                demo: bool = False, style: str | None = None, manual: str = "") -> tuple[bytes, str]:
    """(PNG bytes, caption in Telegram HTML with ordinary emoji). ValueError → message for the owner.

    ``style``: desk (Broker Desk terminal) / app (binodex.app screens); None → CHANNEL_CARDS_STYLE."""
    from bot.services import channel_posts
    channel_cards = results.cards(style)
    if kind not in KINDS or lang not in ("ru", "en"):
        raise ValueError("Выбери вид карточки и язык.")
    now = time.time() if now is None else now
    if manual and not sample:
        raise ValueError("Ручные данные доступны только в тестовом предпросмотре.")
    if sample:
        s, pairs = manual_summary(kind, lang, manual, demo) if manual else _sample(kind, lang, now, demo)
    else:
        if not results.source_buids():
            raise ValueError((await status())[0])
        s = await _summary(kind, now, demo)
        if s is None:
            acc = "демо" if demo else "реальном"
            raise ValueError(" ".join([NOTHING[kind].format(acc=acc), *await status()]))
        ids = sorted({t.asset_id for t in s.trades if t.asset_id is not None})
        pairs = await results.asset_names(ids)
    card_lang = lang if manual else channel_posts.card_lang()
    help_line = bool(channel_posts._help_url())
    with tempfile.TemporaryDirectory(prefix="mint-studio-") as tmp:
        out = Path(tmp) / "card.png"
        if kind == "series":
            await asyncio.to_thread(channel_cards.render_series, s, out, card_lang, pairs=pairs, sample=sample)
            caption = results.series_caption(s, lang, style)
        elif kind == "daytrades":
            await asyncio.to_thread(channel_cards.render_table, s, out, card_lang, pairs=pairs, sample=sample)
            caption = results.table_caption(s, lang, style)
        else:
            await asyncio.to_thread(channel_cards.render_day, s, out, card_lang, pairs=pairs, sample=sample)
            caption = (results.week_caption if kind == "weekstats" else results.day_caption)(s, lang, help_line)
        png = out.read_bytes()
    if manual:
        caption = (f"Ручной сценарий: {s.n} позиций, итог {s.net:+,.2f} USD. Не реальные сделки." if lang == "ru" else
                   f"Manual scenario: {s.n} entries, net {s.net:+,.2f} USD. Not actual trades.")
    if sample:
        mark = "ОБРАЗЕЦ · не настоящие сделки" if lang == "ru" else "SAMPLE · not real trades"
        caption = f"<b>{mark}</b>\n\n{caption}"
    return png, caption


def keyboard(kind: str, lang: str, premium: bool):
    """The channel post's buttons (deposit / demo / help …) with Binodex premium icons."""
    from bot.services import channel_posts
    return channel_posts.keyboard({"today": "daystats"}.get(kind, kind), lang, premium)
