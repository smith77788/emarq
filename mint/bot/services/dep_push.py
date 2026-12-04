"""Пуши задепавшим (ШЕФ 23.11.2026).

Закон: задепал (live_unlocked=1) → НИЧЕГО не шлём, пока лид пользуется ботом.
3 дня тишины → пуш #1, дальше по ОДНОМУ в день: #2, #3 (не пачкой). Потом — основа
(1/день, строится позже). Лид вернулся (нажал что-то / бот торговал) → цикл сбрасывается,
следующая тишина — снова с #1. Тихих часов нет (закон цепочек).

«Тишина» = нет действий лида в боте (lead_actions) И нет реал-сделок (Binodex) 3 суток,
отсчёт не раньше первого депа. Вид лида — живьём из Binodex в момент отправки:
  D1 — ни одной реал-сделки (бота на реале не запускал), деньги на счету
  DR — баланс < $1: слил / вывел → на новый депозит
  DI — деньги на балансе есть, сделки были → вернуть в бота ({bal} = живой баланс)
Тексты — warm_push_texts.CHAINS[D1|DR|DI], 36 локалей (нет перевода → не шлём).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot.db import database as db
from bot.services import trading_engine as te
from bot.services import warm_push_texts as wtx
from bot.services.auth import ensure_fresh_token
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.track_url import set_current_tg
from bot.services.warm_push import _kb

logger = logging.getLogger(__name__)

LIVE = True
SILENCE_S = 3 * 86400      # 3 дня тишины → #1
GAP_S = 86400              # дальше по одному в сутки
PUSHES = 3                 # потом — основа (позже)
DRAINED_USD = 1.0          # баланс ниже — «слил», ставку не покрыть
_TICK_S = 600
_SEND_DELAY = 0.2


def _ts(v: object) -> float:
    try:
        f = float(v)  # type: ignore[arg-type]
        return f / 1000 if f > 1e11 else f
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0


async def _broker_state(tg_id: int) -> tuple[float, int, float] | None:
    """(реал-баланс, число реал-сделок, время последней реал-сделки) или None (нет сессии/API)."""
    tok = await ensure_fresh_token(tg_id)
    if not tok:
        return None
    try:
        async with BrokerApi() as api:
            real, _demo = await api.balances(tok)
            d = await api.trades(tok, status="closed", is_demo="false", limit=100)
    except BrokerError as exc:
        logger.warning("dep push broker failed tg=%s: %s", tg_id, exc)
        return None
    rows = d.get("trades", d if isinstance(d, list) else [])
    last = max((_ts(r.get("close_timestamp") or r.get("open_timestamp")) for r in rows), default=0.0)
    return float(real or 0.0), len(rows), last


def _kind(real: float, n_trades: int) -> str:
    if real < DRAINED_USD:
        return "DR"
    return "D1" if n_trades == 0 else "DI"


async def _tick(bot: Bot) -> int:
    if not LIVE:
        return 0
    now = int(time.time())
    sent = 0
    for c in await db.dep_push_candidates():
        tg_id = c["tg_id"]
        if te.is_running(tg_id):
            continue
        # вернулся после пуша → цикл тишины начинается заново
        if c["idx"] and c["last_act"] > c["last_push"]:
            await db.set_dep_push(tg_id, 0)
            c["idx"] = 0
        if c["idx"] >= PUSHES:
            continue
        quiet_since = max(c["last_act"], c["first_dep"])
        if c["idx"] == 0:
            if now - quiet_since < SILENCE_S:
                continue
        elif now - c["last_push"] < GAP_S:
            continue
        st = await _broker_state(tg_id)
        if st is None:
            continue
        real, n_trades, last_trade = st
        if now - max(quiet_since, int(last_trade)) < SILENCE_S and c["idx"] == 0:
            continue   # бот торговал на реале — это не тишина
        if c["idx"] and last_trade > c["last_push"]:
            await db.set_dep_push(tg_id, 0)   # торговал после пуша — вернулся
            continue
        kind = _kind(real, n_trades)
        p = wtx.push(kind, c["idx"], name=c["name"], lang=c["lang"], extra={"bal": f"{real:,.2f}"})
        if not p:
            continue
        try:
            set_current_tg(tg_id)
            await bot.send_message(tg_id, p["text"], parse_mode="HTML", reply_markup=_kb(p["btns"], c["lang"]))
            await db.set_dep_push(tg_id, c["idx"] + 1, now)
            await db.note_push(tg_id, f"dep:{c['idx'] + 1}")
            sent += 1
            logger.info("dep push tg=%s kind=%s idx=%d bal=%.2f trades=%d", tg_id, kind, c["idx"], real, n_trades)
        except TelegramRetryAfter as exc:
            logger.warning("dep push flood control, sleep %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after + 1)
            return sent
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            logger.warning("dep push to %s permanently failed: %s", tg_id, exc)
            await db.set_dep_push(tg_id, PUSHES, now)   # недоставляем — цикл закрыт
            if isinstance(exc, TelegramForbiddenError):
                await db.mark_blocked(tg_id)
        except Exception as exc:  # noqa: BLE001 — транзиент: повтор в след. тик
            logger.warning("dep push to %s failed (retry): %s", tg_id, exc)
        await asyncio.sleep(_SEND_DELAY)
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("dep push tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
