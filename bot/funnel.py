"""Warm-up funnel delivery: gathers facts, picks the step (services/funnel.py), sends it.

Tone follows the brand ("Записывает всё. Не врёт никогда."): progress, gifts and clear next
steps — no invented social proof and no promises of profit.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

import config
from bot import keyboards as kb
from bot.keyboards import PRIMARY, SUCCESS, btn
from bot.ui import pe
from database import db
from services import funnel

log = logging.getLogger(__name__)
router = Router(name="funnel")

U = config.units


def _kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows] + [
        [btn("Не напоминать", "bell", callback_data="funnel:off")]])


def _start_btn(text: str = "Запустить автотрейд DEMO"):
    return btn(text, "rocket", SUCCESS, callback_data="auto:start")


def _deposit_btn(text: str = "Пополнить счёт"):
    return kb._webapp_btn(text, "wallet", "deposit", icon="card", style=SUCCESS)


def render(step: str, user: dict, facts: funnel.Facts) -> tuple[str, InlineKeyboardMarkup]:
    total = len(config.LEVELS)
    bar = funnel.progress_bar(facts.demo_progress, total)
    gift = U(config.FIRST_DEPOSIT_BONUS)
    first_tier = f"${config.LEVELS[0].min_deposit:,.0f}"
    name = (user.get("first_name") or "").strip()
    hi = f", {name}" if name else ""
    if step == "start_demo":
        return (f"{pe('demo')} <b>Демо-счёт $10 000 уже ждёт тебя{hi}</b>\n\n"
                "Один тап — и бот сам просканирует 15 пар Bybit, найдёт сетап и откроет сделку "
                "с тейк-профитом и стоп-лоссом. Деньги виртуальные, котировки — настоящие.\n\n"
                f"<blockquote>{config.UNIT_EMOJI} На счету: <b>{U(user['mints'])}</b> — 1 Orbis = 1 цикл\n"
                f"{pe('trophy')} Уровни: {bar} 0/{total}</blockquote>\n\n"
                "Жми", _kb([_start_btn()]))
    if step == "start_demo_24h":
        return (f"{pe('clock')} <b>Твои Orbis всё ещё не потрачены</b>\n\n"
                f"У тебя <b>{U(user['mints'])}</b> и $10 000 на демо. Пройди первый уровень — "
                "это 3 цикла и пара минут, а каждая сделка запишется в журнал: видно всё, "
                "и прибыльные, и убыточные.\n\n"
                f"{pe('wheel')} Кстати, Колесо Фортуны раз в сутки даёт бонусные Orbis.",
                _kb([_start_btn("Пройти уровень 1")], [btn("Колесо Фортуны", "wheel", callback_data="wheel")]))
    if step == "next_level":
        nxt = config.get_level(facts.demo_progress + 1)
        return (f"{pe('target')} <b>Уровень {nxt.id} из {total}: {nxt.title}</b>\n\n"
                f"{nxt.tagline}\n\n"
                f"<blockquote>{pe('trophy')} Прогресс: {bar} {facts.demo_progress}/{total}\n"
                f"{config.UNIT_EMOJI} На счету: <b>{U(user['mints'])}</b></blockquote>\n\n"
                "Продолжим с того места, где остановился?",
                _kb([_start_btn(f"Пройти уровень {nxt.id}")]))
    if step == "go_real":
        return (f"{pe('trophy')} <b>Пройдено уровней: {facts.demo_progress} из {total}</b>\n{bar}\n\n"
                "Ты уже видел, как бот работает на демо. Когда будешь готов — подключи свой счёт Bybit: "
                "бот торгует по API-ключу <b>без права вывода</b>, деньги остаются у тебя.\n\n"
                f"<blockquote>{pe('gift')} <b>+{gift}</b> к первому депозиту от {first_tier}\n"
                f"{pe('lock')} Вывод и контроль — только у тебя\n"
                f"{pe('shield')} Риск 0,5–1% на сделку, биржевые стопы</blockquote>\n\n"
                "⚠️ <i>Торговля с плечом рискованна, прибыль не гарантируется.</i>",
                _kb([_deposit_btn("Подключить Bybit и пополнить")], [_start_btn("Ещё уровень на демо")]))
    if step == "demo_complete":
        demo = float(user["demo_balance"])
        diff = demo - config.DEMO_START_BALANCE
        sign = "+" if diff >= 0 else "−"
        return (f"{pe('party')} <b>ПОЗДРАВЛЯЮ!</b>\n\n"
                f"Ты прошёл <b>все {total} уровней</b> демо — весь плейбук BinoDex App\n\n"
                f"<blockquote>{pe('balance')} Демо-баланс: $10,000 → <b>${demo:,.2f}</b> ({sign}${abs(diff):,.2f})\n"
                f"{config.UNIT_EMOJI} На счету: <b>{U(user['mints'])}</b>\n"
                f"{pe('gift')} <b>+{gift}</b> ждут твой первый депозит</blockquote>\n\n"
                "Без хайпа — ты сам видел каждую сделку. Следующий шаг — твой счёт Bybit.\n\n"
                "<b>Забрать бонус — 3 шага:</b>\n"
                "1️⃣ Подключи API-ключ Bybit (без права вывода)\n"
                "2️⃣ Получи личный адрес депозита USDT\n"
                f"3️⃣ Пополни от {first_tier} — бонус придёт автоматически",
                _kb([_deposit_btn("Забрать бонус")], [btn("FAQ", "faq", callback_data="faq")]))
    if step == "deposit_step":
        return (f"{pe('clock')} <b>Остался один шаг — пополнение</b>\n\n"
                f"API-ключ подключён ✅. Пополни счёт Bybit от {first_tier} — бот откроет уровень "
                f"BEGINNER, а ты получишь <b>+{gift}</b> к первому депозиту.\n\n"
                f"<blockquote>{pe('card')} Выбери сеть (TRC20, BEP20, TON, Arbitrum) — бот покажет личный адрес и QR.\n"
                f"{pe('withdraw')} После зачисления нажми «Зачислить на торговый счёт».</blockquote>",
                _kb([btn("Получить адрес депозита", "bank", SUCCESS, callback_data="deposit:addr")],
                    [kb._webapp_btn("Открыть платформу", "wallet", "deposit", icon="platform", style=PRIMARY)]))
    if step == "first_real_trade":
        return (f"{pe('rocket')} <b>Счёт пополнен — можно стартовать</b>\n\n"
                f"На MAINNET: <b>${facts.real_balance:,.2f}</b>. Переключи счёт на MAINNET и запусти первую "
                "сессию: реальные ордера на Bybit с биржевыми TP/SL.\n\n"
                "⚠️ <i>Начни с уровня 1 — минимальный риск на сделку.</i>",
                _kb([btn("Переключить на MAINNET", "live", SUCCESS, callback_data="mode:mainnet")],
                    [btn("Мой аккаунт", "user", callback_data="account")]))
    raise ValueError(step)


def first_deposit_text(balance: float) -> tuple[str, InlineKeyboardMarkup]:
    return (f"{pe('gift')} <b>Первый депозит получен!</b>\n\n"
            f"<blockquote>{pe('balance')} На MAINNET: <b>${balance:,.2f}</b>\n"
            f"{config.UNIT_EMOJI} Бонус: <b>+{U(config.FIRST_DEPOSIT_BONUS)}</b> уже на счету</blockquote>\n\n"
            "Переключи счёт на MAINNET и запусти первую сессию",
            InlineKeyboardMarkup(inline_keyboard=[
                [btn("Переключить на MAINNET", "live", SUCCESS, callback_data="mode:mainnet")],
                [kb._back()]]))


# ------------------------------------------------------------------ facts
def _local_hour(user: dict, now: float) -> int:
    tz = user.get("timezone") or "UTC"
    if tz == "UTC":
        tz = config.FUNNEL_TZ
    try:
        return datetime.fromtimestamp(now, ZoneInfo(tz)).hour
    except Exception:  # noqa: BLE001 — unknown tz name
        return datetime.fromtimestamp(now, ZoneInfo(config.FUNNEL_TZ)).hour


async def gather(user: dict, now: float) -> funnel.Facts:
    rows = await db.fetchall(
        "SELECT mode, COUNT(*) AS n, MAX(COALESCE(finished_at, created_at)) AS last, "
        "SUM(status = 'running') AS running FROM sessions WHERE user_id = ? GROUP BY mode", (user["id"],))
    by_mode = {r["mode"]: r for r in rows}
    demo = by_mode.get(config.MODE_DEMO, {})
    real = by_mode.get(config.MODE_MAINNET, {})
    last = max([float(r["last"] or 0) for r in rows] or [0.0]) or float(user["created_at"])
    keys = await db.api_key_status(user["id"])
    api = keys.get(config.MODE_MAINNET)
    st = user.get("settings") or {}
    sent_at = float(st.get("funnel_last") or 0)
    return funnel.Facts(
        age_s=now - float(user["created_at"]),
        demo_sessions=int(demo.get("n") or 0),
        real_sessions=int(real.get("n") or 0),
        demo_progress=int(user["demo_progress"]),
        has_real_api=bool(api),
        api_age_s=(now - float(api["created_at"])) if api else 0.0,
        real_balance=float((user.get("real_balance") or {}).get(config.MODE_MAINNET, 0) or 0),
        idle_s=now - last,
        running=any(int(r["running"] or 0) for r in rows),
        sent=set(st.get("funnel_sent") or []),
        since_last_sent_s=(now - sent_at) if sent_at else 1e12,
        opted_out=bool(st.get("funnel_off")),
    )


async def _mark_sent(user: dict, step: str, now: float) -> None:
    sent = list((user.get("settings") or {}).get("funnel_sent") or [])
    if step not in sent:
        sent.append(step)
    await db.update_settings(user["id"], funnel_sent=sent, funnel_last=now)


async def tick(bot: Bot, now: float | None = None) -> int:
    """One pass over candidates. Returns how many reminders were sent."""
    now = now or time.time()
    users = await db.fetchall(
        "SELECT id FROM users WHERE is_system = 0 AND chat_id IS NOT NULL AND created_at > ?",
        (now - 30 * 24 * 3600,))
    sent = 0
    for row in users:
        user = await db.get_user(row["id"])
        if not user:
            continue
        try:
            facts = await gather(user, now)
            step = funnel.next_step(facts, _local_hour(user, now))
            if not step:
                continue
            text, markup = render(step, user, facts)
            await _mark_sent(user, step, now)  # before sending: never repeat on a crash/retry
            await bot.send_message(user["chat_id"], text, reply_markup=markup)
            sent += 1
        except TelegramForbiddenError:
            await db.update_settings(user["id"], funnel_off=True)  # user blocked the bot
        except TelegramBadRequest as exc:
            log.info("funnel send to %s failed: %s", user["id"], exc)
        except Exception:  # noqa: BLE001 — one bad user must not stop the loop
            log.exception("funnel tick failed for %s", user["id"])
        await asyncio.sleep(0.05)  # stay far below Telegram's 30 msg/s
    return sent


async def run_forever(bot: Bot) -> None:
    if not config.FUNNEL_ENABLED:
        await asyncio.Event().wait()  # idle forever: run.py treats a finished task as a stop
    await asyncio.sleep(60)
    while True:
        try:
            await tick(bot)
        except Exception:  # noqa: BLE001
            log.exception("funnel loop failed")
        await asyncio.sleep(config.FUNNEL_TICK_S)


def make_first_deposit_hook(bot: Bot):
    async def hook(user_id: int, balance: float) -> None:
        user = await db.get_user(user_id)
        if not user or not user.get("chat_id"):
            return
        text, markup = first_deposit_text(balance)
        try:
            await bot.send_message(user["chat_id"], text, reply_markup=markup)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            log.info("first deposit message to %s failed: %s", user_id, exc)
    return hook


@router.callback_query(F.data == "funnel:off")
async def cb_funnel_off(cb: CallbackQuery) -> None:
    await db.update_settings(cb.from_user.id, funnel_off=True)
    await cb.answer("Готово — напоминаний больше не будет.", show_alert=True)
    if cb.message:
        try:
            await cb.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
