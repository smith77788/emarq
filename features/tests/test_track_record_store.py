import sqlite3

import pytest

from features.track_record import service as tr
from features.track_record import store
from features.track_record.ledger import LedgerError, TradeRecord


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def _trade(tid, pnl, pair="BTC/USDT", mode="demo"):
    return TradeRecord(trade_id=str(tid), pair=pair, direction="BUY", mode=mode,
                       entry_price=100.0, exit_price=100.0 + pnl / 10, size_usd=1000.0,
                       fee_usd=0.5, pnl_usd=float(pnl),
                       opened_at="2026-11-29T10:00:00+00:00", closed_at="2026-11-29T11:00:00+00:00")


def test_append_builds_linked_chain():
    conn = _conn()
    chain_id = tr.chain_id_for(1, "demo")
    e0 = store.append(conn, chain_id, _trade(1, 10))
    e1 = store.append(conn, chain_id, _trade(2, -5))
    e2 = store.append(conn, chain_id, _trade(3, 7))
    assert [e.seq for e in (e0, e1, e2)] == [0, 1, 2]
    assert e1.prev_hash == e0.hash and e2.prev_hash == e1.hash
    assert store.verify(conn, chain_id) is True


def test_append_idempotent_by_trade_id():
    conn = _conn()
    chain_id = tr.chain_id_for(1, "demo")
    assert store.append(conn, chain_id, _trade(1, 10)) is not None
    assert store.append(conn, chain_id, _trade(1, 10)) is None   # дубликат не добавляется
    assert len(store.load_chain(conn, chain_id)) == 1


def test_demo_and_real_are_separate_chains():
    conn = _conn()
    store.append(conn, tr.chain_id_for(1, "demo"), _trade(1, 10, mode="demo"))
    store.append(conn, tr.chain_id_for(1, "mainnet"), _trade(2, 20, mode="mainnet"))
    assert len(store.load_chain(conn, tr.chain_id_for(1, "demo"))) == 1
    assert len(store.load_chain(conn, tr.chain_id_for(1, "mainnet"))) == 1


def test_ledger_is_append_only():
    conn = _conn()
    chain_id = tr.chain_id_for(1, "demo")
    store.append(conn, chain_id, _trade(1, 10))
    with pytest.raises(sqlite3.Error):
        conn.execute("UPDATE ledger_entries SET pnl_usd = 9999 WHERE seq = 0")
    with pytest.raises(sqlite3.Error):
        conn.execute("DELETE FROM ledger_entries WHERE seq = 0")


def test_verify_detects_tampered_canonical():
    conn = _conn()
    chain_id = tr.chain_id_for(1, "demo")
    store.append(conn, chain_id, _trade(1, 10))
    store.append(conn, chain_id, _trade(2, -5))
    # Подмена через новую БД (эмулируем переписанную историю): грузим цепочку и портим payload.
    chain = store.load_chain(conn, chain_id)
    bad = chain[:]
    from dataclasses import replace
    bad[0] = replace(bad[0], canonical='{"tampered":true}')
    from features.track_record.ledger import verify_chain
    with pytest.raises(LedgerError):
        verify_chain(bad)


def test_stats_and_api_roundtrip():
    conn = _conn()
    chain_id = tr.chain_id_for(5, "demo")
    for i, pnl in enumerate([10, -4, 6, -2, 8], 1):
        store.append(conn, chain_id, _trade(i, pnl))
    s = tr.api_stats(conn, chain_id)
    assert s["stats"]["trades"] == 5 and s["stats"]["wins"] == 3 and s["verifiable"] is True
    assert s["stats"]["reliable"] is False   # < 30
    ent = tr.api_entries(conn, chain_id, limit=2, offset=0)
    assert ent["total"] == 5 and len(ent["entries"]) == 2
    v = tr.api_verify(conn, chain_id)
    assert v["valid"] is True and v["entries"] == 5 and v["head_hash"]


def test_daily_anchor_saved():
    conn = _conn()
    chain_id = tr.chain_id_for(1, "demo")
    store.append(conn, chain_id, _trade(1, 10))
    store.append(conn, chain_id, _trade(2, 5))
    anchor = store.build_and_save_anchor(conn, chain_id, "2026-11-29")
    assert anchor is not None and anchor.entry_count == 2 and len(anchor.merkle_root) == 64
    # идемпотентно
    again = store.build_and_save_anchor(conn, chain_id, "2026-11-29")
    assert again.merkle_root == anchor.merkle_root
