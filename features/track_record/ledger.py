"""#8 Публичный проверяемый трек-рекорд.

Каждая закрытая сделка добавляется в hash-chain: hash = sha256(prev_hash || canonical_json).
Цепочка только на добавление; убыточные сделки не удаляются. Раз в сутки корень Меркла
публикуется, чтобы историю нельзя было переписать задним числом.

Чистая стандартная библиотека. Хранилище (SQLite) — тонкий адаптер поверх этих функций,
см. docs/specs/08-verifiable-track-record.md.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Sequence

GENESIS = "0" * 64


class LedgerError(Exception):
    """Нарушена целостность цепочки."""


@dataclass(frozen=True)
class TradeRecord:
    """Закрытая сделка. Поля фиксированы, чтобы канонический JSON был стабилен."""

    trade_id: str
    pair: str
    direction: str            # BUY | SELL
    mode: str                 # demo | testnet | mainnet
    entry_price: float
    exit_price: float
    size_usd: float
    fee_usd: float
    pnl_usd: float
    opened_at: str            # ISO 8601 UTC
    closed_at: str
    exchange_order_id: str | None = None

    def __post_init__(self) -> None:
        if self.direction.upper() not in ("BUY", "SELL"):
            raise ValueError("direction должен быть BUY или SELL")
        object.__setattr__(self, "direction", self.direction.upper())

    def canonical_dict(self) -> dict:
        # Явный порядок и округление, чтобы hash не плавал от формата float.
        return {
            "trade_id": self.trade_id,
            "pair": self.pair,
            "direction": self.direction,
            "mode": self.mode,
            "entry_price": round(self.entry_price, 10),
            "exit_price": round(self.exit_price, 10),
            "size_usd": round(self.size_usd, 10),
            "fee_usd": round(self.fee_usd, 10),
            "pnl_usd": round(self.pnl_usd, 10),
            "opened_at": self.opened_at,
            "closed_at": self.closed_at,
            "exchange_order_id": self.exchange_order_id,
        }


def canonical_json(trade: TradeRecord) -> str:
    """Детерминированный JSON: сортировка ключей, компактные разделители, без ASCII-эскейпа."""
    return json.dumps(trade.canonical_dict(), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)


def entry_hash(prev_hash: str, payload: str) -> str:
    return hashlib.sha256((prev_hash + payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LedgerEntry:
    seq: int
    chain_id: str
    trade: TradeRecord
    canonical: str
    prev_hash: str
    hash: str
    created_at: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["trade"] = self.trade.canonical_dict()
        return d


def append_trade(chain: Sequence[LedgerEntry], chain_id: str, trade: TradeRecord,
                 created_at: str | None = None) -> LedgerEntry:
    """Добавляет сделку в конец цепочки и возвращает новую запись."""
    prev = chain[-1].hash if chain else GENESIS
    seq = (chain[-1].seq + 1) if chain else 0
    payload = canonical_json(trade)
    created = created_at or datetime.now(timezone.utc).isoformat()
    return LedgerEntry(
        seq=seq,
        chain_id=chain_id,
        trade=trade,
        canonical=payload,
        prev_hash=prev,
        hash=entry_hash(prev, payload),
        created_at=created,
    )


def verify_chain(chain: Sequence[LedgerEntry]) -> bool:
    """Пересчитывает всю цепочку и проверяет связность, нумерацию и хеши.

    Бросает LedgerError с указанием seq первой нарушенной записи.
    """
    prev = GENESIS
    for i, e in enumerate(chain):
        if e.seq != i:
            raise LedgerError(f"Разрыв нумерации на позиции {i}: seq={e.seq}")
        if e.prev_hash != prev:
            raise LedgerError(f"seq {e.seq}: prev_hash не совпадает с предыдущей записью")
        recomputed_payload = canonical_json(e.trade)
        if recomputed_payload != e.canonical:
            raise LedgerError(f"seq {e.seq}: сделка изменена (canonical не совпадает)")
        expected = entry_hash(prev, e.canonical)
        if e.hash != expected:
            raise LedgerError(f"seq {e.seq}: hash подделан или запись изменена")
        prev = e.hash
    return True


def merkle_root(hashes: Sequence[str]) -> str:
    """Корень Меркла. При нечётном числе узлов последний дублируется."""
    if not hashes:
        return GENESIS
    level = list(hashes)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [
            hashlib.sha256((level[i] + level[i + 1]).encode("utf-8")).hexdigest()
            for i in range(0, len(level), 2)
        ]
    return level[0]


@dataclass(frozen=True)
class Anchor:
    chain_id: str
    day: str                 # YYYY-MM-DD (UTC)
    first_seq: int
    last_seq: int
    merkle_root: str
    entry_count: int

    def to_dict(self) -> dict:
        return asdict(self)


def daily_anchor(chain: Sequence[LedgerEntry], day: str) -> Anchor | None:
    """Строит Merkle-якорь по записям, closed_at которых попадает в указанный день (UTC)."""
    day_entries = [e for e in chain if e.trade.closed_at[:10] == day]
    if not day_entries:
        return None
    return Anchor(
        chain_id=day_entries[0].chain_id,
        day=day,
        first_seq=day_entries[0].seq,
        last_seq=day_entries[-1].seq,
        merkle_root=merkle_root([e.hash for e in day_entries]),
        entry_count=len(day_entries),
    )


@dataclass(frozen=True)
class TrackRecordStats:
    trades: int
    wins: int
    losses: int
    win_rate: float
    net_pnl_usd: float
    gross_profit_usd: float
    gross_loss_usd: float
    total_fees_usd: float
    profit_factor: float | None
    avg_win_usd: float
    avg_loss_usd: float
    largest_win_usd: float
    largest_loss_usd: float
    max_drawdown_usd: float
    max_drawdown_pct: float
    reliable: bool            # >= 30 сделок
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def compute_stats(chain: Iterable[LedgerEntry], min_sample: int = 30) -> TrackRecordStats:
    """Честная статистика по цепочке: учитывает ВСЕ сделки, включая убыточные."""
    trades = [e.trade for e in chain]
    n = len(trades)
    if n == 0:
        return TrackRecordStats(0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, None,
                                0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False,
                                "Нет закрытых сделок")
    wins = [t.pnl_usd for t in trades if t.pnl_usd > 0]
    losses = [t.pnl_usd for t in trades if t.pnl_usd <= 0]
    gross_profit = sum(wins)
    gross_loss = -sum(losses)  # положительное число
    net = sum(t.pnl_usd for t in trades)

    # Макс. просадка по кривой накопленного PnL.
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in trades:
        cum += t.pnl_usd
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    dd_pct = (max_dd / peak) if peak > 0 else (1.0 if max_dd > 0 else 0.0)

    return TrackRecordStats(
        trades=n,
        wins=len(wins),
        losses=len(losses),
        win_rate=len(wins) / n,
        net_pnl_usd=round(net, 2),
        gross_profit_usd=round(gross_profit, 2),
        gross_loss_usd=round(gross_loss, 2),
        total_fees_usd=round(sum(t.fee_usd for t in trades), 2),
        profit_factor=round(gross_profit / gross_loss, 3) if gross_loss > 0 else None,
        avg_win_usd=round(gross_profit / len(wins), 2) if wins else 0.0,
        avg_loss_usd=round(-gross_loss / len(losses), 2) if losses else 0.0,
        largest_win_usd=round(max(wins), 2) if wins else 0.0,
        largest_loss_usd=round(min(losses), 2) if losses else 0.0,
        max_drawdown_usd=round(max_dd, 2),
        max_drawdown_pct=round(dd_pct, 4),
        reliable=n >= min_sample,
        note="" if n >= min_sample else f"Выборка мала (n={n}), статистика ненадёжна",
    )
