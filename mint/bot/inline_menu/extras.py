"""Inline cards beyond pairs (upgrades 13–25): movers, sessions, league tables, personal
cards, payout calculator, digest, help and popularity. Real data only."""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton

from bot.inline_menu import quotes, store
from bot.inline_menu.texts import raw, tr

KYIV = ZoneInfo("Europe/Kyiv")
MOVERS_POOL = 12          # pairs checked for movers / the digest (best payouts first)
CENT = Decimal("0.01")

# Main sessions in local exchange time, Monday–Friday.
SESSIONS = (("sydney", "Australia/Sydney", 7, 16), ("tokyo", "Asia/Tokyo", 9, 18),
            ("london", "Europe/London", 8, 17), ("newyork", "America/New_York", 8, 17))

CALC_RE = re.compile(r"^\s*\$?\s*(\d{1,7}(?:[.,]\d{1,2})?)\s*\$?\s*(?:(\d{1,3})\s*%?)?\s*$")


def _medal(i: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"{i}.")


# ─────────────────────────── 21. payout calculator ───────────────────────────

def parse_calc(query: str) -> tuple[Decimal, int | None] | None:
    m = CALC_RE.match(query or "")
    if not m:
        return None
    try:
        stake = Decimal(m.group(1).replace(",", "."))
    except InvalidOperation:
        return None
    payout = int(m.group(2)) if m.group(2) else None
    if stake <= 0 or (payout is not None and not 1 <= payout <= 100):
        return None
    return stake, payout


def calc(stake: Decimal, payout: int) -> dict[str, str]:
    """Binary-option payout math in Decimal: profit on a right call, loss on a wrong one,
    and the share of right calls needed to break even (stake / (stake + profit))."""
    stake = stake.quantize(CENT, ROUND_HALF_UP)
    win = (stake * Decimal(payout) / 100).quantize(CENT, ROUND_HALF_UP)
    be = (Decimal(100) * 100 / (100 + Decimal(payout))).quantize(CENT, ROUND_HALF_UP)
    return {"stake": f"{stake}", "win": f"{win}", "back": f"{stake + win}", "be": f"{be}"}


def calc_card(x, stake: Decimal, payout: int):
    from bot.inline_menu.menu import _kb, card
    v = calc(stake, payout)
    return card(f"x:calc:{v['stake']}:{payout}", tr("calc_t", x.lang, stake=v["stake"], payout=payout),
                tr("calc_d", x.lang, win=v["win"], stake=v["stake"]),
                tr("calc_card", x.lang, payout=payout, **v),
                _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))


# ─────────────────────────── 13. movers ───────────────────────────

async def movers(pairs: list[dict[str, Any]]) -> list[tuple[dict, dict]]:
    """(pair, snapshot) for the best-payout pairs, sorted by the hour's change, rising first."""
    pool = pairs[:MOVERS_POOL]
    snaps = await quotes.snapshots([str(p["id"]) for p in pool], "1m")
    out = [(p, snaps[str(p["id"])]) for p in pool if str(p["id"]) in snaps and snaps[str(p["id"])]["change"] is not None]
    return sorted(out, key=lambda ps: ps[1]["change"], reverse=True)


def _move_line(p: dict, s: dict) -> str:
    from bot.inline_menu.menu import pretty
    ch = s["change"]
    return f"• {pretty(p)} · {s['last']} ({'+' if ch >= 0 else ''}{ch}%)"


async def mover_cards(x, pairs: list[dict[str, Any]], rising: bool) -> list:
    from bot.inline_menu.menu import _kb, card, pair_card
    ranked = await movers(pairs)
    picked = [ps for ps in ranked if (ps[1]["change"] > 0 if rising else ps[1]["change"] < 0)]
    if not rising:
        picked.reverse()
    if not picked:
        return []
    label = tr("mv_up" if rising else "mv_down", x.lang)
    word = "растут" if rising else "падают"
    lines = "\n".join(_move_line(p, s) for p, s in picked[:8])
    head = card(f"mv:{'up' if rising else 'down'}", f"{label} · {len(picked)}", tr("mv_desc", x.lang),
                tr("mv_card", x.lang, label=label, lines=lines),
                _kb([InlineKeyboardButton(text=tr("btn_show", x.lang), switch_inline_query_current_chat=word)],
                    [InlineKeyboardButton(text=tr("btn_try", x.lang), url=x.ref)]))
    return [head] + [pair_card(p, x) for p, _ in picked]


# ─────────────────────────── 14. sessions ───────────────────────────

def session_lines(lang: str, now: float | None = None) -> list[str]:
    now_dt = datetime.fromtimestamp(time.time() if now is None else now, KYIV)
    names = raw("cities", lang)
    out = []
    for key, tz, open_h, close_h in SESSIONS:
        local = now_dt.astimezone(ZoneInfo(tz))
        is_open = local.weekday() < 5 and open_h <= local.hour < close_h
        if is_open:
            until = local.replace(hour=close_h, minute=0, second=0, microsecond=0).astimezone(KYIV)
            out.append(tr("ses_open", lang, city=names[key], until=tr("ses_time", lang, hm=until.strftime("%H:%M"))))
            continue
        nxt = local.replace(hour=open_h, minute=0, second=0, microsecond=0)
        if local.hour >= open_h:
            nxt += timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        at = nxt.astimezone(KYIV)
        day = at.strftime("%d.%m ") if at.date() != now_dt.date() else ""
        out.append(tr("ses_closed", lang, city=names[key], at=tr("ses_time", lang, hm=day + at.strftime("%H:%M"))))
    return out


def sessions_card(x, now: float | None = None):
    from bot.inline_menu.menu import _kb, card
    return card("x:sessions", tr("ses_t", x.lang), tr("ses_d", x.lang),
                tr("ses_card", x.lang, lines="\n".join(session_lines(x.lang, now))),
                _kb([InlineKeyboardButton(text=tr("btn_try", x.lang), url=x.ref)]))


# ─────────────────────────── 16–20. league & personal cards ───────────────────────────

async def top_card(x, now: float | None = None):
    from bot.inline_menu.menu import _kb, card
    from bot.league import store as lg
    week = lg.week_key(now)
    rows = await lg.board(week, limit=10)
    lines = "\n".join(tr("top_row", x.lang, i=_medal(i), name=r["name"], points=r["points"], resolved=r["resolved"])
                      for i, r in enumerate(rows, 1)) or tr("top_empty", x.lang)
    return card("x:top", tr("top_t", x.lang), tr("top_d", x.lang), tr("top_card", x.lang, week=week, lines=lines),
                _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), switch_inline_query_current_chat="раунд")],
                    [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))


async def vs_card(x, now: float | None = None):
    from bot.inline_menu.menu import _kb, card
    from bot.league import store as lg
    s = await lg.humans_vs_ai(lg.day_key(now))

    def fmt(pct, n):
        return tr("vs_pct", x.lang, pct=pct, n=n) if n else tr("vs_none", x.lang)
    return card("x:vs", tr("vs_t", x.lang), tr("vs_d", x.lang),
                tr("vs_card", x.lang, h=fmt(s["human_pct"], s["human_n"]), a=fmt(s["ai_pct"], s["ai_n"])),
                _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), switch_inline_query_current_chat="раунд")],
                    [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))


async def leagues_card(x, now: float | None = None):
    import html
    from bot.inline_menu.menu import _kb, card
    from bot.league import store as lg
    week = lg.week_key(now)
    rows = await lg.group_board(week, limit=10)
    lines = "\n".join(tr("lg_row", x.lang, i=_medal(i), title=html.escape(r["title"]), points=r["points"],
                         members=r["members"]) for i, r in enumerate(rows, 1)) or tr("lg_empty", x.lang)
    return card("x:leagues", tr("lg_t", x.lang), tr("lg_d", x.lang), tr("lg_card", x.lang, week=week, lines=lines),
                _kb([InlineKeyboardButton(text=tr("btn_add_group", x.lang), url=f"https://t.me/{x.bot}?startgroup=league")]))


async def me_card(x, now: float | None = None):
    from bot.inline_menu.menu import _kb, card
    from bot.league import store as lg
    week = lg.week_key(now)
    rank, row = await lg.standing(week, x.tg_id)
    today = await lg.calls_today(x.tg_id, now)
    if row and row["resolved"]:
        pct = (Decimal(row["points"]) * 100 / Decimal(row["resolved"])).quantize(Decimal("1"), ROUND_HALF_UP)
        text = tr("me_card", x.lang, points=row["points"], resolved=row["resolved"], pct=pct, rank=rank, today=today)
    else:
        text = tr("me_none", x.lang)
    return card("x:me", tr("me_t", x.lang), tr("me_d", x.lang), text,
                _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), switch_inline_query_current_chat="раунд")],
                    [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))


async def invite_card(x):
    from bot.db.database import referral_stats
    from bot.inline_menu.menu import _kb, _welcome, card
    invited, joined = await referral_stats(x.tg_id)
    return card("x:invite", tr("inv_t", x.lang), tr("inv_d", x.lang, invited=invited, joined=joined),
                tr("inv_card", x.lang, welcome=_welcome()),
                _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]), x.img("level-2"))


# ─────────────────────────── 22–23. digest & help ───────────────────────────

async def digest_card(x, pairs: list[dict[str, Any]], now: float | None = None):
    from bot.inline_menu.menu import _kb, card, payout_of, pretty
    now = time.time() if now is None else now
    top = "\n".join(f"• {pretty(p)} · {payout_of(p)}%" for p in pairs[:3]) or "—"
    ranked = await movers(pairs)
    moves = "\n".join(_move_line(p, s) for p, s in (ranked[:2] + ranked[-1:] if len(ranked) > 2 else ranked)) \
        or tr("dg_nomoves", x.lang)
    from bot.inline_menu.menu import games
    if games():
        w, n = await store.ai_accuracy(store_day(now))
        ai = (tr("ai_acc", x.lang, w=w, n=n) if n else tr("ai_acc_none", x.lang)) + "\n\n"
    else:
        ai = ""   # прогнозы MINT AI — надстройка; без неё строки точности нет
    hm = datetime.fromtimestamp(now, KYIV).strftime("%H:%M")
    return card("x:digest", tr("dg_t", x.lang), tr("dg_d", x.lang),
                tr("dg_card", x.lang, hm=hm, top=top, moves=moves, ai=ai),
                _kb([InlineKeyboardButton(text=tr("btn_try", x.lang), url=x.ref)]), x.img("in-market"))


def store_day(now: float) -> str:
    from bot.league.store import day_key
    return day_key(now)


def help_card(x):
    from bot.inline_menu.menu import _kb, card
    return card("x:help", tr("help_t", x.lang), tr("help_d", x.lang), tr("help_card", x.lang, bot=x.bot),
                _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))


# ─────────────────────────── 25. popular ───────────────────────────

async def by_popularity(cards: list, now: float | None = None) -> list:
    """Order cards by how often their kind was actually sent in the last 7 days (stable)."""
    counts = dict(await store.share_stats(7, now))
    if not counts:
        return cards
    return sorted(cards, key=lambda c: -counts.get(store.kind_of(c.id), 0))
