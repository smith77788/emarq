"""Калибровка-ПУШ (ШЕФ 21.11.2026).

Финалка демо-сессии сама греет на реал. Если после неё ТИШИНА 7 минут (лид не запустил
новую сессию и не жал «на реал») — шлём калибровку пушем: бот откалиброван → переноси на реал.

  _finish (demo)        → schedule_calibration(+7 мин)
  start_demo (любая)    → cancel_calibration (новый результат перепланирует)
  demo:start / real:start → postpone_calibration(+7 мин от активности)

Калибровка = первый пуш цепочки прогрева B6 (warm_push пропускает B6 idx0, пока
калибровка его не заменит; после отправки warm_idx → 1, следующий прогрев ≥ 2 ч).
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from bot.db import database as db
from bot.services import calibration_texts as calib
from bot.services import trading_engine as te
from bot.services.warm_push import _kb

logger = logging.getLogger(__name__)

_TICK_S = 30
_SEND_DELAY = 0.05


async def _tick(bot: Bot) -> int:
    if not calib.LIVE:
        return 0
    sent = 0
    stuck = await db.stuck_active_ids()
    for tg_id, due, sessions, lang, first_name, step, warm_idx, live in await db.calibration_due():
        if live or te.is_running(tg_id) or tg_id in stuck:
            # stuck: лид упёрся в стену (сумма/баланс) — «переноси на реал» сейчас не в тему
            # задепал — калибровка не нужна; торгует прямо сейчас — новый результат перепланирует
            await db.claim_calibration(tg_id, due)
            continue
        if not await db.claim_calibration(tg_id, due):
            continue  # перепланировали/забрали между выборкой и клеймом
        p = calib.push(max(sessions, 1), name=first_name, lang=lang)
        b6_first = step == "B6" and warm_idx == 0
        if not p:  # нет перевода под язык — B6-цепочка всё равно идёт дальше
            await db.mark_calibration_sent(tg_id, b6_first)
            continue
        try:
            await bot.send_message(tg_id, p["text"], parse_mode="HTML", reply_markup=_kb(p["btns"]))
            await db.mark_calibration_sent(tg_id, b6_first)
            await db.note_push(tg_id, "calib")
            sent += 1
            logger.info("calibration push tg=%s stage=%s", tg_id, p["stage"])
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            logger.warning("calibration push to %s permanently failed: %s", tg_id, exc)
            await db.mark_calibration_sent(tg_id, b6_first)
            if isinstance(exc, TelegramForbiddenError):
                await db.mark_blocked(tg_id)
        except Exception as exc:  # noqa: BLE001 — транзиент: вернуть срок, повторим в след. тик
            logger.warning("calibration push to %s failed (retry): %s", tg_id, exc)
            await db.schedule_calibration(tg_id, _TICK_S)
        await asyncio.sleep(_SEND_DELAY)
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("calibration push tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
