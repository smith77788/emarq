"""Binodex cards in Profit Studio: the same images and captions as the channel posts.

Source is the channel's account(s) from CHANNEL_RESULTS_BUIDS — the ``trades`` table that
trade_sync fills from the Binodex Broker API, real or demo trades. Nothing is entered by hand:
if the account has no trades for the chosen period, nothing is built and the owner sees why
(no login on that account, token expired, no trades that day).

Demo cards use the identical layout with the account switch on «Demo Account», exactly as the
Binodex interface shows a demo account, with a big «Demo Account» badge. The mark is part of the
image, so the caption has no demo wording (Broker Desk style: one short «Демо-счёт.» line).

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
from bot.services.result_model import summarize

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


def mode_of(kind: str, lang: str, sample: bool, demo: bool = False, style: str = "app") -> str:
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
    from bot.services.result_model import last_series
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


RANGES = {"today": "Сегодня", "yesterday": "Вчера", "week": "7 дней", "period": "Период"}
MAX_PICK = 200
MAX_PERIOD_DAYS = 92


def _window(kind: str, now: float) -> tuple[int, int]:
    """The close-time window the channel post of ``kind`` reads (for the «nothing there» hint)."""
    today = datetime.fromtimestamp(now, results.KYIV)
    if kind == "series":
        return int(now) - results.SERIES_LOOKBACK_S - 6 * 3600, int(now) + 1
    if kind == "weekstats":
        monday = today - timedelta(days=today.weekday() + 7)
        return results.kyiv_day_bounds(monday)[0], results.kyiv_day_bounds(monday + timedelta(days=6))[1]
    return results.kyiv_day_bounds(today - timedelta(days=0 if kind == "today" else 1))


def range_bounds(rng: str, now: float, date_from: str | None = None,
                 date_to: str | None = None) -> tuple[int, int]:
    """[since, until) in unix seconds for the trade list: Kyiv calendar days, ``period`` inclusive."""
    today = datetime.fromtimestamp(now, results.KYIV)
    if rng == "today":
        return results.kyiv_day_bounds(today)
    if rng == "yesterday":
        return results.kyiv_day_bounds(today - timedelta(days=1))
    if rng == "week":
        return results.kyiv_day_bounds(today - timedelta(days=6))[0], results.kyiv_day_bounds(today)[1]
    if rng == "period":
        try:
            a = datetime.strptime(str(date_from or ""), "%Y-%m-%d").replace(tzinfo=results.KYIV)
            b = datetime.strptime(str(date_to or date_from or ""), "%Y-%m-%d").replace(tzinfo=results.KYIV)
        except ValueError:
            raise ValueError("Укажи даты периода: с какого и по какой день.") from None
        if b < a:
            a, b = b, a
        if (b - a).days >= MAX_PERIOD_DAYS:
            raise ValueError(f"Период не длиннее {MAX_PERIOD_DAYS} дней.")
        return results.kyiv_day_bounds(a)[0], results.kyiv_day_bounds(b)[1]
    raise ValueError("Выбери диапазон сделок.")


async def trade_list(demo: bool, rng: str, now: float | None = None, date_from: str | None = None,
                     date_to: str | None = None) -> dict:
    """Profit Studio's list of the source account's closed trades (one account kind), newest first.

    Every figure is the stored Broker API value as text (Decimal → $ string): nothing is rounded
    into a different number and nothing is added."""
    from bot.services.result_model import usd
    if not results.source_buids():
        raise ValueError((await status())[0])
    now = time.time() if now is None else now
    since, until = range_bounds(rng, now, date_from, date_to)
    trades = await results.recent(demo, since, until, limit=MAX_PICK + 1)
    more = len(trades) > MAX_PICK
    trades = trades[:MAX_PICK]
    pairs = await results.asset_names(sorted({t.asset_id for t in trades if t.asset_id is not None}))
    items = [{"id": str(t.id),
              "time": datetime.fromtimestamp(t.close_ts, results.KYIV).strftime("%d.%m %H:%M:%S"),
              "day": datetime.fromtimestamp(t.close_ts, results.KYIV).strftime("%Y-%m-%d"),
              "pair": results.pretty(t.asset_id, pairs),
              "side": "up" if t.action in ("up", "call", "buy") else "down",
              "amount": usd(t.amount),
              "profit": usd(t.profit, sign=True),
              "result": "win" if t.win else "loss" if t.loss else "refund"} for t in trades]
    out: dict = {"items": items, "more": more, "demo": demo}
    if not items:
        acc = "демо" if demo else "реальном"
        other = await results.kind_count(not demo, since, until)
        hint = (f" На {'реальном' if demo else 'демо'} счёте за это время сделок: {other} — "
                f"проверь переключатель «Счёт».") if other else ""
        out["empty"] = f"На {acc} счёте за выбранные дни закрытых сделок нет.{hint} " + " ".join(await status())
    return out


def _span_label(trades, lang: str) -> tuple[str, str]:
    """(day, period) for a picked set: one Kyiv day → day; several → «15–17 дек» / «Dec 15–17»."""
    a = datetime.fromtimestamp(trades[0].close_ts, results.KYIV)
    b = datetime.fromtimestamp(trades[-1].close_ts, results.KYIV)
    if a.date() == b.date():
        return a.strftime("%Y-%m-%d"), ""
    return "", results._week_label(a, b, lang)


def _asset_label(trades, pairs: dict) -> str:
    names = list(dict.fromkeys(results.pretty(t.asset_id, pairs) for t in trades))
    return ", ".join(names[:3]) + ("…" if len(names) > 3 else "")


async def _picked(kind: str, lang: str, ids: list, demo: bool):
    """Summary of EXACTLY the ticked trades of the chosen account kind (no other trade is added)."""
    if not isinstance(ids, (list, tuple)):
        raise ValueError("Не понял, какие сделки выбраны — обнови список.")
    try:
        want = list(dict.fromkeys(int(str(i)) for i in ids))
    except (TypeError, ValueError):
        raise ValueError("Не понял, какие сделки выбраны — обнови список.") from None
    if not want or len(want) > MAX_PICK:
        raise ValueError(f"Выбери от 1 до {MAX_PICK} сделок.")
    if not results.source_buids():
        raise ValueError((await status())[0])
    trades = await results.picked(want, demo)
    if len(trades) != len(want):
        acc = "демо" if demo else "реальном"
        raise ValueError(f"Часть выбранных сделок не найдена на {acc} счёте источника — обнови список сделок.")
    ids_ = sorted({t.asset_id for t in trades if t.asset_id is not None})
    pairs = await results.asset_names(ids_)
    day, period = _span_label(trades, lang)
    if kind == "series":
        return summarize(trades, demo=demo, asset=_asset_label(trades, pairs)), pairs
    return summarize(trades, demo=demo, day=day, period=period), pairs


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
                demo: bool = False, style: str | None = None,
                trade_ids: list | None = None, manual: str = "") -> tuple[bytes, str]:
    """(PNG bytes, caption in Telegram HTML with ordinary emoji). ValueError → message for the owner.

    ``style``: desk (Broker Desk terminal) / app (binodex.app screens); None → CHANNEL_CARDS_STYLE.
    ``trade_ids``: the trades the owner ticked in Profit Studio — the card and caption are built
    from exactly those (all must belong to the source account and the chosen account kind)."""
    from bot.services import channel_posts
    channel_cards = results.cards(style)
    if kind not in KINDS or lang not in ("ru", "en"):
        raise ValueError("Выбери вид карточки и язык.")
    now = time.time() if now is None else now
    if manual and not sample:
        raise ValueError("Ручные данные доступны только в тестовом предпросмотре.")
    if sample:
        s, pairs = manual_summary(kind, lang, manual, demo) if manual else _sample(kind, lang, now, demo)
    elif trade_ids is not None:
        s, pairs = await _picked(kind, lang, trade_ids, demo)
    else:
        if not results.source_buids():
            raise ValueError((await status())[0])
        s = await _summary(kind, now, demo)
        if s is None:
            raise ValueError(await _nothing(kind, now, demo))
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
            weekly = kind == "weekstats" and not trade_ids     # picked trades: «за 15–17 дек», not «за неделю»
            caption = (results.week_caption if weekly else results.day_caption)(s, lang, help_line, style)
        png = out.read_bytes()
    if trade_ids is not None and not sample:
        caption = await _picked_note(caption, s.trades, lang)
    if manual:
        caption = (f"Ручной сценарий: {s.n} позиций, итог {s.net:+,.2f} USD. Не реальные сделки." if lang == "ru" else
                   f"Manual scenario: {s.n} entries, net {s.net:+,.2f} USD. Not actual trades.")
    if sample:
        caption = f"<b>{SAMPLE_MARK['ru' if lang == 'ru' else 'en']}</b>\n\n{caption}"
    return png, caption


SAMPLE_MARK = {"ru": "ОБРАЗЕЦ · не настоящие сделки", "en": "SAMPLE · not real trades"}


async def build_variants(kind: str, lang: str, sample: bool = False, now: float | None = None,
                         demo: bool = False, style: str | None = None, trade_ids: list | None = None,
                         n: int = 3, keep_base: bool = True, avoid: tuple[str, ...] = (),
                         manual: str = "") -> tuple[bytes, list[str]]:
    """``build`` + up to ``n`` caption wordings (hook and call to try the bot change, the figures don't).
    A sample keeps its «ОБРАЗЕЦ» line on top of every variant. A manual scenario keeps its one
    fixed «не реальные сделки» caption: no other wording is offered for it."""
    from bot.services import caption_variants
    png, caption = await build(kind, lang, sample, now=now, demo=demo, style=style, trade_ids=trade_ids,
                               manual=manual)
    if manual:
        return png, [caption]
    head = f"<b>{SAMPLE_MARK['ru' if lang == 'ru' else 'en']}</b>\n\n" if sample else ""
    base = caption[len(head):] if head and caption.startswith(head) else caption
    bare_avoid = tuple(a[len(head):] if head and a.startswith(head) else a for a in avoid)
    texts = await caption_variants.variants(base, kind, lang, n, keep_base=keep_base, avoid=bare_avoid)
    return png, [head + t for t in texts]


async def _picked_note(caption: str, trades, lang: str) -> str:
    """A hand-picked set that leaves out other trades of those days says so in the caption
    («выбрано 3 из 12 сделок за 17 декабря»), so a chosen subset never reads as the whole day."""
    from bot.services.channel_copy import RISK, day_label
    a = datetime.fromtimestamp(trades[0].close_ts, results.KYIV)
    b = datetime.fromtimestamp(trades[-1].close_ts, results.KYIV)
    since, until = results.kyiv_day_bounds(a)[0], results.kyiv_day_bounds(b)[1]
    total = await results.kind_count(trades[0].is_demo, since, until)
    if total <= len(trades):
        return caption
    when = day_label(a.date(), lang) if a.date() == b.date() else results._week_label(a, b, lang)
    note = (f"На картинке выбранные сделки: {len(trades)} из {total} за {when}." if lang == "ru"
            else f"Selected trades: {len(trades)} of {total} for {when}.")
    risk = RISK["ru" if lang == "ru" else "en"]
    if risk in caption:
        return caption.replace(risk, f"{note}\n\n{risk}", 1)
    return f"{caption}\n\n{note}"


async def _nothing(kind: str, now: float, demo: bool) -> str:
    """Why no card: no trades of this account kind in the post's window; if the OTHER kind has
    trades there, say so (the usual cause: the «Счёт» switch is on the other account)."""
    acc = "демо" if demo else "реальном"
    since, until = _window(kind, now)
    other = await results.kind_count(not demo, since, until)
    hint = (f"Зато на {'реальном' if demo else 'демо'} счёте за это время сделок: {other} — "
            "проверь переключатель «Счёт» или выбери сделки списком.") if other else \
        "Выбери сделки списком «Сделки счёта» за другой день."
    return " ".join([NOTHING[kind].format(acc=acc), hint, *await status()])


def keyboard(kind: str, lang: str, premium: bool):
    """The channel post's buttons (deposit / demo / help …) with Binodex premium icons."""
    from bot.services import channel_posts
    return channel_posts.keyboard({"today": "daystats"}.get(kind, kind), lang, premium)
