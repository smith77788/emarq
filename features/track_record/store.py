"""SQLite-хранилище #8 (схема из docs/specs/08-verifiable-track-record.md).

Таблица ledger_entries — только на добавление (триггеры запрещают UPDATE/DELETE),
поэтому убыточные сделки нельзя удалить или переписать задним числом. Цепочка
восстанавливается из canonical_json, так что verify_chain пересчитывает хеши
независимо от сохранённых значений. Только stdlib sqlite3 + чистый движок ledger.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from .ledger import (
    GENESIS, Anchor, LedgerEntry, TradeRecord, canonical_json, compute_stats,
    daily_anchor, entry_hash, verify_chain,
)

DDL = """
CREATE TABLE IF NOT EXISTS ledger_entries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chain_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  trade_id TEXT,
  canonical_json TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(chain_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_ledger_chain ON ledger_entries (chain_id, seq);
CREATE TABLE IF NOT EXISTS ledger_anchors (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chain_id TEXT, day TEXT, first_seq INTEGER, last_seq INTEGER,
  merkle_root TEXT, published_to TEXT, tx_id TEXT, published_at TEXT,
  UNIQUE(chain_id, day)
);
CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger_entries
  BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger_entries
  BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END;
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def _row_to_entry(r) -> LedgerEntry:
    trade = TradeRecord(**json.loads(r[3]))
    return LedgerEntry(seq=r[1], chain_id=r[0], trade=trade, canonical=r[3],
                       prev_hash=r[4], hash=r[5], created_at=r[6])


def load_chain(conn: sqlite3.Connection, chain_id: str) -> list[LedgerEntry]:
    rows = conn.execute(
        """SELECT chain_id, seq, trade_id, canonical_json, prev_hash, hash, created_at
           FROM ledger_entries WHERE chain_id = ? ORDER BY seq""",
        (chain_id,),
    ).fetchall()
    return [_row_to_entry(r) for r in rows]


def has_trade(conn: sqlite3.Connection, chain_id: str, trade_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM ledger_entries WHERE chain_id = ? AND trade_id = ? LIMIT 1",
        (chain_id, str(trade_id)),
    ).fetchone() is not None


def append(conn: sqlite3.Connection, chain_id: str, trade: TradeRecord,
           created_at: str | None = None) -> LedgerEntry | None:
    """Добавляет сделку в конец цепочки. Идемпотентно по trade_id (повтор → None).

    Атомарно: BEGIN IMMEDIATE фиксирует seq/prev_hash от гонок между закрытиями.
    """
    created = created_at or datetime.now(timezone.utc).isoformat()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM ledger_entries WHERE chain_id = ? AND trade_id = ? LIMIT 1",
                        (chain_id, trade.trade_id)).fetchone() is not None:
            conn.execute("ROLLBACK")
            return None
        row = conn.execute(
            "SELECT seq, hash FROM ledger_entries WHERE chain_id = ? ORDER BY seq DESC LIMIT 1",
            (chain_id,),
        ).fetchone()
        prev_hash = row[1] if row else GENESIS
        seq = (row[0] + 1) if row else 0
        payload = canonical_json(trade)
        h = entry_hash(prev_hash, payload)
        conn.execute(
            """INSERT INTO ledger_entries (chain_id, seq, trade_id, canonical_json, prev_hash, hash, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (chain_id, seq, trade.trade_id, payload, prev_hash, h, created),
        )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return LedgerEntry(seq=seq, chain_id=chain_id, trade=trade, canonical=payload,
                       prev_hash=prev_hash, hash=h, created_at=created)


def verify(conn: sqlite3.Connection, chain_id: str) -> bool:
    """True, если цепочка цела; иначе ledger.LedgerError с seq первой нарушенной записи."""
    return verify_chain(load_chain(conn, chain_id))


def stats(conn: sqlite3.Connection, chain_id: str, min_sample: int = 30):
    return compute_stats(load_chain(conn, chain_id), min_sample)


def build_and_save_anchor(conn: sqlite3.Connection, chain_id: str, day: str) -> Anchor | None:
    """Строит Merkle-якорь за день и сохраняет (идемпотентно по chain_id+day)."""
    anchor = daily_anchor(load_chain(conn, chain_id), day)
    if anchor is None:
        return None
    conn.execute(
        """INSERT INTO ledger_anchors (chain_id, day, first_seq, last_seq, merkle_root, published_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(chain_id, day) DO UPDATE SET first_seq=excluded.first_seq,
             last_seq=excluded.last_seq, merkle_root=excluded.merkle_root,
             published_at=excluded.published_at""",
        (anchor.chain_id, anchor.day, anchor.first_seq, anchor.last_seq, anchor.merkle_root,
         datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    return anchor


def chain_ids(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT chain_id FROM ledger_entries").fetchall()]
