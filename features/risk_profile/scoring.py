"""Детерминированный скоринг риск-профиля. Лимиты решает только этот код, не LLM.

Принципы:
- по умолчанию (нет опроса, неполные ответы) — conservative;
- профиль никогда не даёт больше 1% риска на сделку без отдельного подтверждения
  с расчётом вероятности разорения из #2 (`quote_override`);
- мартингейл и любое увеличение ставки после убытка не поддерживаются;
- просадка показывается честно: 8–15% и больше — реалистично, прибыль не гарантирована.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Mapping, Sequence

from features.risk_of_ruin import GuardConfig, RiskParams, estimate_stats, simulate
from features.risk_of_ruin.engine import status_for

from .questions import MAX_SCORE, QUESTIONNAIRE_VERSION, QUESTIONS, question

PROFILE_CEILING_RISK = 0.01    # больше — только через quote_override + подтверждение
ABSOLUTE_MAX_RISK = 0.02       # выше не разрешаем даже с подтверждением
ABSOLUTE_MAX_KILL_SWITCH = 0.20
ABSOLUTE_MAX_LEVERAGE = 3.0


class Profile(str, Enum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    GROWTH = "growth"


_ORDER = [Profile.CONSERVATIVE, Profile.BALANCED, Profile.GROWTH]


@dataclass(frozen=True)
class Limits:
    max_risk_per_trade: float
    max_leverage: float
    kill_switch: float
    daily_stop: float
    start_level: str
    drawdown_range: tuple[float, float]   # реалистичная просадка от пика, честная вилка


LIMITS: dict[Profile, Limits] = {
    Profile.CONSERVATIVE: Limits(0.005, 1.0, 0.10, 0.02, "NEWBIE", (0.08, 0.10)),
    Profile.BALANCED: Limits(0.0075, 2.0, 0.15, 0.03, "SCALPER", (0.08, 0.15)),
    Profile.GROWTH: Limits(0.01, 3.0, 0.20, 0.03, "BALANCED", (0.12, 0.20)),
}

TITLES = {
    Profile.CONSERVATIVE: "Консервативный",
    Profile.BALANCED: "Сбалансированный",
    Profile.GROWTH: "Рост",
}

# Пороги по сумме баллов (максимум MAX_SCORE = 19).
BALANCED_FROM = 10
GROWTH_FROM = 15


@dataclass(frozen=True)
class RiskProfile:
    profile: Profile
    score: int
    limits: Limits
    answers: Mapping[str, str]
    caps: tuple[str, ...] = ()          # какие правила ограничили профиль
    warnings: tuple[str, ...] = ()
    version: int = QUESTIONNAIRE_VERSION
    is_default: bool = False

    @property
    def title(self) -> str:
        return TITLES[self.profile]

    def to_guard_config(self, user: GuardConfig | None = None) -> GuardConfig:
        """Потолки для guard из #2. Пользовательские настройки могут только ужесточить их."""
        lim = self.limits
        base = user or GuardConfig()
        risk, kill, daily = lim.max_risk_per_trade, lim.kill_switch, lim.daily_stop
        if user is not None:
            risk = min(risk, user.max_risk_per_trade)
            kill = min(kill, user.kill_switch)
            daily = min(daily, user.daily_stop)
        return replace(base, max_risk_per_trade=risk, kill_switch=kill, daily_stop=daily)

    def to_dict(self) -> dict:
        lim = asdict(self.limits)
        lim["drawdown_range"] = list(self.limits.drawdown_range)
        return {
            "profile": self.profile.value, "title": self.title, "score": self.score, "max_score": MAX_SCORE,
            "limits": lim, "answers": dict(self.answers), "caps": list(self.caps),
            "warnings": list(self.warnings), "version": self.version, "is_default": self.is_default,
            "summary": summary_text(self),
        }


def default_profile() -> RiskProfile:
    """Профиль до прохождения опроса — всегда консервативный."""
    return RiskProfile(Profile.CONSERVATIVE, 0, LIMITS[Profile.CONSERVATIVE], {}, is_default=True)


def _cap(current: Profile, ceiling: Profile) -> Profile:
    return min(current, ceiling, key=_ORDER.index)


def score_answers(answers: Mapping[str, str]) -> RiskProfile:
    missing = [q.id for q in QUESTIONS if q.id not in answers]
    if missing:
        raise ValueError(f"нет ответов на вопросы: {', '.join(missing)}")
    extra = set(answers) - {q.id for q in QUESTIONS}
    if extra:
        raise ValueError(f"неизвестные вопросы: {', '.join(sorted(extra))}")

    score = sum(question(qid).option(str(oid)).points for qid, oid in answers.items())
    if score >= GROWTH_FROM:
        profile = Profile.GROWTH
    elif score >= BALANCED_FROM:
        profile = Profile.BALANCED
    else:
        profile = Profile.CONSERVATIVE

    caps: list[str] = []
    warnings: list[str] = []

    def apply(ceiling: Profile, why: str) -> None:
        nonlocal profile
        if _ORDER.index(profile) > _ORDER.index(ceiling):
            caps.append(why)
        profile = _cap(profile, ceiling)

    # Жёсткие правила из спеки
    if answers["funds_source"] == "needed_1y":
        apply(Profile.CONSERVATIVE, "деньги могут понадобиться в ближайший год")
    if answers["savings_share"] == "gt50":
        apply(Profile.CONSERVATIVE, "в боте больше половины сбережений")
    # Kill switch профиля не должен быть сильно больше просадки, которую человек готов пережить
    if answers["drawdown"] in ("5", "10"):
        apply(Profile.CONSERVATIVE, f"комфортная просадка {answers['drawdown']}%")
    if answers["experience"] == "none":
        apply(Profile.BALANCED, "нет опыта торговли")
    if answers["goal"] != "aggressive":
        apply(Profile.BALANCED, "цель — сохранение или умеренный рост")
    if answers["reaction"] == "close_all":
        apply(Profile.BALANCED, "при −10% за неделю вы закроете всё")

    if answers["drawdown"] == "5":
        warnings.append("Реалистичная просадка любой стратегии 8–15%, это больше вашего комфортного уровня. "
                        "Подумайте о меньшей сумме в боте.")
    if answers["reaction"] == "buy_more":
        warnings.append("Докупка в убыток — та же логика, что у мартингейла. Бот так не делает: "
                        "после убытков ставка не растёт.")
    if answers["horizon"] == "lt3m":
        warnings.append("За 3 месяца результат стратегии в основном определяется случайностью.")

    return RiskProfile(profile, score, LIMITS[profile], dict(answers), tuple(caps), tuple(warnings))


def _p(x: float) -> str:
    return f"{x * 100:g}%"


def summary_text(p: RiskProfile) -> str:
    """Детерминированное резюме. LLM-версия (llm.py) подменяет его, только если прошла проверки."""
    lim = p.limits
    lo, hi = lim.drawdown_range
    lines = [
        f"Ваш профиль: {p.title}.",
        f"Риск на сделку до {_p(lim.max_risk_per_trade)} депозита, плечо до {lim.max_leverage:g}x, "
        f"дневной стоп −{_p(lim.daily_stop)}, kill switch при −{_p(lim.kill_switch)} от пика.",
        f"Реалистичная просадка: {lo * 100:g}–{_p(hi)} от пика. Kill switch остановит торговлю, "
        "но резкий гэп мимо стопа может дать немного больше.",
        "Прибыль не гарантирована: возможны убыточные недели и месяцы.",
    ]
    if p.is_default:
        lines.insert(1, "Это стартовые настройки, пока вы не прошли опрос.")
    if p.caps:
        lines.append("Профиль ограничен, потому что " + "; ".join(p.caps) + ".")
    lines += list(p.warnings)
    return " ".join(lines)


# ---------- риск выше потолка профиля ----------

@dataclass(frozen=True)
class OverrideQuote:
    requested_risk: float
    allowed: bool                  # можно ли вообще подтвердить
    needs_confirmation: bool
    p_ruin: float | None
    status: str | None
    text: str                      # всплывающий расчёт для пользователя
    reliable: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def quote_override(profile: RiskProfile, requested_risk: float, reward_risk: float,
                   r_multiples: Sequence[float] = (), fee_r: float = 0.05,
                   martingale_multiplier: float = 1.0, horizon: int = 200, ruin_level: float = 0.5,
                   paths: int = 4000, seed: int | None = 7) -> OverrideQuote:
    """Расчёт для всплывающего окна, когда пользователь хочет риск выше потолка профиля."""
    if martingale_multiplier != 1.0:
        return OverrideQuote(requested_risk, False, False, None, None,
                             "Мартингейл не поддерживается: увеличение ставки после убытка "
                             "резко повышает вероятность потерять депозит.")
    if requested_risk <= profile.limits.max_risk_per_trade:
        return OverrideQuote(requested_risk, True, False, None, None, "В пределах профиля.")
    if requested_risk > ABSOLUTE_MAX_RISK:
        return OverrideQuote(requested_risk, False, False, None, None,
                             f"Больше {_p(ABSOLUTE_MAX_RISK)} на сделку бот не разрешает ни в одном профиле.")

    stats = estimate_stats(r_multiples)
    rr = stats.reward_risk if stats.reliable and stats.reward_risk else reward_risk
    win = stats.win_rate_conservative if stats.sample_size else 1 / (rr + 1)
    rep = simulate(RiskParams(risk_per_trade=requested_risk, reward_risk=rr, win_rate=win, fee_r=fee_r,
                              horizon=horizon, ruin_level=ruin_level, kill_switch=profile.limits.kill_switch),
                   paths=paths, seed=seed)
    note = "" if stats.reliable else f" Сделок мало (n={stats.sample_size}), оценка консервативная."
    text = (f"Риск {_p(requested_risk)} на сделку выше потолка профиля «{profile.title}» "
            f"({_p(profile.limits.max_risk_per_trade)}). Вероятность потерять {ruin_level:.0%} депозита "
            f"за {horizon} сделок ≈ {rep.p_ruin:.1%}." + note + " Подтвердите, если понимаете этот риск.")
    return OverrideQuote(requested_risk, True, True, rep.p_ruin, status_for(rep.p_ruin).value, text,
                         stats.reliable)


def effective_risk(profile: RiskProfile, requested_risk: float, quote: OverrideQuote | None = None,
                   confirmed: bool = False) -> float:
    """Риск, который уйдёт в guard как max_risk_per_trade."""
    ceiling = profile.limits.max_risk_per_trade
    if requested_risk <= ceiling:
        return requested_risk
    if quote and quote.allowed and quote.needs_confirmation and confirmed \
            and abs(quote.requested_risk - requested_risk) < 1e-12:
        return requested_risk
    return ceiling


def clamp_leverage(profile: RiskProfile, requested: float) -> float:
    return max(1.0, min(requested, profile.limits.max_leverage, ABSOLUTE_MAX_LEVERAGE))
