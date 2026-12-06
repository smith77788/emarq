"""Autotrade strategy presets for the AUTOTRADE SETTINGS screen.

Mechanics are NOT invented here — each strategy derives steps/progression from the
APPROVED Level it unlocks at (bot/services/levels.py). Unlock thresholds = the
approved level deposits ($20/100/400/1000/2500), so gating rides the real tariff.
A strategy only adds flavor: name, emoji, expiration, description.

Расклад 7 стратегий по 5 уровням — УТВЕРЖДЁН ШЕФом (13.11.2026):
$20→NEWBIE · $100→Conservative · $400→Balanced · $1000→Precision Strike ·
$2500→High-Profit + Fable + Predator (топ-уровень открывает три).
"""
from __future__ import annotations

from dataclasses import dataclass

from bot.services import levels

# Binodex limits (verified live via /broker/pairs/binary): min expiration 15s
# (some pairs 60s), max 3600s. Options for the «Время экспирации» screen:
EXPIRATIONS: tuple[int, ...] = (15, 30, 60, 120, 300)
MIN_EXPIRATION = 15
# Session series cap. BLUEPRINT §3: series actually run until stop-conditions
# (target_wins / token depletion / demo cap) — this is only an upper bound.
SESSION_CYCLES = 5


@dataclass(frozen=True, slots=True)
class Strategy:
    key: str
    name: str
    emoji: str
    unlock: float    # = an approved Level.min_deposit; mechanics come from that Level
    expiration: int  # default trade expiration, seconds (>= Binodex min 15)
    desc: str        # one-line character / logic

    @property
    def progression(self) -> float:   # Множитель догона — ПО УРОВНЮ разблокировки
        return levels.level_for(self.unlock).multiplier

    @property
    def max_steps(self) -> int:       # Плечи — из разблокирующего уровня
        return levels.level_for(self.unlock).max_steps

    @property
    def max_cycles(self) -> int:      # Максимум циклов (session cap)
        return SESSION_CYCLES

    @property
    def level_name(self) -> str:
        lv = levels.level_for(self.unlock)
        return f"{lv.emoji} {lv.name}"


# unlock = боевые депозиты уровней (levels.py). Одна стратегия на уровень,
# верхний (VIP ELITE $1000) открывает две топовые.
STRATEGIES: tuple[Strategy, ...] = (
    Strategy("newbie",    "NEWBIE",           "⚔️",   20, 15,   # ШЕФ 27.11: реал на 15с
             "Базовый уровень, самый бережный догон. Минимум риска, учебный темп."),
    Strategy("conserv",   "Conservative",     "🛡",  100, 15,   # ШЕФ 27.11: реал на 15с
             "Осторожная серия, редкие просадки, медленный стабильный рост."),
    Strategy("balanced",  "Balanced",         "⚖️",  400, 15,
             "Золотая середина риск/доходность — универсальный профиль."),
    Strategy("precision", "Precision Strike",  "🎯", 1000, 15,
             "Точечные входы, выше частота сделок, глубокий допустимый догон."),
    Strategy("highprof",  "High-Profit",      "⚡", 2500, 15,
             "Агрессивнее: выше цель за сессию и глубина плечей."),
    Strategy("fable",     "Fable",            "🦊", 2500, 15,   # ШЕФ 27.11: всем 15с
             "Топ-уровень, вдумчивый темп (15с) при максимальной глубине."),
    Strategy("predator",  "Predator",         "🐺", 2500, 15,
             "Топ-уровень, максимальная агрессия и скорость (15с)."),
)

DEFAULT_KEY = "newbie"
_BY_KEY = {s.key: s for s in STRATEGIES}


def get(key: str | None) -> Strategy:
    """Strategy by key, falling back to the default."""
    return _BY_KEY.get(key or DEFAULT_KEY, _BY_KEY[DEFAULT_KEY])


def is_unlocked(s: Strategy, real_balance: float) -> bool:
    """Unlocked when the lead's LEVEL clears the strategy's tier. level_for floors
    at BEGINNER, so NEWBIE (base) is always open (incl. демо/$0); higher strategies
    open at their deposit tier. Keeps «уровень ↔ его стратегия» consistent."""
    return levels.level_for(real_balance).min_deposit >= s.unlock


# Language options on the «Язык» sub-screen.
LANGS: tuple[tuple[str, str], ...] = (("ru", "🇷🇺 Русский"), ("en", "🇬🇧 English"), ("uk", "🇺🇦 Українська"))
