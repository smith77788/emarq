"""#10 проводка: store (БД), service (API/начисления) и адаптер трек-рекорда #8."""
import sqlite3

import pytest

from features import integration
from features.trust_wallet import service as tw
from features.trust_wallet import store
from features.trust_wallet.trust import StrategyHistory, compute_trust


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def _history(strategy_id="7", age_days=120, trades=80, demo=False):
    return StrategyHistory(
        strategy_id=strategy_id, age_days=age_days, trades=trades,
        monthly_returns=[0.05, -0.02, 0.04, 0.03], max_drawdown_pct=0.08, p_ruin=0.02,
        declared_profile="balanced", realized_max_risk_per_trade=0.006, is_demo=demo)


def test_trust_upsert_and_get_roundtrip():
    conn = _conn()
    result = compute_trust(_history())
    store.upsert_trust(conn, "7", result)
    got = store.get_trust(conn, "7")
    assert got is not None and got["strategy_id"] == "7"
    assert got["score"] == result.score and got["reliable"] is True
    assert "components" in got and "tenure" in got["components"]


def test_api_trust_unrated_is_honest():
    conn = _conn()
    out = tw.api_trust(conn, "999")
    assert out["rated"] is False and "не рассчитан" in out["note"]


def test_start_copy_idempotent_and_stop():
    conn = _conn()
    r1 = tw.api_copy_start(conn, "100", "7", 500.0, _history())
    r2 = tw.api_copy_start(conn, "100", "7", 500.0, _history())
    assert r1["relation"]["id"] == r2["relation"]["id"]          # не создаёт дубль
    assert len(store.relations_for_strategy(conn, "7")) == 1
    assert tw.api_copy_stop(conn, "100", "7")["ok"] is True
    assert store.active_relation(conn, "100", "7") is None


def test_copy_blocked_below_thresholds():
    conn = _conn()
    with pytest.raises(tw.CopyNotAllowed):
        tw.api_copy_start(conn, "100", "7", 500.0, _history(age_days=10, trades=5))
    with pytest.raises(tw.CopyNotAllowed):
        tw.api_copy_start(conn, "100", "7", 500.0, _history(demo=True))


def test_settle_period_high_water_mark_and_idempotent():
    conn = _conn()
    rel = tw.api_copy_start(conn, "100", "7", 1000.0, _history())["relation"]
    # Первый период: прибыль копирующего +200 → автору 10% = 20 Mints.
    out = tw.settle_period(conn, rel, 200.0, "2026-11")
    assert out["recorded"] is True and out["fee_mints"] == 20.0
    # Тот же период повторно — не начисляет дважды.
    again = tw.settle_period(conn, dict(rel, high_water_mark=200.0), 200.0, "2026-11")
    assert again["recorded"] is False
    # Прибыль просела и восстановилась ровно до HWM → ничего (high-water mark).
    rel2 = store.active_relation(conn, "100", "7")
    assert rel2["high_water_mark"] == 200.0
    flat = tw.settle_period(conn, rel2, 200.0, "2026-12")
    assert flat["fee_mints"] == 0.0 and flat["recorded"] is False
    # Новый максимум +300 → автору 10% с прироста 100 = 10.
    gain = tw.settle_period(conn, rel2, 300.0, "2026-12b")
    assert gain["fee_mints"] == 10.0 and gain["recorded"] is True


def test_author_earnings_aggregate_only():
    conn = _conn()
    rel = tw.api_copy_start(conn, "100", "7", 1000.0, _history())["relation"]
    tw.settle_period(conn, rel, 200.0, "2026-11")
    agg = tw.api_author_earnings(conn, ["7"])
    assert agg["total_mints"] == 20.0 and agg["periods"] == 1
    # Агрегат не раскрывает follower_id.
    assert all("follower" not in str(k) for k in agg["entries"][0].keys())


def test_trust_history_from_track_record_chain():
    from features.track_record import service as trs
    from features.track_record import store as track_store
    from features.track_record.ledger import TradeRecord

    tconn = sqlite3.connect(":memory:")
    track_store.init_schema(tconn)
    chain_id = trs.chain_id_for(7, "mainnet")
    for i, (pnl, month) in enumerate([(40, "01"), (-10, "01"), (25, "02"), (30, "03")], 1):
        track_store.append(tconn, chain_id, TradeRecord(
            trade_id=str(i), pair="BTC/USDT", direction="BUY", mode="mainnet",
            entry_price=100.0, exit_price=101.0, size_usd=1000.0, fee_usd=0.5, pnl_usd=float(pnl),
            opened_at=f"2026-{month}-01T10:00:00+00:00", closed_at=f"2026-{month}-15T11:00:00+00:00"))
    chain = track_store.load_chain(tconn, chain_id)
    h = integration.trust_history_from_chain(7, chain, "balanced", is_demo=False)
    assert h.trades == 4 and h.strategy_id == "7"
    assert len(h.monthly_returns) == 3        # три разных месяца
    assert h.age_days >= 50 and h.is_demo is False
    assert 0 <= h.max_drawdown_pct <= 1 and 0 <= h.p_ruin <= 1
