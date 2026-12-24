"""Telegram bot: commands, pinned progress, Fortune Wheel, live autotrade sessions, FAQ, support relay."""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    MenuButtonWebApp,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

import config
from bot import keyboards as kb
from bot import ui
from bot.ui import pe
from database import db
from features import integration
from services import autotrader as at
from services import chart_generator as charts
from services import market_data as md
from services.market_data import Signal, market

log = logging.getLogger(__name__)
router = Router(name="main")

_bot: Bot | None = None
_bot_username: str = ""
_pin_tasks: dict[int, asyncio.Task] = {}
# Extension point: callables (signal, plan_dict) -> extra HTML appended to the signal card.
signal_card_extras: list = []

e = html.escape


def money(v: float, sign: bool = False) -> str:
    s = f"${abs(v):,.2f}"
    if sign:
        return ("+" if v >= 0 else "-") + s
    return s if v >= 0 else "-" + s


def mode_label(user: dict) -> str:
    return config.MODE_LABELS[user["mode"]]


# ---------------------------------------------------------------- setup
async def setup(bot: Bot) -> None:
    """Register engine hooks and remember the bot instance."""
    global _bot, _bot_username
    _bot = bot
    me = await bot.get_me()
    _bot_username = me.username or ""
    at.on_trade_closed = _on_trade_closed
    at.on_balance_changed = schedule_pin_update
    at.on_risk_alert = _on_risk_alert
    if kb.webapp_enabled():
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Платформа",
                                                                        web_app=WebAppInfo(url=kb.webapp_url())))
        except TelegramBadRequest as exc:
            log.warning("Cannot set menu button: %s", exc)
    else:
        log.warning("WEBAPP_URL is not https — Mini App buttons are disabled (Telegram requires https).")


def bot_username() -> str:
    return _bot_username


# -------------------------------------------------------- quiet mode (#11)
def make_notification_sender(bot: Bot):
    """send(user_id, text, silent) для тихого режима и планировщика дайджеста."""
    async def send(user_id: int, text: str, silent: bool) -> None:
        user = await db.get_user(user_id)
        if not user or not user.get("chat_id"):
            return
        try:
            await bot.send_message(user["chat_id"], text, disable_notification=silent,
                                   disable_web_page_preview=True)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            log.info("notification send failed for %s: %s", user_id, exc)
    return send


def _quiet_markup(buttons: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=label, callback_data=data) for label, data in row] for row in buttons]
    rows.append([InlineKeyboardButton(text="◀️ Главное меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("quiet"))
async def cmd_quiet(message: Message) -> None:
    user = await ensure_user(message)
    from features.quiet_mode import service as quiet
    conn = integration._feature_conn()
    try:
        prefs = quiet.store.get_prefs(conn, user["id"])
        text, buttons = quiet.quiet_menu(prefs)
    finally:
        conn.close()
    await message.answer(text, reply_markup=_quiet_markup(buttons))


@router.callback_query(F.data.startswith("quiet:"))
async def cb_quiet(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    from features.quiet_mode import service as quiet
    conn = integration._feature_conn()
    try:
        try:
            quiet.handle_quiet_callback(conn, user["id"], cb.data)
        except ValueError:
            await cb.answer()
            return
        prefs = quiet.store.get_prefs(conn, user["id"])
        text, buttons = quiet.quiet_menu(prefs)
    finally:
        conn.close()
    await cb.answer("Сохранено")
    await safe_edit(cb, text, _quiet_markup(buttons))


# ------------------------------------------------------------ pinned message
async def update_pin(user_id: int) -> None:
    if not _bot:
        return
    user = await db.get_user(user_id)
    if not user or not user.get("chat_id"):
        return
    text = await at.progress_line(user)
    if user.get("pinned_msg_id"):
        try:
            await _bot.edit_message_text(text=text, chat_id=user["chat_id"], message_id=user["pinned_msg_id"])
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
            log.info("pin edit failed (%s), re-creating", exc)
    try:
        msg = await _bot.send_message(user["chat_id"], text, disable_notification=True)
        await _bot.pin_chat_message(user["chat_id"], msg.message_id, disable_notification=True)
        await db.update_user(user_id, pinned_msg_id=msg.message_id)
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        log.info("cannot pin for %s: %s", user_id, exc)


async def schedule_pin_update(user_id: int) -> None:
    """Debounced pinned-message refresh (several balance changes -> one edit)."""
    if user_id <= 0:
        return
    old = _pin_tasks.get(user_id)
    if old and not old.done():
        return

    async def later():
        await asyncio.sleep(1.5)
        await update_pin(user_id)
    _pin_tasks[user_id] = asyncio.create_task(later())


# ----------------------------------------------------------------- errors
ERROR_TEXT = "Что-то пошло не так. Попробуйте ещё раз через минуту — ваши сделки и баланс не затронуты."


async def on_error(event: ErrorEvent) -> bool:
    """Dispatcher-wide error handler: log the failure and always answer the user.

    Without it an exception inside a callback handler leaves the button spinning until Telegram's
    timeout and a command simply gets no reply. TradeError messages are user-facing by design and
    are shown as-is; anything else gets a generic text (internal details stay in the log)."""
    exc = event.exception
    upd = event.update
    if isinstance(exc, at.TradeError):
        text = str(exc) or ERROR_TEXT
        log.info("handler TradeError on update %s: %s", upd.update_id, exc)
    else:
        text = ERROR_TEXT
        log.error("unhandled error on update %s", upd.update_id, exc_info=exc)
    cb = upd.callback_query
    try:
        if cb:
            try:
                await cb.answer(text[:200], show_alert=True)
            except TelegramBadRequest:
                # the handler already answered the callback (or it expired): reply in the chat
                if cb.message:
                    await cb.message.answer(html.escape(text))
        elif upd.message:
            await upd.message.answer(html.escape(text))
    except Exception:  # noqa: BLE001 — the error handler itself must never raise
        log.exception("failed to report error to user for update %s", upd.update_id)
    return True


# ----------------------------------------------------------------- texts
WELCOME = (
    "◼ <b>BinoDex App</b>\n<i>Записывает всё. Не врёт никогда.</i>\n\n"
    "Бот сам сканирует рынок Bybit и открывает сделки со стоп-лоссом на бирже. "
    "Начни с разминки на демо-счёте: котировки реальные, деньги виртуальные.\n\n"
    "<blockquote>5 уровней разминки · по 3–5 циклов\n"
    "1 Orbis = 1 цикл · у тебя {units}\n"
    "Демо-баланс {balance}\n"
    "+{ref} Orbis за друга · "
    f"+{config.FIRST_DEPOSIT_BONUS} Orbis к первому депозиту\n"
    "Каждая сделка, в плюс и в минус, остаётся в журнале</blockquote>\n\n"
    "<i>Торговля с плечом рискованна, прибыль не гарантируется.</i>\n\n"
    "Запускаем уровень {level}."
)

FAQ: list[tuple[str, str]] = [
    ("🔹 Что такое Orbis?",
     "Orbis — внутренняя единица BinoDex App. <b>1 Orbis = 1 цикл автотрейда</b> (скан рынка + одна сделка "
     "с TP/SL). Нет сетапа — Orbis возвращается. Копирование одной сделки трейдера тоже стоит 1 Orbis.\n\n"
     f"Где взять: регистрация — {config.MINTS_ON_REGISTER}, Колесо Фортуны — раз в сутки, "
     f"друг по ссылке — +{config.REFERRAL_JOIN_BONUS}, друг подключил реальный счёт — "
     f"+{config.REFERRAL_FUNDED_BONUS}, первый депозит на MAINNET — +{config.FIRST_DEPOSIT_BONUS}, "
     f"{config.STREAK_SESSIONS} прибыльные сессии подряд — "
     f"+{config.STREAK_BONUS}, пакеты за Telegram Stars.\n\nOrbis — не деньги и не криптовалюта: их нельзя вывести, продать или обменять."),
    ("🎮 Чем отличаются DEMO, TESTNET и MAINNET?",
     "<b>DEMO</b> — виртуальные $10,000, реальные котировки Bybit, сделки симулируются (с учётом комиссии).\n"
     "<b>BYBIT TESTNET</b> — твой тестовый счёт testnet.bybit.com, настоящие ордера с тестовыми деньгами.\n"
     "<b>BYBIT MAINNET</b> — твой реальный счёт Bybit. Ордера USDT-перпетуалов с биржевыми TakeProfit и StopLoss."),
    ("🔐 Это безопасно? Где хранятся деньги?",
     "Бот <b>некастодиальный</b>: у него нет кошельков, деньги всегда на твоём счёте Bybit.\n"
     "API-ключи шифруются (Fernet/AES) и используются только для торговли. Создавай ключ "
     "<b>без права Withdraw</b> — бот проверяет это при сохранении и предупреждает, если вывод разрешён."),
    ("🏆 Как работают уровни?",
     "Каждый уровень — риск-профиль: % депозита, который теряется при срабатывании стопа, плечо и цель.\n"
     + "\n".join(f"{lv.id}. {lv.name} {lv.emoji}: риск {lv.risk_pct:g}%, плечо до {lv.leverage}x, "
                 f"цель от +{lv.tp_pct:g}%, {lv.cycles} цикла" for lv in config.LEVELS)
     + "\n\nСтоп ставится на 1,5 ATR (часовой), тейк — не ближе 2R. На +1R стоп переносится в безубыток."
     + "\n\nНа DEMO уровни открываются по очереди после завершения сессии на предыдущем. "
       "На MAINNET — по балансу счёта (от $20, $100, $400, $1000, $2500)."),
    ("📉 Есть ли Мартингейл / догоны?",
     "Нет. Мартингейл — главный путь к полному сливу депозита. Каждая сделка рискует 0,5–1% депозита "
     "и защищена биржевым стоп-лоссом, объём после убытка <b>не увеличивается</b>.\n\n"
     "Вместо догонов — <b>пирамидинг</b> (опция, по умолчанию выключен): добавление к позиции только когда "
     "она в профите и стоп уже в безубытке, так что общий риск не растёт.\n\n"
     "Защита депозита:\n"
     f"• дневной стоп −{config.DAILY_LOSS_LIMIT_PCT:g}% — пауза до следующего дня\n"
     f"• просадка −{config.DRAWDOWN_HALVE_PCT:g}% от пика — риск на сделку уменьшается вдвое\n"
     f"• просадка −{config.KILL_SWITCH_PCT:g}% от пика — kill switch, торговля останавливается\n"
     f"• общий открытый риск не больше {config.MAX_OPEN_RISK_PCT:g}%, коррелированные пары считаются одной ставкой\n"
     f"• при экстремальной волатильности (ATR выше {config.ATR_PERCENTILE_LIMIT:g} перцентиля) входов нет\n\n"
     "Реалистичные ожидания: даже с этими правилами просадки 8–15% возможны. Гарантий прибыли нет."),
    ("🔑 Как подключить Bybit?",
     "1. Bybit → Профиль → API → Создать новый ключ → «Системный».\n"
     "2. Права: Единый торговый аккаунт — Чтение и запись (Contract / Orders / Positions) + группа "
     "<b>Wallet</b> (нужна для адреса депозита и перевода Funding→Unified).\n"
     "3. <b>Не ставь</b> галочку Withdraw (Вывод средств).\n"
     "4. Открой «Пополнить / API» в Mini App, вставь ключ и секрет, нажми «Проверить и сохранить»."),
    ("💳 Как пополнить счёт?",
     "Пополнение идёт напрямую на <b>твой</b> счёт Bybit. В Mini App или в боте выбери сеть (TRC20, BEP20, "
     "TON, Arbitrum) — платформа запросит твой личный адрес депозита USDT с Bybit и покажет QR-код.\n\n"
     "Важно: перевод по сети приходит в кошелёк <b>Funding</b> на Bybit. После зачисления нажми "
     "«💸 Зачислить на торговый счёт» — средства перейдут в <b>Unified Trading</b>, откуда торгует бот "
     "(для этого у ключа должна быть включена группа прав <b>Wallet</b>, без Withdraw)."),
    ("👥 Как работает копитрейдинг?",
     "Во вкладке «Копитрейдинг» — рейтинг стратегий и трейдеров с публичным профилем. Статистика "
     "считается по реальным закрытым сделкам. Нажми «Копировать» — новые сделки трейдера будут "
     "повторяться на твоём активном счёте с твоим риск-профилем (1 Orbis за сделку)."),
    ("⚠️ Риски",
     "Торговля криптовалютой с плечом связана с высоким риском. Прошлые результаты, в том числе на "
     "демо-счёте, не гарантируют прибыль. Торгуй только теми средствами, потерю которых готов принять."),
]


# ------------------------------------------------------------------ helpers
async def ensure_user(message_or_cb) -> dict:
    u = message_or_cb.from_user
    user, _ = await db.create_user(u.id, u.username, u.first_name)
    chat_id = message_or_cb.chat.id if isinstance(message_or_cb, Message) else (
        message_or_cb.message.chat.id if message_or_cb.message else u.id)
    if user.get("chat_id") != chat_id:
        await db.update_user(u.id, chat_id=chat_id)
        user["chat_id"] = chat_id
    return user


async def safe_edit(cb: CallbackQuery, text: str, markup=None) -> None:
    """Edit the callback's text message in place; under a photo (welcome banner, profit card, QR)
    send the screen as a new message so the picture and its result stay in the chat."""
    await show(cb, text, markup)


async def main_menu_view(user: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Dashboard: account, strategy, Orbis, DEMO progress and the one next step that matters."""
    unlocked = await at.unlocked_levels(user)
    lv = config.get_level(min(user["level"], unlocked))
    bal = await at.get_balance(user)
    keys = await db.api_key_status(user["id"])
    real = float((user.get("real_balance") or {}).get(config.MODE_MAINNET, 0) or 0)
    total = len(config.LEVELS)
    progress = int(user.get("demo_progress") or 0)
    step = ui.next_step(demo_progress=progress, mints=int(user["mints"]),
                        has_real_api=config.MODE_MAINNET in keys, real_balance=real, mode=user["mode"])
    # DESIGN-SPEC §6: parameters in a quote, one per line, emoji only as an indicator.
    text = (f"{pe('home')} <b>Главное меню</b>\n\n"
            f"<blockquote>Счёт: <b>{mode_label(user)}</b> · <b>{money(bal)}</b>\n"
            f"Стратегия: <b>{lv.name}</b> · экспирация {user['expiration']}\n"
            f"{config.UNIT_TITLE}: <b>{user['mints']}</b> {config.UNIT_EMOJI} · {user['mints']} циклов\n"
            f"Разминка DEMO: {ui.bar(progress, total)} {progress}/{total}</blockquote>\n\n"
            f"<b>Следующий шаг:</b> {step.text}")
    return text, kb.main_menu(user["mode"], step)


async def send_main_menu(target: Message, user: dict) -> None:
    text, markup = await main_menu_view(user)
    await target.answer(text, reply_markup=markup)


async def show(cb: CallbackQuery, text: str, markup=None) -> Message | None:
    """Navigate inside one message. Result cards (photos: profit card, QR, banners) are kept and the
    screen is sent below them instead of overwriting the picture."""
    msg = cb.message
    if msg and not (msg.photo or msg.animation or msg.document):
        try:
            return await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return msg if isinstance(msg, Message) else None
    if msg:
        return await msg.answer(text, reply_markup=markup, disable_web_page_preview=True)
    return None


# ------------------------------------------------------------------ /start
@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    u = message.from_user
    ref = None
    if command.args and command.args.startswith("ref_"):
        try:
            ref = int(command.args[4:])
        except ValueError:
            ref = None
    user, created = await db.create_user(u.id, u.username, u.first_name, ref)
    await db.update_user(u.id, chat_id=message.chat.id)
    user["chat_id"] = message.chat.id

    if created:
        lv = config.LEVELS[0]
        welcome = WELCOME.format(units=config.units(user["mints"]), ref=config.REFERRAL_JOIN_BONUS,
                                 balance=money(user["demo_balance"]), level=1)
        try:
            banner = await asyncio.to_thread(charts.level_banner, lv, 0, user["expiration"], mode_label(user))
            await message.answer_photo(BufferedInputFile(banner, "level1.png"), caption=welcome,
                                       reply_markup=kb.main_menu(user["mode"]))
        except Exception:  # noqa: BLE001 — the welcome must arrive even if the banner can't be drawn
            log.exception("welcome banner failed")
            await message.answer(welcome, reply_markup=kb.main_menu(user["mode"]))
    else:
        await message.answer(
            f"<b>С возвращением, {e(u.first_name or 'трейдер')}.</b>\n\n"
            f"<blockquote>{config.units(user['mints'])} · {money(await at.get_balance(user))} · "
            f"{mode_label(user)}</blockquote>",
            reply_markup=kb.main_menu(user["mode"]),
        )
    await message.answer(f"{pe('platform')} Меню всегда под рукой — кнопки внизу экрана 👇",
                         reply_markup=kb.reply_menu(user["mode"]))
    await update_pin(u.id)


@router.message(Command("menu"))
@router.message(F.text.in_(kb.reply_texts("menu")))
async def cmd_menu(message: Message) -> None:
    user = await ensure_user(message)
    await send_main_menu(message, user)


@router.callback_query(F.data == "menu:main")
async def cb_menu(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    await cb.answer()
    text, markup = await main_menu_view(user)
    await show(cb, text, markup)


@router.callback_query(F.data == "menu:webapp_off")
async def cb_webapp_off(cb: CallbackQuery) -> None:
    await cb.answer("Платформа временно недоступна — все действия можно сделать прямо в боте.", show_alert=True)


# ------------------------------------------------------------------ account
async def account_text(user: dict, refresh: bool = False) -> str:
    demo = float(user["demo_balance"])
    acct_icon = "demo" if user["mode"] == config.MODE_DEMO else "live"
    lines = [
        f"{pe('account')} <b>Мой аккаунт</b>\n",
        f"{pe('user')} Логин: {e('@' + user['username']) if user.get('username') else e(user.get('first_name') or '—')}",
        f"{pe('id')} UID: <code>{user['id']}</code>",
        f"{pe(acct_icon)} Активный счёт: <b>{mode_label(user)}</b>\n",
        f"{pe('balance')} Демо баланс: <b>{money(demo)}</b>",
    ]
    keys = await db.api_key_status(user["id"])
    for mode in (config.MODE_TESTNET, config.MODE_MAINNET):
        if mode in keys:
            bal = await at.get_balance(user, mode, refresh=refresh)
            lines.append(f"{pe('bank')} Bybit {config.MODE_LABELS[mode]}: <b>{bal:,.2f} USDT</b>")
        else:
            lines.append(f"{pe('bank')} Bybit {config.MODE_LABELS[mode]}: не подключён")
    stats = await db.user_stats(user["id"])
    lines += [
        f"\n{pe('coin')} Доступно: <b>{config.units(user['mints'])}</b>",
        f"{pe('stats')} Сделок: {stats['trades']} · винрейт {stats['winrate']}% · PnL {money(stats['pnl'], True)}",
        f"{pe('strategy')} Стратегия: {config.get_level(user['level']).title} · {pe('exp')} экспирация {user['expiration']}",
        f"{pe('friends')} Приглашено друзей: {await db.count_referrals(user['id'])}",
    ]
    return "\n".join(lines)


@router.message(F.text.in_(kb.reply_texts("account")))
@router.message(Command("account"))
async def msg_account(message: Message) -> None:
    user = await ensure_user(message)
    await message.answer(await account_text(user), reply_markup=kb.account_kb(user["mode"]))


@router.callback_query(F.data.in_({"account", "account:refresh"}))
async def cb_account(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    refresh = cb.data == "account:refresh"
    await cb.answer("Баланс обновлён" if refresh else None)
    await safe_edit(cb, await account_text(user, refresh), kb.account_kb(user["mode"]))
    if refresh:
        await schedule_pin_update(user["id"])


@router.callback_query(F.data == "modes")
async def cb_modes(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    keys = await db.api_key_status(user["id"])
    await cb.answer()
    await safe_edit(cb, f"{pe('mode')} <b>Выбор счёта</b>\n\n"
                        "• <b>DEMO</b> — виртуальные $10,000 на реальных котировках\n"
                        "• <b>TESTNET</b> — тестовый счёт Bybit по API-ключу\n"
                        "• <b>MAINNET</b> — твой реальный счёт Bybit (ключ без права вывода)\n\n"
                        f"{pe('lock')} — сначала подключи API-ключ в Mini App.",
                    kb.modes_kb(user["mode"], keys))


@router.callback_query(F.data.startswith("mode:"))
async def cb_set_mode(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    mode = cb.data.split(":", 1)[1]
    if mode not in config.MODES:
        await cb.answer()
        return
    if at.is_running(user["id"]):
        await cb.answer("Дождись окончания сессии", show_alert=True)
        return
    if mode != config.MODE_DEMO and not await db.get_api_keys(user["id"], mode):
        await cb.answer("Сначала подключи API-ключ Bybit в Mini App → «Пополнить / API»", show_alert=True)
        return
    await db.update_user(user["id"], mode=mode)
    user = await db.get_user(user["id"])
    if mode != config.MODE_DEMO:
        await at.get_balance(user, mode, refresh=True)
    await cb.answer(f"Активный счёт: {config.MODE_LABELS[mode]}")
    await safe_edit(cb, await account_text(await db.get_user(user["id"])), kb.account_kb(mode))
    await update_pin(user["id"])


# ----------------------------------------------------------------- settings
@router.callback_query(F.data == "settings")
async def cb_settings(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    unlocked = await at.unlocked_levels(user)
    lv = config.get_level(user["level"])
    await cb.answer()
    await safe_edit(cb, f"{pe('settings')} <b>Настройки автотрейдинга</b>\n\n"
                        f"{pe('strategy')} Стратегия: <b>{lv.title}</b>\n"
                        f"{pe('exp')} Экспирация: <b>{user['expiration']}</b>\n"
                        f"{pe('lang')} Язык: <b>{'🇷🇺 Русский' if user['lang'] == 'ru' else '🇬🇧 English'}</b>\n\n"
                        f"{pe('trophy')} Счёт {mode_label(user)} — разблокировано {unlocked}/{len(config.LEVELS)} стратегий.\n"
                        "Выбери раздел ниже", kb.settings_kb())


@router.callback_query(F.data == "settings:exp")
async def cb_exp(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    await cb.answer()
    await safe_edit(cb, f"{pe('exp')} <b>Экспирация цикла</b>\n\nСколько максимум держать позицию. Если за это время не "
                        "сработал TP или SL — позиция закрывается по рынку.", kb.expiration_kb(user["expiration"]))


@router.callback_query(F.data.startswith("exp:"))
async def cb_set_exp(cb: CallbackQuery) -> None:
    value = cb.data.split(":", 1)[1]
    if value in config.EXPIRATIONS:
        await db.update_user(cb.from_user.id, expiration=value)
        await cb.answer(f"Экспирация: {value}")
    await safe_edit(cb, f"{pe('exp')} <b>Экспирация цикла</b>\n\nСохранено.", kb.expiration_kb(value))


@router.callback_query(F.data == "settings:lang")
async def cb_lang(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    await cb.answer()
    await safe_edit(cb, f"{pe('lang')} <b>Язык интерфейса</b>\n\nПрименяется в Mini App. Сообщения бота — на русском.",
                    kb.lang_kb(user["lang"]))


@router.callback_query(F.data.startswith("lang:"))
async def cb_set_lang(cb: CallbackQuery) -> None:
    lang = cb.data.split(":", 1)[1]
    if lang in ("ru", "en"):
        await db.update_user(cb.from_user.id, lang=lang)
    await cb.answer("Сохранено")
    await safe_edit(cb, f"{pe('lang')} <b>Язык интерфейса</b>\n\nСохранено.", kb.lang_kb(lang))


# ------------------------------------------------------------------- levels
async def levels_text(user: dict) -> str:
    unlocked = await at.unlocked_levels(user)
    lines = [f"{pe('trophy')} <b>УРОВНИ BinoDex App</b>", "<i>5 риск-профилей автотрейдинга</i>\n"]
    for lv in config.LEVELS:
        state = "✅" if lv.id <= unlocked else "🔒"
        lines.append(
            f"<blockquote>{state} <b>{lv.id}. {lv.name}</b> {lv.emoji}\n"
            f"{pe('stats')} Риск {lv.risk_pct:g}% депозита · цель от +{lv.tp_pct:g}% · плечо до {lv.leverage}x\n"
            f"{lv.tier_emoji} MAINNET: {lv.tier} — от ${lv.min_deposit:,.0f} · бонус +{config.units(lv.tier_bonus)}</blockquote>"
        )
    if user["mode"] == config.MODE_DEMO:
        lines.append("На DEMO следующий уровень открывается после завершения сессии на текущем.")
    elif user["mode"] == config.MODE_MAINNET:
        lines.append("На MAINNET уровни открываются по балансу твоего счёта Bybit.")
    else:
        lines.append("На TESTNET открыты все уровни для тестирования.")
    lines.append(f"\nВыбранная стратегия: <b>{config.get_level(user['level']).title}</b>")
    return "\n".join(lines)


@router.callback_query(F.data == "levels")
async def cb_levels(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    await cb.answer()
    await safe_edit(cb, await levels_text(user), kb.levels_kb(user["level"], await at.unlocked_levels(user)))


@router.callback_query(F.data.startswith("level:"))
async def cb_set_level(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    level_id = int(cb.data.split(":", 1)[1])
    unlocked = await at.unlocked_levels(user)
    if level_id > unlocked:
        lv = config.get_level(level_id)
        hint = ("Пройди предыдущий уровень на DEMO" if user["mode"] == config.MODE_DEMO
                else f"Нужен баланс от ${lv.min_deposit:,.0f}")
        await cb.answer(f"🔒 {lv.name}: {hint}", show_alert=True)
        return
    await db.update_user(user["id"], level=level_id)
    user["level"] = level_id
    await cb.answer(f"Стратегия: {config.get_level(level_id).name}")
    await safe_edit(cb, await levels_text(user), kb.levels_kb(level_id, unlocked))


# -------------------------------------------------------------------- mints
@router.callback_query(F.data == "mints")
async def cb_mints(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    await cb.answer()
    text = (
        f"{pe('coin')} <b>ORBIS — оплата циклов</b>\n\n"
        "Orbis — внутренняя единица BinoDex App. Каждый потраченный Orbis — запись в журнале сделок.\n"
        "<b>1 Orbis = 1 цикл автотрейда</b> (скан 15 пар + одна сделка с TP/SL).\n\n"
        f"{pe('withdraw')} <b>Куда уходят</b>\n"
        "• 1 Orbis — один цикл автотрейда\n"
        "• 1 Orbis — одна скопированная сделка\n"
        "• нет сетапа — Orbis возвращается\n"
        f"⏸ {config.NO_UNITS_TEXT}\n\n"
        f"{pe('coin')} <b>Как пополнить</b>\n"
        f"{pe('gift')} Регистрация — {config.units(config.MINTS_ON_REGISTER)} новичку\n"
        f"{pe('wheel')} Колесо Фортуны — бонус раз в 24 часа\n"
        f"{pe('friends')} Друг по ссылке — +{config.REFERRAL_JOIN_BONUS}, подключил реальный счёт — +{config.REFERRAL_FUNDED_BONUS}\n"
        f"{pe('trophy')} Новый уровень MAINNET — бонус от +20 до +2,500\n"
        f"{pe('fire')} Серия — {config.STREAK_SESSIONS} прибыльные сессии подряд = +{config.units(config.STREAK_BONUS)}\n"
        f"{pe('star')} Пакеты за Telegram Stars\n\n"
        "— — — — — — — — —\n"
        f"{pe('wallet')} Баланс: <b>{config.units(user['mints'])}</b>\n"
        f"{pe('rocket')} Запас хода: <b>{user['mints']}</b> циклов"
    )
    await safe_edit(cb, text, kb.mints_kb())


@router.callback_query(F.data == "mints:buy")
async def cb_mints_buy(cb: CallbackQuery) -> None:
    await cb.answer()
    await safe_edit(cb, f"{pe('star')} <b>Пакеты Orbis</b>\n\nОплата через Telegram Stars. Orbis начисляются сразу после "
                        "оплаты и тратятся только на циклы автотрейда. Это не инвестиция и не гарантия прибыли.", kb.packages_kb())


@router.callback_query(F.data.startswith("buy:"))
async def cb_buy(cb: CallbackQuery, bot: Bot) -> None:
    pkg = next((p for p in config.MINT_PACKAGES if p["id"] == cb.data.split(":", 1)[1]), None)
    await cb.answer()
    if not pkg:
        return
    total = pkg["mints"] + pkg["bonus"]
    await bot.send_invoice(
        chat_id=cb.from_user.id,
        title=config.units(total),
        description=f"Пакет для {config.BRAND}: {config.units(total)} = {total} циклов автотрейда. Прибыль не гарантируется.",
        payload=f"mints:{pkg['id']}",
        currency="XTR",
        prices=[LabeledPrice(label=config.units(total), amount=pkg["stars"])],
        provider_token="",
    )


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery) -> None:
    ok = query.invoice_payload.startswith("mints:") and any(
        p["id"] == query.invoice_payload.split(":", 1)[1] for p in config.MINT_PACKAGES)
    await query.answer(ok=ok, error_message=None if ok else "Пакет не найден")


@router.message(F.successful_payment)
async def on_paid(message: Message) -> None:
    sp = message.successful_payment
    pkg = next((p for p in config.MINT_PACKAGES if f"mints:{p['id']}" == sp.invoice_payload), None)
    if not pkg:
        return
    total = pkg["mints"] + pkg["bonus"]
    mints = await db.credit_purchase(message.from_user.id, pkg["id"], sp.total_amount, total,
                                     sp.telegram_payment_charge_id)
    if mints is not None:
        await db.audit(message.from_user.id, "payment.stars", {"package": pkg["id"], "stars": sp.total_amount,
                                                               "mints": total})
        await message.answer(f"✅ Оплата получена! +{config.units(total)} {config.UNIT_EMOJI}\nТеперь у тебя <b>{config.units(mints)}</b>.",
                             reply_markup=kb.main_menu((await db.get_user(message.from_user.id))["mode"]))


# -------------------------------------------------------------------- wheel
def _fmt_wait(seconds: int) -> str:
    h, m = seconds // 3600, (seconds % 3600) // 60
    return f"{h} ч {m} мин" if h else f"{m} мин"


@router.callback_query(F.data == "wheel")
async def cb_wheel(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    wait = int(user["last_wheel_at"] + config.WHEEL_COOLDOWN_HOURS * 3600 - time.time())
    await cb.answer()
    sectors = " · ".join(f"{s}" for s in sorted(set(config.WHEEL_SECTORS)))
    text = (f"{pe('wheel')} <b>Колесо Фортуны</b>\n\n"
            f"Раз в {config.WHEEL_COOLDOWN_HOURS} ч — бонусные {config.UNIT_NAME}: {sectors}\n"
            f"<blockquote>Сейчас: <b>{config.units(user['mints'])}</b> {config.UNIT_EMOJI}</blockquote>\n\n")
    text += ("Готово к спину." if wait <= 0
             else f"Следующая попытка через <b>{_fmt_wait(wait)}</b>.")
    await show(cb, text, kb.wheel_kb(wait <= 0))


@router.callback_query(F.data == "wheel:spin")
async def cb_wheel_spin(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    res = await at.try_spin(user["id"])
    if not res["ok"]:
        await cb.answer(f"Следующая попытка через {_fmt_wait(res['wait'])}", show_alert=True)
        return
    await cb.answer()
    sectors = res["sectors"]
    msg = cb.message
    if not msg:
        return

    def reel(value, *, spinning: bool, tail: str = "") -> str:
        box = (f"<code>╭───────────╮\n"
               f"│   {str(value).center(5)}   │\n"
               f"╰───────────╯</code>")
        if spinning:
            return f"{pe('wheel')} <b>Колесо Фортуны</b>\n\n{box}\n\nвращается{tail}"
        return (f"{pe('wheel')} <b>Колесо Фортуны</b>\n\n{box}\n\n"
                f"Выигрыш: <b>+{config.units(res['prize'])}</b> {config.UNIT_EMOJI}\n"
                f"Баланс: <b>{config.units(res['mints'])}</b> · {res['mints']} циклов автотрейда\n"
                f"Следующий спин через {config.WHEEL_COOLDOWN_HOURS} ч")

    frames = 14
    for i in range(frames):
        idx = (res["sector"] - frames + 1 + i) % len(sectors)
        try:
            await msg.edit_text(reel(sectors[idx], spinning=True, tail="." * (i % 3 + 1)))
        except TelegramBadRequest:
            pass
        await asyncio.sleep(0.16 + i * 0.045)  # eases out, like a wheel slowing to a stop
    await msg.edit_text(reel(res["prize"], spinning=False), reply_markup=kb.wheel_kb(False))


# -------------------------------------------------------------------- invite
@router.callback_query(F.data == "invite")
async def cb_invite(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    link = f"https://t.me/{bot_username()}?start=ref_{user['id']}"
    n = await db.count_referrals(user["id"])
    await cb.answer()
    await show(
            cb, f"{pe('gift')} <b>Пригласить друзей</b>\n\n"
            f"• +{config.units(config.REFERRAL_JOIN_BONUS)} за каждого друга, который запустит бота\n"
            f"• +{config.units(config.REFERRAL_FUNDED_BONUS)}, когда друг подключит реальный счёт Bybit от $20\n\n"
            f"Твоя ссылка:\n<code>{link}</code>\n\n{pe('friends')} Приглашено: <b>{n}</b>",
            kb.invite_kb(link))


# ----------------------------------------------------------------------- FAQ
@router.message(F.text.in_(kb.reply_texts("faq")))
@router.message(Command("faq"))
async def msg_faq(message: Message) -> None:
    await message.answer(f"{pe('faq')} <b>FAQ</b>\n\nВыбери вопрос", reply_markup=kb.faq_kb(FAQ))


@router.callback_query(F.data == "faq")
async def cb_faq(cb: CallbackQuery) -> None:
    await cb.answer()
    await safe_edit(cb, f"{pe('faq')} <b>FAQ</b>\n\nВыбери вопрос", kb.faq_kb(FAQ))


@router.callback_query(F.data.startswith("faq:"))
async def cb_faq_item(cb: CallbackQuery) -> None:
    idx = int(cb.data.split(":", 1)[1])
    await cb.answer()
    if 0 <= idx < len(FAQ):
        q, a = FAQ[idx]
        await safe_edit(cb, f"<b>{q}</b>\n\n{a}", kb.faq_back())


# ------------------------------------------------------------ deposit/withdraw
@router.message(F.text.in_(kb.reply_texts("deposit")))
async def msg_deposit(message: Message) -> None:
    await ensure_user(message)
    await message.answer(_deposit_text(), reply_markup=kb.deposit_kb())


def _deposit_text() -> str:
    return (f"{pe('balance')} <b>Пополнение и API Bybit</b>\n\n"
            "Деньги зачисляются <b>на твой личный счёт Bybit</b> — вывод и контроль только у тебя. "
            "У бота нет кошельков.\n\n"
            "1️⃣ Подключи API-ключ Bybit (без права Withdraw) в Mini App.\n"
            "2️⃣ Выбери сеть — бот покажет твой личный адрес депозита USDT и QR-код.\n"
            "3️⃣ После зачисления нажми «Обновить баланс».\n\n"
            "Пополнить можно прямо здесь или на платформе")


@router.callback_query(F.data == "deposit")
async def cb_deposit(cb: CallbackQuery) -> None:
    await cb.answer()
    await safe_edit(cb, _deposit_text(), kb.deposit_kb())


@router.callback_query(F.data == "deposit:addr")
async def cb_deposit_addr(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    mode = config.MODE_MAINNET  # on-chain deposits are MAINNET-only: testnet does not credit real coins
    if not await db.get_api_keys(user["id"], mode):
        await cb.answer("Сначала подключи API-ключ Bybit MAINNET в Mini App", show_alert=True)
        return
    await cb.answer()
    await safe_edit(cb, f"{pe('bank')} <b>Выбери сеть для депозита USDT</b>", kb.networks_kb())


@router.callback_query(F.data.startswith("deposit:net:"))
async def cb_deposit_net(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    network = cb.data.rsplit(":", 1)[1]
    mode = config.MODE_MAINNET  # on-chain deposits are MAINNET-only: testnet does not credit real coins
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        await cb.answer("API-ключ не подключён", show_alert=True)
        return
    await cb.answer("Запрашиваю адрес у Bybit…")
    try:
        addr = await md.fetch_deposit_address(mode, keys, network)
    except md.ExchangeError as exc:
        if cb.message:
            await cb.message.answer(f"⚠️ {e(str(exc))}")
        return
    try:
        qr = await asyncio.to_thread(charts.qr_png, addr["address"])
    except Exception:  # noqa: BLE001 — still give the address even if the QR cannot be drawn
        log.exception("deposit QR render failed")
        qr = None
    caption = (f"{pe('bank')} <b>Депозит {e(addr['label'])}</b> · {config.MODE_LABELS[mode]}\n\n"
               f"Адрес твоего счёта Bybit:\n<code>{e(addr['address'])}</code>\n"
               + (f"Memo/Tag: <code>{e(addr['tag'])}</code>\n"
                  "❗ Без Memo/Tag депозит не будет зачислен — укажи его обязательно.\n" if addr.get("tag") else "")
               + (f"Минимальный депозит: <b>{addr['min']:g} USDT</b> — меньше не зачисляется.\n" if addr.get("min") else "")
               + "\n⚠️ Отправляй только USDT и только в выбранной сети.\n"
                 "💡 Депозит приходит в кошелёк <b>Funding</b> на Bybit. После зачисления нажми "
                 "«{p} Зачислить на торговый счёт» — средства перейдут в Unified Trading, откуда торгует бот.".format(p=pe('withdraw')))
    if cb.message:
        if qr:
            await cb.message.answer_photo(BufferedInputFile(qr, "deposit.png"), caption=caption,
                                          reply_markup=kb.deposit_sync_kb())
        else:
            await cb.message.answer(caption, reply_markup=kb.deposit_sync_kb())


@router.callback_query(F.data == "deposit:sync")
async def cb_deposit_sync(cb: CallbackQuery) -> None:
    user = await ensure_user(cb)
    mode = user["mode"] if user["mode"] != config.MODE_DEMO else config.MODE_MAINNET
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        await cb.answer("API-ключ не подключён", show_alert=True)
        return
    await cb.answer("Проверяю Funding и перевожу…")
    try:
        res = await md.sweep_funding_to_unified(mode, keys)
        balance = await at.get_balance(await db.get_user(user["id"]), mode, refresh=True)
    except md.ExchangeError as exc:
        if cb.message:
            await cb.message.answer(f"⚠️ {e(str(exc))}")
        return
    moved = res["moved"]
    await update_pin(user["id"])
    if cb.message:
        if res["status"] == "ok":
            await cb.message.answer(f"✅ Зачислено <b>{moved:.2f} USDT</b> на торговый счёт.\n"
                                    f"{pe('balance')} Баланс {config.MODE_LABELS[mode]}: <b>{balance:,.2f} USDT</b>",
                                    reply_markup=kb.back_main())
        elif res["status"] == "pending":
            await cb.message.answer(f"⏳ Перевод <b>{moved:.2f} USDT</b> Funding → Unified принят Bybit и "
                                    "обрабатывается. Баланс обновится через минуту — не повторяйте перевод.",
                                    reply_markup=kb.back_main())
        else:
            await cb.message.answer(f"На кошельке Funding пока пусто. Текущий торговый баланс "
                                    f"{config.MODE_LABELS[mode]}: <b>{balance:,.2f} USDT</b>.\n"
                                    "Если ты только что отправил перевод — дождись подтверждений сети и повтори.",
                                    reply_markup=kb.deposit_sync_kb())


@router.callback_query(F.data == "withdraw")
async def cb_withdraw(cb: CallbackQuery) -> None:
    await cb.answer()
    await safe_edit(cb, f"{pe('withdraw')} <b>Вывод средств</b>\n\n"
                        "Вывод выполняется <b>только на самой бирже Bybit</b> — у бота нет права Withdraw "
                        "и нет доступа к твоим средствам. Ни бот, ни Telegram их не касаются.\n\n"
                        "Открой Bybit → Активы → Вывести.", kb.withdraw_kb())


# --------------------------------------------------------------- autotrade UI
class TelegramSessionUI:
    """Renders session progress in the chat (implements autotrader.SessionUI)."""

    def __init__(self, bot: Bot, chat_id: int, user: dict) -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.user = user
        self.scan_msg: Message | None = None
        self.stop_msg: Message | None = None
        self.cycle = 1
        self.progress_msg: Message | None = None
        self.progress_at = 0.0

    async def _send(self, text: str, **kw) -> Message | None:
        try:
            return await self.bot.send_message(self.chat_id, text, disable_web_page_preview=True, **kw)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            log.info("session send failed: %s", exc)
            return None

    async def progress(self, state: dict) -> None:
        # Telegram edit limits: at most one heartbeat per two seconds, plus stage transitions.
        now = time.monotonic()
        if state["step"] == 4 and now - self.progress_at < 2:
            return
        self.progress_at = now
        step = state["step"]
        names = ["Рынок", "Сигнал и риск", "Открытие", "Контроль TP/SL", "Результат"]
        rows = "\n".join(f"{'✅' if i < step else '⏳' if i == step else '○'} {i}. {n}"
                         for i, n in enumerate(names, 1))
        text = (f"<b>Уровень {self.user['level']}/5 · цикл {state['cycle']}/{state['total']}</b>\n"
                f"{rows}\n\n<b>{e(state['detail'])}</b>\n"
                f"Обновлено {datetime.now(timezone.utc):%H:%M:%S} UTC")
        if self.user["mode"] == config.MODE_DEMO and self.user["demo_progress"] < 5:
            text += f"\n<i>Быстрое DEMO · до {at.DEMO_CYCLE_SECONDS} с на позицию</i>"
        try:
            if self.progress_msg:
                await self.progress_msg.edit_text(text, reply_markup=kb.stop_kb())
            else:
                self.progress_msg = await self._send(text, reply_markup=kb.stop_kb())
        except (TelegramBadRequest, TelegramForbiddenError):
            pass

    async def scanning(self, scanned: int, total: int) -> None:
        bar_n = round(10 * scanned / max(1, total))
        text = (f"<b>Сканирую рынок</b> · {scanned}/{total}\n"
                f"{'■' * bar_n}{'□' * (10 - bar_n)}\n"
                "<blockquote>RSI · MACD · MA50 · MA200 · таймфрейм 1h</blockquote>"
                f"Обновлено {datetime.now(timezone.utc):%H:%M:%S} UTC")
        if self.scan_msg is None:
            self.scan_msg = await self._send(text)
            return
        try:
            await self.scan_msg.edit_text(text)
        except TelegramBadRequest:
            pass

    async def signal_found(self, signal: Signal, cycle: int) -> None:
        self.cycle = cycle
        self.scan_msg = None
        arrow = "BUY ▲" if signal.direction == "buy" else "SELL ▼"
        offline = "\n<i>Офлайн-котировки: Bybit недоступен</i>" if signal.source == "offline" else ""
        title = "Учебный пример" if self.user["mode"] == config.MODE_DEMO and self.user["demo_progress"] < 5 else "Сигнал найден"
        card = (f"<b>{title}</b> · {signal.pair}{' · цикл ' + str(cycle) if cycle > 1 else ''}\n\n"
                f"<blockquote>{e(signal.code())}</blockquote>\n"
                f"{e(signal.reason)}\n\nНаправление <b>{arrow}</b> · сила {signal.score:.0f}/100{offline}")
        lv = config.get_level(self.user["level"])
        plan_info = {"level": lv.name, "risk_pct": lv.risk_pct, "atr": signal.atr, "price": signal.price}
        for extra in signal_card_extras:
            try:
                card += "\n\n" + extra(signal, plan_info)
            except Exception:  # noqa: BLE001 - add-ons must never break the session
                log.exception("signal card extra failed")
        if cycle == 1 and self.user["mode"] != config.MODE_DEMO:
            try:
                p = signal.price
                plan = at.make_plan(signal.pair, signal.direction, p, 10_000, lv, atr=signal.atr)
                df = await market.frame(signal.pair, config.SCAN_TIMEFRAME, 250)
                png = await asyncio.to_thread(charts.signal_chart, df, signal.pair, signal.direction, p,
                                              plan.tp, plan.sl)
                fits = len(card) <= 1000
                await self.bot.send_photo(self.chat_id, BufferedInputFile(png, "signal.png"),
                                          caption=card if fits else None,
                                          reply_markup=None)
                if fits:
                    return
            except Exception:  # noqa: BLE001 - chart is decorative, fall back to text
                log.exception("signal chart failed")
        await self._send(card)

    async def no_setup(self, best: Signal, cycle: int) -> None:
        self.scan_msg = None
        why = "волатильность экстремальная" if best.vol_blocked else "ни один сетап не прошёл фильтры"
        await self._send(f"<b>Цикл {cycle}: сделки нет</b>, {why}.\n"
                         f"<blockquote>Лучший кандидат {best.pair} · {best.score:.0f}/100 · режим {best.regime}</blockquote>\n"
                         "Orbis возвращён. Без подтверждённого сетапа бот в рынок не входит.")

    async def session_started(self, signal: Signal, info: dict) -> None:
        if self.user["mode"] == config.MODE_DEMO:
            return  # progress message already includes controls; avoid blocking training on image uploads
        lv: config.Level = info["level"]
        try:
            png = await asyncio.to_thread(charts.session_banner, signal.pair, info["stake"], info["expiration"], lv)
            await self.bot.send_photo(
                self.chat_id, BufferedInputFile(png, "session.png"),
                caption=("<b>Сессия запущена</b>\n"
                         f"<blockquote>Пара <b>{signal.pair}</b>\n"
                         f"Маржа {money(info['stake'])} · плечо {info['leverage']}x\n"
                         f"Экспирация {info['expiration']} · циклов {lv.cycles}\n"
                         f"Стратегия {lv.name} · риск {lv.risk_pct:g}%</blockquote>"))
        except Exception:  # noqa: BLE001
            log.exception("session banner failed")
        self.stop_msg = await self._send("Сессию можно остановить в любой момент: открытая позиция "
                                         "закроется по рынку.", reply_markup=kb.stop_kb())

    async def cycle_done(self, cycle: dict) -> None:
        t = cycle["trade"]
        pnl = cycle["pnl"]
        # Демо-тень (#9): честный фактический исход цикла в журнал обучения (только DEMO —
        # экран помечен «виртуально»). Не влияет на доставку сообщения.
        if self.user.get("mode") == config.MODE_DEMO:
            integration.record_shadow_from_trade(self.user["id"], t)
        steps = "\n".join(e(s) for s in cycle["steps"])
        # Тихий режим (#11): карточка цикла — мелкое событие (в live без звука, в calm/digest в сводку).
        do_send, silent = integration.decide_delivery(self.user["id"], "cycle_card")
        if do_send:
            dot = "🟢" if pnl > 0 else "🔴"
            await self._send(f"<b>Цикл {cycle['cycle']}</b> · {money(pnl, True)} {dot} · сделок {len(cycle['trades'])}\n"
                             f"{t['pair']} · {'BUY ▲' if t['side'] == 'buy' else 'SELL ▼'}\n"
                             f"<blockquote expandable>Шаги\n{steps}</blockquote>",
                             disable_notification=silent)

    async def finished(self, s: dict) -> None:
        if self.progress_msg:
            try:
                await self.progress_msg.edit_text("✅ Сессия завершена · результат сохранён в истории")
            except TelegramBadRequest:
                pass
        if self.stop_msg:
            try:
                await self.stop_msg.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass
        lv: config.Level = s["level"]
        cycles = [{"cycle": c["cycle"], "trades": [{"pnl": tr["pnl"]} for tr in c["trades"]]} for c in s["cycles"]]
        try:
            png = await asyncio.to_thread(
                charts.profit_card, pnl=s["pnl"], pair=s["pair"], direction=s["direction"], cycles=cycles,
                level_name=lv.name, start_balance=s["start_balance"], mode_label=config.MODE_LABELS[s["mode"]],
                when=datetime.now(timezone.utc))
        except Exception:  # noqa: BLE001
            log.exception("profit card failed")
            png = None
        n = s["wins"] + s["losses"]
        head = (f"<b>Уровень {lv.id} из {len(config.LEVELS)} пройден</b> · {lv.name}" if s["level_passed"] else
                f"<b>Сессия {lv.name} завершена</b>" + (" (остановлена)" if s["status"] == "stopped" else ""))
        table = (f"<blockquote>Экспирация   {s['expiration']}\n"
                 f"Циклы        {len(s['cycles'])}\n"
                 f"Точность     {s['accuracy']}% ({s['wins']}/{n})\n"
                 f"Баланс       {money(s['start_balance'])} → {money(s['end_balance'])}\n"
                 f"Orbis        {s['mints_left']}</blockquote>")
        profit = f"Профит: <b>{money(s['pnl'], True)}</b> {'🟢' if s['pnl'] >= 0 else '🔴'}"
        extra = ""
        if s["pnl"] < 0:
            extra += (f"\n<i>Минус тоже записан в журнал. Стоп сработал как задумано: риск на сделку "
                      f"был {lv.risk_pct:g}% депозита.</i>")
        if s["streak_bonus"]:
            extra += f"\nСерия из {config.STREAK_SESSIONS} прибыльных сессий: +{config.units(s['streak_bonus'])}"
        if s["level_passed"] and lv.id < len(config.LEVELS):
            nxt = config.get_level(lv.id + 1)
            extra += f"\nОткрыт уровень {nxt.id}: <b>{nxt.name}</b>"
            await db.update_user(self.user["id"], level=nxt.id)
        elif s["level_passed"]:
            extra += ("\n<b>Все 5 уровней пройдены.</b> Ты видел, как работает учебная демосессия: "
                      "и прибыльные циклы, и стопы. Учебные 8-секундные сделки не оценивают доходность стратегии. Дальше можно продолжать на демо.")
        caption = f"{head}\n\n{table}\n{profit}{extra}"
        markup = kb.after_session(s["mode"], s["level_passed"] and lv.id < len(config.LEVELS))
        # Тихий режим (#11): итог сессии — важное событие (в calm приходит без звука, в digest — в сводку).
        do_send, silent = integration.decide_delivery(self.user["id"], "session_summary", "important")
        if not do_send:
            return
        if png:
            try:
                await self.bot.send_photo(self.chat_id, BufferedInputFile(png, "profit.png"), caption=caption,
                                          reply_markup=markup, disable_notification=silent)
                return
            except TelegramBadRequest:
                log.exception("send profit card failed")
        await self._send(caption, reply_markup=markup, disable_notification=silent)

    async def failed(self, message: str) -> None:
        if self.progress_msg:
            try:
                await self.progress_msg.edit_text(f"⚠️ Сессия остановлена: {e(message)}", reply_markup=kb.back_main())
            except TelegramBadRequest:
                pass
        if self.stop_msg:
            try:
                await self.stop_msg.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass
        markup = kb.no_mints() if config.NO_UNITS_TEXT in message else kb.back_main()
        await self._send(f"⚠️ {e(message)}", reply_markup=markup)


async def _launch_autotrade(bot: Bot, chat_id: int, user_id: int) -> None:
    user = await db.get_user(user_id)
    if not user:
        return
    try:
        level, _bal = await at.preflight(user)
    except at.TradeError as exc:
        markup = kb.no_mints() if config.NO_UNITS_TEXT in str(exc) else kb.back_main()
        await bot.send_message(chat_id, f"⚠️ {e(str(exc))}", reply_markup=markup)
        return
    stake_hint = (await at.get_balance(user)) * level.risk_pct / 100  # money at risk, not margin
    caption = (f"<b>Уровень {level.id} из {len(config.LEVELS)} · {level.name}</b>\n{level.tagline}\n\n"
               f"<blockquote>Риск на сделку {level.risk_pct:g}% (~{money(stake_hint)})\n"
               f"Стоп / цель 1,5 ATR / от 2R\n"
               f"Плечо до {level.leverage}x\n"
               f"Экспирация {user['expiration']}\n"
               f"Циклов {level.cycles} · 1 Orbis за цикл</blockquote>\n"
               + ("<i>Демо-счёт: виртуальные деньги. Источник котировок показан в сигнале.</i>"
                  if user["mode"] == config.MODE_DEMO else
                  f"<i>Реальные ордера на Bybit {mode_label(user)} с биржевыми TP/SL.</i>"))
    # The banner is decoration: a render or upload failure must never block the session itself.
    try:
        if user["mode"] == config.MODE_DEMO:
            await bot.send_message(chat_id, caption + f"\n<b>Быстрое демо: {at.DEMO_CYCLE_SECONDS} с на позицию.</b>")
        else:
            await _send_level_banner(bot, chat_id, user, level, stake_hint, caption)
    except Exception:  # noqa: BLE001
        log.exception("level banner failed for user %s", user_id)
        await bot.send_message(chat_id, caption)
    ui = TelegramSessionUI(bot, chat_id, user)
    try:
        await at.start_session(user_id, ui)
    except at.TradeError as exc:
        await bot.send_message(chat_id, f"⚠️ {e(str(exc))}", reply_markup=kb.back_main())
    await schedule_pin_update(user_id)


async def _send_level_banner(bot, chat_id, user, level, stake_hint, caption):
    banner = await asyncio.to_thread(charts.level_banner, level, stake_hint, user["expiration"], mode_label(user))
    await bot.send_photo(chat_id, BufferedInputFile(banner, f"level{level.id}.png"), caption=caption)


async def launch_autotrade(bot: Bot, chat_id: int, user_id: int) -> None:
    """Wrapper that guarantees the user always gets a reply: a silent exception (e.g. a failed
    banner render) used to leave the button with zero reaction. Never fail silently."""
    try:
        await _launch_autotrade(bot, chat_id, user_id)
    except Exception:  # noqa: BLE001 — a command must answer, even on an unexpected error
        log.exception("launch_autotrade failed for user %s", user_id)
        try:
            await bot.send_message(
                chat_id,
                "⚠️ Не удалось запустить автотрейд из-за внутренней ошибки. Мы уже разбираемся — "
                "попробуйте ещё раз через минуту.",
                reply_markup=kb.back_main())
        except Exception:  # noqa: BLE001 — never let the error handler itself raise
            log.exception("failed to notify user %s about launch_autotrade error", user_id)


@router.message(F.text.func(kb.is_autotrade_text))
@router.message(Command("autotrade"))
async def msg_autotrade(message: Message, bot: Bot) -> None:
    user = await ensure_user(message)
    await launch_autotrade(bot, message.chat.id, user["id"])


@router.callback_query(F.data.in_({"auto:start", "auto:next"}))
async def cb_autotrade(cb: CallbackQuery, bot: Bot) -> None:
    user = await ensure_user(cb)
    await cb.answer("Запускаю…")
    await launch_autotrade(bot, cb.message.chat.id if cb.message else user["id"], user["id"])


@router.callback_query(F.data == "auto:stop")
@router.message(Command("stop"))
async def cb_stop(event) -> None:
    user_id = event.from_user.id
    ok = at.request_stop(user_id)
    if isinstance(event, CallbackQuery):
        await event.answer("Останавливаю после текущего шага…" if ok else "Нет активной сессии")
        if ok and event.message:
            try:
                await event.message.edit_text("⏹ Остановка… позиция будет закрыта по рынку.")
            except TelegramBadRequest:
                pass
    else:
        await event.answer("⏹ Останавливаю сессию…" if ok else "Нет активной сессии")


# ------------------------------------------------------------ engine hooks
REASON_TEXT = {"tp": "Take-Profit ✅", "sl": "Stop-Loss ⛔", "expiry": "экспирация ⌛", "manual": "вручную",
               "stop": "остановка", "exchange": "на бирже", "error": "ошибка",
               "admin": "оператором", "liquidation": "ликвидация маржи ⚠️"}


async def _on_trade_closed(trade: dict) -> None:
    """Notify about manual and copy trades (session trades are reported by the session UI)."""
    if trade["source"] == "auto" or not _bot:
        return
    user = await db.get_user(trade["user_id"])
    if not user:
        return
    pnl = float(trade["pnl"] or 0)
    src = f"{pe('copy')} Копитрейдинг" if trade["source"] == "copy" else f"{pe('signal')} Ручная сделка"
    text = (f"{src} · {config.MODE_LABELS[trade['mode']]}\n"
            f"{trade['pair']} {'BUY 🟢' if trade['side'] == 'buy' else 'SELL 🔴'} закрыта: "
            f"{REASON_TEXT.get(trade['close_reason'], trade['close_reason'])}\n"
            f"Результат: <b>{money(pnl, True)}</b> ({trade['pnl_pct']:+.1f}%)")
    await db.add_notification(user["id"], text.replace("<b>", "").replace("</b>", ""), "trade")
    # Тихий режим (#11): решает, слать сейчас или отложить в дайджест.
    do_send, silent = integration.decide_delivery(user["id"], "trade_closed")
    if do_send and user["settings"].get("notifications", True) and user.get("chat_id"):
        try:
            await _bot.send_message(user["chat_id"], text, reply_markup=kb.trade_closed_kb(),
                                    disable_notification=silent or not user["settings"].get("sound", True))
        except (TelegramBadRequest, TelegramForbiddenError):
            pass


async def _on_risk_alert(user_id: int, mode: str, drawdown: float) -> None:
    user = await db.get_user(user_id)
    if not _bot or not user or not user.get("chat_id"):
        return
    at.request_stop(user_id)
    try:
        await _bot.send_message(
            user["chat_id"],
            f"🛑 <b>Kill switch</b> · {config.MODE_LABELS[mode]}\n\nПросадка от пика: <b>{drawdown:.1f}%</b> "
            f"(порог {config.KILL_SWITCH_PCT:g}%). Автотрейд и новые сделки на этом счёте остановлены, "
            "открытые позиции защищены стоп-лоссами.\n\nСбросить блокировку можно в Mini App → Настройки → "
            "Защита депозита.")
    except (TelegramBadRequest, TelegramForbiddenError):
        pass


async def notify_admins_support(user: dict, text: str, category: str | None) -> None:
    if not _bot:
        return
    for admin in config.ADMIN_IDS:
        try:
            await _bot.send_message(
                admin, f"🆘 <b>Поддержка</b> · {e(category or 'общий вопрос')}\n"
                       f"От: {e(user.get('first_name') or '')} @{e(user.get('username') or '-')} "
                       f"(<code>{user['id']}</code>)\n\n{e(text)}\n\n"
                       f"Ответ: <code>/reply {user['id']} текст</code>")
        except (TelegramBadRequest, TelegramForbiddenError):
            pass


@router.message(Command("reply"))
async def cmd_reply(message: Message, command: CommandObject) -> None:
    if message.from_user.id not in config.ADMIN_IDS:
        return
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[0].lstrip("-").isdigit():
        await message.answer("Формат: /reply <user_id> <текст>")
        return
    uid, text = int(parts[0]), parts[1]
    await db.add_support_message(uid, "support", text)
    await db.add_notification(uid, "💬 Ответ поддержки: " + text[:200], "support")
    user = await db.get_user(uid)
    if user and user.get("chat_id"):
        try:
            await message.bot.send_message(user["chat_id"], f"💬 <b>Поддержка:</b>\n{e(text)}")
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
    await message.answer("✅ Отправлено")


@router.message(Command("halt"))
async def cmd_halt(message: Message, command: CommandObject) -> None:
    """Emergency stop: no new positions for anyone until /resume. Open positions keep exchange TP/SL."""
    if message.from_user.id not in config.ADMIN_IDS:
        return
    reason = (command.args or "").strip()[:200] or "техническая пауза"
    await db.set_trading_halted(True, reason, message.from_user.id)
    stopped = sum(1 for uid in list(at._sessions) if at.request_stop(uid))
    open_real = [t for t in await db.open_trades() if t["mode"] != config.MODE_DEMO]
    await message.answer(f"⛔ Торговля остановлена: {e(reason)}\n"
                         f"Сессий остановлено: {stopped}. Открытых реальных позиций: {len(open_real)}.\n"
                         "Закрыть их по рынку: <code>/closeall mainnet confirm</code>. Возобновить: /resume")


@router.message(Command("resume"))
async def cmd_resume(message: Message) -> None:
    if message.from_user.id not in config.ADMIN_IDS:
        return
    if config.TRADING_HALTED:
        await message.answer("Остановка задана переменной TRADING_HALTED — снимите её в Railway.")
        return
    await db.set_trading_halted(False, "", message.from_user.id)
    await message.answer("✅ Торговля возобновлена.")


@router.message(Command("closeall"))
async def cmd_closeall(message: Message, command: CommandObject) -> None:
    """Close every open position of one account type at market. Needs an explicit 'confirm'."""
    if message.from_user.id not in config.ADMIN_IDS:
        return
    args = (command.args or "").split()
    if len(args) != 2 or args[0] not in config.MODES or args[1] != "confirm":
        await message.answer("Формат: <code>/closeall mainnet confirm</code> (или testnet / demo)")
        return
    mode = args[0]
    await db.audit(message.from_user.id, "admin.closeall", {"mode": mode})
    trades = [t for t in await db.open_trades(mode=mode) if not t.get("parent_id")]
    ok, failed = 0, []
    for t in trades:
        try:
            await at.close_trade(t["user_id"], t["id"], "admin")
            ok += 1
        except Exception as exc:  # noqa: BLE001 - report every failure, keep closing the rest
            failed.append(f"#{t['id']} {t['pair']}: {exc}")
    text = f"Закрыто {ok} из {len(trades)} позиций {config.MODE_LABELS[mode]}."
    if failed:
        text += "\n\nНе закрылись (проверьте вручную на Bybit):\n" + e("\n".join(failed[:20]))
    await message.answer(text)


@router.message(Command("backup"))
async def cmd_backup(message: Message) -> None:
    if message.from_user.id not in config.ADMIN_IDS:
        return
    path = await db.backup(tag="manual")
    ok = await db.verify_backup(path)
    await message.answer(f"{'✅' if ok else '⚠️'} Бэкап: <code>{e(str(path))}</code>"
                         + ("" if ok else " — не прошёл integrity_check"))


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    if message.from_user.id not in config.ADMIN_IDS:
        return
    await message.answer(f"👥 Пользователей: {await db.count_users()}\n"
                         f"📈 Открытых позиций: {len(await db.open_trades())}\n"
                         f"📡 Источник котировок: {market.source}\n"
                         f"⛔ Остановка торговли: {e(await db.trading_halted() or 'нет')}")


@router.message(F.text)
async def fallback(message: Message) -> None:
    user = await ensure_user(message)
    await message.answer("🤔 Не понял сообщение. Все действия — на кнопках внизу экрана, а ниже — главное меню.",
                         reply_markup=kb.reply_menu(user["mode"]))
    await send_main_menu(message, user)

