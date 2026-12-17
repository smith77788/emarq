"""Пуш-цепочка «зависания» (ШЕФ 23.11.2026).

Лид упёрся в стену и замолчал → пуши ПО ТЕМЕ стены, редко и ровно:
  stake — открыл ввод своей суммы / предупреждение о риске и не выбрал
  low   — на демо осталось меньше, чем нужно на сумму/шаг серии
  broke — демо пусто, автодолив не прошёл (кулдаун) → платформа, ↻ возле баланса
  mints0   — Минты кончились (стоп no_mints / гейт на входе) → 3 пуша на пополнение (ШЕФ 24.11)
  mintslow — Минтов ≤5 после сессии → ОДИН пуш «тают», не чаще 1/сутки (ШЕФ 24.11)
  Минтовые — только НЕ задепавшим (тексты про FTD-подарок); Минты появились → цепочка гаснет.

Лесенка от ПОСЛЕДНЕГО действия лида (тишина), не от времени события:
  #1 — 10 мин тишины · #2 — ≥1 ч после #1 · #3 — ≥4 ч после #2. Дальше — основа (result-пуши).
  Тихих часов НЕТ (ШЕФ 23.11): лид может сидеть ночью — пропал, пуш уходит по таймеру.
Пока цепочка идёт, прогрев (warm_push) и калибровка этому лиду молчат — один пуш, одна тема.

Перед пушем low/broke баланс читается заново: кулдаун прошёл → сами доливаем демо
и шлём «снова $10 000» (цепочка гаснет); демо пусто → broke; есть, но мало → low.
Снятие: реальный старт серии (trading_engine → clear_stuck).
"""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from bot.config import settings
from bot.services.track_url import set_current_tg, tracked
from bot.db import database as db
from bot.i18n import set_current_lang, t
from bot.premium_emoji import GLOBE, HOUSE, MONEY, ROCKET, WRITING
from bot.services import trading_engine as te
from bot.services import warm_push_texts as wtx
from bot.services.wheel import wheel_button
from bot.services.auth import ensure_fresh_token
from bot.services.broker_api import BrokerApi, BrokerError

logger = logging.getLogger(__name__)

_TICK_S = 60
_SEND_DELAY = 0.05
SILENCE_S = 10 * 60                      # #1: 10 мин тишины после последнего действия
GAPS_S = (0, 3600, 4 * 3600)             # ШЕФ 23.11: +10м → +1ч → +4ч (единый закон цепочек)


def _btn_cust(lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t("btn_custom_stake", lang=lang), callback_data="demo:cust",
                                style="success", icon_custom_emoji_id=WRITING)


def _btn_launch(lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t("btn_launch_demo", lang=lang), callback_data="demo:start",
                                style="primary", icon_custom_emoji_id=ROCKET)


def _btn_home(lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t("btn_home_arrow", lang=lang), callback_data="trade:start",
                                icon_custom_emoji_id=HOUSE)


def _btn_platform(lang: str) -> InlineKeyboardButton:
    url = tracked("plat")
    return InlineKeyboardButton(text=t("menu_platform", lang=lang), web_app=WebAppInfo(url=url),
                                style="success", icon_custom_emoji_id=GLOBE)


def _kb(*btns: InlineKeyboardButton) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[b] for b in btns])


async def _demo_state(tg_id: int) -> tuple[str, float | None]:
    """Свежий баланс демо: ('refilled'|'broke'|'low', bal). Не прочитали → ('unknown', None)."""
    token = await ensure_fresh_token(tg_id)
    if not token:
        return "unknown", None
    try:
        async with BrokerApi() as api:
            bal, total = await api.demo_funds(token)
            if total <= te.DEMO_REFILL_MAX:   # долив Binodex разрешён только при total ≤ $10
                try:
                    bal = await api.demo_topup(token)
                except BrokerError as exc:
                    logger.info("stuck: topup still unavailable tg=%s: %s", tg_id, exc)
                    return "broke", bal
                return ("refilled", bal) if bal > te.DEMO_REFILL_MAX else ("broke", bal)
            return "low", bal
    except BrokerError as exc:
        logger.warning("stuck: balance read failed tg=%s: %s", tg_id, exc)
        return "unknown", None


def _fmt(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".")


MINT_KINDS = ("mints0", "mintslow")


def _btn_topup(lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t("btn_topup_acc", lang=lang), callback_data="real:start",
                                style="success", icon_custom_emoji_id=MONEY)


def _btn_mgr(lang: str) -> InlineKeyboardButton:
    label = wtx.button_label("manager", lang)
    return InlineKeyboardButton(text=label, url=tracked("mgr"), style="primary",
                                icon_custom_emoji_id=wtx.BTN["manager"][3])


def _mints_stale(c: dict) -> bool:
    """Тема Минтов уже неактуальна: задепал (у него свои правила/тексты без FTD-подарка),
    Минты пополнились (деп/колесо/рефка) или «тают» превратилось в ноль (ловит гейт)."""
    if c["depositor"]:
        return True
    if c["kind"] == "mints0":
        return c["tokens"] > 0
    return c["tokens"] <= 0 or c["tokens"] > db.MINTS_LOW_MAX


def _build_mints(c: dict) -> tuple[str, InlineKeyboardMarkup, bool]:
    lang = c["lang"]
    set_current_lang(lang)   # wheel_button берёт язык из контекста
    nm = (c.get("first_name") or "").strip()
    name = f", {html.escape(nm)}" if nm else ""
    if c["kind"] == "mintslow":
        return (t("stuck_mintslow_1", lang=lang, n=c["tokens"]),
                _kb(_btn_topup(lang), wheel_button()), False)
    n = c["idx"] + 1
    third = _btn_mgr(lang) if n == 3 else wheel_button()
    return t(f"stuck_mints0_{n}", lang=lang, name=name), _kb(_btn_topup(lang), third), False


async def _build(c: dict) -> tuple[str, InlineKeyboardMarkup, bool] | None:
    """(text, kb, resolved) для зависания c. resolved=True → цепочку гасим после отправки."""
    lang, idx, kind = c["lang"], c["idx"], c["kind"]
    n = idx + 1
    if kind in MINT_KINDS:
        return _build_mints(c)
    if kind == "stake":
        return t(f"stuck_stake_{n}", lang=lang), _kb(_btn_cust(lang), _btn_launch(lang)), False
    state, bal = await _demo_state(c["tg_id"])
    if state == "unknown":
        state, bal = kind, c["bal"]  # API молчит — шлём по последнему известному состоянию
    if state == "refilled":
        return t("stuck_refilled", lang=lang), _kb(_btn_launch(lang)), True
    if state == "broke":
        return t(f"stuck_broke_{n}", lang=lang), _kb(_btn_platform(lang), _btn_home(lang)), False
    # low: демо есть, но было мало на прошлую сумму
    b = _fmt(float(bal or 0))
    return t(f"stuck_low_{n}", lang=lang, bal=b), _kb(_btn_cust(lang), _btn_home(lang)), False


def _due(c: dict, now: int, now_dt: datetime) -> bool:
    last_act = max(c["last_act"], c["since"])
    if now - last_act < SILENCE_S:
        return False                      # лид ещё что-то делает — не мешаем
    idx = c["idx"]
    if idx >= len(GAPS_S):
        return False
    if idx and now - c["last_push"] < GAPS_S[idx]:
        return False
    # ШЕФ 23.11: тихих часов в цепочках НЕТ — лид сидит и ночью, пропал → пуш по таймеру
    return True


async def _tick(bot: Bot) -> int:
    now = int(time.time())
    now_dt = datetime.now(timezone.utc)
    sent = 0
    for c in await db.stuck_candidates():
        tg_id = c["tg_id"]
        if te.is_running(tg_id) or not _due(c, now, now_dt):
            continue
        if c["kind"] in MINT_KINDS and _mints_stale(c):
            await db.clear_stuck(tg_id)   # Минты появились / задепал → тема закрыта, не шлём
            continue
        try:
            set_current_tg(tg_id)   # кнопка «Платформа» → /out (трекер)
            built = await _build(c)
        except Exception as exc:  # noqa: BLE001 — один лид не валит цикл
            logger.warning("stuck push build failed tg=%s: %s", tg_id, exc)
            continue
        if not built:
            continue
        text, kb, resolved = built
        try:
            await bot.send_message(tg_id, text, parse_mode="HTML", reply_markup=kb)
            await db.note_push(tg_id, f"stuck:{c['kind']}")
            sent += 1
            logger.info("stuck push tg=%s kind=%s idx=%d resolved=%s", tg_id, c["kind"], c["idx"], resolved)
            if resolved:
                await db.clear_stuck(tg_id)
            elif c["kind"] == "mintslow":
                await db.finish_stuck_mintslow(tg_id)   # «тают» — один пуш на эпизод
            else:
                await db.advance_stuck(tg_id, c["kind"])
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            logger.warning("stuck push to %s permanently failed: %s", tg_id, exc)
            if c["kind"] == "mintslow":
                await db.finish_stuck_mintslow(tg_id)
            else:
                await db.advance_stuck(tg_id, c["kind"])   # слот сожжён — не долбим
            if isinstance(exc, TelegramForbiddenError):
                await db.mark_blocked(tg_id)
        except Exception as exc:  # noqa: BLE001 — транзиент: повтор в след. тик
            logger.warning("stuck push to %s failed (retry): %s", tg_id, exc)
        await asyncio.sleep(_SEND_DELAY)
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("stuck push tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
