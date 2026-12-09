"""AI-резюме профиля (v1). LLM только формулирует текст; лимиты берутся из скоринга.

Использование в базе:
    prompt = build_llm_prompt(profile)
    text = await llm.complete(prompt)          # любой провайдер
    summary = accept_llm_summary(profile, text)  # вернёт детерминированный текст, если LLM ошибся
"""
from __future__ import annotations

import json
import re

from features.quiet_mode.digest import find_emotional_words
from features.trade_explainer import find_forbidden_claims

from .questions import question
from .scoring import RiskProfile, summary_text

SYSTEM = (
    "Ты помощник торгового бота. Объясни пользователю его риск-профиль простым языком, 3–5 предложений. "
    "Используй только цифры из JSON, ничего не добавляй. Обязательно назови реалистичную просадку "
    "и kill switch. Не обещай прибыль, не используй слова «гарантированно», «без риска», эмодзи "
    "и восклицательные знаки. Не советуй увеличивать риск."
)


def build_llm_prompt(p: RiskProfile) -> dict:
    answers = {question(qid).text: question(qid).option(oid).text for qid, oid in p.answers.items()}
    data = p.to_dict()
    data.pop("summary", None)
    data["answers"] = answers
    return {"system": SYSTEM, "user": json.dumps(data, ensure_ascii=False)}


def _pct_numbers(text: str) -> set[float]:
    return {float(x.replace(",", ".")) for x in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", text)}


def accept_llm_summary(p: RiskProfile, text: str | None) -> str:
    """Принимает текст LLM только если он честный и не выдумывает цифры."""
    fallback = summary_text(p)
    if not text or not text.strip():
        return fallback
    if find_forbidden_claims(text) or find_emotional_words(text):
        return fallback
    lim = p.limits
    allowed = {round(v * 100, 4) for v in (lim.max_risk_per_trade, lim.kill_switch, lim.daily_stop,
                                           *lim.drawdown_range)}
    if p.answers.get("drawdown"):
        allowed.add(float(p.answers["drawdown"]))  # LLM может напомнить выбранную комфортную просадку
    if not _pct_numbers(text) <= allowed:
        return fallback
    kill = f"{lim.kill_switch * 100:g}%"
    if kill not in text:       # просадка/kill switch должны быть названы
        return fallback
    return text.strip()
