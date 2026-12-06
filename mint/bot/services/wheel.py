"""Колесо Фортуны — крючок удержания на Минты (ШЕФ 21.11.2026).

Философия: КАПЕЛЬНИЦА + азарт, а НЕ кормушка. Даёт мало (средний ~3.3 Минта/спин),
кулдаун 8ч (максимум 3 спина/день ≈ 10 Минтов) — хватает «погонять ещё демо», но
наесться нельзя. Хочешь много сразу + реал — депай (деп = $1→1 Минт + 100 FTD).

Само колесо живёт в мини-апке (web/wheel_app.py): там SVG-колесо, анимация,
звук и вибро. Исход решает СЕРВЕР (roll + атомарный claim_wheel_spin), клиент
только докручивает колесо до выпавшего сектора — подделать выигрыш нельзя.
"""
from __future__ import annotations

import random
import time

COOLDOWN_SEC = 8 * 3600  # 8 часов между спинами

# (минты, вес×10). Средний ≈ 3.3 Минта/спин. Джекпот 25 — редкий вау (0.5%).
# Веса в сумме = 1000, читаются как проценты ×10.
SECTORS: list[tuple[int, int]] = [
    (1, 300),   # 30%
    (2, 250),   # 25%
    (3, 200),   # 20%
    (5, 120),   # 12%
    (8, 70),    # 7%
    (10, 40),   # 4%
    (15, 15),   # 1.5%
    (25, 5),    # 0.5% — джекпот
]
AMOUNTS = [s[0] for s in SECTORS]
_WEIGHTS = [s[1] for s in SECTORS]
JACKPOT = max(AMOUNTS)

# Порядок секторов НА КОЛЕСЕ (по часовой от верха): мелкое/крупное вперемешку,
# светлые (mint/blue/gold) чередуются с тёмными — как у настоящего колеса.
VISUAL: list[dict] = [
    {"v": 1, "kind": "mint"},
    {"v": 10, "kind": "dark", "fg": "mint"},
    {"v": 3, "kind": "blue"},
    {"v": 15, "kind": "dark", "fg": "blue"},
    {"v": 2, "kind": "mint"},
    {"v": 8, "kind": "dark", "fg": "ink"},
    {"v": 25, "kind": "gold"},
    {"v": 5, "kind": "dark", "fg": "ink"},
]
assert sorted(s["v"] for s in VISUAL) == sorted(AMOUNTS), "VISUAL must cover every sector once"


def remaining_cooldown(last_at: int, *, now: int | None = None) -> int:
    """Сколько секунд ещё ждать до следующего спина (0 = можно крутить)."""
    now = now if now is not None else int(time.time())
    return max(0, COOLDOWN_SEC - (now - int(last_at or 0)))


def roll() -> int:
    """Взвешенный выбор сектора → сумма Минтов (вызывать ТОЛЬКО после claim)."""
    return random.choices(AMOUNTS, weights=_WEIGHTS, k=1)[0]


def wheel_button(text_key: str = "btn_wheel", style: str = "primary"):
    """Единая кнопка «Колесо Фортуны» → мини-апка на нашем домене, язык лида в ?lang.
    ОДИН эмодзи: премиум 🎰 иконкой, в тексте эмодзи нет (закон кнопок ШЕФа)."""
    from aiogram.types import InlineKeyboardButton, WebAppInfo

    from bot.config import settings
    from bot.i18n import get_current_lang, t
    from bot.premium_emoji import SLOT
    url = f"{settings.webapp_base}/wheel-app?lang={get_current_lang()}"
    return InlineKeyboardButton(text=t(text_key), web_app=WebAppInfo(url=url),
                                style=style, icon_custom_emoji_id=SLOT)
