"""Банк капшнов для сквозного result-слоя (скрин Trade History).

Сквозной слой РЕЗУЛЬТАТЫ идёт поверх всей воронки, но бьёт по 3 СЕГМЕНТАМ — у каждого
свой хвост (рычаг + CTA-кнопка):
  • UNREG       — до реги            → «Создать аккаунт»   (reg:create)
  • REG_NO_FTD  — зарегался, не задепал → «Внести депозит»  (real:start / реф-URL)
  • DORMANT     — слил деп / затих      → «Запустить автотрейд» (live:start)

Капшн = [тело: серия+профит+психология, 12 вариантов, ротация] + [сегментный хвост:
рычаг {N участников} + CTA]. Пара/циклы/профит — из рендера (единый источник). {N} —
РАНДОМ каждый показ (соц-пруф, по блюпринту, не seeded). Эмодзи — только премиум
(❤️❤️❤️ + 👇), стиль ШЕФа 20.11.

ПРАВИЛА: только валютные пары, «серия автобота», профит = сумма серии.
"""
from __future__ import annotations

import json
import random
from datetime import date
from pathlib import Path

from bot.premium_emoji import emoji, HEART, POINT_DOWN, ROCKET, MONEY, ROBOT

# Переводы (31 локаль) живут в bot/i18n/result_push_locales.json:
#   {lang: {"bodies": [12], "tails": {seg: str}, "buttons": {seg: label}}}
# Пока файла нет / нет локали → фолбэк на встроенные RU-дефолты ниже (источник).
_LOCALE_FILE = Path(__file__).resolve().parent.parent / "i18n" / "result_push_locales.json"
try:
    _LOCALES: dict = json.loads(_LOCALE_FILE.read_text()) if _LOCALE_FILE.exists() else {}
except (OSError, ValueError):
    _LOCALES = {}

# ── сегменты ───────────────────────────────────────────────────────────────
UNREG = "unreg"
REG_NO_FTD = "reg_no_ftd"
DORMANT = "dormant"
SEGMENTS = (UNREG, REG_NO_FTD, DORMANT)


def _fmt() -> dict[str, str]:
    h = emoji(HEART, "❤️")
    return {"h3": h + h + h, "dn": emoji(POINT_DOWN, "👇")}


# Тело: {h3} шапка + хук + доказательство. БЕЗ CTA — его даёт сегментный хвост.
# Поля: {p}=пара, {c}=циклов, {t}=профит серии ($).
BODIES: list[str] = [
    "{h3} <b>+${t} за серию. {c} из {c} в плюс — {p}.</b>\n"
    "Бот сам нашёл пару, открыл сделку и забрал профит.\n"
    "Алгоритм работает прямо сейчас, 24/7.",

    "{h3} <b>+${t} на {p}. {c} из {c} в плюс.</b>\n"
    "Эти деньги сегодня забрал алгоритм. Не ты.\n"
    "Он не спал, не сомневался, не ждал «знака» — просто торговал.",

    "{h3} <b>{p} · {c} из {c} · +${t}</b>\n"
    "Пока ты искал идеальный вход — бот сделал {c} сделок и не ошибся.\n"
    "Он не боится, не жадничает, не отыгрывается. Поэтому он в плюсе.",

    "{h3} <b>+${t}, пока ты занимался своими делами.</b>\n"
    "{p}, {c} циклов, все в плюс — бот отработал сам.\n"
    "Ему не нужен твой опыт, графики и бессонные ночи.",

    "{h3} <b>{c} из {c} в плюс. +${t} на {p}.</b>\n"
    "Одни читают про трейдинг годами и сливают.\n"
    "Другие просто включили бота — и он торгует за них 24/7.",

    "{h3} <b>Бот снова закрыл серию в плюс: {p}, +${t}.</b>\n"
    "Пока одни сомневаются — другие уже сняли свой профит.\n"
    "Это не везение, это алгоритм по системе.",

    "{h3} <b>Ещё одна золотая серия: {p}, {c} из {c}, +${t}.</b>\n"
    "Бот входит, добирает, закрывает — без эмоций и ошибок.\n"
    "Каждый день без него — профит, который забрал кто-то другой.",

    "{h3} <b>+${t} за {c} циклов. {p}. Ни одного минуса.</b>\n"
    "Тебе не нужно уметь торговать.\n"
    "Бот сам находит вход и ведёт сделку до профита.",

    "{h3} <b>{p}: {c} входов, {c} в плюс, +${t}.</b>\n"
    "Это не картинка из интернета — это серия автотрейда за сегодня.\n"
    "Рынок открыт — значит, бот уже ищет следующую сделку.",

    "{h3} <b>+${t} сегодня. Завтра будет новая серия.</b>\n"
    "{p}, {c} из {c} — бот не делает пауз.\n"
    "Представь, что весь этот профит капал бы на твой счёт.",

    "{h3} <b>{p} · +${t} · {c} из {c} в плюс.</b>\n"
    "Этот алгоритм не раздают в каждом канале.\n"
    "Он крутится 24/7 и приносит профит тем, кто уже внутри.",

    "{h3} <b>+${t}. {c} сделок. Ноль ошибок.</b>\n"
    "Бот зарабатывал, пока ты листал ленту.\n"
    "Серию собрал сам — от входа до закрытия.",
]

# Сегментный хвост: рычаг {N участников} + CTA-строка. {n}=рандом участников, {dn}=👇.
TAILS: dict[str, str] = {
    UNREG: "\n\nСегодня эту серию забрали <b>{n}</b> человек. Ты мог быть среди них.\n"
           "{dn} Создай аккаунт — и завтра профит твой.",
    # незарег, НЕ прошедший тестовый прогон (разминку) — на прогон, не на регу (ШЕФ 26.11)
    "unreg_wu": "\n\nСегодня эту серию забрали <b>{n}</b> человек. Ты мог быть среди них.\n"
                "{dn} Пройди тестовый прогон — и завтра профит твой.",
    REG_NO_FTD: "\n\n<b>{n}</b> человек уже торгуют на реале, пока ты сидишь на демо.\n"
                "{dn} Пополни счёт — и бот начнёт зарабатывать для тебя.",
    DORMANT: "\n\nБот не останавливался — сегодня <b>{n}</b> человек снова в плюсе.\n"
             "{dn} Вернись, рынок двигается без тебя.",
}

# CTA-кнопка по сегменту: (подпись, callback_data, style, премиум-иконка).
# Все ЗЕЛЁНЫЕ (style="success", ШЕФ 20.11). callback'и — реальные хендлеры из
# registration.py: reg:intro = вход в регу (welcome→мини-апка), real:start = деп-виджет,
# trade:start = домой/реактивация. Подпись БЕЗ эмодзи — иконку даёт icon_custom_emoji_id.
BUTTONS: dict[str, tuple[str, str, str, str]] = {
    UNREG: ("Создать аккаунт", "reg:intro", "success", ROCKET),
    REG_NO_FTD: ("Внести депозит", "real:start", "success", MONEY),
    DORMANT: ("Вернуться в автотрейд", "trade:start", "success", ROBOT),
}

# диапазон «участников» для соц-пруфа (рандом каждый показ)
_N_RANGE = (180, 940)


def _fmt_total(total: float) -> str:
    return (f"{total:,.0f}" if float(total).is_integer() else f"{total:,.2f}").replace(",", " ")


def _loc(lang: str) -> dict | None:
    """Локаль перевода или None (→ встроенные RU-дефолты)."""
    return _LOCALES.get(lang) or _LOCALES.get("en")


def caption(pair: str, cycles: int, total: float, segment: str, *, slot: int = 0,
            day: date | None = None, n_participants: int | None = None,
            lang: str = "ru") -> str:
    """Капшн под скрин результата для сегмента лида на его языке.

    slot 0/1 (утро/вечер) + дата → детерминированный выбор ТЕЛА (оба дневных разные,
    банк проходит до повтора). Хвост и кнопка — по сегменту. {N} — рандом каждый показ.
    Перевод из locale-файла; нет локали → RU-источник.
    """
    day = day or date.today()
    idx = (day.toordinal() * 2 + slot) % len(BODIES)
    n = n_participants if n_participants is not None else random.randint(*_N_RANGE)
    loc = _loc(lang)
    bodies = loc["bodies"] if loc else BODIES
    tails = loc["tails"] if loc else TAILS
    fields = _fmt()
    fields.update(p=pair, c=cycles, t=_fmt_total(total), n=n)
    return (bodies[idx % len(bodies)] + tails[segment]).format(**fields)


def button(segment: str, lang: str = "ru") -> tuple[str, str, str, str]:
    """(подпись, callback_data, style, премиум-иконка) CTA-кнопки для сегмента.

    Подпись — на языке лида (locale-файл), остальное (callback/цвет/иконка) общее.
    """
    label, data, style, icon = BUTTONS[segment]
    loc = _loc(lang)
    if loc and "buttons" in loc and segment in loc["buttons"]:
        label = loc["buttons"][segment]
    return label, data, style, icon


if __name__ == "__main__":
    for seg in SEGMENTS:
        print(f"\n===== {seg} =====\n")
        print(caption("EUR/CHF", 5, 950, seg, n_participants=327))
        print("[кнопка]", button(seg))
