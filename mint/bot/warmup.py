"""Разминка до регистрации — воронка 1:1 по эталону POCKET ROBOT (видео ШЕФа 22.11.2026), в стиле MINT.

Лид жмёт /start → НЕ регистрация, а 4 уровня «за счёт заведения» (без денег и без
регистрации): карточка уровня → «ИИ читает рынок» → «НАЙДЕН ЛУЧШИЙ СИГНАЛ» → живые
циклы таблицами (Rich Messages) → результат с графиком. Прогресс и баланс — в
закреплённом сообщении. Оффер регистрации — после 3-го, 4-го и 5-го уровня (только
после плюса или как тизер «остался самый жирный»). Регистрация = «забрать награду».

Все обещания — только реальные (ШЕФ 22.11): 25 Минтов за регу (= WELCOME_MINTS, копятся
5×5 по уровням), +100 Минтов к первому депу (FTD_GIFT_MINTS), демо Binodex $10 000,
перед регой прямо пишем «1 Минт = $1». Сделки здесь СИМУЛЯЦИЯ — по сценарию уровня,
числа сходятся (ставки мартингейла, выплаты, баланс, точность — считаются, не рисуются).

Тексты: bot/i18n/warmup_locales.json (ru + en; остальные локали → фолбэк en).
Колбэки: wu:go:<n> · wu:unlock · wu:skip · wu:faq · wu:back.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from dataclasses import dataclass
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message, WebAppInfo)

from bot.config import settings
from bot.services.track_url import set_current_tg, tracked
from bot.db.database import get_lead, log_action, set_funnel_step, warmup_get, warmup_save
from bot.i18n import get_current_lang
from bot.premium_emoji import (
    BOLT, BRAIN, BULB, CHECK, DIAMOND, FINGER_DOWN, FIRE, GIFT, GREEN, HAND_WAVE,
    HOURGLASS, MINT, MONEY, PARTY, PERSON, QUESTION, RED, ROBOT, ROCKET, SCANNING, TROPHY,
    WRITING, BACK_ARROW, emoji,
)
from bot.services import levels, rich, session_card, session_chart, strategies
from bot.services.levels import FTD_GIFT_MINTS, WELCOME_MINTS
from bot.services.background import spawn

logger = logging.getLogger("binodex.warmup")
router = Router()

_ROOT = Path(__file__).resolve().parent.parent
_ASSETS = _ROOT / "bot" / "assets"
_BANNERS = _ASSETS / "warmup"
_REG_VIDEO = _BANNERS / "reg.mp4"            # гайд регистрации (сжатый intro.mp4)
_TMP = Path("/tmp/claude/mint_charts")

# Живые лиды получают разминку ТОЛЬКО когда True (ШЕФ 22.11: не спешить — сначала 4 уровня
# + переводы всех 36 локалей + его ОК). До этого — только админы через /warmup.
LIVE = True    # ШЕФ 22.11 23:3x Kyiv: «утверждаю ВСЁ» — разминка для всех лидов

START_BALANCE = 500.0
N_LEVELS = 5                                   # ШЕФ 22.11 (вечер): 5 уровней — как в ролике Leo
MINTS_BY_LEVEL = {1: 5, 2: 5, 3: 5, 4: 5, 5: 5}  # = WELCOME_MINTS 25 (ШЕФ: копятся 5/5/5/5/5)
FX_FIRE = "5104841245755180586"                # 🔥 полноэкранный эффект «сигнал найден»
FX_PARTY = "5046509860389126442"               # 🎉 профитный финиш
assert sum(MINTS_BY_LEVEL.values()) == WELCOME_MINTS and len(MINTS_BY_LEVEL) == N_LEVELS

# темп (сек) — как в видео: уровень ≈ 25–35 c
BEAT = 0.9
ROW_BEAT = 0.55
STEP_PENDING = 1.4
CYCLE_GAP = 0.5

_LOC: dict[str, dict[str, str]] = json.loads(
    (_ROOT / "bot" / "i18n" / "warmup_locales.json").read_text(encoding="utf-8"))

_EMO = {
    "E_DIAMOND": emoji(DIAMOND, "💎"), "E_ROBOT": emoji(ROBOT, "🤖"), "E_MINT": emoji(MINT, "🔥"),
    "E_GIFT": emoji(GIFT, "🎁"), "E_MONEY": emoji(MONEY, "💰"), "E_FINGER": emoji(FINGER_DOWN, "👇"),
    "E_TROPHY": emoji(TROPHY, "🏆"), "E_TARGET": "🎯", "E_BULB": emoji(BULB, "💡"),
    "E_BRAIN": emoji(BRAIN, "🧠"), "E_SCAN": emoji(SCANNING, "🔍"), "E_CHECK": emoji(CHECK, "✅"),
    "E_ROCKET": emoji(ROCKET, "🚀"), "E_GREEN": emoji(GREEN, "🟢"), "E_RED": emoji(RED, "🔴"),
    "E_BOLT": emoji(BOLT, "⚡️"), "E_PARTY": emoji(PARTY, "🎉"), "E_FIRE": emoji(FIRE, "🔥"),
    "E_WAVE": emoji(HAND_WAVE, "👋"),
}


def wt(key: str, lang: str, **kw) -> str:
    text = _LOC.get(lang, {}).get(key) or _LOC["en"].get(key) or _LOC["ru"].get(key, key)
    try:
        return text.format(**_EMO, **kw)
    except (KeyError, IndexError, ValueError) as exc:
        logger.warning("warmup text %s/%s format failed: %s", lang, key, exc)
        return text


def _lang() -> str:
    lang = get_current_lang() or "en"
    return lang if lang in _LOC else ("ru" if lang in ("uk", "be", "kk") else "en")


# ─────────────────────────── сценарий уровней ───────────────────────────

@dataclass(frozen=True)
class Level:
    n: int
    strat: str                               # ключ из strategies.py — экспирация/имя оттуда
    stake: float
    pair: str
    up: bool
    sig: tuple[str, str, str, str]          # RSI, MACD, MA50, MA200 (текст как в эталоне)
    price: float                             # опорная цена для графика
    digits: int
    cycles: tuple[tuple[tuple[bool, float], ...], ...]   # цикл = шаги (win, payout)

    @property
    def strategy(self) -> strategies.Strategy:
        return strategies.get(self.strat)

    @property
    def exp(self) -> int:
        return EXPIRY

    @property
    def mult(self) -> float:                 # множитель догона — как у стратегии в боте
        return self.strategy.progression

    @property
    def max_steps(self) -> int:              # шаги догона — как у стратегии в боте (3/4/5/6/7)
        return self.strategy.max_steps


# ШЕФ 22.11: каждый уровень = РЕАЛЬНАЯ стратегия бота (шаги/множитель из strategies.py), чтобы
# лид после регистрации увидел ровно то же. Порядок = реальный порядок открытия стратегий по уровню
# аккаунта: NEWBIE (старт) → Conservative → Balanced → Precision → High-Profit (3→7 шагов).
# Минус — на 2-м уровне (честный слив цикла, как в эталоне), дальше глубже стратегия → больше профит.
# Глубина отыгрыша в сценарии ≤ того, что покрывает баланс (как в реальном движке).
# ШЕФ 23.11 (лестница A): ставка растёт с уровнем, как в эталоне ($1→$3→$5→$18→$20). При $10 везде
# слив на ур.2 = −$137 (баланс 543→406) и после ур.2 терялось 45% лидов; при $1 — −$13.74.
STAKES = {1: 1.0, 2: 1.0, 3: 3.0, 4: 5.0, 5: 10.0}
EXPIRY = 5                                     # ШЕФ 22.11: экспирация 5 сек везде
_W = lambda p: (True, p)  # noqa: E731
_L = (False, 0.0)
_UPSIG = ("oversold", "bullish cross", "price above", "price above")
LEVELS: dict[int, Level] = {
    # 5 циклов на уровень (= реальная сессия). Шаги/множитель — реальные у каждой стратегии.
    # Красные сделки видны на каждом уровне (отыгрыши). Глубина отыгрыша ≤ того, что покрывает баланс.
    # NEWBIE · 3 шага ×2.2 (стартовая): плюс, отыгрыши на 2-м и 3-м шаге
    1: Level(1, "newbie", STAKES[1], "XAU/USD", True, _UPSIG, 2648.40, 2,
             ((_L, _W(.85)), (_L, _W(.85)), (_L, _L, _W(.85)), (_W(.85),), (_L, _W(.85)))),
    # Conservative · 4 шага ×2.2: ЧЕСТНЫЙ МИНУС — цикл проигран на всех 4 шагах (ставка $1 → −$13.74)
    2: Level(2, "conserv", STAKES[2], "EUR/USD", False, ("overbought", "bearish cross", "price below", "price below"),
             1.08390, 5, ((_W(.92),), (_L, _W(.92)), (_L, _L, _L, _L), (_L, _L, _W(.92)), (_L, _L, _L, _W(.92)))),
    # Balanced · 5 шагов ×2.3: серия из 3 минусов → отыгрыш на 4-м шаге → оффер №1
    3: Level(3, "balanced", STAKES[3], "XAU/USD", True, _UPSIG, 2650.20, 2,
             ((_W(.90),), (_L, _W(.90)), (_L, _L, _L, _W(.90)), (_W(.90),), (_L, _L, _W(.90)))),
    # Precision Strike · 6 шагов ×2.4: лучшая точность → оффер №2 («остался финал»)
    4: Level(4, "precision", STAKES[4], "XAU/USD", False, ("overbought", "bearish cross", "price below", "near price"),
             2651.10, 2, ((_L, _W(.90)), (_W(.90),), (_L, _L, _L, _W(.90)), (_W(.90),), (_W(.90),))),
    # High-Profit · 7 шагов ×2.4: финал, самый большой профит
    5: Level(5, "highprof", STAKES[5], "XAU/USD", True, ("oversold", "bullish cross", "price above", "near price"),
             2649.70, 2, ((_L, _L, _W(.92)), (_W(.92),), (_L, _L, _L, _W(.92)), (_L, _W(.92)), (_L, _L, _W(.92)))),
}
assert all(len(lv.cycles) == strategies.SESSION_CYCLES for lv in LEVELS.values())
assert sorted(LEVELS) == list(range(1, N_LEVELS + 1))
assert all(len(c) <= lv.max_steps for lv in LEVELS.values() for c in lv.cycles)

_running: set[int] = set()


def running() -> frozenset[int]:
    """Лиды, у которых уровень идёт прямо сейчас (пуш-движок их не трогает)."""
    return frozenset(_running)


async def state_for_push(tg_id: int) -> dict[str, object] | None:
    """Поля W-пушей: {bal} — баланс разминки, {m} — Минты в копилке. None — пушить нечего
    (зарегался / прогресса нет)."""
    if await _is_registered(tg_id):
        return None
    st = await warmup_get(tg_id)
    if st is None:
        return None
    return {"bal": _bal(float(st["balance"])), "m": int(st["mints"])}


def _money(x: float) -> str:
    """$1 · $1.9 · $2.2 · $18.4 · $46 — как в эталоне (без лишних нулей)."""
    x = round(abs(x), 2)
    return f"{int(x):,}" if x == int(x) else f"{x:,.2f}".rstrip("0").rstrip(".")


def _bal(x: float) -> str:
    return f"{x:,.2f}"


# ─────────────────────────── клавиатуры ───────────────────────────

def _btn(text: str, data: str, *, style: str | None = None, icon: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style, icon_custom_emoji_id=icon)


def _kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _stage_kb(done: int, lang: str) -> InlineKeyboardMarkup:
    """Кнопки после пройденного уровня `done` — 1:1 со схемой эталона."""
    faq = _btn(wt("btn_faq", lang), "wu:faq", icon=QUESTION)
    skip = _btn(wt("btn_skip", lang), "wu:skip", icon=BACK_ARROW)
    unlock = _btn(wt("btn_unlock", lang), "wu:unlock", style="success", icon=ROCKET)
    if done in (0,):
        return _kb([[_btn(wt("btn_start_lvl1", lang), "wu:go:1", style="success", icon=ROCKET)]])
    if done in (1, 2):
        return _kb([[_btn(wt("btn_next", lang), f"wu:go:{done + 1}", style="success", icon=ROCKET)],
                    [faq], [skip]])
    if done in (3, 4):   # оффер: «открой доступ» сверху, продолжить уровни — ниже
        nxt = done + 1
        go = (_btn(wt("btn_final", lang), f"wu:go:{nxt}", style="primary", icon=TROPHY) if nxt == N_LEVELS
              else _btn(wt("btn_next", lang), f"wu:go:{nxt}", style="primary", icon=ROCKET))
        return _kb([[unlock], [go, faq], [skip]])
    return _kb([[_btn(wt("btn_open_demo", lang), "wu:unlock", style="success", icon=ROCKET)], [faq]])


def _unlock_kb(lang: str, back: bool = False) -> InlineKeyboardMarkup:
    reg_url = f"{settings.webapp_base}/reg-app?lang={get_current_lang()}&m=1"   # m=1 → Минти в мини-аппе
    mgr_url = tracked("mgr")
    rows = [
        [InlineKeyboardButton(text=wt("btn_register", lang), web_app=WebAppInfo(url=reg_url),
                              style="success", icon_custom_emoji_id=ROCKET)],
        # уже есть аккаунт Binodex → вход в один тап через их OAuth (аналог «Войти через Google»
        # эталона). Ссылка без state: свежий state выдаётся по initData при каждом открытии.
        [InlineKeyboardButton(text=wt("btn_login_binodex", lang),
                              web_app=WebAppInfo(url=f"{settings.webapp_base}/reg"),
                              icon_custom_emoji_id=PERSON)],
        [InlineKeyboardButton(text=wt("btn_manager", lang), url=mgr_url,
                              style="primary", icon_custom_emoji_id=WRITING)],
    ]
    if back:   # ушёл с середины разминки → дорога назад, без тупика
        rows.append([_btn(wt("btn_back_wu", lang), "wu:back", icon=BACK_ARROW)])
    return _kb(rows)


# ─────────────────────────── закреп «Прогресс» ───────────────────────────

def _bar(done: int, running: int | None) -> str:
    cells = []
    for i in range(1, N_LEVELS + 1):
        if i <= done:
            cells.append(emoji(CHECK, "✅"))
        elif running == i:
            cells.append(emoji(HOURGLASS, "⏳"))
        else:
            cells.append("○")
    return " ".join(cells)


async def _pin_update(bot: Bot, chat_id: int, st: dict, running: int | None, lang: str) -> int | None:
    text = wt("pin", lang, bar=_bar(st["level_done"], running), bal=_bal(st["balance"]))
    mid = st.get("pin_mid")
    if mid:
        try:
            await bot.edit_message_text(text, chat_id=chat_id, message_id=mid)
            return mid
        except Exception as exc:  # noqa: BLE001 — удалён/слишком старый → перевыпустим
            if "not modified" in str(exc):
                return mid
            logger.info("pin edit failed chat=%s: %s — re-pin", chat_id, exc)
    try:
        msg = await bot.send_message(chat_id, text, disable_notification=True)
        await bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
        return msg.message_id
    except Exception as exc:  # noqa: BLE001 — закреп — украшение, шаг не ломаем
        logger.warning("pin send failed chat=%s: %s", chat_id, exc)
        return mid


async def _state(tg_id: int) -> dict:
    st = await warmup_get(tg_id)
    return st or {"tg_id": tg_id, "level_done": 0, "balance": START_BALANCE, "mints": 0, "pin_mid": None}


async def _save(tg_id: int, st: dict) -> None:
    await warmup_save(tg_id, level_done=st["level_done"], balance=st["balance"],
                      mints=st["mints"], pin_mid=st.get("pin_mid"))


# ─────────────────────────── вход (/start, «Главное меню») ───────────────────────────

async def entry(bot: Bot, chat_id: int, tg_id: int, *, pin: bool = True) -> None:
    """Точка входа незарегистрированного лида. Зовётся из registration.deliver_entry.
    pin=False — без закрепа прогресса (перезапуск/гейт мини-апки: лиду ОДНО сообщение;
    закреп сам появится на старте уровня 1 — run_level → _pin_update)."""
    lang = _lang()
    if tg_id in _running:
        await bot.send_message(chat_id, wt("running", lang))
        return
    st = await _state(tg_id)
    done = st["level_done"]
    if done == 0:
        video = _BANNERS / "welcome.mp4"       # ролик ШЕФа: положил файл → он встаёт в приветствие
        mid = None
        if video.exists():
            mid = await rich.send_rich(chat_id, _to_rich(wt("welcome", lang)), markup=_stage_kb(0, lang),
                                       video=video)
        if mid is None:
            await _send_photo(bot, chat_id, _ASSETS / "welcome.jpg", wt("welcome", lang), _stage_kb(0, lang))
        if pin:
            st["pin_mid"] = await _pin_update(bot, chat_id, st, None, lang)
        await _save(tg_id, st)
        await set_funnel_step(tg_id, "W0")   # прогрев «начни уровень 1» (warm_push, участок W)
        return
    if done >= N_LEVELS:
        await _unlock_screen(bot, chat_id, tg_id, None, lang)
        return
    await bot.send_message(chat_id, wt("resume", lang, m=st["mints"]), reply_markup=_resume_kb(done, lang))


def _to_rich(text: str) -> str:
    """Обычный TG-HTML (абзацы через \\n\\n) → Rich HTML: <p> / <blockquote>, переносы → <br>."""
    text = re.sub(r"\n*(</?blockquote>)\n*", lambda m: ("\n\n" if m.group(1)[1] != "/" else "")
                  + m.group(1) + ("\n\n" if m.group(1)[1] == "/" else ""), text)
    out: list[str] = []
    for chunk in filter(None, (c.strip() for c in text.split("\n\n"))):
        body = chunk.replace("\n", "<br>")
        out.append(body if body.startswith("<blockquote>") else f"<p>{body}</p>")
    return "".join(out)


def _resume_kb(done: int, lang: str) -> InlineKeyboardMarkup:
    nxt = done + 1
    label = wt("btn_final", lang) if nxt == N_LEVELS else f"{wt('btn_next', lang)} · {nxt}"
    return _kb([[_btn(wt("btn_unlock", lang), "wu:unlock", style="success", icon=ROCKET)],
                [_btn(label, f"wu:go:{nxt}", style="primary", icon=BOLT),
                 _btn(wt("btn_faq", lang), "wu:faq", icon=QUESTION)],
                [_btn(wt("btn_skip", lang), "wu:skip", icon=BACK_ARROW)]])


_PHOTO_FID: dict[str, str] = {}


async def _send_photo(bot: Bot, chat_id: int, path: Path, caption: str,
                      kb: InlineKeyboardMarkup | None = None, effect: str | None = None) -> None:
    from bot.media import image
    path = image(path)
    if not path.exists():
        await bot.send_message(chat_id, caption, reply_markup=kb)
        return
    try:
        fid = _PHOTO_FID.get(str(path))   # file_id после первой заливки: не грузим файл каждому лиду
        msg = await bot.send_photo(chat_id, fid or FSInputFile(path), caption=caption, reply_markup=kb,
                                   message_effect_id=effect)
        if not fid and msg.photo:
            _PHOTO_FID[str(path)] = msg.photo[-1].file_id
    except Exception as exc:  # noqa: BLE001 — без картинки, но шаг не теряем
        logger.warning("warmup photo failed chat=%s: %s", chat_id, exc)
        await bot.send_message(chat_id, caption, reply_markup=kb)


# ─────────────────────────── уровень ───────────────────────────

def _cycle_rows(lang: str, n: int, steps: list[str], closed: str | None) -> str:
    return (f'<tr><td colspan="2" align="center">{emoji(BOLT, "⚡")} <b>{wt("cycle", lang, n=n)}</b></td></tr>'
            + "".join(steps)
            + (f'<tr><td colspan="2" align="center">{closed}</td></tr>' if closed else ""))


def _step_rows(lang: str, k: int, icon: str, right: str, scaling: bool,
               strat: str | None = None, switch: bool = False) -> str:
    """strat — ярлык стратегии шага (демо-лестница движка, ШЕФ 27.11); switch — строка
    «переключаюсь на …» перед шагом, где стратегия сменилась. Разминка их не передаёт."""
    pre = (f'<tr><td colspan="2" align="center">🔄 {wt("scaling", lang)}</td></tr>' if scaling else "")
    if strat and switch:
        pre += f'<tr><td colspan="2" align="center"><b>{wt("strat_up", lang, s=strat)}</b></td></tr>'
    # ШЕФ 27.11: «Шаг 1 Стратегия: ⚔️ NEWBIE» — голый «· NEWBIE» лиды не понимали
    head = wt("step_strat", lang, n=k, s=f"<b>{strat}</b>") if strat else wt("step", lang, n=k)
    return (pre + f'<tr><td colspan="2" align="center">{head}</td></tr>'
            f'<tr><td>{icon} {wt("invest", lang)}</td><td align="right">{right}</td></tr>')


async def run_level(bot: Bot, chat_id: int, tg_id: int, n: int, lang: str) -> None:
    lv = LEVELS[n]
    st = await _state(tg_id)
    name = wt(f"lvl{n}_name", lang)
    rnd = random.Random(tg_id * 10 + n)
    st["pin_mid"] = await _pin_update(bot, chat_id, st, n, lang)
    await _save(tg_id, st)

    # 1. карточка уровня
    await _send_photo(bot, chat_id, _BANNERS / f"lvl{n}.jpg",
                      wt("lvl_card", lang, n=n, name=name, desc=wt(f"lvl{n}_desc", lang),
                         stake=_money(lv.stake), exp=lv.exp, steps=lv.max_steps,
                         mult=f"{lv.mult:g}"))
    await asyncio.sleep(BEAT)

    # 2. ИИ читает рынок (остаётся в чате)
    head = wt("ai_reading", lang)
    msg = await bot.send_message(chat_id, head)
    await asyncio.sleep(BEAT)
    await _edit(bot, chat_id, msg.message_id, f"{head}\n\n{wt('scanning', lang)}")
    shown: list[str] = []
    for ind in ("RSI", "MACD", "MA50", "MA200"):
        shown.append(ind)
        tail = " · ".join(shown) + (" · …" if len(shown) < 4 else "")
        await asyncio.sleep(ROW_BEAT)
        await _edit(bot, chat_id, msg.message_id, f"{head}\n\n{wt('scanning', lang)}\n<blockquote>📊 {tail}</blockquote>")
    scanned = rnd.randint(124, 162)
    await asyncio.sleep(BEAT)
    await _edit(bot, chat_id, msg.message_id,
                f"{head}\n\n{wt('scanned', lang, n=scanned)}\n<blockquote>📊 RSI · MACD · MA50 · MA200</blockquote>")
    await asyncio.sleep(BEAT)

    # 3. НАЙДЕН ЛУЧШИЙ СИГНАЛ (+🔥) → строки по одной → «Вхожу в позицию...»
    found = wt("found", lang)
    try:
        sig_msg = await bot.send_message(chat_id, found, message_effect_id=FX_FIRE)
    except Exception:  # noqa: BLE001
        sig_msg = await bot.send_message(chat_id, found)
    rows = [(wt("sig_pair", lang), lv.pair), ("RSI", lv.sig[0]), ("MACD", lv.sig[1]),
            ("MA50", lv.sig[2]), ("MA200", lv.sig[3]),
            (wt("sig_dir", lang), ("UP " + emoji(GREEN, "🟢")) if lv.up else ("DOWN " + emoji(RED, "🔴")))]
    acc: list[str] = []
    for label, val in rows:
        acc.append(f"{label + ':':<14}{val}")
        await asyncio.sleep(ROW_BEAT)
        await _edit(bot, chat_id, sig_msg.message_id, f"{found}\n\n<blockquote>" + "\n".join(acc) + "</blockquote>")
    await asyncio.sleep(BEAT)
    await _edit(bot, chat_id, sig_msg.message_id,
                f"{found}\n\n<blockquote>" + "\n".join(acc) + f"</blockquote>\n\n{wt('entering', lang)}")
    await asyncio.sleep(BEAT)

    # 4. циклы — таблицы Rich Messages, один цикл = одно сообщение
    trading = wt("trading", lang)
    total = 0.0
    trades = wins = recov = 0
    cycle_pnls: list[float] = []
    points: list[session_chart.TradePoint] = []
    price = lv.price
    prev_mid: int | None = None
    prev_collapsed: str | None = None
    for ci, cycle in enumerate(lv.cycles, 1):
        steps_html: list[str] = []
        cum_loss = 0.0
        stake = lv.stake
        cycle_net = 0.0
        mid: int | None = None
        if len(cycle) > 1 and cycle[-1][0]:   # «с отыгрышем» = был минус-шаг и цикл закрыт в плюс
            recov += 1
        for k, (win, payout) in enumerate(cycle, 1):
            if k > 1:
                stake = round(stake * lv.mult, 1) if stake * lv.mult < 100 else round(stake * lv.mult)
            scaling = k == 2
            pending = _step_rows(lang, k, "🎲", f"${_money(stake)} → …", scaling)
            html = f"<p>{trading}</p><table bordered striped>{_cycle_rows(lang, ci, steps_html + [pending], None)}</table>"
            if mid is None:
                mid = await rich.send_rich(chat_id, html)
                if prev_mid and prev_collapsed:   # прошлый цикл сворачиваем, когда пошёл новый
                    await rich.edit_rich(chat_id, prev_mid, prev_collapsed)
            else:
                await rich.edit_rich(chat_id, mid, html)
            await asyncio.sleep(STEP_PENDING)
            trades += 1
            move = rnd.uniform(0.0004, 0.0011) * lv.price
            if win:
                wins += 1
                gross = round(stake * (1 + payout), 2)
                profit = round(stake * payout, 2)
                right = f"+${_money(gross)}" + (f" ({wt('recovered', lang)} {emoji(CHECK, '✅')})" if k > 1 else "")
                steps_html.append(_step_rows(lang, k, emoji(GREEN, "🟢"), f"${_money(stake)} → {right}", scaling))
                cycle_net = round(profit - cum_loss, 2)
                price += move if lv.up else -move
                points.append(session_chart.TradePoint(cycle=ci, step=k, price=round(price, lv.digits),
                                                       won=True, is_start=(k == 1), pnl=profit))
                break
            cum_loss = round(cum_loss + stake, 2)
            steps_html.append(_step_rows(lang, k, emoji(RED, "🔴"), f"${_money(stake)} → −${_money(stake)}", scaling))
            cycle_net = -cum_loss
            price += -move if lv.up else move
            points.append(session_chart.TradePoint(cycle=ci, step=k, price=round(price, lv.digits),
                                                   won=False, is_start=(k == 1), pnl=-stake))
            if k < len(cycle):
                html = f"<p>{trading}</p><table bordered striped>{_cycle_rows(lang, ci, steps_html, None)}</table>"
                await rich.edit_rich(chat_id, mid, html)
                await asyncio.sleep(0.6)
        cycle_net = round(cycle_net, 2)
        total = round(total + cycle_net, 2)
        cycle_pnls.append(cycle_net)
        win_c = cycle_net > 0
        closed = (f'{emoji(CHECK, "✅")} <b>{wt("closed_win", lang, v=_money(cycle_net))}</b>' if win_c
                  else f'❌ <b>{wt("closed_loss", lang, v=_money(-cycle_net))}</b>')
        table = f"<table bordered striped>{_cycle_rows(lang, ci, steps_html, closed)}</table>"
        if mid:
            await rich.edit_rich(chat_id, mid, table)
        res = (f'{emoji(CHECK, "✅")} +${_money(cycle_net)}' if win_c else f"❌ −${_money(-cycle_net)}")
        inner = f"<table bordered striped>{''.join(steps_html)}</table>"
        prev_collapsed = (f'<p>{emoji(BOLT, "⚡")} <b>{wt("collapsed", lang, n=ci, res=res, k=len(steps_html))}</b></p>'
                          f'<details><summary>{wt("steps_summary", lang)}</summary>{inner}</details>')
        prev_mid = mid
        await asyncio.sleep(CYCLE_GAP)
    if prev_mid and prev_collapsed:
        await rich.edit_rich(chat_id, prev_mid, prev_collapsed)

    # 5. результат: график + таблицы в одном пузыре
    bal_before = st["balance"]
    st["balance"] = round(bal_before + total, 2)
    st["mints"] = min(WELCOME_MINTS, st["mints"] + MINTS_BY_LEVEL[n])
    st["level_done"] = max(st["level_done"], n)
    acc_pct = round(wins / trades * 100) if trades else 0
    chart = await _render_chart(tg_id, n, lv, total, cycle_pnls, points, trades, lang)
    head = wt("res_win" if total > 0 else "res_loss", lang, n=n, name=name)
    money_row = (wt("r_profit", lang, v=_money(total)) if total >= 0 else wt("r_loss", lang, v=_money(-total)))
    body = (f"<p>{head}</p>"
            f"<table bordered striped>"
            f'<tr><td>{wt("r_expiry", lang)}</td><td align="right">{lv.exp}s</td></tr>'
            f'<tr><td>{wt("r_cycles", lang)}</td><td align="right">{wt("r_cycles_val", lang, n=len(lv.cycles), r=recov)}</td></tr>'
            f'<tr><td>{wt("r_accuracy", lang)}</td><td align="right">{acc_pct}% ({wins}/{trades})</td></tr>'
            f'<tr><td colspan="2" align="center">{money_row}</td></tr></table>'
            f"<table bordered striped>"
            f'<tr><td>{wt("r_balance", lang)}</td><td align="right">${_bal(bal_before)} → ${_bal(st["balance"])}</td></tr>'
            f'<tr><td>{wt("r_mints", lang)}</td><td align="right">+{MINTS_BY_LEVEL[n]} · {emoji(MINT, "🔥")} {st["mints"]}/{WELCOME_MINTS}</td></tr>'
            f"</table>"
            f'<aside>{emoji(BULB, "💡")} {wt(f"lvl{n}_tip", lang)}</aside>'
            f'<blockquote>{wt("fuel_note", lang)}</blockquote>')
    await rich.send_rich(chat_id, body, photo=chart, effect=FX_PARTY if total > 0 else None)
    st["pin_mid"] = await _pin_update(bot, chat_id, st, None, lang)
    await _save(tg_id, st)
    await set_funnel_step(tg_id, f"W{st['level_done']}")   # остановится тут → W-цепочка пушей
    try:
        await log_action(tg_id, "wu", f"done:{n}")
    except Exception as exc:  # noqa: BLE001 — трекер не ломает воронку
        logger.debug("wu track failed: %s", exc)
    await asyncio.sleep(BEAT)

    # 6. что дальше — по схеме эталона
    await _stage_prompt(bot, chat_id, st, lang)


async def _stage_prompt(bot: Bot, chat_id: int, st: dict, lang: str) -> None:
    done = st["level_done"]
    if done in (1, 2):
        nx = done + 1
        await bot.send_message(chat_id, wt("next", lang, n=nx, name=wt(f"lvl{nx}_name", lang),
                                           desc=wt(f"lvl{nx}_desc", lang), mints=MINTS_BY_LEVEL[nx]),
                               reply_markup=_stage_kb(done, lang))
    elif done in (3, 4):
        await bot.send_message(chat_id, wt(f"offer{done}", lang, m=st["mints"]),
                               reply_markup=_stage_kb(done, lang))
    elif done >= N_LEVELS:
        try:
            await bot.send_message(chat_id, wt("congrats", lang, bal=_bal(st["balance"])), message_effect_id=FX_PARTY)
        except Exception:  # noqa: BLE001
            await bot.send_message(chat_id, wt("congrats", lang, bal=_bal(st["balance"])))
        await asyncio.sleep(BEAT)
        await bot.send_message(chat_id, wt("warmup_over", lang), reply_markup=_stage_kb(N_LEVELS, lang))


async def _render_chart(tg_id: int, n: int, lv: Level, total: float, cycles: list[float],
                        points: list, trades: int, lang: str) -> Path | None:
    _TMP.mkdir(parents=True, exist_ok=True)
    out = _TMP / f"wu_{tg_id}_{n}.png"
    kw = dict(pair=lv.pair, direction="up" if lv.up else "down", total=total, cycles=cycles,
              points=points, trades=trades, lang=lang)
    try:
        return Path(await asyncio.to_thread(session_card.render, out, **kw))
    except Exception as exc:  # noqa: BLE001 — премиум-карта не вышла → matplotlib
        logger.warning("warmup card render failed tg=%s: %s", tg_id, exc)
        try:
            return Path(session_chart.render(out, **kw))
        except Exception as exc2:  # noqa: BLE001
            logger.warning("warmup chart fallback failed tg=%s: %s", tg_id, exc2)
            return None


async def _edit(bot: Bot, chat_id: int, mid: int, text: str) -> None:
    try:
        await bot.edit_message_text(text, chat_id=chat_id, message_id=mid)
    except Exception as exc:  # noqa: BLE001 — анимация, не критично
        logger.debug("warmup edit failed: %s", exc)


async def _unlock_screen(bot: Bot, chat_id: int, tg_id: int, state: FSMContext | None, lang: str) -> None:
    st = await _state(tg_id)
    early = st["level_done"] < N_LEVELS
    key = "unlock_early" if early else "unlock_done"
    kb = _unlock_kb(lang, back=early)
    mid = None
    if _REG_VIDEO.exists():   # видео регистрации от и до — прямо в сообщении
        mid = await rich.send_rich(chat_id, _to_rich(wt(key, lang)), markup=kb, video=_REG_VIDEO)
    if mid is None:
        await _send_photo(bot, chat_id, _BANNERS / "unlock.jpg", wt(key, lang), kb)
    await set_funnel_step(tg_id, "A2")


# ─────────────────────────── колбэки ───────────────────────────

async def _strip_kb(cb: CallbackQuery) -> None:
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001 — старое/фото-сообщение
        pass


async def _is_registered(tg_id: int) -> bool:
    lead = await get_lead(tg_id)
    return bool(lead and lead.get("access_token_enc"))


@router.callback_query(F.data.startswith("wu:go:"))
async def cb_go(cb: CallbackQuery) -> None:
    lang = _lang()
    tg_id, chat_id = cb.from_user.id, cb.message.chat.id
    if tg_id in _running:
        await cb.answer(wt("running", lang).replace(_EMO["E_FINGER"], "👇"), show_alert=False)
        return
    # Старая кнопка уровня у зарегистрированного → его реальный экран, разминку не повторяем.
    if await _is_registered(tg_id) and tg_id not in settings.admin_ids:
        await cb.answer()
        from bot.registration import deliver_entry
        await deliver_entry(cb.bot, chat_id, tg_id, cb.from_user.first_name or "")
        return
    st = await _state(tg_id)
    nxt = st["level_done"] + 1
    arg = cb.data.rsplit(":", 1)[1]          # номер уровня или "next" (кнопки пушей)
    n = nxt if arg == "next" else (int(arg) if arg.isdigit() else -1)
    if n != nxt or nxt > N_LEVELS:
        # Старая/чужая кнопка: уровень уже пройден (повтор накрутил бы баланс и Минты) или вся
        # разминка позади → показываем актуальный экран (resume / регистрация), без повтора.
        await cb.answer()
        await _strip_kb(cb)
        await entry(cb.bot, chat_id, tg_id)
        return
    await cb.answer()
    await _strip_kb(cb)
    _running.add(tg_id)

    async def _go() -> None:
        try:
            await run_level(cb.bot, chat_id, tg_id, n, lang)
        except Exception as exc:  # noqa: BLE001 — лид не должен застрять: отдаём кнопки этапа
            logger.exception("warmup level %s failed tg=%s: %s", n, tg_id, exc)
            st2 = await _state(tg_id)
            await cb.bot.send_message(chat_id, wt("resume", lang, m=st2["mints"]),
                                      reply_markup=_resume_kb(min(st2["level_done"], 4), lang))
        finally:
            _running.discard(tg_id)

    spawn(_go())


@router.callback_query(F.data.in_({"wu:unlock", "wu:skip"}))
async def cb_unlock(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    if await _is_registered(cb.from_user.id) and cb.from_user.id not in settings.admin_ids:
        from bot.registration import deliver_entry
        await deliver_entry(cb.bot, cb.message.chat.id, cb.from_user.id, cb.from_user.first_name or "")
        return
    await _strip_kb(cb)
    await _unlock_screen(cb.bot, cb.message.chat.id, cb.from_user.id, state, _lang())


_FAQ_BQ = re.compile(r"<blockquote[^>]*>(.*?)</blockquote>", re.S)
_FAQ_QA = re.compile(r"\s*(.*?)<b>(.*?)</b>\s*\n(.*)", re.S)


def _faq_items(lang: str) -> tuple[str, list[tuple[str, str, str]]]:
    """Текст «faq» (36 локалей) → заголовок + [(эмодзи, вопрос, ответ)]. Один источник правды:
    кнопки-вопросы как в эталоне строятся из того же текста, без второй копии переводов."""
    full = wt("faq", lang)
    head = full.split("<blockquote", 1)[0].strip()
    items = []
    for part in _FAQ_BQ.findall(full):
        m = _FAQ_QA.match(part)
        if m:
            items.append((m.group(1).strip(), m.group(2).strip(), m.group(3).strip()))
    return head, items


def _faq_menu_kb(lang: str, items: list[tuple[str, str, str]]) -> InlineKeyboardMarkup:
    rows = [[_btn(re.sub(r"<[^>]+>", "", q), f"wu:faq:{i}", icon=QUESTION)]
            for i, (_, q, _) in enumerate(items)]
    rows.append([_btn(wt("btn_back", lang), "wu:back", icon=BACK_ARROW)])
    rows.append([_btn(wt("btn_skip", lang), "wu:skip", style="success", icon=ROCKET)])
    return _kb(rows)


@router.callback_query(F.data == "wu:faq")
async def cb_faq(cb: CallbackQuery) -> None:
    """FAQ как в эталоне: каждый вопрос — своя кнопка; ответ открывается в том же сообщении."""
    lang = _lang()
    await cb.answer()
    head, items = _faq_items(lang)
    if not items:   # текст не распарсился → старый вид целиком, лид не застрянет
        await cb.message.answer(wt("faq", lang), reply_markup=_kb([
            [_btn(wt("btn_back", lang), "wu:back", icon=BACK_ARROW)],
            [_btn(wt("btn_skip", lang), "wu:skip", style="success", icon=ROCKET)],
        ]))
        return
    await cb.message.answer(head, reply_markup=_faq_menu_kb(lang, items))


@router.callback_query(F.data.startswith("wu:faq:") | (F.data == "wu:faqls"))
async def cb_faq_item(cb: CallbackQuery) -> None:
    lang = _lang()
    await cb.answer()
    head, items = _faq_items(lang)
    if cb.data == "wu:faqls":
        text, kb = head, _faq_menu_kb(lang, items)
    else:
        try:
            emo, q, a = items[int(cb.data.rsplit(":", 1)[1])]
        except (ValueError, IndexError):
            return
        text = f"{emo} <b>{q}</b>\n\n{a}".strip()
        kb = _kb([[_btn(wt("btn_faq", lang), "wu:faqls", icon=QUESTION)],
                  [_btn(wt("btn_back", lang), "wu:back", icon=BACK_ARROW)]])
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:   # «message is not modified» / слишком старое — шлём новым
        await cb.message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "wu:back")
async def cb_back(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await _strip_kb(cb)
    await state.clear()   # экран реги ставил ввод почты — вернулся в разминку, ввод снимаем
    st = await _state(cb.from_user.id)
    lang = _lang()
    if st["level_done"] == 0:
        await cb.message.answer(wt("welcome", lang), reply_markup=_stage_kb(0, lang))
    else:
        await _stage_prompt(cb.bot, cb.message.chat.id, st, lang)


@router.message(Command("warmup"))
async def cmd_warmup(message: Message) -> None:
    """Админ: прогнать разминку с нуля (сброс прогресса), даже если аккаунт зарегистрирован."""
    if message.from_user.id not in settings.admin_ids:
        return
    await warmup_save(message.from_user.id, level_done=0, balance=START_BALANCE, mints=0, pin_mid=None)
    await entry(message.bot, message.chat.id, message.from_user.id)


_SR_LAT = dict(zip(
    "абвгдђежзијклљмнњопрстћуфхцчџшАБВГДЂЕЖЗИЈКЛЉМНЊОПРСТЋУФХЦЧЏШ",
    ["a", "b", "v", "g", "d", "đ", "e", "ž", "z", "i", "j", "k", "l", "lj", "m", "n", "nj", "o", "p",
     "r", "s", "t", "ć", "u", "f", "h", "c", "č", "dž", "š", "A", "B", "V", "G", "D", "Đ", "E", "Ž",
     "Z", "I", "J", "K", "L", "Lj", "M", "N", "Nj", "O", "P", "R", "S", "T", "Ć", "U", "F", "H", "C",
     "Č", "Dž", "Š"]))


def bot_script(text: str, lang: str | None) -> str:
    """Разминка у sr — кириллицей, а основной бот (после реги) — латиницей (messages.json).
    Строки разминки, показанные внутри основного бота, приводим к его алфавиту."""
    if lang == "sr":
        return "".join(_SR_LAT.get(ch, ch) for ch in text)
    return text


def norm_lang(lang: str | None) -> str:
    lang = lang or "en"
    return lang if lang in _LOC else ("ru" if lang in ("uk", "be", "kk") else "en")


async def reg_success_text(tg_id: int, lang: str | None, uid: object, email: str) -> str | None:
    """Мостик после регистрации для лида, прошедшего разминку: «то же самое — на демо $10 000
    живыми сделками» + 25 Минтов по кнопке «Начать торговлю». None → обычный текст success."""
    st = await warmup_get(tg_id)
    if not st or int(st["level_done"]) <= 0 or not (LIVE or tg_id in settings.admin_ids):
        return None
    return wt("reg_success", norm_lang(lang), uid=uid, email=email, welcome=WELCOME_MINTS)


async def after_registered(bot: Bot, tg_id: int) -> None:
    """Рега завершена → снять закреп «Прогресс разминки» (он больше не актуален)."""
    st = await warmup_get(tg_id)
    if not st or not st.get("pin_mid"):
        return
    try:
        await bot.unpin_chat_message(tg_id, message_id=int(st["pin_mid"]))
    except Exception as exc:  # noqa: BLE001 — уже снят/удалён — не важно
        logger.debug("warmup unpin failed tg=%s: %s", tg_id, exc)
    await warmup_save(tg_id, level_done=int(st["level_done"]), balance=float(st["balance"]),
                      mints=int(st["mints"]), pin_mid=None)


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.message(StateFilter(None), F.text.regexp(_EMAIL_RE.pattern))
async def on_email_anytime(message: Message, state: FSMContext) -> None:
    """Лид прислал почту в чат. Рега в ЧАТЕ запрещена (ШЕФ 23.11: только мини-апка — там
    видно гео). Незарегистрированный → его шаг разминки / кнопка мини-апки; зареганный →
    обычный ответ «вопрос — менеджеру» (fallback)."""
    if await _is_registered(message.from_user.id):
        await on_free_text(message)
        return
    from bot.registration import to_reg_app
    await to_reg_app(message.bot, message.chat.id, message.from_user.id, state)


# Подключается в main.py ПОСЛЕДНИМ: ловит только то, что не взял ни один хендлер.
fallback_router = Router()

_FREE_MSG = (F.text & ~F.text.startswith("/")) | F.photo | F.voice | F.video | F.video_note \
    | F.sticker | F.document | F.audio | F.animation


@fallback_router.message(StateFilter(None), F.chat.type == "private", _FREE_MSG)
async def on_free_text(message: Message) -> None:
    """ШЕФ 23.11.2026: что бы лид ни написал боту (и чего не взял ни один хендлер) —
    бот сам ничего не отвечает, только «Есть вопрос? Задай его менеджеру» + кнопка
    на менеджера. Каждый раз, сразу. Для всех лидов (до и после регистрации)."""
    from bot.i18n import t

    mgr_url = tracked("mgr")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=t("btn_write_manager"), url=mgr_url, icon_custom_emoji_id=WRITING)]])
    await message.answer(t("ask_manager"), reply_markup=kb)
