"""Pure model of closed Binodex trades for result cards (stdlib only, no I/O).

Everything a result card shows is derived here from closed-trade rows exactly as the
Broker API returns them (``GET /v1/broker/user/trades?status=closed``):

* money is ``Decimal`` built from ``str()`` of the API value, never from float math;
* ``profit`` is the REALIZED net result: >0 win, <0 loss, 0 refund (Broker API contract);
* a row with no close half (``close_timestamp``/``profit`` missing) is PENDING and is
  never shown as a loss — it is skipped;
* a real-account feed refuses demo rows outright (``AccountMismatch``), so a demo trade
  can never be drawn under a "Real Account" header.

Binary trade amounts are USD on every account (the API reports USD for binary trades and
puts the account's own figures in ``*_local``), so cards print ``$``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
CENT = Decimal("0.01")
SERIES_GAP_S = 10 * 60          # a pause longer than this starts a new series


class AccountMismatch(ValueError):
    """A row of the other account (demo vs real) reached a feed of one account."""


@dataclass
class Trade:
    id: int
    asset_id: int | None
    action: str                 # "up" / "down" (as Binodex returns it)
    amount: Decimal
    profit: Decimal             # net: >0 win, <0 loss, 0 refund
    open_ts: int                # unix seconds
    close_ts: int
    open_price: Decimal | None = None
    close_price: Decimal | None = None
    is_demo: bool = False

    @property
    def win(self) -> bool:
        return self.profit > 0

    @property
    def loss(self) -> bool:
        return self.profit < 0

    @property
    def refund(self) -> bool:
        return self.profit == 0

    @property
    def pct(self) -> int:
        """Return on stake in whole percent (the payout for a win, -100 for a loss)."""
        if not self.amount:
            return 0
        return int((self.profit / self.amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))

    @property
    def duration_s(self) -> int:
        return max(0, self.close_ts - self.open_ts)


@dataclass
class Summary:
    trades: list[Trade]
    asset: str = ""             # pretty symbol for a series; "" for a period
    demo: bool = False
    day: str = ""               # Kyiv date (YYYY-MM-DD) of day stats
    period: str = ""            # free label of the period ("16 Dec 2026", "Week")
    wins: int = 0
    losses: int = 0
    refunds: int = 0
    volume: Decimal = Decimal(0)
    net: Decimal = Decimal(0)
    best: Decimal = Decimal(0)
    worst: Decimal = Decimal(0)
    max_win_streak: int = 0
    curve: list[tuple[int, Decimal]] = field(default_factory=list)   # (close_ts, cumulative net)

    @property
    def n(self) -> int:
        return len(self.trades)

    @property
    def win_rate(self) -> int:
        """Share of winning trades among decided ones (refunds are neither), whole percent."""
        decided = self.wins + self.losses
        if not decided:
            return 0
        return int((Decimal(self.wins * 100) / decided).quantize(Decimal(1), rounding=ROUND_HALF_UP))

    @property
    def recovered(self) -> bool:
        """First trade lost, the series still closed in profit (posted as «❌ → ✅»)."""
        return bool(self.trades) and self.trades[0].loss and self.net > 0


def dec(x: Any) -> Decimal:
    """API number → Decimal cents. Goes through ``str`` so 0.1 stays 0.1."""
    return Decimal(str(x if x is not None else 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def _price(x: Any) -> Decimal | None:
    if x is None or x == "":
        return None
    return Decimal(str(x))


def summarize(trades: list[Trade], **kw: Any) -> Summary:
    """Totals of ``trades`` in close order. Net is the exact sum of realized profits."""
    s = Summary(trades=trades, **kw)
    run = Decimal(0)
    streak = 0
    for t in trades:
        s.wins += t.win
        s.losses += t.loss
        s.refunds += t.refund
        s.volume += t.amount
        run += t.profit
        s.curve.append((t.close_ts, run))
        if t.win:
            streak += 1
            s.max_win_streak = max(s.max_win_streak, streak)
        elif t.loss:
            streak = 0
    if trades:
        s.best = max(t.profit for t in trades)
        s.worst = min(t.profit for t in trades)
    s.net = run
    return s


def last_series(trades: list[Trade], now: int, lookback_s: int = 24 * 3600) -> list[Trade]:
    """The latest run of trades on one asset, gaps < SERIES_GAP_S, closed within the lookback."""
    if not trades or now - trades[-1].close_ts > lookback_s:
        return []
    out = [trades[-1]]
    for t in reversed(trades[:-1]):
        if t.asset_id != out[0].asset_id or out[0].open_ts - t.close_ts > SERIES_GAP_S:
            break
        out.insert(0, t)
    return out


def trade_from_api(row: dict[str, Any]) -> Trade | None:
    """One ``close_trade.success``-shaped row → Trade. None for a still-pending row."""
    if row.get("close_timestamp") in (None, 0) or row.get("profit") is None or row.get("id") is None:
        return None
    close_ms = int(row["close_timestamp"])
    open_ms = int(row.get("open_timestamp") or close_ms)
    return Trade(
        id=int(row["id"]),
        asset_id=int(row["asset_id"]) if row.get("asset_id") is not None else None,
        action=str(row.get("action") or "").lower(),
        amount=dec(row.get("amount")),
        profit=dec(row.get("profit")),
        open_ts=open_ms // 1000,
        close_ts=close_ms // 1000,
        open_price=_price(row.get("open_price")),
        close_price=_price(row.get("close_price")),
        is_demo=bool(row.get("is_demo")),
    )


def trades_from_api(rows: Iterable[dict[str, Any]], *, demo: bool = False) -> list[Trade]:
    """Closed-trade rows of ONE account → trades in close order, deduplicated by id.

    ``demo=False`` (the default) is a real-account feed: any row flagged ``is_demo`` is
    refused with ``AccountMismatch`` instead of being drawn as real. Pending rows are skipped.
    """
    out: dict[int, Trade] = {}
    for row in rows:
        if "is_demo" in row and bool(row["is_demo"]) != demo:
            raise AccountMismatch(f"trade {row.get('id')}: is_demo={row['is_demo']!r} in a "
                                  f"{'demo' if demo else 'real'}-account feed")
        t = trade_from_api(row)
        if t is None:
            continue
        t.is_demo = demo
        out[t.id] = t
    return sorted(out.values(), key=lambda t: (t.close_ts, t.id))


# ─────────────────────────── assets ───────────────────────────

@dataclass(frozen=True)
class Asset:
    base: str        # "EUR" (or the whole symbol when it is not a 6-letter pair)
    quote: str       # "USD" or ""
    otc: bool
    digits: int | None = None

    @property
    def name(self) -> str:
        return f"{self.base}/{self.quote}" if self.quote else self.base

    @property
    def label(self) -> str:
        return f"{self.name} OTC" if self.otc else self.name


def asset_of(asset_id: int | None, pairs: dict[int, dict[str, Any]] | None = None) -> Asset:
    """Display data of a Binodex asset from ``GET /broker/pairs/binary`` rows (by numeric id)."""
    p = (pairs or {}).get(int(asset_id)) if asset_id is not None else None
    if not p:
        return Asset(f"Asset #{asset_id}", "", False)
    sym = str(p.get("symbol") or p.get("name") or p.get("id") or "").upper()
    for junk in ("_OTC", "-OTC", "/OTC", "OTC", "_", "-", "/", " "):
        sym = sym.replace(junk, "")
    digits = p.get("digits")
    digits = int(digits) if isinstance(digits, int) or str(digits or "").isdigit() else None
    if len(sym) == 6 and sym.isalpha():
        return Asset(sym[:3], sym[3:], bool(p.get("is_otc")), digits)
    return Asset(sym or f"#{asset_id}", "", bool(p.get("is_otc")), digits)


# ─────────────────────────── formatting ───────────────────────────

MINUS = "-"


def usd(x: Decimal, sign: bool = False) -> str:
    """Platform money format: ``$1,300.00`` / ``+$135.00`` / ``-$500.00``."""
    q = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    body = f"${abs(q):,.2f}"
    if q < 0:
        return MINUS + body
    return ("+" + body) if sign and q > 0 else body


def usd_short(x: Decimal) -> str:
    """Axis label: ``$1.5k`` / ``-$500`` / ``$0``."""
    q = Decimal(x)
    a = abs(q)
    if a >= 1000:
        k = (a / 1000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP).normalize()
        body = f"${k:f}k"
    else:
        body = f"${a.quantize(Decimal(1), rounding=ROUND_HALF_UP)}"
    return (MINUS + body) if q < 0 else body


UNITS = {"en": ("sec", "min", "h"), "ru": ("сек", "мин", "ч")}


def duration(sec: int, lang: str = "en") -> str:
    us, um, uh = UNITS.get(lang, UNITS["en"])
    if sec < 60:
        return f"{sec} {us}"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} {um} {s} {us}" if s else f"{m} {um}"
    h, m = divmod(m, 60)
    return f"{h} {uh} {m} {um}" if m else f"{h} {uh}"


def price(x: Decimal | None, digits: int | None) -> str:
    if x is None:
        return "—"
    if digits is not None:
        return f"{x:.{digits}f}"
    return f"{x.normalize():f}"
