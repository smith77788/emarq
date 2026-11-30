"""#4: источник данных лиг из трек-рекорда #8 и автосоздание сезона.

Конвертер цепочки #8 → StrategyResult живёт в адаптере features.integration
(единственный слой, которому можно связывать фичи), поэтому тестируем его оттуда.
"""
import sqlite3
from datetime import datetime, timedelta, timezone

from features import integration
from features.battle_leagues import service as bl
from features.battle_leagues import store
from features.battle_leagues.ranking import League


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def test_result_from_trades_equity_math():
    # cap_base = max size = 1000; net = +120 → return 0.12
    sizes = [1000.0, 1000.0, 1000.0]
    pnls = [100.0, -40.0, 60.0]
    r = integration.league_result_from_trades(7, League.BALANCED, sizes, pnls)
    assert r is not None
    assert r.trades == 3
    assert abs(r.return_pct - 0.12) < 1e-9
    # просадка эквити: пик 1100 после 1-й, провал до 1060 → 40/1100
    assert abs(r.max_dd - (40.0 / 1100.0)) < 1e-6
    assert r.league is League.BALANCED


def test_empty_chain_is_none():
    assert integration.league_result_from_trades(1, League.GROWTH, [], []) is None


def test_no_losses_gives_zero_ruin():
    r = integration.league_result_from_trades(1, League.GROWTH, [500.0] * 5, [10.0, 20.0, 5.0, 8.0, 12.0])
    assert r.p_ruin == 0.0


def test_ruin_rises_for_losing_strategy():
    # Отрицательное матожидание + заметный риск на сделку → p_ruin > 0.
    pnls = [-50.0, -50.0, 30.0, -50.0, -50.0, 30.0, -50.0, -50.0] * 5
    r = integration.league_result_from_trades(2, League.GROWTH, [200.0] * len(pnls), pnls)
    assert r.p_ruin > 0.0
    assert r.return_pct < 0


def test_result_from_chain_reads_track_record():
    # Собираем мини-цепочку через трек-рекорд и проверяем конвертацию.
    from features.track_record import service as tr
    from features.track_record import store as track_store
    from features.track_record.ledger import TradeRecord

    tconn = sqlite3.connect(":memory:")
    track_store.init_schema(tconn)
    chain_id = tr.chain_id_for(5, "mainnet")
    for i, pnl in enumerate([40.0, -10.0, 25.0], 1):
        track_store.append(tconn, chain_id, TradeRecord(
            trade_id=str(i), pair="BTC/USDT", direction="BUY", mode="mainnet",
            entry_price=100.0, exit_price=101.0, size_usd=1000.0, fee_usd=0.5, pnl_usd=pnl,
            opened_at="2026-11-29T10:00:00+00:00", closed_at="2026-11-29T11:00:00+00:00"))
    chain = track_store.load_chain(tconn, chain_id)
    r = integration.league_result_from_chain(5, League.CONSERVATIVE, chain)
    assert r.trades == 3 and abs(r.return_pct - 0.055) < 1e-9


def test_ensure_current_season_creates_and_reuses():
    conn = _conn()
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    s1 = bl.ensure_current_season(conn, now)
    assert s1 is not None and s1["status"] == "active"
    # В пределах окна — тот же сезон.
    s2 = bl.ensure_current_season(conn, now + timedelta(days=3))
    assert s2["id"] == s1["id"]


def test_ensure_current_season_rolls_over_after_expiry():
    conn = _conn()
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    s1 = bl.ensure_current_season(conn, now)
    s2 = bl.ensure_current_season(conn, now + timedelta(weeks=bl.SEASON_WEEKS, days=1))
    assert s2["id"] != s1["id"]
    # Старый сезон закрыт.
    old = conn.execute("SELECT status FROM seasons WHERE id = ?", (s1["id"],)).fetchone()
    assert old[0] == "finished"
