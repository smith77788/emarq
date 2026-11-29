"""#6 Персональный риск-профиль (docs/specs/06-risk-profile.md)."""
from .llm import accept_llm_summary, build_llm_prompt
from .questions import MAX_SCORE, QUESTIONNAIRE_VERSION, QUESTIONS, public_questions
from .scoring import (
    ABSOLUTE_MAX_RISK, LIMITS, PROFILE_CEILING_RISK, Limits, OverrideQuote, Profile, RiskProfile,
    clamp_leverage, default_profile, effective_risk, quote_override, score_answers, summary_text,
)

__all__ = [
    "ABSOLUTE_MAX_RISK", "LIMITS", "Limits", "MAX_SCORE", "OverrideQuote", "PROFILE_CEILING_RISK", "Profile",
    "QUESTIONNAIRE_VERSION", "QUESTIONS", "RiskProfile", "accept_llm_summary", "build_llm_prompt",
    "clamp_leverage", "default_profile", "effective_risk", "public_questions", "quote_override",
    "score_answers", "summary_text",
]
