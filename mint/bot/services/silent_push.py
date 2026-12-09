"""«Лео-фидбек» — 3 сообщения (ШЕФ 25.11.2026).

Закон (новые лиды, с CUTOVER): старт + сутки без депа → РАЗОВО в seeded-случайное время
следующих суток, не впритык к пушам цепочек и мимо окон result-пуша.
Старая база (до CUTOVER): ни разу не писал боту и не заходил 24ч+1мин → волной.
Три сообщения подряд на языке лида, тексты ШЕФа 1-в-1 (премиум-эмодзи из
сниффера var/custom_emoji_dump.jsonl, mid 661683/661685/661690). Без кнопок: лид
отвечает прямо в боте → lead_msg_alert → ШЕФ отписывает.
Старые молчуны идут той же очередью (сначала самые старые), плавно воркерами.
Вкл/выкл — флаг-файл var/silent_push.on (рестарт не нужен).
Тексты: bot/i18n/silent_push_locales.json (36 локалей).
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import datetime
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot.db import database as db
from bot.services import trading_engine as te
from bot.services.lead_timezone import resolve_lead_tz

logger = logging.getLogger(__name__)

FLAG = Path(__file__).resolve().parents[2] / "var" / "silent_push.on"
_I18N = Path(__file__).resolve().parents[1] / "i18n"
SILENCE_S = 24 * 3600 + 60      # 24ч + 1 мин
GAP_S = 1.2                     # пауза между тремя сообщениями
WORKERS = 6
BATCH = 300
_TICK_S = 60
# ШЕФ 25.11 22:09: с этого момента правило для НОВЫХ — старт + сутки без депа (писал/нет —
# неважно) → пуш в любое время следующих суток. Старая база (до CUTOVER) — прежнее правило
# (не писал + 24ч тишины), уходит волной.
CUTOVER = 1795644614            # 2026-11-25 22:10 UTC
GUARD_S = 45 * 60               # не ближе 45 мин к другому пушу лиду
_RESULT_HOURS = {10, 11, 18, 19, 20}   # локальные окна result_push — не пересекаемся

# премиум-эмодзи из эталона ШЕФа (сниффер 25.11)
E_ROBOT = "5355051922862653659"
E_HANDSHAKE = "5463256910851546817"
E_DOWN = "5231102735817918643"
_PH = {
    "bot": f'<tg-emoji emoji-id="{E_ROBOT}">🤖</tg-emoji>',
    "hs": f'<tg-emoji emoji-id="{E_HANDSHAKE}">🤝</tg-emoji>',
    "down": f'<tg-emoji emoji-id="{E_DOWN}">👇</tg-emoji>',
}

_TEXTS: dict[str, list[str]] = json.loads((_I18N / "silent_push_locales.json").read_text("utf-8"))


def _lang(lang: str) -> str:
    if lang in _TEXTS:
        return lang
    base = (lang or "").split("-")[0]
    return base if base in _TEXTS else "en"


def messages(lang: str) -> list[str]:
    return [t.format(**_PH) for t in _TEXTS[_lang(lang)]]


async def send_to(bot: Bot, tg_id: int, lang: str) -> None:
    """3 сообщения подряд, БЕЗ кнопок (ШЕФ 25.11 22:02: лид отвечает прямо в боте,
    ответ прилетает алертом — отписываем оттуда). Исключения — вызывающему."""
    for i, t in enumerate(messages(lang)):
        if i:
            await asyncio.sleep(GAP_S)
        await bot.send_message(tg_id, t, parse_mode="HTML")


async def _one(bot: Bot, tg_id: int, lang: str) -> bool:
    if te.is_running(tg_id):
        return False
    now = int(time.time())
    await db.set_silent_push(tg_id, now)  # claim до отправки: рестарт посреди → без дублей
    try:
        await send_to(bot, tg_id, lang)
        await db.note_push(tg_id, "leo")
        logger.info("silent push tg=%s lang=%s", tg_id, lang)
        return True
    except TelegramRetryAfter as exc:
        await db.set_silent_push(tg_id, 0)
        logger.warning("silent push flood control, sleep %ss", exc.retry_after)
        await asyncio.sleep(exc.retry_after + 1)
    except TelegramForbiddenError as exc:
        await db.set_silent_push(tg_id, -1)
        await db.mark_blocked(tg_id)
        logger.info("silent push tg=%s blocked: %s", tg_id, exc)
    except TelegramBadRequest as exc:
        await db.set_silent_push(tg_id, -1)
        logger.warning("silent push tg=%s bad request: %s", tg_id, exc)
    except Exception as exc:  # noqa: BLE001 — транзиент: повтор в след. тик
        await db.set_silent_push(tg_id, 0)
        logger.warning("silent push tg=%s failed (retry): %s", tg_id, exc)
    return False


def _due_at(tg_id: int, created: int, lang: str, country: str | None) -> int:
    """Новый лид: время пуша = случайный (seeded по tg_id — стабильно между рестартами)
    момент СЛЕДУЮЩИХ суток после 24ч+1мин от старта. Локальные окна result-пуша
    (10–11, 18–20 по времени лида) обходим сдвигом на +3ч."""
    r = random.Random(f"silent|{tg_id}")
    due = created + SILENCE_S + r.randint(0, 86399)
    tz = resolve_lead_tz(lang, country)
    if datetime.fromtimestamp(due, tz).hour in _RESULT_HOURS:
        due += 3 * 3600
    return due


async def _new_lead_batch(now: int) -> list[dict]:
    """Режим «новые» (стартанули после CUTOVER): сутки без депа → пуш в своё время,
    не впритык к цепочкам: идёт зависание / двигатель торгует / другой пуш < GUARD_S /
    сейчас окно result-пуша у лида → откладываем до след. тика."""
    rows = await db.silent_push_new_leads(CUTOVER, SILENCE_S)
    if not rows:
        return []
    stuck = await db.stuck_active_ids()
    out = []
    for c in rows:
        if now < _due_at(c["tg_id"], c["created"], c["lang"], c["country"]):
            continue
        if c["tg_id"] in stuck or now - c["last_push"] < GUARD_S:
            continue
        if datetime.fromtimestamp(now, resolve_lead_tz(c["lang"], c["country"])).hour in _RESULT_HOURS:
            continue
        out.append(c)
    return out[:BATCH]


async def _tick(bot: Bot) -> int:
    from bot.services import push_dispatch
    if not FLAG.exists() or push_dispatch.enabled():
        return 0  # при диспетчере Лео — разовый пункт основы
    now = int(time.time())
    batch = await db.silent_push_candidates(SILENCE_S, BATCH, CUTOVER)  # старая база (волна)
    if not batch:
        batch = await _new_lead_batch(now)
    if not batch:
        return 0
    q: asyncio.Queue[dict] = asyncio.Queue()
    for c in batch:
        q.put_nowait(c)
    sent = 0

    async def worker() -> None:
        nonlocal sent
        while not q.empty() and FLAG.exists():
            c = q.get_nowait()
            if await _one(bot, c["tg_id"], c["lang"]):
                sent += 1

    await asyncio.gather(*(worker() for _ in range(WORKERS)))
    logger.info("silent push tick: %d/%d sent", sent, len(batch))
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            n = await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("silent push tick failed: %s", exc)
            n = 0
        await asyncio.sleep(1 if n else _TICK_S)
