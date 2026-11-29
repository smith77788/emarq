import sqlite3

import pytest

from features.battle_leagues import (
    BattleSide, League, LeaderOrder, RANK_MIN_TRADES, StrategyResult, copy_order, rank_league,
    risk_adjusted_score, ruin_penalty, run_battle,
)
from features.battle_leagues import service, store
from features.risk_of_ruin import AccountState
from features.risk_profile import default_profile, score_answers

RECKLESS = StrategyResult(1, League.GROWTH, 60, return_pct=0.50, max_dd=0.40, p_ruin=0.30)
STEADY = StrategyResult(2, League.GROWTH, 60, return_pct=0.12, max_dd=0.08, p_ruin=0.02)


def test_ruin_penalty_monotonic():
    assert ruin_penalty(0.05) == 1.0
    assert ruin_penalty(0.10) == pytest.approx(0.5)
    assert ruin_penalty(0.20) == pytest.approx(0.25)
    assert ruin_penalty(0.02) == 1.0


def test_reckless_ranks_below_steady():
    # Голая доходность у безрассудного выше (50% vs 12%), но рейтинг ставит осторожного первым.
    assert RECKLESS.return_pct > STEADY.return_pct
    assert risk_adjusted_score(STEADY) > risk_adjusted_score(RECKLESS)
    table = rank_league([RECKLESS, STEADY])
    first = next(e for e in table if e.rank == 1)
    assert first.strategy_id == 2


def test_dd_floor_prevents_blowup():
    tiny_dd = StrategyResult(3, League.BALANCED, 40, return_pct=0.10, max_dd=0.0, p_ruin=0.0)
    # просадка 0 не даёт бесконечный счёт — делим на пол 2%
    assert risk_adjusted_score(tiny_dd) == pytest.approx(0.10 / 0.02)


def test_negative_return_scores_below_zero():
    loser = StrategyResult(4, League.BALANCED, 40, return_pct=-0.10, max_dd=0.15, p_ruin=0.0)
    assert risk_adjusted_score(loser) < 0


def test_min_trades_gate():
    few = StrategyResult(5, League.BALANCED, RANK_MIN_TRADES - 1, return_pct=0.30, max_dd=0.05, p_ruin=0.0)
    many = StrategyResult(6, League.BALANCED, RANK_MIN_TRADES, return_pct=0.05, max_dd=0.05, p_ruin=0.0)
    table = rank_league([few, many])
    by_id = {e.strategy_id: e for e in table}
    assert by_id[5].rank is None and not by_id[5].ranked      # мало сделок — вне зачёта
    assert by_id[6].rank == 1 and by_id[6].ranked             # даже с меньшим доходом


def test_battle_winner_is_risk_adjusted():
    r = run_battle(BattleSide(1, 0.50, 0.40, 0.30), BattleSide(2, 0.12, 0.08, 0.02))
    assert r.winner_id == 2                                   # не тот, у кого выше доход
    assert r.to_dict()["a_return_pct"] == 0.50


def test_battle_tie():
    r = run_battle(BattleSide(1, 0.10, 0.10), BattleSide(2, 0.10, 0.10))
    assert r.winner_id is None


def test_copy_leader_capped_by_profile_and_guard():
    # Лидер рискует 3% на сделку; копирующий — консервативный профиль (потолок 0.5%).
    profile = default_profile()
    state = AccountState(balance=1000, peak_equity=1000, day_start_balance=1000, r_multiples=())
    dec = copy_order(LeaderOrder("BTC/USDT", "BUY", risk_per_trade=0.03, reward_risk=1.5), profile, state)
    assert dec.capped_by_profile
    assert dec.risk_per_trade <= 0.005                        # не выше потолка профиля
    assert "снижен до вашего профиля" in dec.reason
    assert dec.decision in ("allow", "reduce", "halt")


def test_copy_leader_halts_on_blown_account():
    profile = score_answers({"experience": "gt3y", "drawdown": "30", "horizon": "gt3y",
                             "savings_share": "lt10", "reaction": "wait", "goal": "aggressive",
                             "funds_source": "free"})
    blown = AccountState(balance=800, peak_equity=1000, day_start_balance=1000, r_multiples=())  # −20% от пика
    dec = copy_order(LeaderOrder("BTC/USDT", "BUY", 0.01, 1.5), profile, blown)
    assert dec.decision == "halt"


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


def test_season_table_and_api():
    conn = _conn()
    sid = store.create_season(conn, "Сезон 1", "2026-11-01", "2026-11-29")
    service.recompute_league(conn, sid, [RECKLESS, STEADY])
    cur = service.api_current(conn)
    assert cur["season"]["id"] == sid and "учитывает риск" in cur["ranking_note"]
    assert [c["key"] for c in cur["columns"]] == ["return_pct", "max_dd", "p_ruin", "score"]
    table = service.api_table(conn, "growth")
    assert table["rows"][0]["strategy_id"] == 2 and table["rows"][0]["rank"] == 1
    with pytest.raises(ValueError):
        service.api_table(conn, "unknown")


def test_battle_api_roundtrip():
    conn = _conn()
    out = service.api_create_battle(conn, {
        "a": {"strategy_id": 1, "return_pct": 0.5, "max_dd": 0.4, "p_ruin": 0.3},
        "b": {"strategy_id": 2, "return_pct": 0.12, "max_dd": 0.08, "p_ruin": 0.02},
        "starts_at": "2026-11-22", "ends_at": "2026-11-29"})
    assert out["winner_id"] == 2
    assert service.api_get_battle(conn, out["id"])["winner_id"] == 2
    assert service.api_get_battle(conn, 999) is None


def test_no_active_season():
    conn = _conn()
    assert service.api_current(conn)["season"] is None
    assert service.api_table(conn, "balanced")["rows"] == []
