"""Exact money arithmetic for the trading core.

All monetary results (PnL, fees, balance deltas) are computed in ``Decimal`` and quantized
once, here. The quantized value is what gets stored in ``trades.pnl`` AND what is applied to
the balance, so the two can never drift apart. Prices and quantities arrive as floats from the
exchange / market feed; they are converted through ``str()`` so the decimal value is the one
the float prints as (not its binary expansion).

Trade columns are still SQLite REAL (demo_ledger stores exact TEXT) (a separate migration to integer micro-units is tracked in
docs/TRADING_CORE.md); values written are already quantized to ``USD_QUANT`` so a REAL holds
them exactly enough for the 1e-6 ledger tolerance used by services/invariants.py.
"""
from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Union

import config

USD_QUANT = Decimal(config.MONEY_QUANT)  # 1e-8 USDT: Bybit's settlement precision
# Any numeric input (exchange floats, config, DB values). Functions taking Num convert it with D()
# on entry and compute in Decimal; it does not mean float arithmetic.
Num = Union[Decimal, int, float, str]
PCT_QUANT = Decimal("0.01")
ZERO = Decimal(0)


class MoneyError(ValueError):
    """A non-finite or malformed monetary input."""


def D(x) -> Decimal:
    """Float/int/str -> Decimal via its shortest repr. Rejects NaN/inf (never a valid amount)."""
    if isinstance(x, Decimal):
        d = x
    else:
        try:
            d = Decimal(str(x))
        except (InvalidOperation, ValueError) as exc:
            raise MoneyError(f"bad monetary value: {x!r}") from exc
    if not d.is_finite():
        raise MoneyError(f"non-finite monetary value: {x!r}")
    return d


def q_usd(x) -> Decimal:
    return D(x).quantize(USD_QUANT, rounding=ROUND_HALF_EVEN)


def usd(x) -> float:
    """Quantized USD as float, for the REAL columns and JSON."""
    return float(q_usd(x))


def pnl_breakdown(side: str, entry, exit_price, qty, fee_rate) -> tuple[Decimal, Decimal, Decimal]:
    """(gross, fees, net) of a round trip, each quantized to USD_QUANT.

    `net` is quantized from the exact (unrounded) gross - fees, so it may differ from
    `gross - fees` of the rounded parts by at most one USD_QUANT.
    """
    if side not in ("buy", "sell"):
        raise MoneyError(f"bad side: {side!r}")
    e, x, q, f = D(entry), D(exit_price), D(qty), D(fee_rate)
    if e <= 0 or x <= 0 or q < 0 or f < 0:
        raise MoneyError("entry/exit must be > 0, qty and fee rate >= 0")
    sign = 1 if side == "buy" else -1
    raw_gross = (x - e) * q * sign
    raw_fees = (e + x) * q * f
    return q_usd(raw_gross), q_usd(raw_fees), q_usd(raw_gross - raw_fees)


def net_pnl(side: str, entry, exit_price, qty, fee_rate) -> Decimal:
    """Exact (unquantized) net PnL; quantize once at the storage boundary with q_usd()."""
    if side not in ("buy", "sell"):
        raise MoneyError(f"bad side: {side!r}")
    e, x, q, f = D(entry), D(exit_price), D(qty), D(fee_rate)
    sign = 1 if side == "buy" else -1
    return (x - e) * q * sign - (e + x) * q * f


def pnl_pct(pnl, stake) -> float:
    s = D(stake)
    if s <= 0:
        return 0.0
    return float((D(pnl) / s * 100).quantize(PCT_QUANT, rounding=ROUND_HALF_EVEN))


def total(values) -> Decimal:
    """Exact sum of monetary values (session totals, journal sums)."""
    acc = ZERO
    for v in values:
        acc += D(v or 0)
    return acc
