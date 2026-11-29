"""Inline, reply and WebApp keyboards."""
from __future__ import annotations

from urllib.parse import quote

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)

import config

BYBIT_WITHDRAW_URL = "https://www.bybit.com/user/assets/withdraw"
BYBIT_API_URL = "https://www.bybit.com/app/user/api-management"


def webapp_enabled() -> bool:
    """Telegram only accepts https:// Mini App URLs."""
    return config.WEBAPP_URL.startswith("https://")


def webapp_url(tab: str | None = None) -> str:
    return f"{config.WEBAPP_URL}/?tab={tab}" if tab else f"{config.WEBAPP_URL}/"


def _webapp_btn(text: str, tab: str | None = None, fallback: str = "menu:webapp_off") -> InlineKeyboardButton:
    if webapp_enabled():
        return InlineKeyboardButton(text=text, web_app=WebAppInfo(url=webapp_url(tab)))
    return InlineKeyboardButton(text=text, callback_data=fallback)


def _rows(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


def mode_suffix(mode: str) -> str:
    return config.MODE_LABELS.get(mode, "DEMO")


# ----------------------------------------------------------------- main menu
def main_menu(mode: str) -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text=f"Запустить автотрейд · {mode_suffix(mode)}", callback_data="auto:start")],
        [_webapp_btn("Пополнить / API", "wallet", "deposit"),
         InlineKeyboardButton(text="Мой аккаунт", callback_data="account")],
        [InlineKeyboardButton(text=config.UNIT_TITLE, callback_data="mints"),
         InlineKeyboardButton(text="Уровни", callback_data="levels")],
        [InlineKeyboardButton(text="Колесо Фортуны", callback_data="wheel"),
         InlineKeyboardButton(text="FAQ", callback_data="faq")],
        [InlineKeyboardButton(text="Пригласить друзей", callback_data="invite")],
    )


def back_main() -> InlineKeyboardMarkup:
    return _rows([InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")])


# -------------------------------------------------------------- session flow
def signal_kb(code: str) -> InlineKeyboardMarkup:
    return _rows([InlineKeyboardButton(text="Копировать код", copy_text=CopyTextButton(text=code[:256]))])


def stop_kb() -> InlineKeyboardMarkup:
    return _rows([InlineKeyboardButton(text="Остановить", callback_data="auto:stop")])


def after_session(mode: str, next_level: bool) -> InlineKeyboardMarkup:
    first = (InlineKeyboardButton(text="Следующий уровень", callback_data="auto:next") if next_level
             else InlineKeyboardButton(text=f"Запустить ещё · {mode_suffix(mode)}", callback_data="auto:start"))
    connect = [_webapp_btn("Подключить Bybit", "wallet", "deposit")] if mode == config.MODE_DEMO else []
    return _rows(
        [first],
        connect,
        [_webapp_btn("Открыть платформу", "trade"), InlineKeyboardButton(text="FAQ", callback_data="faq")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def no_mints() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text=f"Пополнить {config.UNIT_TITLE}", callback_data="mints:buy")],
        [InlineKeyboardButton(text="Колесо Фортуны", callback_data="wheel"),
         InlineKeyboardButton(text="Пригласить друзей", callback_data="invite")],
    )


# ------------------------------------------------------------------ account
def account_kb(mode: str) -> InlineKeyboardMarkup:
    return _rows(
        [_webapp_btn("Пополнить", "wallet", "deposit")],
        [InlineKeyboardButton(text="Вывести", callback_data="withdraw"),
         InlineKeyboardButton(text="Настройки", callback_data="settings")],
        [InlineKeyboardButton(text="Обновить", callback_data="account:refresh"),
         InlineKeyboardButton(text=f"Счёт · {mode_suffix(mode)}", callback_data="modes")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def modes_kb(current: str, has_keys: dict) -> InlineKeyboardMarkup:
    rows = []
    for mode in config.MODES:
        mark = "● " if mode == current else ""
        lock = "" if mode == config.MODE_DEMO or has_keys.get(mode) else " 🔒"
        label = {"demo": "DEMO ($10,000)", "testnet": "BYBIT TESTNET", "mainnet": "BYBIT MAINNET"}[mode]
        rows.append([InlineKeyboardButton(text=f"{mark}{label}{lock}", callback_data=f"mode:{mode}")])
    rows.append([_webapp_btn("Подключить API Bybit", "wallet", "deposit")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="account")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def settings_kb() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text="Стратегия автотрейдинга", callback_data="levels")],
        [InlineKeyboardButton(text="Экспирация", callback_data="settings:exp"),
         InlineKeyboardButton(text="Язык", callback_data="settings:lang")],
        [_webapp_btn("Тема и уведомления", "settings", "settings")],
        [InlineKeyboardButton(text="← Назад", callback_data="account")],
    )


def expiration_kb(current: str) -> InlineKeyboardMarkup:
    btns = [InlineKeyboardButton(text=("● " if k == current else "") + k, callback_data=f"exp:{k}")
            for k in config.EXPIRATIONS]
    return InlineKeyboardMarkup(inline_keyboard=[btns[:3], btns[3:],
                                                 [InlineKeyboardButton(text="← Назад", callback_data="settings")]])


def lang_kb(current: str) -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text=("● " if current == "ru" else "") + "Русский", callback_data="lang:ru"),
         InlineKeyboardButton(text=("● " if current == "en" else "") + "English", callback_data="lang:en")],
        [InlineKeyboardButton(text="← Назад", callback_data="settings")],
    )


def levels_kb(selected: int, unlocked: int) -> InlineKeyboardMarkup:
    rows = []
    for lv in config.LEVELS:
        if lv.id <= unlocked:
            mark = "● " if lv.id == selected else ""
            rows.append([InlineKeyboardButton(text=f"{mark}{lv.id}. {lv.name} · риск {lv.risk_pct:g}%",
                                              callback_data=f"level:{lv.id}")])
        else:
            rows.append([InlineKeyboardButton(text=f"🔒 {lv.id}. {lv.name}", callback_data=f"level:{lv.id}")])
    rows.append([InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def mints_kb() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text=f"Пополнить {config.UNIT_TITLE}", callback_data="mints:buy")],
        [InlineKeyboardButton(text="Колесо Фортуны", callback_data="wheel"),
         InlineKeyboardButton(text="Пригласить друзей", callback_data="invite")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def packages_kb() -> InlineKeyboardMarkup:
    rows = []
    for p in config.MINT_PACKAGES:
        bonus = f" +{p['bonus']} бонус" if p["bonus"] else ""
        rows.append([InlineKeyboardButton(text=f"{config.units(p['mints'])}{bonus} — {p['stars']} ⭐",
                                          callback_data=f"buy:{p['id']}")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="mints")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def wheel_kb(can_spin: bool) -> InlineKeyboardMarkup:
    first = (InlineKeyboardButton(text="Крутить", callback_data="wheel:spin") if can_spin
             else InlineKeyboardButton(text="Приходите позже", callback_data="wheel"))
    return _rows([first], [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")])


def deposit_kb() -> InlineKeyboardMarkup:
    return _rows(
        [_webapp_btn("Пополнить на платформе", "wallet", "deposit:addr")],
        [InlineKeyboardButton(text="Адрес депозита здесь", callback_data="deposit:addr")],
        [InlineKeyboardButton(text="Где взять API-ключи", url=BYBIT_API_URL)],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def networks_kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=v["label"], callback_data=f"deposit:net:{k}")]
            for k, v in config.DEPOSIT_NETWORKS.items()]
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="deposit")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def deposit_sync_kb() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text="Зачислить на торговый счёт", callback_data="deposit:sync")],
        [InlineKeyboardButton(text="Мой аккаунт", callback_data="account")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def withdraw_kb() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text="Вывести на Bybit", url=BYBIT_WITHDRAW_URL)],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def invite_kb(link: str) -> InlineKeyboardMarkup:
    share = f"https://t.me/share/url?url={link}&text=" + quote(f"{config.BRAND} — автотрейд, который записывает каждую сделку. Без обещаний прибыли.")
    return _rows(
        [InlineKeyboardButton(text="Поделиться ссылкой", url=share)],
        [InlineKeyboardButton(text="Скопировать ссылку", copy_text=CopyTextButton(text=link))],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def faq_kb(items: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=q, callback_data=f"faq:{i}")] for i, (q, _a) in enumerate(items)]
    rows.append([InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def faq_back() -> InlineKeyboardMarkup:
    return _rows([InlineKeyboardButton(text="← К вопросам", callback_data="faq")],
                 [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")])


def trade_closed_kb() -> InlineKeyboardMarkup:
    return _rows([_webapp_btn("Открыть историю", "history")])


# ------------------------------------------------------------ warm-up funnel
def welcome_kb() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text="▶ Смотреть разминку", callback_data="auto:start")],
        [_webapp_btn("Открыть платформу", "trade"), InlineKeyboardButton(text="Как это работает", callback_data="faq")],
    )


def returning_kb(next_level: int | None) -> InlineKeyboardMarkup:
    first = (InlineKeyboardButton(text=f"▶ Продолжить · уровень {next_level}", callback_data="auto:start")
             if next_level else InlineKeyboardButton(text="Запустить ещё · DEMO", callback_data="auto:start"))
    return _rows(
        [first],
        [_webapp_btn("Подключить Bybit", "wallet", "deposit")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    )


def funnel_final() -> InlineKeyboardMarkup:
    return _rows(
        [InlineKeyboardButton(text="Забрать награду", callback_data="funnel:reward")],
        [InlineKeyboardButton(text="Продолжить на демо", callback_data="auto:start")],
    )


def funnel_reward() -> InlineKeyboardMarkup:
    rows = [
        [_webapp_btn("Подключить Bybit", "wallet", "deposit")],
        [InlineKeyboardButton(text="Уровни по депозиту", callback_data="levels")],
    ]
    if config.SUPPORT_USERNAME:
        rows.append([InlineKeyboardButton(text="Написать менеджеру", url=f"https://t.me/{config.SUPPORT_USERNAME}")])
    rows.append([InlineKeyboardButton(text="Продолжить на демо", callback_data="auto:start")])
    return _rows(*rows)


def funnel_remind() -> InlineKeyboardMarkup:
    return _rows(
        [_webapp_btn("Подключить Bybit", "wallet", "deposit")],
        [InlineKeyboardButton(text="Что я получу", callback_data="funnel:reward"),
         InlineKeyboardButton(text="Не напоминать", callback_data="funnel:off")],
    )
