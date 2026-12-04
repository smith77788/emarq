"""Сквозной result-слой: ежедневный скрин «результат дня» → рассылка по сегментам.

2 пуша/день (утро/вечер) по ЛОКАЛЬНОМУ времени КАЖДОГО лида (не по Киеву на всех).
Лиды группируются в таймзона-бакеты (по country→tz, фолбэк lang→tz); бакет стреляет,
когда его local-время входит в утреннее/вечернее окно. Один скрин на (бакет, слот),
as_of = local-время бакета → время сделок никогда не «из будущего» для лида. Капшн+кнопка
по сегменту (UNREG/REG_NO_FTD/DORMANT) и языку. Дедуп в БД по (бакет, local-день, слот).

Предохранитель `settings.result_push_enabled`:
  False → планировщик вхолостую (ничего не шлёт).
  True  → боевая рассылка. Включает ШЕФ после апрува симулятора.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, time, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import settings
from bot.db import database as db
from bot.services import result_push_texts as texts
from bot.services.lead_timezone import resolve_tz_name
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# Локальные окна (часы местного времени лида): утро 10:00–11:59, вечер 18:00–20:59.
_MORNING_HOURS = (10, 11)
_EVENING_HOURS = (18, 19, 20)
_FIRE_GRACE_S = 2 * 3600   # опоздали >2ч после таргета (бот лежал) → пропуск слота, не спамим днём
_TICK_S = 600              # опрос бакетов раз в 10 мин
_SEND_DELAY = 0.05         # пауза между отправками (≈20/сек, под лимит Telegram)
_IMG = Path(__file__).resolve().parent.parent.parent / "var" / "result_shot_push.png"
_UTC = timezone.utc


def _slot_hours(slot: int) -> tuple[int, ...]:
    return _MORNING_HOURS if slot == 0 else _EVENING_HOURS


def _local_slot_time(bucket: str, local_ordinal: int, slot: int) -> time:
    """Seeded local-время слота в бакете: стабильно в течение дня, меняется день-ко-дню
    и между бакетами. Рандомные минута/час внутри окна — не все стреляют ровно в :00."""
    r = random.Random(f"{bucket}|{local_ordinal}|{slot}")
    hrs = _slot_hours(slot)
    return time(r.choice(hrs), r.randint(0, 59))


def _kb(segment: str, lang: str) -> InlineKeyboardMarkup:
    label, data, style, icon = texts.button(segment, lang)
    btn = InlineKeyboardButton(text=label, callback_data=data, style=style,
                               icon_custom_emoji_id=icon)
    return InlineKeyboardMarkup(inline_keyboard=[[btn]])


async def broadcast_once(bot: Bot, targets: list[tuple[int, str, str]], *, slot: int,
                         as_of: datetime, seed: int | None = None, day=None) -> int:
    """Разослать последнюю РЕАЛЬНУЮ серию (autopilot/results.py) по targets=(tg_id, lang, segment).

    Сгенерированный скрин (seeded random, всегда в плюс) и случайный «N участников» больше
    не используются. Нет настроенного счёта /apresults или свежей серии → 0, ничего не шлём.
    slot/as_of/seed/day оставлены для совместимости вызова.
    """
    from bot.autopilot import results, results_card
    s = await results.series()
    if s is None:
        logger.info("result push: no real series (account not set or no fresh trades) — skip")
        return 0
    path = str(await asyncio.to_thread(results_card.render_series, s, _IMG))
    file_id: str | None = None
    sent = 0
    for tg_id, lang, segment in targets:
        for _attempt in range(2):
            try:
                photo = file_id if file_id else FSInputFile(path)
                cap = results.series_caption(s) if lang in ("ru", "uk") else results.series_caption_en(s)
                msg = await bot.send_photo(tg_id, photo, caption=cap, parse_mode="HTML",
                                           reply_markup=_kb(segment, lang))
                file_id = file_id or msg.photo[-1].file_id
                await db.note_push(tg_id, "result")
                sent += 1
                break
            except TelegramRetryAfter as exc:   # лимит Telegram: ждём, а не долбим дальше (тормозит живых)
                logger.warning("result push flood control, sleep %ss", exc.retry_after)
                await asyncio.sleep(exc.retry_after + 1)
            except Exception as exc:  # noqa: BLE001 — один лид не должен валить рассылку
                logger.warning("result push to %s failed: %s", tg_id, exc)
                if isinstance(exc, TelegramForbiddenError):
                    await db.mark_blocked(tg_id)
                break
        await asyncio.sleep(_SEND_DELAY)
    return sent


async def _tick(bot: Bot) -> None:
    """Один проход: сгруппировать лидов по таймзонам, отстрелять назревшие (бакет,слот)."""
    from bot.services import push_dispatch
    if push_dispatch.enabled():
        return  # основу ведёт диспетчер (ШЕФ 26.11)
    now_utc = datetime.now(_UTC)
    try:
        leads = await db.leads_for_result_push()
    except Exception as exc:  # noqa: BLE001
        logger.error("leads_for_result_push failed: %s", exc)
        return
    # ШЕФ 23.11: пока идёт тематическая цепочка (3 пуша по шагу) — основа этому лиду молчит
    try:
        from bot import warmup
        from bot.services import warm_push_texts as wtx
        live = wtx.LIVE_STEPS | (wtx.W_STEPS if warmup.LIVE else frozenset())
        in_chain = await db.chain_active_ids(live, wtx.CHAIN_PUSHES)
    except Exception as exc:  # noqa: BLE001 — сбой фильтра не валит основу
        logger.warning("chain_active_ids failed: %s", exc)
        in_chain = set()
    buckets: dict[str, list[tuple[int, str, str]]] = {}
    for tg_id, lang, country, segment in leads:
        if tg_id in in_chain:
            continue
        # ШЕФ 23.11: задепавшим резы не шлём — их ведёт dep_push (3 дня тишины → 1/день)
        if segment == "dormant":
            continue
        buckets.setdefault(resolve_tz_name(lang, country), []).append((tg_id, lang, segment))

    for bucket, members in buckets.items():
        try:
            tz = ZoneInfo(bucket)
        except Exception:  # noqa: BLE001
            tz = _UTC
        local_now = now_utc.astimezone(tz)
        for slot in (0, 1):
            tgt = _local_slot_time(bucket, local_now.toordinal(), slot)
            tgt_dt = local_now.replace(hour=tgt.hour, minute=tgt.minute, second=0, microsecond=0)
            if local_now < tgt_dt:
                continue
            dayk = local_now.date().isoformat()
            if await db.result_push_fired(bucket, dayk, slot):
                continue
            if not settings.result_push_enabled:
                continue  # предохранитель: не шлём и не метим — включат, добьём в окне
            if (local_now - tgt_dt).total_seconds() > _FIRE_GRACE_S:
                await db.result_push_mark_fired(bucket, dayk, slot)  # окно упущено, пропуск
                continue
            seed = int(local_now.strftime("%Y%m%d"))
            try:
                sent = await broadcast_once(
                    bot, members, slot=slot, as_of=local_now.replace(tzinfo=None),
                    seed=seed, day=local_now.date())
            except Exception as exc:  # noqa: BLE001
                logger.error("broadcast bucket=%s slot=%s failed: %s", bucket, slot, exc)
                continue
            await db.result_push_mark_fired(bucket, dayk, slot)
            logger.info("result push bucket=%s slot=%s local=%s sent=%d/%d",
                        bucket, slot, tgt_dt.strftime("%H:%M"), sent, len(members))


async def scheduler_loop(bot: Bot) -> None:
    """Каждые _TICK_S опрашивает бакеты и шлёт назревшие слоты по local-времени."""
    while True:
        try:
            await _tick(bot)
        except Exception as exc:  # noqa: BLE001 — тик не должен ронять цикл
            logger.error("result push tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
