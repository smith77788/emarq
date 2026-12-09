"""Опросник риск-профиля (#6). 7 вопросов, у каждого варианта — баллы скоринга.

Баллы видит только сервер; клиенту отдаётся `public_questions()` без них.
"""
from __future__ import annotations

from dataclasses import dataclass

QUESTIONNAIRE_VERSION = 1


@dataclass(frozen=True)
class Option:
    id: str
    text: str
    points: int


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    options: tuple[Option, ...]

    def option(self, option_id: str) -> Option:
        for o in self.options:
            if o.id == option_id:
                return o
        raise ValueError(f"вопрос {self.id}: нет варианта {option_id!r}")


QUESTIONS: tuple[Question, ...] = (
    Question("experience", "Какой у вас опыт торговли?", (
        Option("none", "Не торговал(а)", 0),
        Option("lt1y", "Меньше года", 1),
        Option("1to3y", "1–3 года", 2),
        Option("gt3y", "Больше 3 лет", 3),
    )),
    Question("drawdown", "Какую временную просадку депозита вы переживёте спокойно?", (
        Option("5", "5%", 0),
        Option("10", "10%", 1),
        Option("20", "20%", 2),
        Option("30", "30%", 3),
    )),
    Question("horizon", "На какой срок вы запускаете бота?", (
        Option("lt3m", "До 3 месяцев", 0),
        Option("3to12m", "3–12 месяцев", 1),
        Option("1to3y", "1–3 года", 2),
        Option("gt3y", "Больше 3 лет", 3),
    )),
    Question("savings_share", "Какую долю ваших сбережений составляет сумма в боте?", (
        Option("lt10", "Меньше 10%", 3),
        Option("10to25", "10–25%", 2),
        Option("25to50", "25–50%", 1),
        Option("gt50", "Больше 50%", 0),
    )),
    Question("reaction", "Депозит за неделю упал на 10%. Что вы сделаете?", (
        Option("close_all", "Закрою всё", 0),
        Option("wait", "Подожду, пусть работают правила", 2),
        # Докупка в убыток — та же логика, что у мартингейла: баллов за неё не больше, чем за терпение.
        Option("buy_more", "Докуплю", 1),
    )),
    Question("goal", "Какая у вас цель?", (
        Option("preserve", "Сохранить капитал", 0),
        Option("moderate", "Умеренный рост", 2),
        Option("aggressive", "Агрессивный рост", 3),
    )),
    Question("funds_source", "Эти деньги могут понадобиться вам в ближайший год?", (
        Option("free", "Нет, это свободные средства", 2),
        Option("needed_1y", "Да, могут понадобиться", 0),
    )),
)

_BY_ID = {q.id: q for q in QUESTIONS}
MAX_SCORE = sum(max(o.points for o in q.options) for q in QUESTIONS)


def question(qid: str) -> Question:
    try:
        return _BY_ID[qid]
    except KeyError:
        raise ValueError(f"неизвестный вопрос: {qid}") from None


def public_questions() -> list[dict]:
    return [{"id": q.id, "text": q.text, "options": [{"id": o.id, "text": o.text} for o in q.options]}
            for q in QUESTIONS]
