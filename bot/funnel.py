"""Honest warm-up funnel: from the DEMO warm-up to the user's own Bybit account.

Rules (owner, 29.11): no profit promises, losses are shown as plainly as profits, no invented
numbers or social proof. Everything we show comes from the user's own journal or from config.

State lives in ``users.settings``:
- ``funnel``: {"at": <ts when all 5 demo levels were passed>, "n": <reminders sent>}
- ``funnel_off``: true when the user pressed «Не напоминать».
Reminders: +1h, +24h, +72h after the last level, at most 3, silent, only while the user has no
MAINNET API key.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

import config
from bot import keyboards as kb
from database import db

log = logging.getLogger(__name__)

REMIND_AFTER = (3600, 86400, 3 * 86400)
TICK_S = 600


def _money(v: float, sign: bool = False) -> str:
    s = f"${abs(v):,.2f}"
    if sign:
        return ("+" if v >= 0 else "−") + s
    return ("−" if v < 0 else "") + s


async def demo_stats(user_id: int, since: float = 0) -> dict:
    row = await db.fetchone(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins, "
        "SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) AS losses, COALESCE(SUM(pnl), 0) AS pnl, "
        "COALESCE(MIN(pnl), 0) AS worst FROM trades "
        "WHERE user_id = ? AND mode = ? AND status = 'closed' AND closed_at >= ?",
        (user_id, config.MODE_DEMO, since))
    row = row or {}
    return {k: (row.get(k) or 0) for k in ("n", "wins", "losses", "pnl", "worst")}


async def has_real_account(user_id: int) -> bool:
    try:
        return bool(await db.get_api_keys(user_id, config.MODE_MAINNET))
    except Exception:  # noqa: BLE001
        return False


def tiers_block() -> str:
    rows = "\n".join(f"{lv.tier} · от ${lv.min_deposit:,.0f} · +{lv.tier_bonus} Orbis" for lv in config.LEVELS)
    return f"<blockquote>{rows}</blockquote>"


def welcome_text(user: dict) -> str:
    return (
        "◼ <b>BLACKBOX</b>\n<i>Записывает всё. Не врёт никогда.</i>\n\n"
        "Бот сам сканирует рынок Bybit и открывает сделки со стоп-лоссом на бирже. "
        "Начни с разминки на демо-счёте: котировки реальные, деньги виртуальные.\n\n"
        f"<blockquote>5 уровней разминки · по 3–5 циклов\n"
        f"1 Orbis = 1 цикл · у тебя {config.units(user['mints'])}\n"
        f"Демо-баланс {_money(user['demo_balance'])}\n"
        "Каждая сделка, в плюс и в минус, остаётся в журнале</blockquote>\n\n"
        "<i>Торговля с плечом рискованна, прибыль не гарантируется.</i>"
    )


async def returning_text(user: dict, first_name: str, balance: float) -> str:
    passed = int(user.get("demo_progress") or 0)
    total = len(config.LEVELS)
    track = "✓" * passed + "○" * (total - passed)
    if passed < total:
        nxt = config.get_level(passed + 1)
        tail = f"Следующий шаг: уровень {nxt.id}, {nxt.name}."
    else:
        tail = "Разминка пройдена. Можно продолжать на демо или подключить свой счёт Bybit."
    return (f"<b>С возвращением, {first_name}.</b>\n\n"
            f"<blockquote>Разминка {track} · {passed}/{total}\n"
            f"Orbis {user['mints']} · демо {_money(balance)}</blockquote>\n\n{tail}")


def finale_extra() -> str:
    return ("\n\n<b>Все 5 уровней пройдены.</b> Ты видел, как бот работает на реальных котировках: "
            "и прибыльные циклы, и стопы. Для реального счёта есть награда.")


async def reward_text(user_id: int) -> str:
    s = await demo_stats(user_id)
    journal = (f"Твоя разминка: {s['n']} сделок, {s['wins']} в плюс, {s['losses']} в минус, "
               f"итог {_money(s['pnl'], True)} на виртуальных деньгах."
               if s["n"] else "Журнал разминки пока пуст.")
    return (
        "<b>Награда за разминку</b>\n\n"
        f"{journal} Это запись прошлого, а не обещание будущей прибыли.\n\n"
        "Бонус Orbis начисляется один раз, когда баланс твоего счёта Bybit впервые достигает уровня:\n"
        f"{tiers_block()}\n\n"
        "<b>Три шага до реальной торговли</b>\n"
        "1. Счёт на Bybit, если его ещё нет.\n"
        "2. API-ключ без права вывода. Бот проверяет это при сохранении.\n"
        "3. Пополнение от $20 на свой счёт. Деньги остаются у тебя, бот их не хранит.\n\n"
        f"<i>Защита: риск 0,5–1% на сделку, дневной стоп −{config.DAILY_LOSS_LIMIT_PCT:g}%, "
        f"kill switch при просадке −{config.KILL_SWITCH_PCT:g}%. Убытки возможны.</i>"
    )


async def reminder_text(user_id: int, n: int) -> str:
    if n == 0:
        return ("Демо-разминка пройдена, бонус за подключение ждёт.\n\n"
                f"Начать можно с $20 на своём счёте Bybit: это уровень BEGINNER и +{config.LEVELS[0].tier_bonus} Orbis. "
                "Ключ создаётся без права вывода, средства не покидают твой счёт.")
    if n == 1:
        s = await demo_stats(user_id)
        worst = f" Самая неудачная сделка: {_money(s['worst'], True)}." if s["n"] and s["worst"] < 0 else ""
        return ("Частый вопрос перед подключением: что будет, если бот уйдёт в минус?\n\n"
                f"<blockquote>Риск на сделку 0,5–1% депозита\nСтоп-лосс стоит на бирже\n"
                f"Дневной стоп −{config.DAILY_LOSS_LIMIT_PCT:g}%\n"
                f"Kill switch −{config.KILL_SWITCH_PCT:g}% от пика</blockquote>\n\n"
                f"Убытки бывают, но их размер ограничен заранее.{worst}")
    return ("Последнее напоминание, дальше молчим.\n\n"
            "Демо остаётся бесплатным: можно продолжать разминку сколько угодно. "
            "Если решишь торговать на своём счёте, кнопка ниже.")


async def start(user_id: int) -> None:
    """Called when all 5 demo levels are passed."""
    user = await db.get_user(user_id)
    if not user or (user.get("settings") or {}).get("funnel"):
        return
    await db.update_settings(user_id, funnel={"at": time.time(), "n": 0})


async def stop(user_id: int) -> None:
    await db.update_settings(user_id, funnel_off=True)


async def tick(bot: Bot) -> int:
    rows = await db.fetchall(
        "SELECT id, chat_id, settings FROM users WHERE id > 0 AND chat_id IS NOT NULL "
        "AND settings LIKE '%\"funnel\"%'")
    sent = 0
    now = time.time()
    for r in rows:
        st = json.loads(r.get("settings") or "{}")
        f = st.get("funnel") or {}
        n = int(f.get("n") or 0)
        if st.get("funnel_off") or n >= len(REMIND_AFTER) or now - float(f.get("at") or now) < REMIND_AFTER[n]:
            continue
        if await has_real_account(r["id"]):
            await db.update_settings(r["id"], funnel={**f, "n": len(REMIND_AFTER)})
            continue
        await db.update_settings(r["id"], funnel={**f, "n": n + 1})
        try:
            await bot.send_message(r["chat_id"], await reminder_text(r["id"], n), reply_markup=kb.funnel_remind(),
                                   disable_notification=True)
            sent += 1
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            log.info("funnel reminder to %s failed: %s", r["id"], exc)
    return sent


async def scheduler(bot: Bot) -> None:
    while True:
        try:
            await tick(bot)
        except Exception:  # noqa: BLE001 — scheduler must not die
            log.exception("funnel tick failed")
        await asyncio.sleep(TICK_S)
