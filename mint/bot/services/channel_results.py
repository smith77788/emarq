"""Trading results for channel autoposts (no generated numbers): the REAL account by default;
the demo account's trades only on request (CHANNEL_RESULTS_DEMO or an explicit ``demo=True``),
and then always marked as demo on the card and in the caption.

Source: the ``trades`` table that ``services.trade_sync`` fills from Binodex
(``GET /broker/user/trades``). Only the account(s) the owner names in
``CHANNEL_RESULTS_BUIDS`` are published (Binodex user ids, e.g. the team's own
autotrading account connected to the bot). Nothing is invented, sampled or seeded:

* a *series* is the latest run of trades on one asset with gaps under SERIES_GAP_S,
  shown exactly as closed: losses and refunds included;
* *day stats* cover every trade of the account(s) in a Kyiv calendar day.

No source or no trades → callers get None and post nothing. Money is Decimal
(the table stores REAL; values pass through ``str``).
Ported from the unmerged real-results branch (PR 96), decoupled from the autopilot.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import aiosqlite

from bot.config import settings
from bot.services.result_model import (CENT, KYIV, SERIES_GAP_S, Summary, Trade, asset_of,  # noqa: F401 — re-exported
                                       last_series as _last_series, summarize)

logger = logging.getLogger(__name__)

SERIES_LOOKBACK_S = 24 * 3600   # a series older than this is not "today's result"
NO_EXPIRY = 4102444800          # 2100-01-01: a token stored without an expiry date


def _dec(x: Any) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT)


def _price(x: Any) -> Decimal | None:
    return None if x in (None, "") else Decimal(str(x))


def last_series(trades: list[Trade], now: int) -> list[Trade]:
    return _last_series(trades, now, SERIES_LOOKBACK_S)


def source_buids() -> list[int]:
    return [int(p) for p in (settings.channel_results_buids or "").replace(" ", "").split(",") if p.isdigit()]


def source_demo() -> bool:
    """CHANNEL_RESULTS_DEMO=true → the posts use the account's DEMO trades (owner's request, 17.12:
    no real account yet). Such posts are always marked as demo, the way Binodex marks a demo
    account: «Demo Account» tab/pill on the card, «DEMO account: virtual money» line under it and
    «(demo account, virtual money)» in the caption. They never claim to be a real account."""
    return bool(settings.channel_results_demo)


def _demo(demo: bool | None) -> bool:
    return source_demo() if demo is None else bool(demo)


async def rows(buids: list[int], demo: bool, since: int, until: int) -> list[Trade]:
    """Closed trades of the source account(s) and ONE account kind, in close order."""
    from bot.db.database import _db_file
    from bot.services import trade_sync
    await trade_sync.ensure_table()            # also adds the price columns on an old DB
    marks = ",".join("?" * len(buids))
    sql = ("SELECT id, asset_id, action, amount, profit, open_ts, close_ts, open_price, close_price "  # nosec B608 — marks are "?"
           f"FROM trades WHERE buid IN ({marks}) AND is_demo=? AND close_ts>=? AND close_ts<? ORDER BY close_ts, id")
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        async with db.execute(sql, (*buids, 1 if demo else 0, since, until)) as cur:
            got = await cur.fetchall()
    return [Trade(int(r[0]), r[1], str(r[2] or "").lower(), _dec(r[3]), _dec(r[4]), int(r[5] or r[6]),
                  int(r[6]), _price(r[7]), _price(r[8]), demo) for r in got]


_rows = rows   # old name, kept for callers/tests


async def _query(where: str, args: tuple, order: str = "close_ts DESC, id DESC", limit: int = 500) -> list[Trade]:
    """Closed trades of the source account(s), any account kind; each Trade keeps its own is_demo."""
    from bot.db.database import _db_file
    from bot.services import trade_sync
    buids = source_buids()
    if not buids:
        return []
    await trade_sync.ensure_table()
    marks = ",".join("?" * len(buids))
    sql = ("SELECT id, asset_id, action, amount, profit, open_ts, close_ts, open_price, close_price, is_demo "  # nosec B608 — marks are "?", where/order are fixed strings of this module
           f"FROM trades WHERE buid IN ({marks}) AND {where} ORDER BY {order} LIMIT ?")
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        async with db.execute(sql, (*buids, *args, int(limit))) as cur:
            got = await cur.fetchall()
    return [Trade(int(r[0]), r[1], str(r[2] or "").lower(), _dec(r[3]), _dec(r[4]), int(r[5] or r[6]),
                  int(r[6]), _price(r[7]), _price(r[8]), bool(r[9])) for r in got]


async def recent(demo: bool, since: int, until: int, limit: int = 200) -> list[Trade]:
    """Profit Studio's trade list: the latest closed trades of ONE account kind, newest first."""
    return await _query("is_demo=? AND close_ts>=? AND close_ts<?", (1 if demo else 0, since, until), limit=limit)


async def picked(ids: list[int], demo: bool) -> list[Trade]:
    """Exactly the chosen trades (source account(s), the chosen kind only), in close order.

    An id from another account or of the other account kind is simply not returned; the caller
    compares the count so a card is never built from a different set than the owner ticked."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return await _query(f"is_demo=? AND id IN ({marks})", (1 if demo else 0, *ids), order="close_ts, id",
                        limit=len(ids))


async def kind_count(demo: bool, since: int, until: int) -> int:
    """How many closed trades of one account kind the source account(s) have in a window."""
    from bot.db.database import _db_file
    from bot.services import trade_sync
    buids = source_buids()
    if not buids:
        return 0
    await trade_sync.ensure_table()
    marks = ",".join("?" * len(buids))
    sql = (f"SELECT COUNT(*) FROM trades WHERE buid IN ({marks}) AND is_demo=? "  # nosec B608 — marks are "?"
           "AND close_ts>=? AND close_ts<?")
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        async with db.execute(sql, (*buids, 1 if demo else 0, since, until)) as cur:
            return int((await cur.fetchone())[0])


async def source_status(demo: bool | None = None) -> list[tuple[int, int | None, int | None]]:
    """[(buid, sign-in valid until, last synced close)] for each source account.

    ``demo`` True/False counts only demo/real trades for the last close; None — any kind.

    Valid-until is None when the account isn't signed in to the bot at all, NO_EXPIRY when its
    token has no expiry date.

    trade_sync pulls trades only while the account's sign-in in the bot is still valid, so
    an expired one means the posts stop getting new trades; /postpreview says so."""
    from bot.db.database import _db_file
    from bot.services import trade_sync
    await trade_sync.ensure_table()
    out = []
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        for buid in source_buids():
            try:
                async with db.execute("SELECT MAX(COALESCE(token_expires_at, ?)) FROM leads "
                                      "WHERE binodex_user_id=? AND access_token_enc IS NOT NULL", (NO_EXPIRY, buid)) as cur:
                    exp = (await cur.fetchone())[0]
            except aiosqlite.OperationalError:      # no leads table (fresh DB)
                exp = None
            kind_sql, kind_args = ("", ()) if demo is None else (" AND is_demo=?", (1 if demo else 0,))
            async with db.execute("SELECT MAX(close_ts) FROM trades WHERE buid=?" + kind_sql,  # nosec B608 — fixed strings
                                  (buid, *kind_args)) as cur:
                last = (await cur.fetchone())[0]
            out.append((buid, int(exp) if exp is not None else None, int(last) if last else None))
    return out


_all_pairs: tuple[float, dict[int, dict[str, Any]]] = (0.0, {})


async def asset_names(ids: list[int] | None = None) -> dict[int, dict[str, Any]]:
    """Broker pairs by id (inline-menu cache, then the full ``GET /broker/pairs/binary`` list
    for ids the menu filtered out). Empty on a broker failure: a name must not cost the post."""
    global _all_pairs
    out: dict[int, dict[str, Any]] = {}
    try:
        from bot.inline_menu import menu
        out = {int(p["id"]): p for p in await menu.load_pairs() if str(p.get("id", "")).isdigit()}
    except Exception:  # noqa: BLE001
        out = {}
    missing = [i for i in (ids or []) if i is not None and int(i) not in out]
    if missing:
        stamp, cached = _all_pairs
        if not cached or time.monotonic() - stamp > 3600:
            try:
                from bot.services.broker_api import BrokerApi
                async with BrokerApi() as api:
                    cached = {int(p["id"]): p for p in await api.pairs_binary() if str(p.get("id", "")).isdigit()}
                _all_pairs = (time.monotonic(), cached)
            except Exception as exc:  # noqa: BLE001
                logger.info("pairs lookup failed: %s", exc)
        out = {**cached, **out}
    return out


def pretty(asset_id: int | None, pairs: dict[int, dict[str, Any]]) -> str:
    return asset_of(asset_id, pairs).label


async def series(now: float | None = None, demo: bool | None = None) -> Summary | None:
    buids = source_buids()
    if not buids:
        return None
    now_i = int(time.time() if now is None else now)
    demo = _demo(demo)
    trades = last_series(await rows(buids, demo, now_i - SERIES_LOOKBACK_S - 6 * 3600, now_i + 1), now_i)
    if not trades:
        return None
    return summarize(trades, asset=pretty(trades[0].asset_id, await asset_names([trades[0].asset_id])), demo=demo)


def kyiv_day_bounds(day: datetime) -> tuple[int, int]:
    start = day.astimezone(KYIV).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


async def day_stats(now: float | None = None, days_ago: int = 1, demo: bool | None = None) -> Summary | None:
    buids = source_buids()
    if not buids:
        return None
    now_f = time.time() if now is None else now
    day = datetime.fromtimestamp(now_f, KYIV) - timedelta(days=days_ago)
    since, until = kyiv_day_bounds(day)
    demo = _demo(demo)
    trades = await rows(buids, demo, since, until)
    if not trades:
        return None
    return summarize(trades, demo=demo, day=day.strftime("%Y-%m-%d"))


async def week_stats(now: float | None = None, demo: bool | None = None) -> Summary | None:
    """The last full Kyiv week (Mon–Sun) before ``now``: every trade of the source account(s)."""
    buids = source_buids()
    if not buids:
        return None
    now_f = time.time() if now is None else now
    today = datetime.fromtimestamp(now_f, KYIV)
    monday = today - timedelta(days=today.weekday() + 7)
    since, _ = kyiv_day_bounds(monday)
    _, until = kyiv_day_bounds(monday + timedelta(days=6))
    demo = _demo(demo)
    trades = await rows(buids, demo, since, until)
    if not trades:
        return None
    sunday = monday + timedelta(days=6)
    return summarize(trades, demo=demo, period=_week_label(monday, sunday, settings.channel_posts_lang))


def _week_label(a: datetime, b: datetime, lang: str | None) -> str:
    from bot.services.channel_copy import MONTHS_EN, MONTHS_RU
    if (lang or "").lower().startswith("ru"):
        m = MONTHS_RU
        return (f"{a.day}–{b.day} {m[b.month - 1]}" if a.month == b.month
                else f"{a.day} {m[a.month - 1]} – {b.day} {m[b.month - 1]}")
    m = MONTHS_EN
    return f"{m[a.month - 1]} {a.day}–{b.day}" if a.month == b.month else f"{m[a.month - 1]} {a.day} – {m[b.month - 1]} {b.day}"


# ─────────────────────────── captions (facts only) ───────────────────────────
# Text lives in channel_copy (the reference posts' form, within the agreed limits).

def money(x: Decimal, sign: bool = False) -> str:
    from bot.services.channel_copy import money as _money
    return _money(x, "ru", sign)


STYLES = ("app", "desk")


def card_style(style: str | None = None) -> str:
    """app = the binodex.app mobile screens (default), desk = the Broker Desk terminal."""
    v = str(style or settings.channel_cards_style or "app").strip().lower()
    return v if v in STYLES else "app"


def cards(style: str | None = None):
    """Renderer module of the chosen card style (same API: render_series / render_day / render_table)."""
    if card_style(style) == "app":
        from bot.services import channel_cards
        return channel_cards
    from bot.services import channel_cards_desk
    return channel_cards_desk


def demo_note(style: str | None = None) -> bool:
    """True when the card style has no big «Демо-счёт» badge (desk): then the caption keeps one
    short demo line. The app style shows the badge, so its captions say nothing about the demo."""
    return card_style(style) != "app"


def series_caption(s: Summary, lang: str = "en", style: str | None = None) -> str:
    from bot.services import channel_copy
    return channel_copy.series_edition(s, lang, cards(style).MAX_SERIES_CARDS,
                                       edition=s.trades[-1].id, demo_note=demo_note(style))


def day_caption(s: Summary, lang: str = "en", help_line: bool = False, style: str | None = None) -> str:
    from bot.services import channel_copy
    edition = datetime.fromtimestamp(s.trades[-1].close_ts, KYIV).date().toordinal()
    return channel_copy.stats_edition(s, lang, edition=edition, help_line=help_line, demo_note=demo_note(style))


def week_caption(s: Summary, lang: str = "en", help_line: bool = False, style: str | None = None) -> str:
    from bot.services import channel_copy
    date = datetime.fromtimestamp(s.trades[-1].close_ts, KYIV).date()
    return channel_copy.stats_edition(s, lang, edition=(date.toordinal() - 1) // 7,
                                     help_line=help_line, demo_note=demo_note(style))


def table_caption(s: Summary, lang: str = "en", style: str | None = None) -> str:
    from bot.services import channel_copy
    return channel_copy.table_caption(s, lang, cards(style).MAX_TABLE_ROWS, demo_note=demo_note(style))
