"""Inline, reply and WebApp keyboards.

Buttons are coloured with the Bot API 9.4 ``style`` field (primary = blue, success = green,
danger = red) and carry an icon. The icon is a Telegram Premium custom emoji when its id is
configured in ``PREMIUM_EMOJI`` (env, JSON {"rocket": "5368...", ...}); otherwise a regular
emoji is put in front of the text.
"""
from __future__ import annotations

from urllib.parse import quote

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

import config
from bot import ui

BYBIT_WITHDRAW_URL = "https://www.bybit.com/user/assets/withdraw"
BYBIT_API_URL = "https://www.bybit.com/app/user/api-management"

PRIMARY, SUCCESS, DANGER = "primary", "success", "danger"

ICONS = ui.ICONS  # re-exported: icon names are shared with message text (bot/ui.py)


def _icon_text(text: str, icon: str | None) -> tuple[str, str | None]:
    if not icon:
        return text, None
    eid = config.PREMIUM_EMOJI.get(icon)
    if eid:
        return text, eid
    return f"{ICONS.get(icon, '')} {text}".strip(), None


def btn(text: str, icon: str | None = None, style: str | None = None, **kw) -> InlineKeyboardButton:
    text, eid = _icon_text(text, icon)
    if eid:
        kw["icon_custom_emoji_id"] = eid
    if style and config.BUTTON_STYLES:
        kw["style"] = style
    return InlineKeyboardButton(text=text, **kw)


def webapp_enabled() -> bool:
    """Telegram only accepts https:// Mini App URLs."""
    return config.WEBAPP_URL.startswith("https://")


def webapp_url(tab: str | None = None) -> str:
    return f"{config.WEBAPP_URL}/?tab={tab}" if tab else f"{config.WEBAPP_URL}/"


def _webapp_btn(text: str, tab: str | None = None, fallback: str = "menu:webapp_off",
                icon: str | None = None, style: str | None = None) -> InlineKeyboardButton:
    if webapp_enabled():
        return btn(text, icon, style, web_app=WebAppInfo(url=webapp_url(tab)))
    return btn(text, icon, style, callback_data=fallback)


def _rows(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


def mode_suffix(mode: str) -> str:
    return config.MODE_LABELS.get(mode, "DEMO")


def _back(text: str = "Главное меню", data: str = "menu:main") -> InlineKeyboardButton:
    return btn(text, "back", callback_data=data)


# ----------------------------------------------------------- reply keyboard
# The bot receives only the visible text of a reply button. With a premium icon the emoji is drawn
# by Telegram and is not part of the text, so handlers accept both spellings (see reply_texts).
REPLY_BUTTONS = {
    "autotrade": ("rocket", "Запустить АВТОТРЕЙД"),
    "menu": ("home", "Главное меню"),
    "deposit": ("card", "Пополнить"),
    "account": ("user", "Мой аккаунт"),
    "faq": ("faq", "FAQ"),
}


def _plain(key: str) -> str:
    icon, label = REPLY_BUTTONS[key]
    return f"{ICONS[icon]} {label}"


REPLY_AUTOTRADE = _plain("autotrade")
REPLY_MENU = _plain("menu")
REPLY_DEPOSIT = _plain("deposit")
REPLY_ACCOUNT = _plain("account")
REPLY_FAQ = _plain("faq")


def reply_texts(key: str) -> set[str]:
    """Every text a press of this reply button can produce (old keyboards included)."""
    return {_plain(key), REPLY_BUTTONS[key][1]}


def is_autotrade_text(text: str | None) -> bool:
    """The autotrade button carries the account suffix ("… DEMO"), so match by prefix."""
    return bool(text) and any(text.startswith(t) for t in reply_texts("autotrade"))


def _rbtn(key: str, style: str | None = None, suffix: str = "") -> KeyboardButton:
    icon, label = REPLY_BUTTONS[key]
    eid = config.PREMIUM_EMOJI.get(icon)
    kw = {"style": style} if style and config.BUTTON_STYLES else {}
    if eid:
        kw["icon_custom_emoji_id"] = eid
        text = label
    else:
        text = _plain(key)
    return KeyboardButton(text=f"{text} {suffix}".strip(), **kw)


def reply_menu(mode: str) -> ReplyKeyboardMarkup:
    """Persistent bottom menu: always one tap from the key actions."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [_rbtn("autotrade", SUCCESS, mode_suffix(mode))],
            [_rbtn("deposit", PRIMARY), _rbtn("account")],
            [_rbtn("menu"), _rbtn("faq")],
        ],
        resize_keyboard=True, is_persistent=True, input_field_placeholder="Выбери действие 👇",
    )


# ----------------------------------------------------------------- main menu
def next_step_btn(step: ui.NextStep) -> InlineKeyboardButton:
    if step.webapp:
        return _webapp_btn(step.button, step.webapp, step.callback, icon=step.icon, style=SUCCESS)
    return btn(step.button, step.icon, SUCCESS, callback_data=step.callback)


def main_menu(mode: str, step: ui.NextStep | None = None) -> InlineKeyboardMarkup:
    # The personal next step goes first unless it is the autotrade launch, which is always there.
    # One coloured button per keyboard (DESIGN-SPEC §6): the lead action only.
    lead = [next_step_btn(step)] if step and step.callback != "auto:start" else []
    return _rows(
        lead,
        [btn(f"Запустить автотрейд · {mode_suffix(mode)}", "rocket", None if lead else SUCCESS,
             callback_data="auto:start")],
        [_webapp_btn("Пополнить", "wallet", "deposit", icon="card"),
         btn("Мой аккаунт", "user", callback_data="account")],
        [btn(config.UNIT_TITLE, "coin", callback_data="mints"),
         btn("Уровни", "trophy", callback_data="levels")],
        [btn("Колесо Фортуны", "wheel", callback_data="wheel"),
         btn("FAQ", "faq", callback_data="faq")],
        [btn("Пригласить друзей", "gift", callback_data="invite")],
    )


def back_main() -> InlineKeyboardMarkup:
    return _rows([_back()])


# -------------------------------------------------------------- session flow
def signal_kb(code: str) -> InlineKeyboardMarkup:
    """Legacy callers receive navigation, never a code-copy control."""
    return back_main()


def stop_kb() -> InlineKeyboardMarkup:
    return _rows([btn("Остановить", "stop", DANGER, callback_data="auto:stop")])


def after_session(mode: str, next_level: bool) -> InlineKeyboardMarkup:
    first = (btn("Следующий уровень", "next", SUCCESS, callback_data="auto:next") if next_level
             else btn(f"Запустить ещё · {mode_suffix(mode)}", "rocket", SUCCESS, callback_data="auto:start"))
    connect = ([_webapp_btn("Подключить Bybit", "wallet", "deposit", icon="wallet", style=PRIMARY)]
               if mode == config.MODE_DEMO else [])
    return _rows(
        [first],
        connect,
        [_webapp_btn("Открыть платформу", "trade", icon="platform", style=PRIMARY),
         btn("FAQ", "faq", callback_data="faq")],
        [_back()],
    )


def no_mints() -> InlineKeyboardMarkup:
    return _rows(
        [btn(f"Пополнить {config.UNIT_TITLE}", "star", SUCCESS, callback_data="mints:buy")],
        [btn("Колесо Фортуны", "wheel", callback_data="wheel"),
         btn("Пригласить друзей", "gift", callback_data="invite")],
    )


# ------------------------------------------------------------------ account
def account_kb(mode: str) -> InlineKeyboardMarkup:
    return _rows(
        [_webapp_btn("Пополнить", "wallet", "deposit", icon="card", style=SUCCESS)],
        [btn("Вывести", "withdraw", callback_data="withdraw"),
         btn("Настройки", "settings", callback_data="settings")],
        [btn("Обновить", "refresh", callback_data="account:refresh"),
         btn(f"Счёт · {mode_suffix(mode)}", "demo" if mode == config.MODE_DEMO else "live", PRIMARY,
             callback_data="modes")],
        [_back()],
    )


def modes_kb(current: str, has_keys: dict) -> InlineKeyboardMarkup:
    rows = []
    for mode in config.MODES:
        active = mode == current
        locked = not (mode == config.MODE_DEMO or has_keys.get(mode))
        label = {"demo": "DEMO ($10,000)", "testnet": "BYBIT TESTNET", "mainnet": "BYBIT MAINNET"}[mode]
        icon = "check" if active else ("lock" if locked else ("demo" if mode == config.MODE_DEMO else "live"))
        rows.append([btn(label, icon, SUCCESS if active else None, callback_data=f"mode:{mode}")])
    rows.append([_webapp_btn("Подключить API Bybit", "wallet", "deposit", icon="key", style=PRIMARY)])
    rows.append([_back("Назад", "account")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def settings_kb() -> InlineKeyboardMarkup:
    return _rows(
        [btn("Стратегия автотрейдинга", "target", callback_data="levels")],
        [btn("Экспирация", "clock", callback_data="settings:exp"),
         btn("Язык", "lang", callback_data="settings:lang")],
        [_webapp_btn("Тема и уведомления", "settings", "settings", icon="bell")],
        [_back("Назад", "account")],
    )


def expiration_kb(current: str) -> InlineKeyboardMarkup:
    btns = [btn(k, "check" if k == current else None, SUCCESS if k == current else None, callback_data=f"exp:{k}")
            for k in config.EXPIRATIONS]
    return InlineKeyboardMarkup(inline_keyboard=[btns[:3], btns[3:], [_back("Назад", "settings")]])


def lang_kb(current: str) -> InlineKeyboardMarkup:
    return _rows(
        [btn("Русский", "check" if current == "ru" else None, SUCCESS if current == "ru" else None,
             callback_data="lang:ru"),
         btn("English", "check" if current == "en" else None, SUCCESS if current == "en" else None,
             callback_data="lang:en")],
        [_back("Назад", "settings")],
    )


def levels_kb(selected: int, unlocked: int) -> InlineKeyboardMarkup:
    rows = []
    for lv in config.LEVELS:
        if lv.id <= unlocked:
            active = lv.id == selected
            rows.append([btn(f"{lv.id}. {lv.name} · риск {lv.risk_pct:g}%", "check" if active else None,
                             SUCCESS if active else None, callback_data=f"level:{lv.id}")])
        else:
            rows.append([btn(f"{lv.id}. {lv.name} · от ${lv.min_deposit:,.0f}", "lock", callback_data=f"level:{lv.id}")])
    rows.append([_back()])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def mints_kb() -> InlineKeyboardMarkup:
    return _rows(
        [btn(f"Пополнить {config.UNIT_TITLE}", "star", SUCCESS, callback_data="mints:buy")],
        [btn("Колесо Фортуны", "wheel", callback_data="wheel"),
         btn("Пригласить друзей", "gift", callback_data="invite")],
        [_back()],
    )


def packages_kb() -> InlineKeyboardMarkup:
    rows = []
    for i, p in enumerate(config.MINT_PACKAGES):
        bonus = f" +{p['bonus']} бонус" if p["bonus"] else ""
        rows.append([btn(f"{config.units(p['mints'])}{bonus} — {p['stars']} ⭐", "diamond" if i else "coin",
                         SUCCESS if i == 1 else None, callback_data=f"buy:{p['id']}")])
    rows.append([_back("Назад", "mints")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def wheel_kb(can_spin: bool) -> InlineKeyboardMarkup:
    first = (btn("Крутить", "wheel", SUCCESS, callback_data="wheel:spin") if can_spin
             else btn("Приходите позже", "clock", callback_data="wheel"))
    return _rows([first], [_back()])


def deposit_kb() -> InlineKeyboardMarkup:
    return _rows(
        [_webapp_btn("Пополнить на платформе", "wallet", "deposit:addr", icon="platform", style=SUCCESS)],
        [btn("Адрес депозита здесь", "bank", SUCCESS, callback_data="deposit:addr")],
        [btn("Где взять API-ключи", "key", PRIMARY, url=BYBIT_API_URL)],
        [_back()],
    )


def networks_kb() -> InlineKeyboardMarkup:
    rows = [[btn(v["label"], "coin", PRIMARY, callback_data=f"deposit:net:{k}")]
            for k, v in config.DEPOSIT_NETWORKS.items()]
    rows.append([_back("Назад", "deposit")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def deposit_sync_kb() -> InlineKeyboardMarkup:
    return _rows(
        [btn("Зачислить на торговый счёт", "withdraw", SUCCESS, callback_data="deposit:sync")],
        [btn("Мой аккаунт", "user", callback_data="account")],
        [_back()],
    )


def withdraw_kb() -> InlineKeyboardMarkup:
    return _rows(
        [btn("Вывести на Bybit", "withdraw", SUCCESS, url=BYBIT_WITHDRAW_URL)],
        [_back()],
    )


def invite_kb(link: str) -> InlineKeyboardMarkup:
    share = f"https://t.me/share/url?url={link}&text=" + quote(f"{config.BRAND} — автотрейд, который записывает каждую сделку. Без обещаний прибыли.")
    return _rows(
        [btn("Поделиться ссылкой", "share", SUCCESS, url=share)],
        [btn("Скопировать ссылку", "copy", PRIMARY, copy_text=CopyTextButton(text=link))],
        [_back()],
    )


def faq_kb(items: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    rows = [[btn(q, callback_data=f"faq:{i}")] for i, (q, _a) in enumerate(items)]
    rows.append([_back()])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def faq_back() -> InlineKeyboardMarkup:
    return _rows([_back("К вопросам", "faq")], [_back()])


def trade_closed_kb() -> InlineKeyboardMarkup:
    return _rows([_webapp_btn("Открыть историю", "history", icon="history", style=PRIMARY)])

