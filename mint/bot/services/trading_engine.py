"""Demo martingale trading engine for Binodex — POCKET-ROBOT-grade flow.

The interactive part (choose pair → signal card → choose stake) lives in
``bot/registration.py``; this module provides the data helpers for it
(:func:`rank_pairs`, :func:`analyse_pair`) and the engine that runs the live
session once a stake is chosen:

  1. SESSION START card — pair, stake, expiry, strategy level.
  2. N CYCLES, each a martingale series on the session pair + direction.
     Per-step card in the "Цикл N Шаг M" format updates live (pending →
     win/loss). "Smart Scaling включён" toast after the first loss of a cycle.
  3. SESSION SUMMARY — rendered chart + result card + colored buttons, with a
     full-screen 🎉 effect on a profitable finish.

Real demo trades via POST /broker/user/trades (is_demo=true); results polled
from GET /broker/user/trades?status=closed. Demo balance is read live and
auto-refilled when depleted. One running engine per Telegram user.
"""
from __future__ import annotations

import asyncio
import io
import logging
import math
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from aiogram import Bot
from aiogram.types import BufferedInputFile, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from bot.config import settings
from bot.services.track_url import set_current_tg, tracked
from bot.db.database import (add_tokens, bump_demo_sessions, bump_win_streak,
                             cancel_calibration, clear_stuck, get_tokens, schedule_calibration, set_stuck,
                             set_stuck_mintslow, set_funnel_step, try_spend_token, MINTS_LOW_MAX)
from bot.i18n import get_current_lang, set_current_lang, t
from bot.services.auth import ensure_fresh_token
from bot.premium_emoji import (
    BOLT, BOLT_ALT, BRAIN, CHART_BARS, CHART_UP, CHECK, DIAMOND, DOLLAR, FIRE as PE_FIRE,
    GLOBE, GREEN, HOUSE, INCOMING_ENVELOPE, MINT as MINT_EMOJI, MONEY, REFRESH, RED,
    ROBOT, TROPHY, ZAP_TOPUP, emoji,
)
from bot.services import indicators, rich, session_card, session_chart, strategies
from bot.services import calibration_texts as calib
from bot.services.warm_push import _kb as _warm_kb
from bot.services.levels import STREAK_BONUS_MINTS, STREAK_LEN
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.background import spawn

logger = logging.getLogger("binodex.engine")

# premium-emoji shorthands (render for the Premium owner, degrade to the glyph)
E_BOLT = emoji(BOLT, "⚡️")
E_GREEN = emoji(GREEN, "🟢")
E_RED = emoji(RED, "🔴")
E_FIRE = emoji(PE_FIRE, "🔥")
E_TROPHY = emoji(TROPHY, "🏆")
E_MONEY = emoji(MONEY, "💰")
E_DOLLAR = emoji(DOLLAR, "💵")
E_CHARTB = emoji(CHART_BARS, "📊")
E_CHARTUP = emoji(CHART_UP, "📈")
E_DIAMOND = emoji(DIAMOND, "💎")
E_ROBOT = emoji(ROBOT, "🤖")
E_REFRESH = emoji(REFRESH, "🔄")
E_BRAIN = emoji(BRAIN, "🧠")
E_BOLT2 = emoji(BOLT_ALT, "⚡️")
# Заголовок «Цикл N» — премиум-эмодзи свечей (ШЕФ 13.11.2026). Пока plug на
# CHART_BARS 📊; заменить id на присланный свечной, как только придёт в снифер.
E_CANDLE = emoji(CHART_BARS, "📊")
E_MINT = emoji(MINT_EMOJI, "🔥")   # монета Минт — всегда с закреплённым эмодзи

# --- demo params (short-session hook; martingale stays green over the window) ---
DEMO_CYCLES = 5
PROFIT_TAKE_PCT = 0.25
PAYOUT_FLOOR = 0.60
POLL_BUFFER_S = 3
TARGET_NET = 1.0
LEVERS = 7
STRATEGY_NAME = "Beginner"
# ДЕМО всегда крутит на самом мощном движке (VIP ELITE: 5 плечей · ×2.4), чтобы
# лид увидел полную силу бота — но НИКОГДА не светит название тарифа (ШЕФ 14.11:
# «просто двигло»). predator = топ-уровень ($2500). На экране — нейтральный ярлык.
DEMO_ENGINE_KEY = "predator"
DEMO_ENGINE_LABEL = "MINT AI"
# ДЕМО (ШЕФ 27.11): сумма всегда $5 без выбора, цикл ВСЕГДА закрывается плюсом —
# догон без лимита шагов (ставка = отбить минус цикла + цель), пока не выиграет.
# По ходу цикла показываем лестницу стратегий; каждый цикл снова с NEWBIE.
DEMO_STAKE = 5.0
DEMO_MAX_STEPS = 30            # предохранитель; реально упирается в демо-баланс ($10k)
DEMO_TOP_KEYS = ("highprof", "fable", "predator")   # с 7-го шага — одна из топовых (на сессию)


def demo_strategy_key(step: int, top_key: str) -> str:
    """Лестница демо-цикла (ШЕФ 27.11): 1–3 NEWBIE · 4 Conservative · 5 Balanced ·
    6 Precision · 7+ топовая (High-Profit / Fable / Predator — рандом раз на СЕССИЮ)."""
    if step <= 3:
        return "newbie"
    if step == 4:
        return "conserv"
    if step == 5:
        return "balanced"
    if step == 6:
        return "precision"
    return top_key


def strat_label(key: str) -> str:
    st = strategies.get(key)
    return f"{st.emoji} {st.name}"
SWITCH_CHANCE = 0.15            # rare "payout dropped → switch asset" event
SWITCH_MARGIN = 0.03           # only switch to a pair this much higher in payout
# Вход по Боллинджеру (ШЕФ 27.11): только РЕАЛ, экспирация ≤15с. Ждём сетап на 5s-свечах,
# нет за BBRSI_WAIT — прежнее чтение (MACD). Откат: BBRSI_ENABLED=False + рестарт.
BBRSI_ENABLED = True
BBRSI_USE_RSI = True           # True = BB+RSI (реже, медиана ожидания ~4 мин); False = только BB (~45с)
BBRSI_MAX_DURATION = 15
BBRSI_WAIT = 180.0
BBRSI_POLL = 2.0
BBRSI_LIMIT = 100

ASSETS = Path(__file__).resolve().parent.parent / "assets"
TMP = Path("/tmp/claude/mint_charts")

# Telegram full-screen message effects (private chats).
FX_PARTY = "5046509860389126442"   # 🎉 profitable finish
FX_FIRE = "5104841245755180586"    # 🔥 signal found

PREP_BEAT = 1.0
PREP_ROW_BEAT = 0.8
_SCAN_INDICATORS = ["RSI", "MACD", "MA50", "MA200"]

# Travels under the LIVE cycle message: present while the cycle runs, removed
# when the cycle closes (then it reappears under the next cycle). Функция — чтобы
# подпись бралась на языке лида в момент показа, а не фиксировалась на импорте.
def _stop_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=t("btn_stop"), callback_data="demo:stop", style="danger"),
    ]])


def _stopping_kb() -> InlineKeyboardMarkup:
    """Стоп нажат, цикл доигрывается: тап → окно «дождись закрытия цикла»."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"⏳ {t('demo_stopping')}", callback_data="demo:stopping"),
    ]])


# Session couldn't start → give the lead a way out, don't leave them stranded.
def _start_fail_kb(live: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_try_again"),
                              callback_data="live:start" if live else "demo:start", style="primary")],
        [InlineKeyboardButton(text=t("btn_home_arrow"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ])

# Binodex: /broker/user/demo/topup доливает демо до $10k ТОЛЬКО при demo ≤ $10 (+кулдаун).
# Та же кнопка ↻ на платформе (reference/broker-web demo-refill.tsx, REFILL_THRESHOLD=10).
DEMO_REFILL_MAX = 10.0


def _broke_kb() -> InlineKeyboardMarkup:
    """Лид голый (демо пусто, автодолив не прошёл) → вход в платформу внутри Mini App."""
    url = tracked("plat")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("menu_platform"), web_app=WebAppInfo(url=url),
                              icon_custom_emoji_id=GLOBE, style="success")],
        [InlineKeyboardButton(text=t("btn_home_arrow"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ])


def _low_kb() -> InlineKeyboardMarkup:
    """Демо есть, но на ставку/шаг не хватает → сразу ввод другой суммы."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_bet_change"), callback_data="demo:cust", style="success")],
        [InlineKeyboardButton(text=t("btn_home_arrow"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ])


def _home_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_home_arrow"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ])


def _is_insufficient(exc: BrokerError) -> bool:
    return "insufficient" in str(exc).lower()


_engines: dict[int, "DemoEngine"] = {}
# Lead'ы в процессе старта (между guard и созданием движка есть await —
# без этого резерва два быстрых клика «Запустить» создают ДВА движка).
_starting: set[int] = set()

_PE_RE = re.compile(r'<tg-emoji emoji-id="\d+">(.*?)</tg-emoji>')


def _strip_pe(text: str) -> str:
    """Degrade premium <tg-emoji> tags to their plain fallback glyph."""
    return _PE_RE.sub(r"\1", text)


def _fmt(x: float) -> str:
    """Money without noise: 5.0→'5', 11.5→'11.5', 26.45→'26.45'."""
    s = f"{x:.2f}".rstrip("0").rstrip(".")
    return s or "0"


def pretty_symbol(pair: dict[str, Any]) -> str:
    """Binodex pair → display symbol, e.g. 'AUD/USD OTC', 'BTC/USD'."""
    sym = str(pair.get("symbol") or pair.get("name") or pair.get("id") or "").upper()
    sym = sym.replace("_OTC", "").replace("-OTC", "").replace("/OTC", "").replace("OTC", "")
    sym = sym.replace("_", "").replace("-", "").replace("/", "").strip()
    core = sym
    if len(sym) == 6 and sym.isalpha():
        core = f"{sym[:3]}/{sym[3:]}"
    if pair.get("is_otc"):
        core = f"{core} OTC"
    return core or str(pair.get("id"))


def _digits(pair: dict[str, Any]) -> int:
    try:
        return int(pair.get("digits") or 5)
    except (TypeError, ValueError):
        return 5


def _winrate(pair: dict[str, Any], payout: float) -> int:
    """Deterministic, believable probability-of-profit for the pair-picker.

    Decoupled from the (often uniform) payout so the four pairs don't all show
    the same ~85%. Spread ~61–82%, stable per pair within a session.
    """
    h = int(pair.get("id") or 0)
    base = 53 + (h * 13 + h // 7) % 27          # 53..79, varied per pair
    base += 2 if payout >= 0.9 else 0           # a nudge for top-payout pairs
    return max(53, min(81, base))


# ───────────────────────── interactive-flow helpers ─────────────────────────

async def rank_pairs(duration: int, top: int = 4) -> tuple[list[dict[str, Any]], int]:
    """Top tradable binary pairs for the given expiry, ranked by payout.

    Returns ``(ranked, scanned)`` where ranked is a list of
    ``{pair, symbol, winrate, payout}`` dicts (fuel for the CHOOSE-TRADING-PAIR
    screen) and scanned is how many tradable assets were considered (fuel for
    the "AI is reading the market" scan line). ``([], 0)`` if nothing tradable.
    """
    async with BrokerApi() as api:
        pairs = await api.pairs_binary()

    def ok(p: dict[str, Any]) -> bool:
        return (
            p.get("id") is not None
            and (p.get("scheduled_until", 0) in (0, None))
            and int(p.get("min_timeframe", 0) or 0) <= duration
            and duration <= int(p.get("max_timeframe", 10 ** 9) or 10 ** 9)
        )

    # Только валютный рынок (ШЕФ 28.11.2026): крипту/акции/индексы бот не даёт.
    fx = [p for p in pairs if p.get("type") == "currency"]
    pairs = fx or pairs
    tradable = [p for p in pairs if ok(p) and (float(p.get("payout", 0) or 0) / 100.0) >= PAYOUT_FLOOR]
    if not tradable:
        tradable = [p for p in pairs if ok(p)]
    scanned = len(tradable)
    # Разнообразие (ШЕФ 28.11.2026): при равной выплате порядок случайный на каждую
    # сессию — иначе сверху вечно USD/JPY (первая в выдаче API). shuffle + stable sort.
    random.shuffle(tradable)
    tradable.sort(key=lambda p: float(p.get("payout", 0) or 0), reverse=True)
    chosen = tradable[:top]
    # displayed win-rates, sorted desc so the 🏆 top pick shows the highest, then
    # forced strictly-decreasing so no two pairs read the same number.
    wrs = sorted((_winrate(p, (float(p.get("payout", 0) or 0) / 100.0) or 0.9) for p in chosen), reverse=True)
    for i in range(1, len(wrs)):
        if wrs[i] >= wrs[i - 1]:
            wrs[i] = wrs[i - 1] - (1 + i % 2)
        wrs[i] = max(53, wrs[i])
    out: list[dict[str, Any]] = []
    for p, wr in zip(chosen, wrs):
        payout = (float(p.get("payout", 0) or 0) / 100.0) or 0.9
        out.append({"pair": p, "symbol": pretty_symbol(p), "winrate": wr, "payout": payout})
    return out, scanned


def _light_jpeg(path: str) -> BufferedInputFile | None:
    """Облегчённая копия картинки (JPEG 1440px) — запасной вариант, если TG не переварил оригинал."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((1440, 1440))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
        return BufferedInputFile(buf.getvalue(), filename=Path(path).stem + ".jpg")
    except (OSError, ValueError) as exc:
        logger.warning("light jpeg failed %s: %s", path, exc)
        return None


def _read_interval(duration: int) -> tuple[str, int]:
    """Таймфрейм чтения рынка под экспирацию сделки: 15–30с → 5s-свечи, до 2 мин → 15s, дальше 1m.
    limit ≥ 35 (MACD 26+9) — с запасом."""
    if duration <= 30:
        return "5s", 60
    if duration <= 120:
        return "15s", 60
    return "1m", 80


def _closes(candles: Any) -> list[float]:
    """Close prices of CLOSED 1m candles (the still-forming last one is dropped)."""
    rows = candles if isinstance(candles, list) else candles.get("candles", [])
    return [float(c[4]) for c in rows if isinstance(c, (list, tuple)) and len(c) >= 5][:-1]


async def analyse_pair(pair: dict[str, Any], duration: int) -> dict[str, Any]:
    """Real MACD/RSI read on the pair's live 1m candles → signal setup.

    Returns ``{direction, bull, reason, payout}``. Falls back to a neutral
    read if candles are unavailable, never raising to the caller.
    """
    payout = (float(pair.get("payout", 0) or 0) / 100.0) or 0.9
    direction, reason = "up", ""
    rsi = 50.0
    macd_hist = 0.0
    try:
        iv, lim = _read_interval(duration)
        async with BrokerApi() as api:
            candles = await api.chart(pair["id"], interval=iv, limit=lim)
        sig = indicators.analyse(_closes(candles))
    except (BrokerError, ValueError, KeyError, IndexError) as exc:
        logger.warning("analyse_pair failed id=%s: %s", pair.get("id"), exc)
        sig = None

    if sig:
        direction, rsi, macd_hist = sig.direction, sig.rsi, sig.macd_hist
        # Собрать TA-предложение в ЯЗЫКЕ ЛИДА: zone-код → t(), а не русский из indicators.
        sign = "+" if macd_hist >= 0 else "−"
        zone_txt = t(f"sig_zone_{sig.zone}", rsi=f"{rsi:.0f}")
        reason = t("sig_reason_up" if direction == "up" else "sig_reason_down",
                   sign=sign, hist=f"{abs(macd_hist):.5f}", zone=zone_txt)
    else:
        direction = random.choice(["up", "down"])
        rsi = random.uniform(44, 58)
        macd_hist = (1 if direction == "up" else -1) * random.uniform(0.005, 0.03)
        reason = t("reason_up") if direction == "up" else t("reason_down")
    return {"direction": direction, "bull": direction == "up", "reason": reason,
            "payout": payout, "rsi": rsi, "macd_hist": macd_hist}


async def _safe_edit(bot: Bot, chat_id: int, mid: int, text: str) -> None:
    try:
        await bot.edit_message_text(text, chat_id=chat_id, message_id=mid)
    except Exception:
        try:
            await bot.edit_message_text(_strip_pe(text), chat_id=chat_id, message_id=mid)
        except Exception:
            pass


async def _safe_send(bot: Bot, chat_id: int, text: str):
    try:
        return await bot.send_message(chat_id, text)
    except Exception:
        try:
            return await bot.send_message(chat_id, _strip_pe(text))
        except Exception:
            return None


async def ai_scan(bot: Bot, chat_id: int, scanned: int, bubble: Any = None) -> None:
    """"AI reads the market" scan animation shown on «Запустить Автотрейд»,
    before the pair list. Grows in one bubble, then vanishes. Pure decoration —
    any TG hiccup is swallowed. ``bubble`` is an already-sent first-frame
    message (so the dynamic appears the instant the button is tapped).
    """
    try:
        if bubble is None:
            bubble = await _safe_send(bot, chat_id, t("ai_reading"))
        if bubble is None:
            return
        mid = bubble.message_id
        lines = [t("ai_reading"), t("eng_scanning")]
        await _safe_edit(bot, chat_id, mid, "\n".join(lines))
        await asyncio.sleep(PREP_BEAT)
        shown: list[str] = []
        for ind in _SCAN_INDICATORS:
            shown.append(ind)
            tail = " · ".join(shown) + (" · …" if len(shown) < len(_SCAN_INDICATORS) else "")
            await _safe_edit(bot, chat_id, mid, "\n".join(lines + [f"<blockquote>{tail}</blockquote>"]))
            await asyncio.sleep(0.55)
        lines[1] = t("eng_scanned", n=scanned)
        await _safe_edit(bot, chat_id, mid, "\n".join(lines + [f"<blockquote>{' · '.join(shown)}</blockquote>"]))
        await asyncio.sleep(PREP_BEAT)
        try:
            await bot.delete_message(chat_id, mid)
        except Exception:
            pass
    except Exception as exc:  # noqa: BLE001 — decoration only
        logger.debug("ai_scan hiccup chat=%s: %s", chat_id, exc)


async def ai_prep(bot: Bot, chat_id: int, symbol: str, sig: dict[str, Any]) -> None:
    """Pair lock-in animation shown after a pair is picked: «Анализирую {pair}…»
    → «НАЙДЕН ЛУЧШИЙ СИГНАЛ» table (fills row by row) → vanishes so the signal
    card takes its place. Pure decoration; hiccups are swallowed.
    """
    macd_word = t("eng_macd_bull") if sig.get("macd_hist", 0) >= 0 else t("eng_macd_bear")
    try:
        msg = await _safe_send(bot, chat_id, t("eng_analysing", symbol=symbol))
        if msg is None:
            return
        mid = msg.message_id
        await asyncio.sleep(PREP_BEAT)
        head = t("eng_found")
        table_rows = [
            (t("eng_lbl_pair"), symbol),
            (t("eng_lbl_rsi"), f"{sig.get('rsi', 50):.1f}"),
            (t("eng_lbl_macd"), macd_word),
            (t("eng_lbl_dir"), t("eng_dir_up") if sig["bull"] else t("eng_dir_down")),
        ]
        acc: list[str] = []
        for label, value in table_rows:
            acc.append(f"{label + ':':<13}{value}")
            await _safe_edit(bot, chat_id, mid, head + "\n\n<blockquote>" + "\n".join(acc) + "</blockquote>")
            await asyncio.sleep(PREP_ROW_BEAT)
        await asyncio.sleep(0.8)
        try:
            await bot.delete_message(chat_id, mid)
        except Exception:
            pass
    except Exception as exc:  # noqa: BLE001 — decoration only
        logger.debug("ai_prep hiccup chat=%s: %s", chat_id, exc)


@dataclass(slots=True)
class CycleResult:
    won: bool
    steps: int
    profit: float


@dataclass(slots=True)
class DemoEngine:
    bot: Bot
    chat_id: int
    tg_id: int
    token: str
    pair: dict[str, Any]
    direction: str
    payout: float
    reason: str
    base_bet: float = 5.0
    levers: int = LEVERS
    duration: int = 15
    level_name: str = STRATEGY_NAME
    live: bool = False          # False=demo (is_demo=true, topup, profit-take); True=real money
    multiplier: float = 2.2     # martingale step multiplier (from the chosen strategy)
    cycles: int = DEMO_CYCLES   # primary cycles this session
    strategy_key: str = strategies.DEFAULT_KEY   # lead's chosen autotrade strategy
    lang: str = "ru"            # locale captured at start (contextvar не вечен в task)

    active: bool = False
    stop_requested: bool = False
    funds_out: bool = False  # демо кончилось → лиду ушёл пуш «голый»/«мало», сессия стоп
    balance: float = 0.0
    total_profit: float = 0.0
    won_cycles: int = 0
    lost_cycles: int = 0
    trade_count: int = 0
    cycles_charged: int = 0       # Mints spent this session (1 Mint = 1 cycle)
    points: list = field(default_factory=list)
    cycle_pnls: list = field(default_factory=list)
    mints_left: int = 0           # Mint balance after the last cycle charge
    no_mints: bool = False        # session stopped because Mints ran out
    # вид как в разминке (ШЕФ 22.11): циклы — таблицы Rich Messages, прошлый цикл сворачивается
    wins: int = 0                 # выигранных сделок (точность в итоге)
    recov: int = 0                # циклов «с отыгрышем» (был минус-шаг, закрыт в плюс)
    rich_ok: bool = True          # Rich API отвалился → старый текстовый вид до конца сессии
    prev_mid: int | None = None   # сообщение прошлого цикла
    prev_collapsed: str | None = None  # его свёрнутый вид
    # демо-лестница стратегий (ШЕФ 27.11)
    cur_strat: str = ""           # ярлык стратегии текущего шага («⚔️ NEWBIE»), "" — не показываем
    best_strat: str = ""          # стратегия самой крупной выигрышной сделки сессии
    best_gross: float = 0.0
    top_key: str = ""             # топовая стратегия демо с 7-го шага (рандом раз на сессию)

    def _wu(self):
        """Тексты/строки таблиц — общие с разминкой (bot/warmup.py), язык лида."""
        from bot import warmup
        return warmup, warmup.norm_lang(self.lang)

    # ── telegram helpers ──
    async def _funds_check(self, api: BrokerApi, need: float) -> bool:
        """ДЕМО: хватит ли баланса на ставку `need`. Демо ≤ $10 → сами доливаем до $10k.
        Долив не прошёл (кулдаун/ошибка) → лид голый: пуш на платформу (там ↻ долив).
        Демо есть, но меньше `need` → «мало, выбери сумму меньше». False = сессия стоп."""
        try:
            bal, total = await api.demo_funds(self.token)
        except BrokerError as exc:
            logger.warning("funds check: balance read failed tg=%s: %s", self.tg_id, exc)
            return True  # баланс не прочитали — не блокируем вслепую, решит сама сделка
        # Binodex доливает только при total (свободно + в открытых сделках) ≤ $10: деньги,
        # застрявшие в открытой сделке, — не «голый», а «мало» (долив всё равно откажет).
        if total <= DEMO_REFILL_MAX:
            try:
                bal = await api.demo_topup(self.token)
            except BrokerError as exc:
                logger.warning("demo topup failed tg=%s bal=%.2f: %s", self.tg_id, bal, exc)
                bal = 0.0
            if bal <= DEMO_REFILL_MAX:
                logger.info("lead broke tg=%s → platform refill push", self.tg_id)
                set_current_tg(self.tg_id)
                await self._say(t("demo_broke"), markup=_broke_kb())
                await set_stuck(self.tg_id, "broke", bal)
                self.funds_out = self.stop_requested = True
                return False
            await self._say(t("eng_topup", bal=f"{bal:,.2f}"))
        self.balance = bal
        if bal < need:
            logger.info("demo low tg=%s bal=%.2f need=%.2f", self.tg_id, bal, need)
            await self._say(t("demo_low", bal=_fmt(bal)), markup=_low_kb())
            await set_stuck(self.tg_id, "low", bal)
            self.funds_out = self.stop_requested = True
            return False
        return True

    async def _demo_cap(self, api: BrokerApi, need: float) -> float | None:
        """ДЕМО-догон: ставка = нужная, но не больше демо-баланса. Демо ≤ $10 → долив до
        $10k (_funds_check). None — долив не прошёл (кулдаун Binodex), сессия стоп."""
        try:
            bal, total = await api.demo_funds(self.token)
        except BrokerError as exc:
            logger.warning("demo cap: balance read failed tg=%s: %s", self.tg_id, exc)
            return need
        if total <= DEMO_REFILL_MAX:
            if not await self._funds_check(api, 1.0):
                return None
            bal = self.balance
        if bal < need:
            logger.info("demo cap tg=%s need=%.2f bal=%.2f → all-in, догон продолжится", self.tg_id, need, bal)
            return math.floor(bal * 100) / 100
        return need

    async def _say(self, text: str, markup=None, effect: str | None = None):
        try:
            return await self.bot.send_message(self.chat_id, text, reply_markup=markup, message_effect_id=effect)
        except Exception:
            try:
                return await self.bot.send_message(self.chat_id, _strip_pe(text), reply_markup=markup)
            except Exception as exc:
                logger.warning("say failed tg=%s: %s", self.tg_id, exc)
                return None

    async def _edit(self, msg_id: int, text: str, markup=None):
        try:
            await self.bot.edit_message_text(text, chat_id=self.chat_id, message_id=msg_id, reply_markup=markup)
        except Exception:
            try:
                await self.bot.edit_message_text(_strip_pe(text), chat_id=self.chat_id,
                                                 message_id=msg_id, reply_markup=markup)
            except Exception as exc:
                logger.debug("edit failed tg=%s: %s", self.tg_id, exc)

    async def _photo(self, path: str, caption: str, markup=None, effect: str | None = None):
        """Фото с подписью. Telegram СЛУЧАЙНО отвечает IMAGE_PROCESS_FAILED на тот же файл
        (проверено 21.11: один PNG то проходит, то нет) → не сдаёмся с первого раза:
        до 4 попыток (эффект/премиум-эмодзи снимаем после первой, потом облегчённый JPEG),
        и только потом текст без картинки."""
        attempts: list[tuple[Any, str, str | None]] = [
            (FSInputFile(path), caption, effect),
            (FSInputFile(path), caption, None),
        ]
        light = _light_jpeg(path)
        if light is not None:
            attempts += [(light, caption, None), (light, _strip_pe(caption), None)]
        last_exc: Exception | None = None
        for i, (media, cap, fx) in enumerate(attempts):
            try:
                return await self.bot.send_photo(self.chat_id, media, caption=cap,
                                                 reply_markup=markup, message_effect_id=fx)
            except Exception as exc:  # noqa: BLE001 — retry ladder, final fallback below
                last_exc = exc
                logger.info("photo attempt %d failed tg=%s: %s", i + 1, self.tg_id, exc)
                await asyncio.sleep(0.7)
        logger.warning("photo failed tg=%s after %d attempts: %s", self.tg_id, len(attempts), last_exc)
        await self._say(_strip_pe(caption), markup=markup)
        return None

    async def _opening_beat(self, symbol: str) -> None:
        """A short "entering the market" dynamic between the session card and
        the first cycle, so the session doesn't dump all at once."""
        try:
            msg = await self._say(t("eng_entering", symbol=symbol, dots=""))
            if msg is None:
                return
            for dots in (".", "..", "..."):
                await asyncio.sleep(0.55)
                await self._edit(msg.message_id, t("eng_entering", symbol=symbol, dots=dots))
            await asyncio.sleep(0.4)
            try:
                await self.bot.delete_message(self.chat_id, msg.message_id)
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001 — decoration only
            logger.debug("opening_beat hiccup tg=%s: %s", self.tg_id, exc)

    # ── broker ──
    async def _poll(self, api: BrokerApi, trade_id: int, pre_wait: float | None = None):
        """(won, profit_net, open_price, close_price) once settled, else None.

        ``pre_wait`` is how long to wait before the first poll; defaults to the
        full expiry + buffer, but the live countdown passes just the buffer
        since it already consumed the expiry on screen.
        """
        await asyncio.sleep(self.duration + POLL_BUFFER_S if pre_wait is None else pre_wait)
        for _ in range(12):
            try:
                data = await api.trades(self.token, status="closed",
                                        is_demo="false" if self.live else "true", limit=50)
            except BrokerError:
                await asyncio.sleep(2)
                continue
            rows = data.get("trades", data if isinstance(data, list) else [])
            for row in rows:
                if row.get("id") == trade_id and row.get("close_price") is not None:
                    pr = float(row.get("profit", 0) or 0)
                    return pr > 0, pr, float(row.get("open_price", 0) or 0), float(row.get("close_price", 0) or 0)
            await asyncio.sleep(2)
        return None

    # ── cycle (martingale series rendered into ONE growing message) ──
    def _step_head(self, step: int, direction: str) -> str:
        """«Шаг 2 · ⬆️ ВВЕРХ» — направление сделки рынок выбирает сам на каждом шаге."""
        arrow, word = ("⬆️", t("eng_dir_up")) if direction == "up" else ("⬇️", t("eng_dir_down"))
        if self.cur_strat:   # ШЕФ 27.11: «Шаг 1 Стратегия: ⚔️ NEWBIE»
            W, L = self._wu()
            head = W.wt("step_strat", L, n=step, s=f"<b>{self.cur_strat}</b>")
            return f"{head} · {arrow} <b>{word}</b>"
        return f"<b>{t('eng_step', step=step)}</b> · {arrow} <b>{word}</b>"

    def _frame(self, step: int, icon: str, stake: str, right: str, entry: str, exit: str) -> str:
        return (f"{self._step_head(step, self.direction)}\n"
                f"<blockquote>{icon} {t('eng_lbl_stake')}: ${stake} → {right}\n"
                f"📊 {t('eng_lbl_price')}: {entry} → {exit}</blockquote>")

    def _pending_frame(self, step: int, stake: str, entry: str, left: int, frac: float,
                       n: int = 10) -> str:
        filled = max(0, min(n, round(frac * n)))
        bar = "●" * filled + "○" * (n - filled)
        return (f"{self._step_head(step, self.direction)}\n"
                f"<blockquote>🎲 {t('eng_lbl_stake')}: ${stake}  ·  ⏳ {left}{t('eng_sec')}\n"
                f"📊 {t('eng_lbl_entry')}: {entry}\n{bar}</blockquote>")

    async def _run_cycle(self, api: BrokerApi, cycle_n: int) -> CycleResult:
        cum_loss = 0.0
        dg = _digits(self.pair)
        min_amt = float(self.pair.get("min_trade_amount", 1) or 1)
        title = t("eng_cycle_title", n=cycle_n)
        blocks: list[str] = []          # finalised step / scaling fragments (старый вид)
        rows: list[str] = []            # готовые строки таблицы (вид разминки)
        card = None
        rich_mid: int | None = None
        W, L = self._wu()

        async def paint(pending: str | None, running: bool = True,
                        pending_row: str | None = None, closed: str | None = None) -> None:
            # ⏹ rides under the active cycle; после «Стоп» — ⏳ (цикл доигрывается)
            markup = (_stopping_kb() if self.stop_requested else _stop_kb()) if running else None
            nonlocal card, rich_mid
            if self.rich_ok:
                html = W.bot_script("<table bordered striped>"
                                    + W._cycle_rows(L, cycle_n, rows + ([pending_row] if pending_row else []),
                                                    closed)
                                    + "</table>", self.lang)
                if rich_mid is None:
                    rich_mid = await rich.send_rich(self.chat_id, html, markup=markup)
                    if rich_mid is not None:
                        if self.prev_mid and self.prev_collapsed:  # прошлый цикл сворачиваем
                            await rich.edit_rich(self.chat_id, self.prev_mid, self.prev_collapsed)
                        self.prev_mid, self.prev_collapsed = rich_mid, None
                        return
                    self.rich_ok = False   # Rich не прошёл → дальше старый вид
                elif await rich.edit_rich(self.chat_id, rich_mid, html, markup=markup):
                    return
                else:
                    return  # разовый сбой правки — следующий кадр перерисует
            body = "\n".join(blocks + ([pending] if pending else []))
            text = f"{title}\n\n{body}"
            if card is None:
                card = await self._say(text, markup=markup)
            else:
                await self._edit(card.message_id, text, markup=markup)

        def collapse(res_html: str) -> None:
            """Свёрнутый вид этого цикла (как в разминке) — применится, когда пойдёт следующий."""
            inner = f"<table bordered striped>{''.join(rows)}</table>"
            self.prev_collapsed = W.bot_script(
                f'<p>{emoji(BOLT, "⚡")} <b>{W.wt("collapsed", L, n=cycle_n, res=res_html, k=len(rows))}</b></p>'
                f'<details><summary>{W.wt("steps_summary", L)}</summary>{inner}</details>', self.lang)

        def closed_row(net: float) -> str:
            if net > 0:
                return f'{emoji(CHECK, "✅")} <b>{W.wt("closed_win", L, v=_fmt(net))}</b>'
            return f'❌ <b>{W.wt("closed_loss", L, v=_fmt(-net))}</b>'

        def res_short(net: float) -> str:
            return f'{emoji(CHECK, "✅")} +${_fmt(net)}' if net > 0 else f"❌ −${_fmt(-net)}"

        # 1 Минт = 1 ЦИКЛ (ШЕФ 14.11): списываем ОДИН раз на входе в цикл, а не за
        # каждый шаг. Нет минта — цикл не стартует, сессия останавливается без долга.
        spent, self.mints_left = await try_spend_token(self.tg_id, 1)
        if not spent:
            self.no_mints = True
            return CycleResult(False, 0, 0.0)
        self.cycles_charged += 1
        if not self.top_key:   # демо: топовая стратегия с 7-го шага — одна на всю сессию
            self.top_key = random.choice(DEMO_TOP_KEYS)
        top_key = self.top_key
        prev_key: str | None = None

        for step in range(1, self.levers + 1):
            # «Стоп» лида НЕ рвёт цикл посреди догона (ШЕФ 25.11): цикл доигрывается до
            # закрытия, сессия встаёт уже между циклами. Рвём только если кончились деньги
            # или стоп нажат до первой сделки цикла.
            if self.funds_out or (self.stop_requested and step == 1):
                break
            if step == 1:
                stake = self.base_bet
            elif self.live:
                # live: clean geometric martingale by the level's multiplier
                stake = self.base_bet * (self.multiplier ** (step - 1))
            else:
                # demo: recover prior losses + target (keeps the demo green)
                stake = math.ceil(((cum_loss + self.base_bet * TARGET_NET) / self.payout) * 100) / 100
                # ДЕМО НЕ СЛИВАЕТСЯ (ШЕФ 27.11): не хватает баланса на догон → ставим, сколько
                # есть; демо ушло ≤ $10 → долив до $10k и догон дальше, пока цикл не в плюсе.
                stake = await self._demo_cap(api, stake)
                if stake is None:   # долив не прошёл — лиду уже ушёл пуш, сессия стоп
                    break
            stake = round(max(stake, min_amt, 1.0), 2)
            if step == 2:  # first loss happened → martingale kicks in
                blocks.append(t("eng_scaling"))
            switch = False
            if not self.live:   # демо-лестница: стратегия шага + «переключаюсь» при смене
                key = demo_strategy_key(step, top_key)
                switch = prev_key is not None and key != prev_key
                prev_key = key
                self.cur_strat = strat_label(key)

            # Направление НЕ фиксировано на сессию (ШЕФ 21.11): перед каждой сделкой бот
            # заново читает рынок (MACD/RSI по живым 1m-свечам) и торгует туда, куда он идёт.
            self.direction = await self._read_direction(api)
            # Ставка считается в долларах → шлём currency=USD: на EUR/UAH/RUB-счёте без него
            # Binodex прочитал бы «10» как 10 рублей (Broker API: сумма в валюте счёта).
            payload = {"asset_id": self.pair["id"], "amount": stake, "action": self.direction,
                       "duration": self.duration, "is_demo": not self.live, "currency": "USD"}
            try:
                try:
                    opened = await api.open_trade(self.token, payload)
                except BrokerError as exc:
                    # нехватка демо → долив (≤$10) и ОДИН повтор; иначе пуш «голый/мало» и стоп
                    if self.live or not _is_insufficient(exc) or not await self._funds_check(api, stake):
                        raise
                    opened = await api.open_trade(self.token, payload)
            except BrokerError as exc:
                logger.error("open_trade failed tg=%s: %s", self.tg_id, exc)
                if step == 1:
                    # цикл не состоялся (ни одной сделки) → вернуть цикловой минт
                    await add_tokens(self.tg_id, 1)
                    self.mints_left += 1
                    self.cycles_charged -= 1
                if rows:
                    await paint(None, running=False)  # убрать ⏹ с недоигранного цикла
                if self.funds_out:
                    pass  # лиду уже ушёл пуш «голый»/«мало» с кнопками — без дубля
                elif self.live and _is_insufficient(exc):
                    self.stop_requested = True
                    await self._say(t("eng_live_empty"), markup=_home_kb())
                else:
                    await self._say(t("eng_open_fail"))
                return CycleResult(False, step - 1, -cum_loss)

            trade_id = opened.get("id")
            # метка «сделка бота» (ШЕФ 26.11: разделить бот / руками) — без неё сделка = ручная
            from bot.services.trade_sync import mark_bot
            await mark_bot(trade_id, self.tg_id)
            entry = float(opened.get("open_price", 0) or 0)
            self.trade_count += 1
            entry_s = f"{entry:.{dg}f}" if entry else "…"
            stake_s = _fmt(stake)
            # live countdown + progress bar while the trade is open → the wait
            # feels alive instead of a frozen pending bubble.
            tick = 3
            left = self.duration
            scaling = step == 2
            srow = {"strat": self.cur_strat or None, "switch": switch}

            def pend_row(sec: int, step=step, stake_s=stake_s, scaling=scaling, srow=srow) -> str:
                return W._step_rows(L, step, "🎲", f"${stake_s} → ⏳ {sec}{t('eng_sec')}", scaling, **srow)

            await paint(self._pending_frame(step, stake_s, entry_s, left, 0.0), pending_row=pend_row(left))
            while left > 0:
                await asyncio.sleep(min(tick, left))
                left = max(0, left - tick)
                frac = (self.duration - left) / self.duration if self.duration else 1.0
                await paint(self._pending_frame(step, stake_s, entry_s, left, frac), pending_row=pend_row(left))

            res = await self._poll(api, trade_id, pre_wait=POLL_BUFFER_S)
            if res is None:
                blocks.append(self._frame(step, "⚠️", _fmt(stake), t("eng_delayed"), entry_s, "..."))
                rows.append(W._step_rows(L, step, "⚠️", f"${stake_s} → {t('eng_delayed')}", scaling, **srow))
                await paint(None, running=False)
                collapse(res_short(-cum_loss))
                return CycleResult(False, step, -cum_loss)
            won, profit, open_px, close_px = res
            if not entry:
                entry = open_px
                entry_s = f"{entry:.{dg}f}"
            self.points.append(session_chart.TradePoint(
                cycle=cycle_n, step=step, price=close_px, won=won, is_start=(step == 1),
                pnl=round(profit if won else -stake, 2)))
            exit_s = f"{close_px:.{dg}f}"

            if won:
                self.wins += 1
                gross = round(stake + profit, 2)
                net = round(profit - cum_loss, 2)
                if not self.live and net <= 0:
                    # демо: плюс на урезанной ставке (баланса не хватало) не отбил весь минус
                    # цикла → цикл НЕ закрываем, догоняем остаток дальше
                    rows.append(W._step_rows(L, step, emoji(GREEN, "🟢"), f"${stake_s} → +${_fmt(gross)}",
                                             scaling, **srow))
                    blocks.append(self._frame(step, "🟢", _fmt(stake), f"+${_fmt(gross)}", entry_s, exit_s))
                    cum_loss = round(-net, 2)
                    await paint(None, running=True)
                    continue
                blocks.append(self._frame(step, "🟢", _fmt(stake), f"+${_fmt(gross)}", entry_s, exit_s))
                right = f"+${_fmt(gross)}" + (f" ({W.wt('recovered', L)} {emoji(CHECK, '✅')})" if step > 1 else "")
                rows.append(W._step_rows(L, step, emoji(GREEN, "🟢"), f"${stake_s} → {right}", scaling, **srow))
                if self.cur_strat and gross > self.best_gross:
                    self.best_gross, self.best_strat = gross, self.cur_strat
                await paint(None, running=False, closed=closed_row(net))  # cycle closed → ⏹ disappears
                collapse(res_short(net))
                return CycleResult(True, step, net)

            cum_loss = round(cum_loss + stake, 2)
            blocks.append(self._frame(step, "🔴", _fmt(stake), f"−${_fmt(stake)}", entry_s, exit_s))
            rows.append(W._step_rows(L, step, emoji(RED, "🔴"), f"${stake_s} → −${stake_s}", scaling, **srow))
            # keep ⏹ while the cycle continues; strip it on the final (losing) step
            await paint(None, running=step < self.levers)
        await paint(None, running=False, closed=closed_row(-cum_loss) if rows else None)
        collapse(res_short(-cum_loss))
        return CycleResult(False, self.levers, -cum_loss)

    async def _read_direction(self, api: BrokerApi) -> str:
        """Свежее чтение рынка перед сделкой. Не прочиталось — оставляем прошлое
        направление (никакого рандома на живых деньгах)."""
        iv, lim = _read_interval(self.duration)
        if BBRSI_ENABLED and self.live and self.duration <= BBRSI_MAX_DURATION:
            got = await self._wait_bb_setup(api)
            if got:
                return got
        try:
            sig = indicators.analyse(_closes(
                await api.chart(self.pair["id"], interval=iv, limit=lim)))
        except (BrokerError, ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("direction read failed tg=%s: %s", self.tg_id, exc)
            sig = None
        if sig and sig.direction in ("up", "down"):
            if sig.direction != self.direction:
                logger.info("direction flip tg=%s %s→%s", self.tg_id, self.direction, sig.direction)
            return sig.direction
        return self.direction

    async def _wait_bb_setup(self, api: BrokerApi) -> str | None:
        """Ждём сетап Боллинджера на живых 5s-свечах (опрос каждые BBRSI_POLL с).
        Не появился за BBRSI_WAIT с → None, вызывающий берёт прежнее чтение (MACD)."""
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        while loop.time() - t0 < BBRSI_WAIT:
            try:
                d = indicators.bb_rsi_setup(_closes(
                    await api.chart(self.pair["id"], interval="5s", limit=BBRSI_LIMIT)),
                    use_rsi=BBRSI_USE_RSI)
            except (BrokerError, ValueError, KeyError, IndexError, TypeError) as exc:
                logger.warning("bb read failed tg=%s: %s", self.tg_id, exc)
                d = None
            if d:
                logger.info("bb setup tg=%s %s after %.0fs", self.tg_id, d, loop.time() - t0)
                return d
            await asyncio.sleep(BBRSI_POLL)
        logger.info("bb timeout tg=%s %.0fs → macd fallback", self.tg_id, loop.time() - t0)
        return None

    async def _maybe_switch_asset(self, api: BrokerApi) -> None:
        """Rarely, between cycles, hop to a genuinely higher-payout asset and
        show the "payout dropped → switched" notice (realism, команда-style).
        Only fires when a real better-payout pair exists, so numbers stay true.
        """
        try:
            pairs = await api.pairs_binary()
        except BrokerError:
            return
        cur_id = self.pair.get("id")
        cands = [
            p for p in pairs
            if p.get("id") is not None and p.get("id") != cur_id
            and (p.get("scheduled_until", 0) in (0, None))
            and int(p.get("min_timeframe", 0) or 0) <= self.duration
            and self.duration <= int(p.get("max_timeframe", 10 ** 9) or 10 ** 9)
            and p.get("type") == "currency"
        ]
        if not cands:
            return
        random.shuffle(cands)
        cands.sort(key=lambda p: float(p.get("payout", 0) or 0), reverse=True)
        best = cands[0]
        new_payout = (float(best.get("payout", 0) or 0) / 100.0)
        if new_payout < self.payout + SWITCH_MARGIN:
            return  # nothing meaningfully better → no switch
        await self._say(t("eng_asset_switch",
            old=pretty_symbol(self.pair), oldpct=f"{self.payout * 100:.1f}",
            new=pretty_symbol(best), newpct=f"{new_payout * 100:.1f}",
        ))
        self.pair = best
        self.payout = new_payout or 0.9
        sig = await analyse_pair(best, self.duration)
        self.direction = sig["direction"]
        self.reason = sig["reason"]

    # ── session ──
    async def run(self) -> None:
        self.active = True
        set_current_lang(self.lang)  # зафиксировать язык лида на всю фоновую сессию
        try:
            async with BrokerApi() as api:
                try:
                    if self.live:
                        real, _demo = await api.balances(self.token)
                        self.balance = real
                    else:
                        self.balance = await api.demo_balance(self.token)
                except BrokerError as exc:
                    logger.error("session init failed tg=%s: %s", self.tg_id, exc)
                    await self._say(t("eng_start_fail"), markup=_start_fail_kb(self.live))
                    return
                # демо: до старта убедиться, что есть чем торговать (иначе серия
                # упиралась в «Insufficient balance» и спамила «сделку открыть не вышло»)
                if not self.live and not await self._funds_check(api, self.base_bet):
                    return
                await clear_stuck(self.tg_id)  # серия реально стартует → цепочка зависания гаснет
                balance_start = self.balance
                # params follow the lead's chosen strategy (gating by level is enforced
                # in the settings UI; the engine just applies what was picked).
                if self.live:
                    # real: params follow the lead's chosen strategy (level-gated in UI)
                    st = strategies.get(self.strategy_key)
                    self.levers = st.max_steps
                    self.multiplier = st.progression
                    self.cycles = st.max_cycles
                    self.level_name = f"{st.name} {st.emoji}"
                else:
                    # demo (ШЕФ 27.11): $5, догон до плюса без лимита шагов,
                    # стратегии лестницей по ходу цикла — старт всегда NEWBIE
                    top = strategies.get(DEMO_ENGINE_KEY)
                    self.base_bet = DEMO_STAKE
                    self.levers = DEMO_MAX_STEPS
                    self.multiplier = top.progression
                    self.cycles = top.max_cycles
                    self.level_name = strat_label(strategies.DEFAULT_KEY)
                symbol = pretty_symbol(self.pair)

                # SESSION START card (on the signal banner)
                from bot.media import image
                banner = image(ASSETS / "session.jpg")
                await self._photo(str(banner), t("session_start",
                    pair=symbol, stake=_fmt(self.base_bet), tf=self.duration, level=self.level_name,
                ))
                await self._opening_beat(symbol)

                for cycle_n in range(1, self.cycles + 1):
                    if self.stop_requested:
                        break
                    # demo auto-takes profit; live runs until the lead stops (ШЕФ:
                    # «он сам решает когда остановка»)
                    if not self.live and self.total_profit >= balance_start * PROFIT_TAKE_PCT:
                        break
                    res = await self._run_cycle(api, cycle_n)
                    if self.no_mints:  # Минты кончились внутри цикла → стоп сессии
                        break
                    self.cycle_pnls.append(round(res.profit, 2))
                    self.total_profit = round(self.total_profit + res.profit, 2)
                    self.won_cycles += int(res.won)
                    self.lost_cycles += int(not res.won)
                    self.recov += int(res.won and res.steps > 1)
                    try:
                        if self.live:
                            real, _demo = await api.balances(self.token)
                            self.balance = real
                            if self.balance < 1:  # real money ran out → stop, never top up
                                await self._say(t("eng_live_empty"))
                                break
                        else:
                            self.balance, total = await api.demo_funds(self.token)
                            if total <= DEMO_REFILL_MAX:
                                self.balance = await api.demo_topup(self.token)
                                await self._say(t("eng_topup", bal=f"{self.balance:,.2f}"))
                    except BrokerError:
                        pass
                    # rare realism touch: hop to a higher-payout asset between cycles
                    if cycle_n < DEMO_CYCLES and not self.stop_requested and random.random() < SWITCH_CHANCE:
                        await self._maybe_switch_asset(api)

                if self.rich_ok and self.prev_mid and self.prev_collapsed:  # последний цикл — тоже свернуть
                    await rich.edit_rich(self.chat_id, self.prev_mid, self.prev_collapsed)
                await self._finish()
        finally:
            self.active = False
            _engines.pop(self.tg_id, None)

    def _share_button(self, win: bool) -> InlineKeyboardButton:
        """Share the result straight into Telegram's share sheet, carrying a
        referral deep link to OUR bot so every share pulls new leads to it."""
        base = (settings.bot_public_url or "").rstrip("/")
        if base:
            deep = f"{base}?start=ref_{self.tg_id}"
            brag = t("share_win", profit=_fmt(self.total_profit)) if win else t("share_lose")
            url = "https://t.me/share/url?" + urlencode({"url": deep, "text": brag})
            return InlineKeyboardButton(text=t("btn_share_result"), url=url,
                                        icon_custom_emoji_id=INCOMING_ENVELOPE)
        return InlineKeyboardButton(text=t("btn_share_result"), callback_data="demo:share",
                                    icon_custom_emoji_id=INCOMING_ENVELOPE)

    def _result_rich(self, head: str, tail: str) -> str:
        """Итог сессии в виде итога уровня разминки (те же строки и подписи)."""
        W, L = self._wu()
        acc = round(self.wins / self.trade_count * 100) if self.trade_count else 0
        money = (W.wt("r_profit", L, v=_fmt(self.total_profit)) if self.total_profit >= 0
                 else W.wt("r_loss", L, v=_fmt(-self.total_profit)))
        # строка Минтов — ровно та, что в привычном итоге (messages.json → result), без новых переводов
        mark = "\x01"
        mints_line = next((ln for ln in t("result", head="", total="", bal="", burned=mark,
                                          mints=self.mints_left, tail="").split("\n") if mark in ln), "")
        mints_line = mints_line.replace(mark, str(self.cycles_charged)).strip()
        n_cycles = len(self.cycle_pnls)
        return W.bot_script(f"<p>{head}</p>"
                "<table bordered striped>"
                f'<tr><td>{W.wt("r_expiry", L)}</td><td align="right">{self.duration}s</td></tr>'
                f'<tr><td>{W.wt("r_cycles", L)}</td><td align="right">'
                f'{W.wt("r_cycles_val", L, n=n_cycles, r=self.recov)}</td></tr>'
                f'<tr><td>{W.wt("r_accuracy", L)}</td><td align="right">{acc}% ({self.wins}/{self.trade_count})</td></tr>'
                + (f'<tr><td>{W.wt("r_best_strat", L)}</td><td align="right"><b>{self.best_strat}</b></td></tr>'
                   if self.best_strat else "")
                + f'<tr><td colspan="2" align="center">{money}</td></tr></table>'
                "<table bordered striped>"
                f'<tr><td>{W.wt("r_balance", L)}</td><td align="right">${self.balance:,.2f}</td></tr>'
                + (f'<tr><td colspan="2" align="center">{mints_line}</td></tr>' if mints_line else "")
                + "</table>"
                + W._to_rich(tail), self.lang)

    async def _finish(self) -> None:
        self.active = False
        if not self.live:  # демо-серия доиграла → B6 (застрял = не перенёс на реал)
            try:
                await set_funnel_step(self.tg_id, "B6")
            except Exception as exc:  # noqa: BLE001 — воронка не должна ронять финиш
                logger.warning("funnel B6 set failed tg=%s: %s", self.tg_id, exc)
        symbol = pretty_symbol(self.pair)
        chart_path = None
        TMP.mkdir(parents=True, exist_ok=True)
        _render_kw = dict(pair=symbol, direction=self.direction, total=self.total_profit,
                          cycles=self.cycle_pnls, points=self.points, trades=self.trade_count,
                          lang=self.lang)
        try:
            # premium 3D card (headless chromium) — blocking, so off the event loop
            chart_path = await asyncio.to_thread(
                session_card.render, TMP / f"s_{self.tg_id}.png", **_render_kw)
        except Exception as exc:
            logger.warning("premium card render failed tg=%s: %s — matplotlib fallback", self.tg_id, exc)
            try:
                chart_path = session_chart.render(TMP / f"s_{self.tg_id}.png", **_render_kw)
            except Exception as exc2:
                logger.warning("chart render failed tg=%s: %s", self.tg_id, exc2)

        win = self.total_profit > 0
        # Серия профитных БОЕВЫХ сессий подряд → подарок (демо не считается:
        # оно почти всегда зелёное, стрик там ломал бы воронку пополнения).
        streak_note = ""
        if self.live:
            try:
                _streak, bonus = await bump_win_streak(
                    self.tg_id, win, STREAK_LEN, STREAK_BONUS_MINTS)
                if bonus:
                    self.mints_left += bonus
                    streak_note = t("streak_note", n=STREAK_LEN, bonus=bonus)
            except Exception as exc:  # noqa: BLE001 — bonus is garnish, never block finish
                logger.warning("win-streak bump failed tg=%s: %s", self.tg_id, exc)
        # Минты кончились / тают → пуш-цепочка Минтов (stuck_push, ШЕФ 24.11). Сбой — не мешает финалу.
        try:
            if self.no_mints or self.mints_left <= 0:
                await set_stuck(self.tg_id, "mints0")
            elif self.mints_left <= MINTS_LOW_MAX:
                await set_stuck_mintslow(self.tg_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("mints stuck mark failed tg=%s: %s", self.tg_id, exc)
        if self.no_mints:
            # Минты кончились в ходе сессии → приоритетный прогрев на пополнение.
            head =t("fin_head_nomints_win") if win else t("fin_head_nomints_lose")
            tail = t("fin_tail_nomints")
        elif win and not self.live:
            # Демо-профит → греем на реал: «эти +$X на реале были бы твоими».
            head = t("fin_head_win")
            tail = t("fin_tail_demo_win", profit=_fmt(self.total_profit))
        elif win:
            head = t("fin_head_win")
            tail = t("fin_tail_win")
        else:
            head = t("fin_head_lose")
            tail = t("fin_tail_lose")
        caption = t("result",
            head=head, total=_fmt(self.total_profit), bal=f"{self.balance:,.2f}",
            burned=self.cycles_charged, mints=self.mints_left, tail=tail + streak_note,
        )
        share_btn = self._share_button(win)
        if self.no_mints:
            from bot.services.wheel import wheel_button
            rows = [[InlineKeyboardButton(text=t("btn_topup_mints"),
                                          callback_data="real:start", style="success",
                                          icon_custom_emoji_id=ZAP_TOPUP)],
                    [wheel_button()],
                    [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                                          icon_custom_emoji_id=HOUSE)],
                    [share_btn]]
        else:
            # реал-сессия → «ещё раз» ведёт в реал (live:start), демо → в демо; иначе реал бросало в демо
            rows = [[InlineKeyboardButton(text=t("btn_launch_again"),
                                          callback_data="live:start" if self.live else "demo:start",
                                          style="primary")],
                    [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                                          icon_custom_emoji_id=HOUSE)],
                    [share_btn]]
            if win and not self.live:
                # Первая кнопка после демо-профита — на реал.
                rows.insert(0, [InlineKeyboardButton(
                    text=t("btn_go_real"), callback_data="real:start",
                    style="success", icon_custom_emoji_id=MONEY)])
        kb = InlineKeyboardMarkup(inline_keyboard=rows)
        effect = FX_PARTY if win else None
        sent = None
        if self.rich_ok:   # вид как в итоге уровня разминки: график + таблицы в одном пузыре
            try:
                sent = await rich.send_rich(self.chat_id, self._result_rich(head, tail + streak_note),
                                            markup=kb, effect=effect, photo=chart_path)
            except Exception as exc:  # noqa: BLE001 — итог не теряем: ниже старый вид
                logger.warning("rich result failed tg=%s: %s", self.tg_id, exc)
        if sent is None and chart_path:
            await self._photo(chart_path, caption, markup=kb, effect=effect)
        elif sent is None:
            await self._say(caption, markup=kb, effect=effect)

        # Калибровка бота (ШЕФ 21.11): НЕ сразу под результатом, а ПУШЕМ через 7 мин
        # тишины (bot/services/calibration_push.py). Результат уже греет на реал; если
        # лид молчит — дожимаем калибровкой. Новая сессия отменяет, «на реал» сдвигает.
        if not self.live:
            try:
                await bump_demo_sessions(self.tg_id)
                if calib.LIVE:
                    await schedule_calibration(self.tg_id, calib.PUSH_DELAY_S)
            except Exception as exc:  # noqa: BLE001 — калибровка не роняет финиш
                logger.warning("calibration schedule failed tg=%s: %s", self.tg_id, exc)


# ─────────────────────────────── public API ───────────────────────────────

async def start_demo(bot: Bot, chat_id: int, tg_id: int, *, setup: dict[str, Any],
                     base_bet: float = 5.0, live: bool = False,
                     strategy_key: str = strategies.DEFAULT_KEY,
                     expiration: int | None = None) -> bool:
    """Run a session from a pre-built setup. live=True trades real money.
    Martingale shape (steps/multiplier/cycles) comes from the chosen strategy;
    expiration overrides the setup's default when the lead set one."""
    if live and not settings.live_trading_enabled:
        # defense-in-depth: real trades never start while the kill-switch is off,
        # no matter how we were called.
        logger.warning("live start blocked by kill-switch tg=%s", tg_id)
        return False
    # Атомарный guard (aiogram обрабатывает апдейты параллельно): активная сессия
    # ИЛИ уже стартует. `_starting.add` до любого await закрывает окно гонки —
    # второй одновременный клик видит резерв и выходит, не плодя второй движок.
    if (tg_id in _engines and _engines[tg_id].active) or tg_id in _starting:
        logger.info("start_demo ignored — already running/starting tg=%s", tg_id)
        return False
    _starting.add(tg_id)
    try:
        token = await ensure_fresh_token(tg_id)
        if not token:
            await bot.send_message(chat_id, t("eng_need_account"))
            return False
        duration = int(expiration or setup.get("duration", 15))
        engine = DemoEngine(
            bot=bot, chat_id=chat_id, tg_id=tg_id, token=token,
            pair=setup["pair"], direction=setup["direction"], payout=setup["payout"],
            reason=setup.get("reason", ""), base_bet=base_bet, duration=duration,
            live=live, strategy_key=strategy_key, lang=get_current_lang(),
        )
        engine.active = True           # занять слот синхронно, до create_task
        _engines[tg_id] = engine
        spawn(engine.run())
        try:  # лид снова торгует → калибровка-пуш не нужен (новый результат перепланирует)
            await cancel_calibration(tg_id)
        except Exception as exc:  # noqa: BLE001 — не мешаем старту сессии
            logger.warning("cancel calibration failed tg=%s: %s", tg_id, exc)
        return True
    finally:
        _starting.discard(tg_id)


def stop_demo(tg_id: int) -> bool:
    eng = _engines.get(tg_id)
    if eng and eng.active:
        eng.stop_requested = True
        return True
    return False


def is_running(tg_id: int) -> bool:
    eng = _engines.get(tg_id)
    return bool(eng and eng.active)


# Все тексты движка — в bot/i18n/locales/*/messages.json (ключи eng_*/sig_*/fin_*/
# session_start/result/...), берутся через t() на языке лида (см. DemoEngine.lang).
