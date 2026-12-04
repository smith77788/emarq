"""Движок прогревочных пушей по подучасткам воронки (основные пуши).

Лид открыл бота и завис на подшаге (W/A/B/C) → цепочка из 3 пушей по теме шага:
+10 мин → +1 ч → +4 ч (ШЕФ 23.11). Дальше лид на основе (result-пуши 2 раза в день).
Как только лид сделал шаг — set_funnel_step сбрасывает warm_idx, стартует новая тема.
Тихих часов НЕТ (ШЕФ 23.11): лид сидит и ночью — пропал, все 3 пуша идут по таймеру.
Задепал (live_unlocked=1) → прогрев молчит (фильтр в leads_for_warm).

Форвард-триггер: греются только лиды с проставленным funnel_step (вошли в подшаг
после включения трекинга) — старые 17k с NULL-шагом не бластятся.

Предохранитель `settings.warm_push_enabled` (default False).
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from bot.config import settings
from bot.services.track_url import set_current_tg, tracked
from bot.db import database as db
from bot.services import warm_push_texts as wtx

logger = logging.getLogger(__name__)
_TICK_S = 60          # опрос раз в минуту (для отзывчивости на «+3 мин»)
_SEND_DELAY = 0.05
_MIN_GAP_S = 3600  # минимум между двумя пушами одной цепочки (= кратчайший шаг лесенки)
_B6_CALIB_WAIT_S = 3600  # B6 idx0 отдан калибровка-пушу; столько ждём его, потом страховка
_UTC = timezone.utc


def _first_delay(tg_id: int, step: str, step_since: int) -> int:
    """Задержка первого пуша: seeded-рандом в FIRST_DELAY_RANGE (5–7 мин) — у каждого
    лида своя, но одна и та же на каждом тике (не плывёт)."""
    lo, hi = wtx.FIRST_DELAY_RANGE
    return random.Random(f"{tg_id}:{step}:{step_since}").randint(lo, hi)


def _due_at(tg_id: int, step: str, step_since: int, last_at: int,
            warm_idx: int) -> datetime | None:
    """UTC-время очередного пуша: idx0 — от «завис», остальные — от ПРЕДЫДУЩЕГО пуша
    (ровная растянутая цепочка, без накопления просрочки). None если индекс вне лесенки."""
    sched = wtx.CHAIN_SCHEDULE
    if warm_idx >= len(sched):
        return None
    base = step_since if (warm_idx == 0 or not last_at) else last_at
    if warm_idx == 0:
        delay = wtx.FIRST_DELAY_OVERRIDE.get(step) or _first_delay(tg_id, step, step_since)
    else:
        delay = sched[warm_idx][1]
    return datetime.fromtimestamp(base, _UTC) + timedelta(seconds=delay)


def _mgr_url() -> str:
    """Ссылка на личного менеджера (единый источник — settings)."""
    return tracked("mgr")


def _kb(btns: list[tuple[str, str, str, str]], lang: str = "en") -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for label, data, style, icon in btns:
        if data == "mgr":  # URL-кнопка на менеджера
            b = InlineKeyboardButton(text=label, url=_mgr_url(),
                                     style=style, icon_custom_emoji_id=icon)
        elif data == "regapp":  # мини-апп регистрации с Минти (как на экране «Открыть доступ»)
            b = InlineKeyboardButton(
                text=label, style=style, icon_custom_emoji_id=icon,
                web_app=WebAppInfo(url=f"{settings.webapp_base}/reg-app?lang={lang}&m=1"))
        else:
            b = InlineKeyboardButton(text=label, callback_data=data,
                                     style=style, icon_custom_emoji_id=icon)
        rows.append([b])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _tick(bot: Bot) -> int:
    if not settings.warm_push_enabled:
        return 0
    now = datetime.now(_UTC)
    try:
        leads = await db.leads_for_warm()
    except Exception as exc:  # noqa: BLE001
        logger.error("leads_for_warm failed: %s", exc)
        return 0
    from bot import warmup  # ленивый импорт: warmup тянет тяжёлые рендеры
    wu = warmup.LIVE        # поток разминки включён → W-цепочки + версии A2/A3/B1/B6
    stuck = await db.stuck_active_ids()  # идёт цепочка зависания — она главная, прогрев молчит
    sent = 0
    for tg_id, step, step_since, warm_idx, lang, country, first_name, last_at in leads:
        # шаг должен быть ЖИВЫМ (утверждён + переведён) — иначе движок его не трогает
        is_w = step in wtx.W_STEPS
        if not (step in wtx.LIVE_STEPS or (is_w and wu)):
            continue
        if warm_idx >= wtx.chain_len(step, wu) or step_since <= 0:
            continue
        if tg_id in warmup.running() or tg_id in stuck:  # смотрит уровень / идёт stuck-цепочка
            continue
        # Первый пуш B6 = калибровка-пуш (calibration_push, 7 мин тишины). Ждём её;
        # страховка: если за час так и не ушла (калибровка выкл./сбой) — шлём B6 idx0 сами.
        if step == "B6" and warm_idx == 0 and now.timestamp() - step_since < _B6_CALIB_WAIT_S:
            continue
        due = _due_at(tg_id, step, step_since, last_at, warm_idx)
        if due is None or now < due:
            continue
        # анти-пачка: просроченные за ночь пуши не вылетают подряд, минимум _MIN_GAP_S между ними
        # (#1 новой темы — без этого гейта: лид только что сделал шаг, +10 мин от шага — закон)
        if warm_idx and last_at and now.timestamp() - last_at < _MIN_GAP_S:
            continue
        extra: dict[str, object] = {}
        if is_w:
            st = await warmup.state_for_push(tg_id)
            if st is None:  # уже зарегался / нет прогресса — W-цепочка неактуальна
                continue
            extra = st
        elif step == "D0":
            # сколько ещё внести до разлока реала — живое число из копилки депов
            from bot.services.levels import topup_needed_usd
            need = topup_needed_usd(await db.pending_live_deposit(tg_id))
            if need <= 0:   # копилка уже на пороге (разлок вот-вот) — D0 неактуален
                continue
            extra = {"need": need}
        p = wtx.push(step, warm_idx, name=first_name, lang=lang, wu=wu, extra=extra)
        if not p:
            continue
        try:
            set_current_tg(tg_id)   # url-кнопки пуша → /out (трекер)
            await bot.send_message(tg_id, p["text"], parse_mode="HTML",
                                   reply_markup=_kb(p["btns"], lang))
            await db.advance_warm_idx(tg_id)
            await db.note_push(tg_id, f"warm:{step}")
            sent += 1
            logger.info("warm push tg=%s step=%s idx=%d", tg_id, step, warm_idx)
        except TelegramRetryAfter as exc:
            # лимит Telegram: стоп тика и ждём — иначе долбим дальше и тормозим ответы живым лидам
            logger.warning("warm push flood control, sleep %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after + 1)
            return sent
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            # ПЕРМАНЕНТ (заблокировал бота / чат недоступен / битое сообщение) —
            # ретрай каждый тик бессмыслен. Сжигаем слот (idx+1), чтобы цепочка
            # сама дошла до конца, а не долбила заблокировавшего лида вечно.
            logger.warning("warm push to %s permanently failed: %s", tg_id, exc)
            await db.advance_warm_idx(tg_id)
            if isinstance(exc, TelegramForbiddenError):
                await db.mark_blocked(tg_id)
        except Exception as exc:  # noqa: BLE001 — транзиент (сеть/лимит): один лид не валит цикл
            logger.warning("warm push to %s failed (retry next tick): %s", tg_id, exc)
            # idx НЕ продвигаем — попробуем в след. тик
        await asyncio.sleep(_SEND_DELAY)
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("warm push tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
