import json

import pytest

from features.track_record import (
    Anchor, LedgerEntry, LedgerError, TradeRecord,
    append_trade, canonical_json, compute_stats, daily_anchor,
    entry_hash, merkle_root, verify_chain,
)
from features.track_record.ledger import GENESIS


def trade(tid, pnl, closed="2026-11-29T10:00:00+00:00", **kw):
    d = dict(trade_id=tid, pair="BTC/USDT", direction="BUY", mode="mainnet",
             entry_price=97000.0, exit_price=97500.0, size_usd=500.0,
             fee_usd=0.55, pnl_usd=pnl, opened_at="2026-11-29T09:00:00+00:00",
             closed_at=closed, exchange_order_id="ord-" + tid)
    d.update(kw)
    return TradeRecord(**d)


def build_chain(trades, chain_id="user:1:mainnet"):
    chain = []
    for i, t in enumerate(trades):
        chain.append(append_trade(chain, chain_id, t, created_at=f"2026-11-29T10:0{i}:00+00:00"))
    return chain


def test_canonical_json_is_deterministic_and_order_independent():
    a = trade("t1", 5.0)
    b = TradeRecord(
        exchange_order_id="ord-t1", closed_at="2026-11-29T10:00:00+00:00",
        opened_at="2026-11-29T09:00:00+00:00", pnl_usd=5.0, fee_usd=0.55,
        size_usd=500.0, exit_price=97500.0, entry_price=97000.0, mode="mainnet",
        direction="BUY", pair="BTC/USDT", trade_id="t1",
    )
    assert canonical_json(a) == canonical_json(b)
    assert json.loads(canonical_json(a))["pnl_usd"] == 5.0


def test_append_links_hashes():
    chain = build_chain([trade("t1", 5), trade("t2", -3)])
    assert chain[0].prev_hash == GENESIS
    assert chain[0].seq == 0 and chain[1].seq == 1
    assert chain[1].prev_hash == chain[0].hash
    assert chain[0].hash == entry_hash(GENESIS, chain[0].canonical)


def test_verify_passes_on_untouched_chain():
    chain = build_chain([trade(f"t{i}", (-1) ** i * 4) for i in range(5)])
    assert verify_chain(chain) is True


def test_verify_detects_edited_trade():
    chain = build_chain([trade("t1", 5), trade("t2", -3)])
    # Переписываем убыточную сделку в прибыльную, не трогая hash.
    tampered = LedgerEntry(
        seq=chain[1].seq, chain_id=chain[1].chain_id, trade=trade("t2", 99),
        canonical=chain[1].canonical, prev_hash=chain[1].prev_hash,
        hash=chain[1].hash, created_at=chain[1].created_at,
    )
    with pytest.raises(LedgerError, match="изменена"):
        verify_chain([chain[0], tampered])


def test_verify_detects_deleted_losing_trade():
    chain = build_chain([trade("t1", 5), trade("t2", -8), trade("t3", 4)])
    # Удаляем убыточную t2 и пытаемся сшить t1 -> t3.
    with pytest.raises(LedgerError):
        verify_chain([chain[0], chain[2]])


def test_verify_detects_reordering():
    chain = build_chain([trade("t1", 5), trade("t2", -3)])
    with pytest.raises(LedgerError):
        verify_chain([chain[1], chain[0]])


def test_merkle_root_stable_and_sensitive():
    hs = [f"{i:064x}" for i in range(5)]
    assert merkle_root(hs) == merkle_root(list(hs))
    assert merkle_root(hs) != merkle_root(hs[:-1] + ["deadbeef"])
    assert merkle_root([]) == GENESIS
    assert merkle_root(["abc"]) == "abc"


def test_daily_anchor_groups_by_day():
    chain = build_chain([
        trade("t1", 5, closed="2026-11-29T10:00:00+00:00"),
        trade("t2", -3, closed="2026-11-29T18:00:00+00:00"),
        trade("t3", 2, closed="2026-11-30T08:00:00+00:00"),
    ])
    a = daily_anchor(chain, "2026-11-29")
    assert isinstance(a, Anchor)
    assert a.entry_count == 2 and a.first_seq == 0 and a.last_seq == 1
    assert daily_anchor(chain, "2026-12-01") is None


def test_stats_includes_losses_honestly():
    chain = build_chain([trade("t1", 10), trade("t2", -5), trade("t3", -5), trade("t4", 8)])
    s = compute_stats(chain)
    assert s.trades == 4 and s.wins == 2 and s.losses == 2
    assert s.net_pnl_usd == pytest.approx(8.0)
    assert s.gross_profit_usd == pytest.approx(18.0)
    assert s.gross_loss_usd == pytest.approx(10.0)
    assert s.profit_factor == pytest.approx(1.8)
    assert s.largest_loss_usd == pytest.approx(-5.0)
    assert not s.reliable and "n=4" in s.note


def test_stats_max_drawdown():
    # кривая PnL: +10, +5(дно −10 от пика 20? нет) ... проверим простой случай
    chain = build_chain([trade("t1", 20), trade("t2", -15), trade("t3", 5)])
    s = compute_stats(chain)
    # пик 20, провал до 5 => просадка 15, затем 10; max dd = 15, pct = 15/20
    assert s.max_drawdown_usd == pytest.approx(15.0)
    assert s.max_drawdown_pct == pytest.approx(0.75)


def test_empty_stats():
    s = compute_stats([])
    assert s.trades == 0 and s.profit_factor is None and not s.reliable


def test_entry_to_dict_json_serialisable():
    chain = build_chain([trade("t1", 5)])
    json.dumps(chain[0].to_dict(), ensure_ascii=False)
