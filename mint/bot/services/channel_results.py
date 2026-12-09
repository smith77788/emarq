"""Real trading results for channel autoposts (no generated numbers).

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

import html
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import aiosqlite

from bot.config import settings

KYIV = ZoneInfo("Europe/Kyiv")
SERIES_GAP_S = 10 * 60          # a pause longer than this starts a new series
SERIES_LOOKBACK_S = 24 * 3600   # a series older than this is not "today's result"
CENT = Decimal("0.01")

RISK = {
    "ru": ("<i>Это реальные сделки нашего счёта, включая минусы. Прошлые результаты не гарантируют "
           "будущих. Бинарные опционы — высокий риск: можно потерять весь депозит.</i>"),
    "en": ("<i>Real trades of our account, losses included. Past results do not guarantee future ones. "
           "Binary options are high risk: you can lose your entire deposit.</i>"),
}


@dataclass
class Trade:
    id: int
    asset_id: int | None
    action: str                 # "up" / "down" (as Binodex returns it)
    amount: Decimal
    profit: Decimal             # net: >0 win, <0 loss, 0 refund
    open_ts: int
    close_ts: int

    @property
    def win(self) -> bool:
        return self.profit > 0

    @property
    def loss(self) -> bool:
        return self.profit < 0

    @property
    def pct(self) -> int:
        """Return on stake, whole percent (the payout for a win)."""
        if not self.amount:
            return 0
        return int((self.profit / self.amount * 100).to_integral_value())


@dataclass
class Summary:
    trades: list[Trade]
    asset: str = ""             # pretty symbol for a series; "" for a day
    demo: bool = False
    day: str = ""               # Kyiv date for day stats
    wins: int = 0
    losses: int = 0
    refunds: int = 0
    volume: Decimal = Decimal(0)
    net: Decimal = Decimal(0)
    best: Decimal = Decimal(0)
    curve: list[tuple[int, Decimal]] = field(default_factory=list)   # (close_ts, cumulative net)

    @property
    def n(self) -> int:
        return len(self.trades)

    @property
    def win_rate(self) -> int:
        decided = self.wins + self.losses
        return round(self.wins * 100 / decided) if decided else 0

    @property
    def recovered(self) -> bool:
        """First trade lost, the series still closed in profit (posted as «❌ → ✅»)."""
        return bool(self.trades) and self.trades[0].loss and self.net > 0


def _dec(x: Any) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT)


def source_buids() -> list[int]:
    return [int(p) for p in (settings.channel_results_buids or "").replace(" ", "").split(",") if p.isdigit()]


def source_demo() -> bool:
    return bool(settings.channel_results_demo)


async def _rows(buids: list[int], demo: bool, since: int, until: int) -> list[Trade]:
    from bot.db.database import _db_file
    marks = ",".join("?" * len(buids))
    sql = ("SELECT id, asset_id, action, amount, profit, open_ts, close_ts FROM trades "  # nosec B608 — marks are "?"
           f"WHERE buid IN ({marks}) AND is_demo=? AND close_ts>=? AND close_ts<? ORDER BY close_ts, id")
    try:
        async with aiosqlite.connect(_db_file(), timeout=30) as db:
            async with db.execute(sql, (*buids, 1 if demo else 0, since, until)) as cur:
                rows = await cur.fetchall()
    except aiosqlite.OperationalError as exc:        # trade_sync has not created ``trades`` yet
        if "no such table" in str(exc):
            return []
        raise
    return [Trade(int(r[0]), r[1], str(r[2] or "").lower(), _dec(r[3]), _dec(r[4]), int(r[5] or r[6]), int(r[6]))
            for r in rows]


def summarize(trades: list[Trade], **kw: Any) -> Summary:
    s = Summary(trades=trades, **kw)
    run = Decimal(0)
    for t in trades:
        s.wins += t.win
        s.losses += t.loss
        s.refunds += not t.win and not t.loss
        s.volume += t.amount
        run += t.profit
        s.curve.append((t.close_ts, run))
        s.best = max(s.best, t.profit)
    s.net = run
    return s


def last_series(trades: list[Trade], now: int) -> list[Trade]:
    """The latest run of trades on one asset, gaps < SERIES_GAP_S, closed within the lookback."""
    if not trades or now - trades[-1].close_ts > SERIES_LOOKBACK_S:
        return []
    out = [trades[-1]]
    for t in reversed(trades[:-1]):
        if t.asset_id != out[0].asset_id or out[0].open_ts - t.close_ts > SERIES_GAP_S:
            break
        out.insert(0, t)
    return out


async def asset_names() -> dict[int, dict[str, Any]]:
    """Broker pairs by id (cached by the inline menu). Empty on a broker failure."""
    try:
        from bot.inline_menu import menu
        return {int(p["id"]): p for p in await menu.load_pairs() if str(p.get("id", "")).isdigit()}
    except Exception:  # noqa: BLE001 — a name lookup must not cost the post
        return {}


def pretty(asset_id: int | None, pairs: dict[int, dict[str, Any]]) -> str:
    from bot.league.service import pretty_symbol
    p = pairs.get(int(asset_id)) if asset_id is not None else None
    return pretty_symbol(p) if p else f"Asset #{asset_id}"


async def series(now: float | None = None) -> Summary | None:
    buids = source_buids()
    if not buids:
        return None
    now_i = int(time.time() if now is None else now)
    demo = source_demo()
    trades = last_series(await _rows(buids, demo, now_i - SERIES_LOOKBACK_S - 6 * 3600, now_i + 1), now_i)
    if not trades:
        return None
    return summarize(trades, asset=pretty(trades[0].asset_id, await asset_names()), demo=demo)


def kyiv_day_bounds(day: datetime) -> tuple[int, int]:
    start = day.astimezone(KYIV).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


async def day_stats(now: float | None = None, days_ago: int = 1) -> Summary | None:
    buids = source_buids()
    if not buids:
        return None
    now_f = time.time() if now is None else now
    day = datetime.fromtimestamp(now_f, KYIV) - timedelta(days=days_ago)
    since, until = kyiv_day_bounds(day)
    demo = source_demo()
    trades = await _rows(buids, demo, since, until)
    if not trades:
        return None
    return summarize(trades, demo=demo, day=day.strftime("%Y-%m-%d"))


# ─────────────────────────── captions (facts only) ───────────────────────────

def money(x: Decimal, sign: bool = False) -> str:
    q = x.quantize(CENT)
    s = f"{abs(q):,.2f}".replace(",", " ")
    if s.endswith(".00"):
        s = s[:-3]
    if sign:
        return ("+" if q > 0 else "−" if q < 0 else "") + "$" + s
    return ("−" if q < 0 else "") + "$" + s


def series_caption(s: Summary, lang: str = "en") -> str:
    asset = html.escape(s.asset)
    if lang == "ru":
        head = (f"📊 <b>{asset}: первая сделка ❌, но восстановление ✅ — итог {money(s.net, sign=True)}</b>"
                if s.recovered else f"📊 <b>{asset}: {s.wins} из {s.n} в плюс, итог {money(s.net, sign=True)}</b>")
        lines = [head, f"Последняя серия автотрейда на нашем {'демо-счёте' if s.demo else 'реальном счёте'} — "
                       "как есть, без отбора."]
        if s.losses:
            lines.append(f"Минусовых сделок: {s.losses}. Они на картинке тоже.")
        if s.refunds:
            lines.append(f"Возвратов: {s.refunds}.")
        lines.append(f"Объём серии: {money(s.volume)}.")
        if s.demo:
            lines.append("Это демо: виртуальные деньги, реальные котировки.")
    else:
        head = (f"📊 <b>{asset}: first trade ❌ but recovery ✅ — total {money(s.net, sign=True)}</b>"
                if s.recovered else f"📊 <b>{asset}: {s.wins} of {s.n} in profit, total {money(s.net, sign=True)}</b>")
        lines = [head, f"Latest autotrading series on our {'demo' if s.demo else 'real'} account, as it closed — "
                       "no cherry-picking."]
        if s.losses:
            lines.append(f"Losing trades: {s.losses}. They are on the card too.")
        if s.refunds:
            lines.append(f"Refunds: {s.refunds}.")
        lines.append(f"Series volume: {money(s.volume)}.")
        if s.demo:
            lines.append("This is demo: virtual money, real quotes.")
    return "\n".join(lines + ["", RISK.get(lang, RISK["en"])])


def day_caption(s: Summary, lang: str = "en") -> str:
    d = datetime.strptime(s.day, "%Y-%m-%d").strftime("%d.%m")
    if lang == "ru":
        lines = [f"🗓 <b>Итог дня {d}: {money(s.net, sign=True)}</b> ({'демо-счёт' if s.demo else 'реальный счёт'})",
                 f"Сделок: {s.n} · в плюс: {s.wins} · в минус: {s.losses}"
                 + (f" · возвратов: {s.refunds}" if s.refunds else ""),
                 f"Проходимость: {s.win_rate}% · объём: {money(s.volume)}"]
    else:
        lines = [f"🗓 <b>{d} result: {money(s.net, sign=True)}</b> ({'demo' if s.demo else 'real'} account)",
                 f"Trades: {s.n} · in profit: {s.wins} · in loss: {s.losses}"
                 + (f" · refunds: {s.refunds}" if s.refunds else ""),
                 f"Win rate: {s.win_rate}% · volume: {money(s.volume)}"]
    return "\n".join(lines + ["", RISK.get(lang, RISK["en"])])
