"""Native, compact Telegram reply keyboard for the registered MINT menu."""
from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from bot.config import settings
from bot.i18n import all_variants, available_langs, get_current_lang, t
from bot.premium_emoji import ALLOWED, CARD, GIFT, GLOBE, HOUSE, MINT, PERSON, QUESTION, ROCKET, SLOT, TROPHY

# Use only identifiers from the owner's approved emoji registry. Keep fallback
# labels as actual reply text because Telegram sends only text for these taps.
_BUTTONS = {
    "launch_demo": ("btn_launch_demo", ROCKET, "success", "🚀"),
    "launch_real": ("btn_launch_real", ROCKET, "primary", "🚀"),
    "home": ("btn_home", HOUSE, None, "🏠"),
    "topup": ("btn_topup", CARD, None, "💳"),
    "account": ("btn_account", PERSON, None, "👤"),
    "wheel": ("btn_wheel", SLOT, None, "🎡"),
    "mints": ("btn_mints", MINT, None, "🪙"),
    "levels": ("btn_levels", TROPHY, None, "🏆"),
    "invite": ("btn_invite", GIFT, None, "🎁"),
    "round": (None, GLOBE, None, "🌍"),
    "faq": ("btn_faq", QUESTION, None, "❓"),
}
_SHORT = {
    "ru": {"launch_demo": "Автотрейд · демо", "launch_real": "Автотрейд · реал",
           "home": "Главное меню", "account": "Аккаунт", "wheel": "Колесо",
           "invite": "Пригласить", "round": "Мировой раунд"},
    "uk": {"launch_demo": "Автотрейд · демо", "launch_real": "Автотрейд · реал",
           "home": "Меню", "account": "Акаунт", "round": "Світовий раунд"},
    "en": {"launch_demo": "Autotrade · Demo", "launch_real": "Autotrade · Live",
           "home": "Menu", "account": "Account"},
}


def _label(key: str, lang: str) -> str:
    label = _SHORT.get(lang, {}).get(key)
    if label:
        return label
    if key == "round":
        return "World Round"
    return t(_BUTTONS[key][0], lang=lang)


def reply_texts(key: str) -> set[str]:
    """Match the current keyboard, its fallback, and already-shown old buttons."""
    glyph = _BUTTONS[key][3]
    labels = {_label(key, lang) for lang in (*available_langs(), "en")}
    if key == "home":
        labels.add("Меню")
    return all_variants("rbtn_" + key) | labels | {f"{glyph} {label}" for label in labels}


# Include the compact layout shipped before the unified menu.
LEGACY_TEXTS = frozenset().union(*(reply_texts(key) for key in (
    "launch_demo", "launch_real", "home", "topup", "account", "faq",
)))
MENU_TEXTS = frozenset().union(*(reply_texts(key) for key in _BUTTONS))


def _button(key: str, *, decorated: bool) -> KeyboardButton:
    _, icon, style, glyph = _BUTTONS[key]
    label = _label(key, get_current_lang())
    if not decorated or icon not in ALLOWED:
        return KeyboardButton(text=f"{glyph} {label}")
    return KeyboardButton(text=label, icon_custom_emoji_id=icon, style=style)


def main_reply_kb(mode_demo: bool = True, administrator: bool = False,
                  *, decorated: bool = True) -> ReplyKeyboardMarkup:
    launch = "launch_demo" if mode_demo else "launch_real"
    rows = [[_button(key, decorated=decorated) for key in row] for row in (
        (launch,), ("topup", "account"), ("wheel", "mints"), ("levels", "invite"),
        ("round", "faq") if settings.mint_extras_enabled else ("faq",), ("home",),
    )]
    if administrator:
        # The dedicated console matches this exact text and verifies membership.
        rows.append([KeyboardButton(text="Администрирование")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)
