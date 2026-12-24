"""Тесты адаптера подключения фич к платформе (части без базовых зависимостей)."""
import asyncio
import sqlite3

import pytest

from features import integration
from features.risk_profile import Profile, score_answers, store as rp_store


def _conn():
    return sqlite3.connect(":memory:")


def test_init_feature_schemas_creates_all_tables():
    conn = _conn()
    integration.init_feature_schemas(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"notification_prefs", "notification_queue", "risk_profiles",
            "shadow_trades", "league_entries", "battles", "seasons"} <= tables


def test_guard_config_defaults_conservative_without_survey():
    conn = _conn()
    integration.init_feature_schemas(conn)
    cfg = integration.guard_config_for(conn, user_id=1)      # опроса нет
    assert cfg.max_risk_per_trade == 0.005                   # conservative


def test_guard_config_follows_saved_profile():
    conn = _conn()
    integration.init_feature_schemas(conn)
    profile = score_answers({"experience": "gt3y", "drawdown": "30", "horizon": "gt3y",
                             "savings_share": "lt10", "reaction": "wait", "goal": "aggressive",
                             "funds_source": "free"})
    assert profile.profile is Profile.GROWTH
    rp_store.save(conn, 1, profile)
    cfg = integration.guard_config_for(conn, 1)
    assert cfg.max_risk_per_trade == 0.01 and cfg.kill_switch == 0.20


def test_brand_from_config_is_populated():
    brand = integration.brand_from_config()
    assert brand.name == "BinoDex App" and "Не врёт" in brand.slogan
    assert "BinoDex App" in brand.footer_html()


def test_notify_routes_critical_through_quiet_mode():
    conn = _conn()
    integration.init_feature_schemas(conn)
    # пользователь в режиме дайджеста
    from features.quiet_mode import NotificationPrefs
    from features.quiet_mode import store as quiet_store
    quiet_store.save_prefs(conn, NotificationPrefs(1, "digest"))
    sent = []

    async def send(uid, text, silent):
        sent.append((uid, text, silent))

    async def run():
        # обычная карточка цикла в дайджесте — в очередь, не беспокоит
        d1 = await integration.route_user_notification(1, "cycle_card", "цикл", send, conn=conn)
        # критичное (HALT из #2) — проходит сразу со звуком
        d2 = await integration.route_user_notification(1, "guard_halt", "СТОП", send, conn=conn)
        return d1, d2

    d1, d2 = asyncio.run(run())
    assert d1.action.value == "queue" and d2.action.value == "send" and not d2.silent
    assert [s[1] for s in sent] == ["СТОП"]

