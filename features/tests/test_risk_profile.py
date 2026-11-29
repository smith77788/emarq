import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from features.risk_of_ruin import GuardConfig
from features.risk_profile import (
    ABSOLUTE_MAX_RISK, LIMITS, MAX_SCORE, QUESTIONS, Profile, accept_llm_summary, clamp_leverage,
    default_profile, effective_risk, public_questions, quote_override, score_answers, summary_text,
)
from features.risk_profile import service, store
from features.risk_profile.llm import build_llm_prompt
from features.trade_explainer import find_forbidden_claims

UTC = timezone.utc

AGGRESSIVE = {"experience": "gt3y", "drawdown": "30", "horizon": "gt3y", "savings_share": "lt10",
              "reaction": "wait", "goal": "aggressive", "funds_source": "free"}
MODERATE = {"experience": "1to3y", "drawdown": "20", "horizon": "1to3y", "savings_share": "10to25",
            "reaction": "wait", "goal": "moderate", "funds_source": "free"}
CAREFUL = {"experience": "none", "drawdown": "5", "horizon": "lt3m", "savings_share": "25to50",
           "reaction": "close_all", "goal": "preserve", "funds_source": "free"}


def test_seven_questions_and_points_hidden():
    assert len(QUESTIONS) == 7 and MAX_SCORE == 19
    assert all("points" not in o for q in public_questions() for o in q["options"])


def test_limits_table_matches_spec():
    assert LIMITS[Profile.CONSERVATIVE].max_risk_per_trade == 0.005
    assert LIMITS[Profile.CONSERVATIVE].max_leverage == 1
    assert LIMITS[Profile.BALANCED].kill_switch == 0.15
    assert LIMITS[Profile.GROWTH].max_risk_per_trade == 0.01
    assert LIMITS[Profile.GROWTH].kill_switch == 0.20
    assert max(l.max_leverage for l in LIMITS.values()) <= 3
    assert all(l.max_risk_per_trade <= 0.01 for l in LIMITS.values())


def test_profiles_by_answers():
    assert score_answers(AGGRESSIVE).profile is Profile.GROWTH
    assert score_answers(MODERATE).profile is Profile.BALANCED
    assert score_answers(CAREFUL).profile is Profile.CONSERVATIVE


@pytest.mark.parametrize("override", [{"funds_source": "needed_1y"}, {"savings_share": "gt50"},
                                      {"drawdown": "10"}])
def test_hard_rules_force_conservative(override):
    p = score_answers({**AGGRESSIVE, **override})
    assert p.profile is Profile.CONSERVATIVE and p.caps


def test_no_experience_caps_at_balanced():
    assert score_answers({**AGGRESSIVE, "experience": "none"}).profile is Profile.BALANCED


def test_buy_more_not_rewarded_and_warned():
    wait = score_answers(AGGRESSIVE)
    buy = score_answers({**AGGRESSIVE, "reaction": "buy_more"})
    assert buy.score < wait.score
    assert any("мартингейл" in w for w in buy.warnings)


def test_validation():
    with pytest.raises(ValueError):
        score_answers({"experience": "none"})
    with pytest.raises(ValueError):
        score_answers({**MODERATE, "goal": "moon"})
    with pytest.raises(ValueError):
        score_answers({**MODERATE, "extra": "x"})


def test_default_is_conservative():
    p = default_profile()
    assert p.profile is Profile.CONSERVATIVE and p.is_default
    assert p.limits.max_risk_per_trade == 0.005


@pytest.mark.parametrize("answers", [AGGRESSIVE, MODERATE, CAREFUL])
def test_summary_is_honest(answers):
    p = score_answers(answers)
    text = summary_text(p)
    assert find_forbidden_claims(text) == []
    assert "Прибыль не гарантирована" in text
    assert "просадка" in text and f"{p.limits.kill_switch * 100:g}%" in text
    lo, _ = p.limits.drawdown_range
    assert lo >= 0.08  # интерфейс не обещает просадку меньше 8%


def test_guard_config_from_profile():
    p = score_answers(MODERATE)
    cfg = p.to_guard_config()
    assert cfg.max_risk_per_trade == 0.0075 and cfg.kill_switch == 0.15 and cfg.daily_stop == 0.03
    stricter = p.to_guard_config(GuardConfig(max_risk_per_trade=0.003, kill_switch=0.10, daily_stop=0.02))
    assert stricter.max_risk_per_trade == 0.003 and stricter.kill_switch == 0.10
    looser = p.to_guard_config(GuardConfig(max_risk_per_trade=0.05, kill_switch=0.5, daily_stop=0.1))
    assert looser.max_risk_per_trade == 0.0075 and looser.kill_switch == 0.15


def test_override_requires_confirmation_with_ruin_estimate():
    p = score_answers(AGGRESSIVE)
    q = quote_override(p, 0.015, reward_risk=1.5, paths=1500)
    assert q.allowed and q.needs_confirmation and q.p_ruin is not None
    assert "Подтвердите" in q.text
    assert effective_risk(p, 0.015) == 0.01
    assert effective_risk(p, 0.015, q, confirmed=False) == 0.01
    assert effective_risk(p, 0.015, q, confirmed=True) == 0.015
    assert effective_risk(p, 0.02, q, confirmed=True) == 0.01  # подтверждение только на ту же цифру


def test_override_limits_and_martingale():
    p = score_answers(AGGRESSIVE)
    assert not quote_override(p, ABSOLUTE_MAX_RISK + 0.01, 1.5).allowed
    mg = quote_override(p, 0.005, 1.5, martingale_multiplier=2)
    assert not mg.allowed and "Мартингейл" in mg.text
    assert not quote_override(p, 0.005, 1.5).needs_confirmation


def test_leverage_clamp():
    assert clamp_leverage(default_profile(), 10) == 1
    assert clamp_leverage(score_answers(AGGRESSIVE), 10) == 3
    assert clamp_leverage(score_answers(MODERATE), 0.5) == 1


def test_llm_summary_checks():
    p = score_answers(MODERATE)
    prompt = build_llm_prompt(p)
    assert "Не обещай прибыль" in prompt["system"]
    assert "points" not in prompt["user"]
    good = ("Профиль сбалансированный: риск до 0.75% на сделку, дневной стоп 3%. "
            "Реалистичная просадка 8–15%, при −15% от пика сработает kill switch.")
    assert accept_llm_summary(p, good) == good
    fallback = summary_text(p)
    assert accept_llm_summary(p, "Гарантированный доход, kill switch 15%") == fallback
    assert accept_llm_summary(p, "Просадка не больше 3%, kill switch 15% 🚀") == fallback
    assert accept_llm_summary(p, "Риск 4% на сделку, kill switch 15%.") == fallback  # выдуманная цифра
    assert accept_llm_summary(p, "Всё будет спокойно.") == fallback                    # нет kill switch
    assert accept_llm_summary(p, None) == fallback


def test_api_flow_and_retake_cooldown():
    conn = sqlite3.connect(":memory:")
    store.init_schema(conn)
    assert len(service.api_questions()["questions"]) == 7
    assert service.api_get(conn, 5)["is_default"] is True
    t0 = datetime(2026, 11, 29, 12, tzinfo=UTC)
    out = service.api_submit(conn, 5, MODERATE, now=t0)
    assert out["profile"] == "balanced"
    assert service.current_profile(conn, 5).profile is Profile.BALANCED
    with pytest.raises(service.RetakeTooSoon):
        service.api_submit(conn, 5, AGGRESSIVE, now=t0 + timedelta(days=3))
    out = service.api_submit(conn, 5, AGGRESSIVE, now=t0 + timedelta(days=7))
    assert out["profile"] == "growth"
    got = service.api_get(conn, 5)
    assert got["next_retake_at"] == (t0 + timedelta(days=14)).isoformat()
