"""Разовая рассылка-анонс «В MINT появилось Колесо Фортуны» (ШЕФ 21.11.2026).

Каждому лиду ОДИН раз, на его языке: видео (Минти дёргает рычаг, колесо крутится) +
текст wheel_announce + кнопка «Крутить колесо» (мини-апка сразу).

• Дедуп — атомарный claim в leads.wheel_announced_at (рестарт/второй тик дубль не пошлют).
• Кто уже крутил — колесо знает, не шлём.
• Тихие часы лида 23–08 local — ждёт утра.
• Блок/чат недоступен → отметка остаётся, не долбим. Транзиент/flood → назад в очередь.
• Флаг WHEEL_ANNOUNCE_ENABLED (.env). Видео: bot/assets/wheel_announce.mp4.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import FSInputFile, InlineKeyboardMarkup, Message

from bot.config import settings
from bot.db import database as db
from bot.i18n import set_current_lang, t
from bot.services import wheel
from bot.services.lead_timezone import is_quiet_local, resolve_lead_tz

logger = logging.getLogger("bot.services.wheel_announce")

ROOT = Path(__file__).resolve().parents[2]
VIDEO = ROOT / "bot/assets/wheel_announce.mp4"
_FID_CACHE = ROOT / "var/wheel_announce_file_id.json"
_TICK_S = 60
_BATCH = 500                # за тик (≈30 с отправки) — остаток в следующий тик
_SEND_DELAY = 0.06          # ~16 msg/s — под лимитом Telegram, место остаётся прогреву
_W, _H, _DUR = 1080, 1350, 11
_UTC = timezone.utc


def _load_fid() -> str | None:
    try:
        d = json.loads(_FID_CACHE.read_text(encoding="utf-8"))
        if d.get("mtime") and VIDEO.stat().st_mtime <= d["mtime"] + 0.5:
            return d.get("id")
    except (OSError, ValueError):
        pass
    return None


def _save_fid(msg: Message | None) -> None:
    if msg is None or not msg.animation:
        return
    try:
        _FID_CACHE.write_text(json.dumps({"id": msg.animation.file_id,
                                          "mtime": VIDEO.stat().st_mtime}), encoding="utf-8")
    except OSError as exc:
        logger.warning("wheel announce file_id cache write failed: %s", exc)


_warned = False


def _warn_missing() -> None:
    global _warned
    if not _warned:
        _warned = True
        logger.warning("wheel announce: %s нет на диске — анонс уходит текстом без видео", VIDEO)


def build(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    set_current_lang(lang)
    kb = InlineKeyboardMarkup(inline_keyboard=[[wheel.wheel_button("btn_wheel_spin_now", "success")]])
    return t("wheel_announce"), kb


async def send(bot: Bot, tg_id: int, lang: str) -> Message:
    """Анонс одному лиду (используется и для превью ШЕФу)."""
    text, kb = build(lang)
    if not VIDEO.is_file():   # видео нет в сборке → тот же текст с кнопкой, без видео
        _warn_missing()
        return await bot.send_message(tg_id, text, reply_markup=kb)
    fid = _load_fid()
    if fid:
        try:
            return await bot.send_animation(tg_id, fid, caption=text, reply_markup=kb,
                                            width=_W, height=_H, duration=_DUR)
        except TelegramBadRequest as exc:  # file_id протух → перезалить
            logger.info("wheel announce cached file_id rejected, re-upload: %s", exc)
    msg = await bot.send_animation(tg_id, FSInputFile(str(VIDEO)), caption=text, reply_markup=kb,
                                   width=_W, height=_H, duration=_DUR)
    _save_fid(msg)
    return msg


async def _tick(bot: Bot) -> int:
    from bot.services import push_dispatch
    if not settings.wheel_announce_enabled or push_dispatch.enabled():
        return 0  # ШЕФ 26.11: анонс колеса после реги — убран, колесо только по Минтам
    now = datetime.now(_UTC)
    try:
        rows = await db.leads_wheel_announce_due(limit=100_000)
    except Exception as exc:  # noqa: BLE001
        logger.error("leads_wheel_announce_due failed: %s", exc)
        return 0
    sent = 0
    for tg_id, lang, country in rows:
        if sent >= _BATCH:
            break
        if is_quiet_local(now, resolve_lead_tz(lang, country)):
            continue  # ночь у лида — утром
        if not await db.claim_wheel_announce(tg_id):
            continue
        try:
            await send(bot, tg_id, lang or "en")
            sent += 1
        except TelegramRetryAfter as exc:  # flood control — вернуть и подождать
            await db.release_wheel_announce(tg_id)
            logger.warning("wheel announce flood control, sleep %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after + 1)
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            logger.info("wheel announce to %s permanently failed: %s", tg_id, exc)
            if isinstance(exc, TelegramForbiddenError):
                await db.mark_blocked(tg_id)
        except Exception as exc:  # noqa: BLE001 — транзиент: назад в очередь
            logger.warning("wheel announce to %s failed (retry next tick): %s", tg_id, exc)
            await db.release_wheel_announce(tg_id)
        await asyncio.sleep(_SEND_DELAY)
    if sent:
        logger.info("wheel announce tick: sent %d, queue was %d", sent, len(rows))
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("wheel announce tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
