"""Перезапуск на новую версию бота (ШЕФ 23.11).

Кому: незарегистрированные лиды, которые ни разу не видели новую разминку, + лиды на чужих
аккаунтах Binodex (их сперва отвязывает scripts/relaunch_enqueue.py). Что: ровно то, что видит
новый лид на /start — приветствие разминки (warmup.entry) на его языке; «чужим» перед ним —
relaunch_foreign. Очередь в leads.relaunch_q / relaunch_at, рассылка идёт только пока лежит
флаг-файл var/relaunch.on (стоп = удалить файл, рестарт не нужен).

Темп: _SEND_DELAY между лидами, ночь лида (по его таймзоне) — пропускаем до утра,
RetryAfter → ждём сколько сказал Telegram, заблочил/удалён → relaunch_at = -1.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot.db import database as db
from bot.i18n import set_current_lang, t
from bot.services.lead_timezone import is_quiet_local, resolve_lead_tz

logger = logging.getLogger(__name__)

FLAG = Path(__file__).resolve().parents[2] / "var" / "relaunch.on"
_TICK_S = 60
_SEND_DELAY = 0.35          # пауза каждого воркера между лидами
_WORKERS = 4                # ШЕФ 23.11 «ускоряй»: 4 лида параллельно (~2 лида/с, ~6 сообщений/с ≪ лимита 30/с)
_BATCH = 2000


async def send_one(bot: Bot, tg_id: int, lang: str, foreign: bool) -> None:
    from bot import warmup
    set_current_lang(lang or "en")
    if foreign:
        await bot.send_message(tg_id, t("relaunch_foreign"))
    await warmup.entry(bot, tg_id, tg_id, pin=False)   # ОДНО сообщение лиду (ШЕФ 23.11)


async def _report_done(bot: Bot) -> None:
    import aiosqlite
    from bot.config import settings
    async with aiosqlite.connect(db._db_file()) as con:
        async def one(sql: str) -> int:
            async with con.execute(sql) as cur:
                return int((await cur.fetchone())[0])
        sent = await one("SELECT COUNT(*) FROM leads WHERE relaunch_q=1 AND relaunch_at>1")
        blocked = await one("SELECT COUNT(*) FROM leads WHERE relaunch_q=1 AND relaunch_at=-1")
        self_came = await one("SELECT COUNT(*) FROM leads WHERE relaunch_q=1 AND relaunch_at=1")
        started = await one("SELECT COUNT(DISTINCT a.tg_id) FROM lead_actions a JOIN leads l ON l.tg_id=a.tg_id "
                            "WHERE l.relaunch_q=1 AND l.relaunch_at>1 AND a.action IN ('wu:go:1','wu:go:next') "
                            "AND a.ts >= l.relaunch_at")
    text = (f"✅ <b>Перезапуск на новую версию завершён</b>\n\n"
            f"Доставлено: <b>{sent}</b>\nЗаблокировали бота: <b>{blocked}</b>\n"
            f"Пришли сами раньше рассылки: <b>{self_came}</b>\n"
            f"Нажали «Запустить уровень 1» после рассылки: <b>{started}</b>")
    for admin in settings.admin_ids:
        try:
            await bot.send_message(admin, text, parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            logger.warning("relaunch report to %s failed: %s", admin, exc)
    FLAG.unlink(missing_ok=True)
    logger.info("relaunch finished: sent=%d blocked=%d", sent, blocked)


async def _tick(bot: Bot) -> int:
    if not FLAG.exists():
        return 0
    rows = await db.relaunch_due(20_000)   # широкое окно: ночные лиды не должны запирать очередь
    if not rows:   # очередь пуста → итог админам один раз, флаг снимаем (рассылка завершена)
        await _report_done(bot)
        return 0
    now = datetime.now(timezone.utc)
    queue: asyncio.Queue = asyncio.Queue()
    for r in rows:
        if not is_quiet_local(now, resolve_lead_tz(r[1], r[2])):   # ночь у лида — утром
            queue.put_nowait(r)
    counter = {"sent": 0}
    pause = asyncio.Event()
    pause.set()   # set = можно слать; clear = Telegram попросил подождать — стоят ВСЕ воркеры

    async def worker() -> None:
        while FLAG.exists() and counter["sent"] < _BATCH:
            try:
                tg_id, lang, _country = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            await pause.wait()
            foreign = await db.was_foreign_reset(tg_id)
            if not foreign and not await db.lead_fresh_for_relaunch(tg_id):
                await db.set_relaunch_at(tg_id, 1)     # пришёл сам / зарегался — не дублируем
                continue
            if not await db.claim_relaunch(tg_id):
                continue
            try:
                await send_one(bot, tg_id, lang, foreign)
                await db.note_push(tg_id, "relaunch")
                counter["sent"] += 1
            except TelegramRetryAfter as exc:
                await db.set_relaunch_at(tg_id, 0)
                logger.warning("relaunch flood control, all workers sleep %ss", exc.retry_after)
                pause.clear()
                await asyncio.sleep(exc.retry_after + 1)
                pause.set()
            except (TelegramForbiddenError, TelegramBadRequest) as exc:
                await db.set_relaunch_at(tg_id, -1)
                logger.info("relaunch to %s undeliverable: %s", tg_id, exc)
            except Exception as exc:  # noqa: BLE001 — транзиент: назад в очередь
                await db.set_relaunch_at(tg_id, 0)
                logger.warning("relaunch to %s failed (retry): %s", tg_id, exc)
            await asyncio.sleep(_SEND_DELAY)

    await asyncio.gather(*(worker() for _ in range(_WORKERS)))
    sent = counter["sent"]
    if sent:
        logger.info("relaunch tick: sent %d (batch %d)", sent, len(rows))
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("relaunch tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
