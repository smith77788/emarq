"""#5 проводка: hash-chain фонда (store), заявки/идемпотентность (service), адаптер."""
import sqlite3

from features import integration
from features.support_pool import service as pool
from features.support_pool import store


def _conn():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    return conn


_GOOD = {"guard_respected": True, "within_profile_risk": True, "news_stop_enabled": True}


def test_ledger_balance_and_hash_chain():
    conn = _conn()
    store.record_contribution(conn, "1", 50.0)
    store.record_contribution(conn, "2", 30.0)
    assert store.balance(conn) == 80.0
    assert store.verify_chain(conn) is True
    store.record_payout(conn, "1", 20.0)
    assert store.balance(conn) == 60.0
    assert store.verify_chain(conn) is True


def test_hash_chain_detects_tamper():
    conn = _conn()
    store.record_contribution(conn, "1", 50.0)
    conn.execute("UPDATE pool_ledger SET mints_cm = 999999 WHERE id = 1")
    assert store.verify_chain(conn) is False


def test_api_pool_shape_and_disclaimer():
    conn = _conn()
    store.record_contribution(conn, "1", 100.0)
    out = pool.api_pool(conn)
    assert out["balance_mints"] == 100.0 and out["verifiable"] is True
    assert "не страховка" in out["disclaimer"]


def test_claim_rejected_when_rules_broken():
    conn = _conn()
    store.record_contribution(conn, "pool", 1000.0)
    bad = {"guard_respected": False, "within_profile_risk": True, "news_stop_enabled": True}
    out = pool.submit_claim(conn, "7", 0.20, 400.0, bad)
    assert out["eligible"] is False and out["credit_mints"] == 0.0
    assert out["rules_failed"]


def test_claim_rejected_when_pool_empty():
    conn = _conn()
    out = pool.submit_claim(conn, "7", 0.20, 400.0, _GOOD)
    assert out["eligible"] is False and "нет средств" in out["reason"]


def test_claim_approved_pays_and_is_idempotent():
    conn = _conn()
    store.record_contribution(conn, "pool", 1000.0)
    # Просадка 20%, убыток $400, правила соблюдены → 25% от 400 = 100 Mints (= месячный лимит).
    out = pool.submit_claim(conn, "7", 0.20, 400.0, _GOOD)
    assert out["eligible"] is True and out["credit_mints"] == 100.0 and out["recorded"] is True
    assert store.balance(conn) == 900.0        # выплата списана с фонда
    # Повторная заявка за тот же месяц ничего не платит.
    again = pool.submit_claim(conn, "7", 0.20, 400.0, _GOOD)
    assert again["recorded"] is False and again["credit_mints"] == 0.0
    assert store.balance(conn) == 900.0


def test_contribution_is_ten_percent():
    conn = _conn()
    rec = integration.record_pool_contribution(conn, 7, 50.0)
    assert rec is not None and rec["mints"] == 5.0   # 10% от 50
    assert store.balance(conn) == 5.0


def test_conduct_from_real_news_pref():
    # news_stop отключён у пользователя → within conduct news_stop_enabled False.
    conn = _conn()
    from features.news_autostop import store as news_store
    news_store.init_schema(conn)
    # нужны схемы risk_profile и track_record для pool_conduct
    from features.risk_profile import store as rp_store
    from features.track_record import store as track_store
    rp_store.init_schema(conn)
    track_store.init_schema(conn)
    conn.execute("INSERT INTO news_stop_prefs (user_id, enabled) VALUES (7, 0)")
    conduct = integration.pool_conduct(conn, 7)
    assert conduct["news_stop_enabled"] is False
    assert conduct["within_profile_risk"] is True     # нет сделок → риск 0 ≤ потолок
