"""МЕГА-пуш «Фортуна снова открыта» (ШЕФ 21.11.2026).

Колесо дозарядилось (прошло COOLDOWN после спина) → лиду улетает живая анимация
крутящегося колеса MINT (бесшовный луп, bot/assets/wheel_unlock.mp4) + цепляющий
текст + кнопка «Крутить колесо», открывающая мини-апку сразу.

• Только тем, кто уже крутил (знает колесо). 1 пуш на КАЖДЫЙ заряд — атомарный
  claim в БД (рестарт/второй тик дубль не пошлют).
• Тихие часы лида 23–08 local (как прогрев) — ночной заряд ждёт утра.
• 3 текста ротируются по номеру заряда — не приедаются.
• Флаг WHEEL_PUSH_ENABLED (.env). Видео: scripts/make_wheel_push_video.py.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import FSInputFile, InlineKeyboardMarkup, Message

from bot.config import settings
from bot.db import database as db
from bot.i18n import set_current_lang, t
from bot.services import wheel
from bot.services.lead_timezone import is_quiet_local, resolve_lead_tz

logger = logging.getLogger("bot.services.wheel_push")

ROOT = Path(__file__).resolve().parents[2]
VIDEO = ROOT / "bot/assets/wheel_unlock.mp4"
_FID_CACHE = ROOT / "var/wheel_push_file_id.json"
_TICK_S = 60
_SEND_DELAY = 0.06          # ~16 msg/s — под лимитом Telegram
_VARIANTS = 3
_UTC = timezone.utc


def _load_fid() -> str | None:
    """file_id анимации — только если видео на диске не новее кэша."""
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
        logger.warning("wheel push file_id cache write failed: %s", exc)


_warned = False


def _warn_missing() -> None:
    global _warned
    if not _warned:
        _warned = True
        logger.warning("wheel push: %s нет на диске — пуш уходит текстом без анимации", VIDEO)


def build(lang: str, variant: int) -> tuple[str, InlineKeyboardMarkup]:
    """Текст + клава пуша на языке лида (fallback EN внутри t())."""
    set_current_lang(lang)
    text = t(f"wheel_push_{variant % _VARIANTS + 1}")
    kb = InlineKeyboardMarkup(inline_keyboard=[[wheel.wheel_button("btn_wheel_spin_now", "success")]])
    return text, kb


async def send(bot: Bot, tg_id: int, lang: str, variant: int) -> Message:
    """Отправить МЕГА-пуш одному лиду (используется и превью для ШЕФа)."""
    text, kb = build(lang, variant)
    if not VIDEO.is_file():   # видео нет в сборке → тот же текст с кнопкой, без анимации
        _warn_missing()
        return await bot.send_message(tg_id, text, reply_markup=kb)
    fid = _load_fid()
    if fid:
        try:
            return await bot.send_animation(tg_id, fid, caption=text, reply_markup=kb,
                                            width=1080, height=1350, duration=6)
        except TelegramBadRequest as exc:  # file_id протух → перезалить файл
            logger.info("wheel push cached file_id rejected, re-upload: %s", exc)
    msg = await bot.send_animation(tg_id, FSInputFile(str(VIDEO)), caption=text, reply_markup=kb,
                                   width=1080, height=1350, duration=6)
    _save_fid(msg)
    return msg


async def _tick(bot: Bot) -> int:
    from bot.services import push_dispatch
    if not settings.wheel_push_enabled or push_dispatch.enabled():
        return 0  # при диспетчере колесо = событие «Минты на исходе/кончились» (push_dispatch)
    now = datetime.now(_UTC)
    try:
        rows = await db.leads_wheel_recharged(wheel.COOLDOWN_SEC)
    except Exception as exc:  # noqa: BLE001
        logger.error("leads_wheel_recharged failed: %s", exc)
        return 0
    # ШЕФ 24.11: идёт тематическая цепочка (шаг/зависание/Минты) — колесо ждёт её конца
    # (не claim'им → заряд не теряется, пуш уйдёт после цепочки)
    try:
        from bot import warmup
        from bot.services import warm_push_texts as wtx
        live = wtx.LIVE_STEPS | (wtx.W_STEPS if warmup.LIVE else frozenset())
        in_chain = await db.chain_active_ids(live, wtx.CHAIN_PUSHES) | await db.stuck_active_ids()
    except Exception as exc:  # noqa: BLE001 — без фильтра не шлём вовсе (закон важнее колеса)
        logger.warning("wheel push chain filter failed, skip tick: %s", exc)
        return 0
    sent = 0
    for tg_id, lang, country, last_at in rows:
        if tg_id in in_chain:
            continue
        if is_quiet_local(now, resolve_lead_tz(lang, country)):
            continue  # ночь у лида — заряд подождёт утра
        if not await db.claim_wheel_push(tg_id, last_at):
            continue
        variant = int(last_at) // wheel.COOLDOWN_SEC
        try:
            await send(bot, tg_id, lang or "en", variant)
            await db.note_push(tg_id, "wheel")
            sent += 1
            logger.info("wheel push tg=%s variant=%d", tg_id, variant % _VARIANTS + 1)
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            # перманент (блок/чат недоступен) — отметка остаётся, долбить не будем
            logger.warning("wheel push to %s permanently failed: %s", tg_id, exc)
            if isinstance(exc, TelegramForbiddenError):
                await db.mark_blocked(tg_id)
        except Exception as exc:  # noqa: BLE001 — транзиент: снять отметку, повтор в след. тик
            logger.warning("wheel push to %s failed (retry next tick): %s", tg_id, exc)
            await db.release_wheel_push(tg_id, last_at)
        await asyncio.sleep(_SEND_DELAY)
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("wheel push tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
