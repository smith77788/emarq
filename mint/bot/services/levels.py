"""Trading levels (status tiers).

ЦЕНЫ (депозиты) — УТВЕРЖДЕНЫ ШЕФом, НЕ ТРОГАТЬ: $20/$100/$400/$1000/$2500.
Механика (ШЕФ 21.11.2026): шаги догона 3→7 по уровням (минимум 3), множитель ×2.2–×2.4.

Кнопки суммы (реал) — всегда 5, кривая через опорные точки ШЕФа (21.11):
$20 → $1 / РИСК до $5; $2500 → $5–15 / РИСК 20–35–50. Растёт с КАЖДЫМ долларом депо.
| уровень      | деп   | шагов | ×    | кнопки на мин. депе                  |
| 🟢 BEGINNER  | $20   | 3     | ×2.2 | $1⭐ · РИСК $2 $3 $4 $5                |
| 🔵 MASTER    | $100  | 4     | ×2.2 | $1 $2⭐ · РИСК $3 $5 $10               |
| 🟣 GURU      | $400  | 5     | ×2.3 | $2 $5⭐ · РИСК $10 $15 $20             |
| 🟡 VIP       | $1000 | 6     | ×2.4 | $3 $10⭐ · РИСК $15 $25 $30            |
| 🔴 VIP ELITE | $2500 | 7     | ×2.4 | $5 $15⭐ · РИСК $20 $35 $50            |

Минты: 1 Минт = $1 → депозит $20 = 20 минтов (usd × 1) + подарок 100 за FTD.
"""
from __future__ import annotations

from dataclasses import dataclass

MIN_STAKE = 1.0            # Binodex floor (min_trade_amount = $1, verified live)
PAYOUT_FLOOR = 0.72        # only trade pairs paying ≥72% (martingale needs it)

# ─────────────────── Экономика Минтов (политика ШЕФа 14.11.2026) ───────────────────
# Минт — валюта бота. 1 Минт = 1 ЦИКЛ автотрейда (ШЕФ 14.11: списывается ОДИН раз
# за весь цикл — вход + все догоны мартингейла внутри него). Нет минтов — нет
# сделок (демо и реал): кнопка сигнала замораживается, прогреваем на депозит.
MINT_PRICE_USD = 1.0       # 1 Минт = $1
MINTS_PER_USD = 1          # депозит: $1 → 1 Минт (деп $20 → 20). Бонус, не покупка.
WELCOME_MINTS = 25         # за регистрацию аккаунта — крутить демку пока не кончатся (ШЕФ 21.11: 50→25, быстрее упор в стену → деп/колесо)
FTD_GIFT_MINTS = 100       # подарок за ПЕРВЫЙ депозит (разово) сверх деп-минтов
MINT_PER_CYCLE = 1         # списание за цикл автотрейда (один раз на цикл)
# Реф-награды — ТОЛЬКО за реальные деньги друга (ШЕФ 14.11: за голую регу фармят
# левыми акками). flat 250 за ПЕРВЫЙ депозит друга (FTD, разово), не за регистрацию.
REFERRAL_FLAT_MINTS = 250
# Пожизненная доля реферера со ВСЕХ депозитов приглашённого: 5 Минтов за $1 (verbatim
# ШЕФ: реферал задепал $100 → 250 flat + 500 доля = 750). Начисляется на usd депозита.
REFERRAL_DEPOSIT_RATE = 5
# Серия профитных БОЕВЫХ сессий подряд → подарок (ШЕФ 14.11: 3 подряд = +10).
# Только live: демо держит зелёное почти всегда, стрик на демо ломал бы воронку.
STREAK_LEN = 3
STREAK_BONUS_MINTS = 10


@dataclass(frozen=True, slots=True)
class Level:
    name: str
    emoji: str
    min_deposit: float     # Деп от — УТВЕРЖДЕНО, verbatim
    max_steps: int         # Шаги догона (martingale legs) — 3→7 (ШЕФ 21.11: минимум 3)
    multiplier: float      # Множитель догона (per-level, ×2.2–×2.4)


# Цены verbatim. Ascending by min_deposit.
LEVELS: tuple[Level, ...] = (
    Level("BEGINNER",  "🟢",   20, 3, 2.2),
    Level("MASTER",    "🔵",  100, 4, 2.2),
    Level("GURU",      "🟣",  400, 5, 2.3),
    Level("VIP",       "🟡", 1000, 6, 2.4),
    Level("VIP ELITE", "🔴", 2500, 7, 2.4),
)

# активация реала = первый уровень (BEGINNER $20) — ЧТО ВИДИТ ЛИД («от $20»).
MIN_LIVE_DEPOSIT = LEVELS[0].min_deposit
# Комиссия платёжки снимается на ВСЕХ уровнях депозита (ШЕФ 14.11.2026): номинал
# приходит на счёт меньше. По факту видели 10.75% ($20 деп → $17.85), поэтому буфер
# берём 12% — с запасом, чтобы на границе уровня лид не застревал. Все пороги (разлок
# + тариф уровня) сравниваются с номиналом × (1 − fee), а не с голым номиналом.
DEPOSIT_FEE_PCT = 0.12


def net_threshold(nominal: float) -> float:
    """Эффективный порог номинала с поправкой на комиссию платёжки (× 0.88)."""
    return nominal * (1.0 - DEPOSIT_FEE_PCT)


# Фактический порог разлока реала: $20 номинал после комиссии ($20 × 0.88 = $17.6).
# Деп $20 → ~$17.85 на счёт → разлок проходит. Липкий флаг live_unlocked, ставится
# постбэком по СУММЕ ДЕПА, не по текущему балансу (баланс тает от торговли).
LIVE_UNLOCK_DETECT_USD = net_threshold(MIN_LIVE_DEPOSIT)


def topup_needed_usd(pending_net: float) -> int:
    """Сколько НОМИНАЛОМ ещё внести, чтобы копилка депов (нетто) дошла до порога разлока.
    Нетто → номинал через ту же комиссию (с запасом), округление вверх до целого $."""
    import math
    short = LIVE_UNLOCK_DETECT_USD - max(pending_net, 0.0)
    return max(1, math.ceil(short / (1.0 - DEPOSIT_FEE_PCT))) if short > 0 else 0


def level_for(balance: float) -> Level:
    """Highest level whose (fee-adjusted) min_deposit the balance clears (BEGINNER
    floor). Комиссия на всех уровнях: $100-деп доходит ~$90 → всё равно MASTER."""
    chosen = LEVELS[0]
    for lv in LEVELS:
        if balance >= net_threshold(lv.min_deposit):
            chosen = lv
    return chosen


def mints_for(usd: float) -> int:
    """Минты за депозит: 1 Минт = $1 → usd × 1 (подарок за FTD считается отдельно)."""
    return int(round(usd / MINT_PRICE_USD))


def _nice(x: float) -> float:
    """Round a stake to a clean, human number (≥ MIN_STAKE)."""
    if x <= MIN_STAKE:
        return MIN_STAKE
    if x < 20:
        return float(round(x))
    if x < 100:
        return float(round(x / 5) * 5)
    return float(round(x / 10) * 10)


# Круглые суммы для кнопок.
_STAKE_LADDER = (1, 2, 3, 4, 5, 10, 15, 20, 25, 30, 35, 40, 50, 75, 100, 150, 200, 250, 300, 400, 500,
                 750, 1000, 1500, 2000, 2500)


# Кривая сумм через опорные точки ШЕФа (21.11): $20 → зелёная $1, РИСК до $5;
# $2500 → зелёные $5–15, РИСК 20–35–50. Степенная кривая: сумма = опора × (баланс/20)^k —
# растёт с КАЖДЫМ долларом депо, но мягче депо (догон ×2.2–2.4 удваивает ставку на минусе).
# (Вариант «до 5% депо — зелёная» ШЕФ попробовал и откатил: «верни как было».)
_GREEN_AT_20, _GREEN_EXP = 1.0, 0.56    # верхняя зелёная: $20→1 · $100→2 · $400→5 · $1000→10 · $2500→15
_RISK_AT_20, _RISK_EXP = 5.0, 0.477     # верхний РИСК:    $20→5 · $100→10 · $400→20 · $1000→30 · $2500→50


def _nearest(x: float, below: float = float("inf")) -> float:
    """Ближайшая круглая сумма лесенки (строго меньше `below`, если задано)."""
    opts = [float(a) for a in _STAKE_LADDER if a < below] or [MIN_STAKE]
    return min(opts, key=lambda a: (abs(a - x), a))


def stake_buttons(balance: float) -> tuple[list[float], list[float], float]:
    """Кнопки суммы реала — ВСЕГДА 5. Зелёные (2): верхняя = кривая, нижняя ≈ ⅓ от неё
    (⭐ = верхняя). РИСК (3): первая сумма выше зелёной · середина · верх кривой РИСКа.
    $20 → $1⭐ · РИСК $2 $3 $4 $5;  $100 → $1 $2⭐ · $3 $5 $10;  $2500 → $5 $15⭐ · $20 $35 $50.
    Любую другую сумму лид вводит сам («Своя сумма»)."""
    k = max(balance, 1.0) / 20.0
    top_g = _nearest(_GREEN_AT_20 * k ** _GREEN_EXP)
    low_g = _nearest(top_g / 3, below=top_g) if top_g > MIN_STAKE else top_g
    safe = [low_g, top_g] if low_g < top_g else [top_g]
    top_r = max(_nearest(_RISK_AT_20 * k ** _RISK_EXP), _nearest(top_g * 2))
    pool = [float(a) for a in _STAKE_LADDER if top_g < a <= top_r]
    n = 5 - len(safe)
    if len(pool) <= n:
        risk = pool
    else:
        mid = min(pool[1:-1], key=lambda a: (abs(a - (pool[0] + pool[-1]) / 2), -a))
        risk = [pool[0], mid, pool[-1]] if n == 3 else (pool[:n - 1] + [pool[-1]])
    return safe, risk, top_g


def recommended_stake(balance: float) -> float:
    """⭐-сумма из кнопок (для экрана «Уровни» и прочих подсказок)."""
    return stake_buttons(balance)[2]
