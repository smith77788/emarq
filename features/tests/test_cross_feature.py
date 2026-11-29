"""Интеграционные тесты связок между фичами (#2/#6/#9/#11/#4).

Покрывают пути, которые свяжутся при подключении хуков базы (docs/integration-11-06.md),
чтобы поломка на стыке ловилась сразу, а не после интеграции.
"""
import sqlite3
from datetime import date, datetime, timezone

import pytest

from features.risk_of_ruin import AccountState, Decision, GuardConfig, OrderRisk, evaluate
from features.risk_profile import (
    ABSOLUTE_MAX_RISK, Profile, default_profile, effective_risk, quote_override, score_answers,
)
from features.risk_profile import service as rp_service, store as rp_store
from features.quiet_mode import Action, Event, Mode, NotificationPrefs, Severity, route
from features.quiet_mode.router import EXCHANGE_API_ERROR, GUARD_HALT, NEWS_AUTOSTOP
from features.battle_leagues import League, LeaderOrder, StrategyResult, copy_order, rank_league
from features.demo_shadow import Candle, ShadowSignal, ShadowTradeRow, build_summary, simulate_shadow
from features.demo_shadow import service as shadow_service, store as shadow_store
from features.trade_explainer import OrderPlan, Signal

UTC = timezone.utc

CONSERVATIVE_ANSWERS = {"experience": "none", "drawdown": "5", "horizon": "lt3m",
                        "savings_share": "gt50", "reaction": "close_all", "goal": "preserve",
                        "funds_source": "needed_1y"}
AGGRESSIVE_ANSWERS = {"experience": "gt3y", "drawdown": "30", "horizon": "gt3y",
                      "savings_share": "lt10", "reaction": "wait", "goal": "aggressive",
                      "funds_source": "free"}


def _flat_account():
    return AccountState(balance=1000, peak_equity=1000, day_start_balance=1000, r_multiples=())


# ───────────────────────── #6 риск-профиль ↔ #2 guard ─────────────────────────

def test_profile_ceiling_is_enforced_by_guard():
    """Риск, запрошенный выше потолка профиля, guard режет до потолка перед сделкой."""
    profile = score_answers(AGGRESSIVE_ANSWERS)             # growth, потолок 1%
    assert profile.profile is Profile.GROWTH
    cfg = profile.to_guard_config()
    assert cfg.max_risk_per_trade == 0.01
    g = evaluate(_flat_account(), OrderRisk(risk_per_trade=0.05, reward_risk=1.5), cfg)
    assert g.decision is Decision.REDUCE and g.risk_per_trade <= 0.01


def test_conservative_defaults_until_survey_taken():
    """Пока опрос не пройден, действует консервативный потолок 0.5%, а не что попало."""
    conn = sqlite3.connect(":memory:")
    rp_store.init_schema(conn)
    profile = rp_service.current_profile(conn, user_id=1)   # опроса нет
    assert profile.is_default and profile.profile is Profile.CONSERVATIVE
    cfg = profile.to_guard_config()
    assert cfg.max_risk_per_trade == 0.005
    g = evaluate(_flat_account(), OrderRisk(risk_per_trade=0.05, reward_risk=1.5), cfg)
    assert g.risk_per_trade <= 0.005


@pytest.mark.parametrize("hard_field", [{"funds_source": "needed_1y"}, {"savings_share": "gt50"}])
def test_hard_rule_overrides_aggressive_answers(hard_field):
    """Даже при агрессивных ответах 'деньги нужны в течение года' / '>50% сбережений' → conservative."""
    profile = score_answers({**AGGRESSIVE_ANSWERS, **hard_field})
    assert profile.profile is Profile.CONSERVATIVE and profile.caps   # cap зафиксирован: профиль понижен
    assert profile.to_guard_config().max_risk_per_trade == 0.005


@pytest.mark.parametrize("answers", [CONSERVATIVE_ANSWERS, AGGRESSIVE_ANSWERS])
def test_risk_above_2pct_never_enabled(answers):
    """Больше 2% на сделку не включается ни при каком профиле, даже с подтверждением."""
    profile = score_answers(answers)
    q = quote_override(profile, 0.05, reward_risk=1.5, paths=600)
    assert not q.allowed                                    # >2% вообще нельзя подтвердить
    assert effective_risk(profile, 0.05, q, confirmed=True) <= profile.limits.max_risk_per_trade
    assert profile.limits.max_risk_per_trade <= ABSOLUTE_MAX_RISK


def test_martingale_is_rejected_everywhere():
    """Мартингейл отклоняется и профилем, и guard #2."""
    profile = score_answers(AGGRESSIVE_ANSWERS)
    q = quote_override(profile, 0.005, reward_risk=1.5, martingale_multiplier=2)
    assert not q.allowed and "артингейл" in q.text
    g = evaluate(_flat_account(),
                 OrderRisk(risk_per_trade=0.01, reward_risk=1.5, martingale_multiplier=2.0),
                 profile.to_guard_config())
    assert g.decision is Decision.HALT


# ───────────────────────── #11 тихий режим: критичное всегда ─────────────────────────

@pytest.mark.parametrize("mode", [Mode.LIVE, Mode.CALM, Mode.DIGEST])
@pytest.mark.parametrize("kind", [GUARD_HALT, NEWS_AUTOSTOP, EXCHANGE_API_ERROR])
def test_critical_events_always_delivered(mode, kind):
    """Kill switch / дневной стоп (guard_halt), авто-стоп, ошибки биржи проходят в любом режиме."""
    prefs = NotificationPrefs(user_id=1, mode=mode)
    d = route(prefs, Event(kind))
    assert d.action is Action.SEND and d.silent is False


def test_guard_halt_flows_into_notification_as_critical():
    """HALT из #2 на пробитом счёте доставляется даже в режиме дайджеста."""
    blown = AccountState(balance=800, peak_equity=1000, day_start_balance=1000, r_multiples=())
    g = evaluate(blown, OrderRisk(risk_per_trade=0.005, reward_risk=1.5),
                 default_profile().to_guard_config())
    assert g.decision is Decision.HALT
    prefs = NotificationPrefs(user_id=1, mode=Mode.DIGEST)
    d = route(prefs, Event(GUARD_HALT, Severity.CRITICAL, payload={"reason": g.reason}))
    assert d.action is Action.SEND and not d.silent


def test_ordinary_cycle_card_is_queued_in_digest():
    """Обычная карточка цикла в режиме дайджеста не беспокоит — уходит в очередь."""
    from features.quiet_mode.router import CYCLE_CARD
    d = route(NotificationPrefs(user_id=1, mode=Mode.DIGEST), Event(CYCLE_CARD))
    assert d.action is Action.QUEUE


# ───────────────────────── #4 копирование лидера через профиль копирующего ─────────────────────────

def test_copy_does_not_inherit_leader_risk():
    """Лидер на 3% риска: консервативный копирующий получает свой потолок, а не риск лидера."""
    copier = default_profile()                              # conservative, 0.5%
    leader = LeaderOrder("BTC/USDT", "BUY", risk_per_trade=0.03, reward_risk=1.5, leverage=10)
    dec = copy_order(leader, copier, _flat_account())
    assert dec.capped_by_profile
    assert dec.risk_per_trade <= 0.005                      # не 3% лидера
    assert dec.leverage <= 1.0                              # плечо тоже под профиль копирующего


def test_copy_blocked_when_copier_account_is_in_drawdown():
    """Копирование проходит guard копирующего: на просадке — HALT, сделки лидера не копируются."""
    copier = score_answers(AGGRESSIVE_ANSWERS)
    blown = AccountState(balance=790, peak_equity=1000, day_start_balance=1000, r_multiples=())
    dec = copy_order(LeaderOrder("BTC/USDT", "BUY", 0.01, 1.5), copier, blown)
    assert dec.decision == "halt" and dec.risk_per_trade == 0.0


# ───────────────────────── #9 демо-тень изолирована от рейтингов и трек-рекорда ─────────────────────────

def test_shadow_trades_stored_separately_from_leagues():
    """Демо-сделки живут в своей таблице shadow_trades, не в league_entries."""
    conn = sqlite3.connect(":memory:")
    shadow_store.init_schema(conn)
    sig = ShadowSignal("BTC/USDT", "BUY", 100, 98, 104, signal_id=1)
    shadow_service.run_shadow(conn, 1, sig, [Candle(105, 100, 104)], 1000)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "shadow_trades" in tables and "league_entries" not in tables


def test_shadow_rows_cannot_feed_the_league_ranking():
    """Строка демо-сделки не является StrategyResult — её нельзя подать в рейтинг лиги."""
    row = ShadowTradeRow("BTC/USDT", "BUY", "tp", 12.0, "skipped")
    assert not isinstance(row, StrategyResult)
    assert not hasattr(row, "score") and not hasattr(row, "league")
    # рейтинг строится только из StrategyResult (трек-рекорд #8), демо туда не попадает
    table = rank_league([StrategyResult(1, League.GROWTH, 40, 0.1, 0.05, 0.0)])
    assert all(isinstance(e.strategy_id, int) for e in table)


def test_shadow_output_is_marked_virtual():
    """Любой экран демо честно помечен как виртуальная торговля."""
    summary = build_summary([ShadowTradeRow("BTC/USDT", "BUY", "tp", 5.0, "taken")])
    assert "виртуальная торговля" in summary.to_telegram_html().lower()
    res = simulate_shadow(ShadowSignal("BTC/USDT", "BUY", 100, 98, 104),
                          [Candle(101, 97, 98)], 1000)
    card = shadow_service.lesson_card(
        res,
        Signal("BTC/USDT", "BUY", price=100, rsi=28),
        OrderPlan(balance=1000, risk_per_trade=0.005, sl_pct=0.02, tp_pct=0.04))
    assert "Реальные деньги не участвуют" in card["disclaimer"]
