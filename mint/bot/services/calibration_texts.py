"""Калибровка бота — ПУШ через 7 минут тишины после демо-результата (ШЕФ 21.11.2026).

Цель воронки — ДЕПОЗИТ лида на его же счёт (бот торгует им вживую). Демо = один раз
увидеть, как бот работает. Поэтому калибровка НЕ держит лида на демо («ещё 2 сессии» —
выпилено): уже после ПЕРВОЙ сессии бот «откалиброван» → переноси на реал.

  demo-сессий == 1 → этап 1: «бот откалиброван» → реал (+ «ещё серия» вторым)
  demo-сессий >= 2 → этап 2: «ты уже видел бота в деле, результат остаётся на демо» → реал + менеджер

Шлёт `calibration_push.py` (не _finish). Тон — закон проекта «греем, не попрошайничаем»:
факт выгоды, без «пожалуйста/не упусти/последний шанс». Честность (закон 0.1): только
реальные бонусы — FTD-подарок +100 Минтов (levels.FTD_GIFT_MINTS), старт реала от $20.

btns — формат warm_push (label, cb|"mgr", style, icon); "mgr" → URL менеджера.
"""
from __future__ import annotations

import json
from pathlib import Path

from bot.premium_emoji import (emoji, CHART_BARS, CHECK, DIAMOND, DOLLAR, FIRE, GIFT, GREEN,
                               MINT, MONEY, PERSON, POINT_DOWN, TROPHY)
from bot.services.levels import FTD_GIFT_MINTS

_LOCALE_FILE = Path(__file__).resolve().parent.parent / "i18n" / "calibration_locales.json"
try:
    _LOCALES: dict = json.loads(_LOCALE_FILE.read_text()) if _LOCALE_FILE.exists() else {}
except (OSError, ValueError):
    _LOCALES = {}

# активна ли подача — ВКЛ 2026-11-20
LIVE: bool = True
# тишина после демо-результата, после которой уходит калибровка-пуш = пуш #1 цепочки B6
# (ШЕФ 23.11: единый закон цепочек +10м/+1ч/+4ч; было 7 мин)
PUSH_DELAY_S: int = 10 * 60


def _e() -> dict[str, str | int]:
    return {
        "check": emoji(CHECK, "✅"), "green": emoji(GREEN, "🟢"),
        "trophy": emoji(TROPHY, "🏆"), "gift": emoji(GIFT, "🎁"),
        "diamond": emoji(DIAMOND, "💎"), "coin": emoji(MONEY, "💰"), "money": emoji(DOLLAR, "💵"),
        "person": emoji(PERSON, "👤"), "dn": emoji(POINT_DOWN, "👇"), "fire": emoji(FIRE, "🔥"),
        "mint": emoji(MINT, "🪙"), "ftd": FTD_GIFT_MINTS,
    }


# label, callback|"mgr", style, icon
BTN = {
    "again":   ("Запустить ещё серию", "demo:start", "primary", CHART_BARS),
    "topup":   ("Перейти на реальный счёт", "real:start", "success", MONEY),
    "manager": ("Написать менеджеру", "mgr", "primary", PERSON),
}

# Лесенка стратегий (реальные уровни levels.py × strategies.py).
_LADDER = (
    "{fire} Чем выше деп — тем больше стратегий в арсенале:\n"
    "<blockquote>🟢 $20 — ⚔️ NEWBIE\n"
    "🔵 $100 — 🛡 Conservative\n"
    "🟣 $400 — ⚖️ Balanced\n"
    "🟡 $1000 — 🎯 Precision Strike\n"
    "🔴 $2500 — ⚡ High-Profit · 🦊 Fable · 🐺 Predator</blockquote>"
)

STAGES: dict[int, dict[str, object]] = {
    1: {
        "text": "{trophy} <b>Бот откалиброван под рынок{name}.</b>\n\n"
                "Ты видел демо: бот сам находит вход, ведёт серию и фиксирует результат.\n\n"
                "<blockquote>{green} Тот же бот\n"
                "{green} Та же стратегия\n"
                "{coin} Только результат — на твоём реальном счёте</blockquote>\n\n"
                "{gift} <b>+{ftd}</b> {mint} Минтов в подарок за первый депозит\n"
                "{diamond} Реал стартует от <b>$20</b>\n\n"
                + _LADDER + "\n\n"
                "{dn} Переноси бота на реал",
        "btns": ["topup", "again"],
    },
    2: {
        "text": "{fire} <b>Ты уже не раз видел бота в деле{name}.</b>\n\n"
                "Результат каждой демо-серии остаётся на демо-счёте. На реале тот же бот "
                "работает на твоём балансе — и результат можно вывести.\n\n"
                "<blockquote>{gift} <b>+{ftd}</b> {mint} Минтов в подарок за первый депозит\n"
                "{diamond} Реал стартует от <b>$20</b></blockquote>\n\n"
                + _LADDER + "\n\n"
                "Вопросы по старту — менеджер ответит {dn}",
        "btns": ["topup", "manager"],
    },
}


def stage_for(demo_sessions: int) -> int:
    """1-я демо-сессия → этап 1; вторая и дальше → этап 2."""
    return 1 if demo_sessions <= 1 else 2


def push(demo_sessions: int, *, name: str | None = None, lang: str = "ru") -> dict[str, object] | None:
    """Калибровка-пуш для текущего числа демо-сессий, на языке лида. None если нет перевода."""
    stage = stage_for(demo_sessions)
    loc = _LOCALES.get(lang)
    if loc is None and lang != "ru":
        return None  # предохранитель: иностранцу RU-текст не уходит
    item = STAGES[stage]
    text_tpl = str(item["text"])
    if loc and str(stage) in loc.get("stages", {}):
        text_tpl = loc["stages"][str(stage)]
    fields = _e()
    fields["name"] = f", {name.strip()}" if name and name.strip() else ""
    text = text_tpl.format(**fields)
    btns = []
    for key in item["btns"]:  # type: ignore[union-attr]
        label, cb, style, icon = BTN[key]
        if loc and key in loc.get("buttons", {}):
            label = loc["buttons"][key]
        btns.append((label, cb, style, icon))
    return {"stage": stage, "text": text, "btns": btns}


if __name__ == "__main__":
    for n in (1, 2, 5):
        p = push(n, name="ШЕФ")
        print(f"\n===== demo #{n} → этап {p['stage']} =====\n{p['text']}\n"
              f"btns: {[b[0] for b in p['btns']]}")
