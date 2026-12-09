"""Обработчики API #6 без зависимости от FastAPI. База оборачивает их в роуты:

    GET  /api/risk-profile/questions -> api_questions()
    POST /api/risk-profile           -> api_submit(conn, user_id, body["answers"])
    GET  /api/risk-profile           -> api_get(conn, user_id)
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Mapping

from . import store
from .questions import QUESTIONNAIRE_VERSION, public_questions
from .scoring import RiskProfile, default_profile, score_answers

RETAKE_COOLDOWN = timedelta(days=7)


class RetakeTooSoon(Exception):
    """Повторный опрос раньше, чем через 7 дней (защита от подбора ответов). База отвечает 429."""

    def __init__(self, next_at: datetime):
        self.next_at = next_at
        super().__init__(f"Пройти опрос заново можно после {next_at:%d.%m.%Y %H:%M} UTC")


def next_retake_at(updated_at: datetime) -> datetime:
    return updated_at + RETAKE_COOLDOWN


def current_profile(conn: sqlite3.Connection, user_id: int) -> RiskProfile:
    """Профиль для guard (#2). Нет опроса — консервативные дефолты."""
    loaded = store.load(conn, user_id)
    return loaded[0] if loaded else default_profile()


def api_questions() -> dict:
    return {"version": QUESTIONNAIRE_VERSION, "questions": public_questions()}


def api_submit(conn: sqlite3.Connection, user_id: int, answers: Mapping[str, str],
               now: datetime | None = None) -> dict:
    """ValueError → 422, RetakeTooSoon → 429."""
    now = now or datetime.now(timezone.utc)
    existing = store.load(conn, user_id)
    if existing is not None and now < next_retake_at(existing[1]):
        raise RetakeTooSoon(next_retake_at(existing[1]))
    profile = score_answers({k: str(v) for k, v in answers.items()})
    store.save(conn, user_id, profile, now)
    out = profile.to_dict()
    out["next_retake_at"] = next_retake_at(now).isoformat()
    return out


def api_get(conn: sqlite3.Connection, user_id: int) -> dict:
    loaded = store.load(conn, user_id)
    if loaded is None:
        out = default_profile().to_dict()
        out["next_retake_at"] = None
        return out
    profile, updated_at = loaded
    out = profile.to_dict()
    out["next_retake_at"] = next_retake_at(updated_at).isoformat()
    return out
