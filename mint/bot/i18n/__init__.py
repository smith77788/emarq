"""Интернационализация MINT AUTOBOT.

Архитектура — по образцу phantom (services/i18n), адаптирована под MINT:
- маппим Telegram language_code → нашу 2-буквенную локаль через _LANG_MAP;
- тексты лежат в bot/i18n/locales/{lang}/messages.json;
- t(key, lang, **kwargs) → перевод с фолбэком на EN, затем на сам ключ.
  Пока локаль не переведена (нет messages.json / ключа) — лид видит EN, бот не ломается.
- У MINT нет своих каналов (в отличие от phantom) — CIS-cohort / pick_channel_url не нужны.

Публичное API:
    detect_lang(tg_lang_code) -> str   # TG-код → наша локаль
    t(key, lang, **kwargs) -> str      # перевод ключа
    available_langs() -> list[str]     # локали с непустым messages.json (для кнопки «Язык»)
    LANG_LABELS: dict[str, str]        # «🇷🇺 Русский» и т.п. для кнопок
"""
from __future__ import annotations

import contextvars
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# Язык текущего апдейта (ставит i18n-middleware один раз на лида). t() читает его
# сам — не нужно таскать lang через все билдеры/хендлеры. asyncio-task-local.
_current_lang: contextvars.ContextVar[str] = contextvars.ContextVar("mint_lang", default="en")


def set_current_lang(lang: str) -> None:
    """Выставить язык текущего апдейта (из middleware или после смены в настройках)."""
    _current_lang.set(lang if lang in SUPPORTED_LANGS else DEFAULT_LANG)


def get_current_lang() -> str:
    return _current_lang.get()

# Полный набор как в phantom (под реальное гео трафика). Контент доливается по локалям;
# пока нет перевода — фолбэк EN (см. t()).
SUPPORTED_LANGS: tuple[str, ...] = (
    "ru", "uk", "en", "es", "pt", "de", "fr", "ar", "hi", "id", "it",
    "pl", "cs", "sv", "fi", "da", "nl", "ja", "ko",
    "tr", "vi", "th", "bn", "ur", "sw", "fa", "am", "mk", "sr",
    "he", "hu",  # Hebrew (RTL, Israel) + Magyar (Hungary)
    "el", "ro", "ms",  # Greek + Romanian + Malay
    "ph", "en-NG",  # Filipino (Taglish) + Naija-flavored English — как в phantom
)
DEFAULT_LANG = "en"

# Подписи для кнопки «Язык» (флаг + родное имя). Только для реально доступных локалей.
LANG_LABELS: dict[str, str] = {
    "ru": "🇷🇺 Русский", "uk": "🇺🇦 Українська", "en": "🇬🇧 English",
    "es": "🇪🇸 Español", "pt": "🇵🇹 Português", "de": "🇩🇪 Deutsch",
    "fr": "🇫🇷 Français", "ar": "🇸🇦 العربية", "hi": "🇮🇳 हिन्दी",
    "id": "🇮🇩 Indonesia", "it": "🇮🇹 Italiano", "pl": "🇵🇱 Polski",
    "cs": "🇨🇿 Čeština", "sv": "🇸🇪 Svenska", "fi": "🇫🇮 Suomi",
    "da": "🇩🇰 Dansk", "nl": "🇳🇱 Nederlands", "ja": "🇯🇵 日本語",
    "ko": "🇰🇷 한국어", "tr": "🇹🇷 Türkçe", "vi": "🇻🇳 Tiếng Việt",
    "th": "🇹🇭 ไทย", "bn": "🇧🇩 বাংলা", "ur": "🇵🇰 اردو",
    "sw": "🇰🇪 Kiswahili", "fa": "🇮🇷 فارسی", "am": "🇪🇹 አማርኛ",
    "mk": "🇲🇰 Македонски", "sr": "🇷🇸 Српски",
    "he": "🇮🇱 עברית", "hu": "🇭🇺 Magyar",
    "el": "🇬🇷 Ελληνικά", "ro": "🇷🇴 Română", "ms": "🇲🇾 Melayu",
    "ph": "🇵🇭 Filipino", "en-NG": "🇳🇬 Naija English",
}

# Telegram language_code → наша локаль. Регионы/варианты схлопываются в базовую.
_LANG_MAP: dict[str, str] = {
    "ru": "ru", "be": "ru", "kk": "ru", "ky": "ru", "tg": "ru", "tt": "ru",
    "uz": "ru", "az": "ru", "hy": "ru", "mo": "ru",
    "uk": "uk",
    "en": "en", "en-us": "en", "en-gb": "en", "en-ng": "en-NG",
    "ph": "ph", "fil": "ph", "tl": "ph",
    "es": "es", "es-es": "es", "es-mx": "es", "es-ar": "es",
    "pt": "pt", "pt-br": "pt", "pt-pt": "pt",
    "de": "de", "de-de": "de", "de-at": "de", "de-ch": "de",
    "fr": "fr", "fr-fr": "fr", "fr-ca": "fr",
    "ar": "ar", "ar-sa": "ar", "ar-ae": "ar", "ar-eg": "ar",
    "hi": "hi", "hi-in": "hi",
    "id": "id",
    "ms": "ms", "ms-my": "ms", "ms-bn": "ms",
    "it": "it", "it-it": "it",
    "pl": "pl", "pl-pl": "pl",
    "cs": "cs", "cs-cz": "cs",
    "sv": "sv", "sv-se": "sv", "sv-fi": "sv",
    "fi": "fi", "fi-fi": "fi",
    "da": "da", "da-dk": "da",
    "nl": "nl", "nl-nl": "nl", "nl-be": "nl",
    "ja": "ja", "ja-jp": "ja",
    "ko": "ko", "ko-kr": "ko",
    "tr": "tr", "tr-tr": "tr",
    "vi": "vi", "vi-vn": "vi",
    "th": "th", "th-th": "th",
    "bn": "bn", "bn-bd": "bn", "bn-in": "bn",
    "ur": "ur", "ur-pk": "ur", "ur-in": "ur",
    "sw": "sw", "sw-ke": "sw", "sw-tz": "sw",
    "fa": "fa", "fa-ir": "fa", "fa-af": "fa",
    "am": "am", "am-et": "am",
    "mk": "mk", "mk-mk": "mk",
    "sr": "sr", "sr-latn": "sr", "sr-cyrl": "sr", "sr-rs": "sr",
    "bs": "sr", "hr": "sr", "me": "sr", "sh": "sr",
    "he": "he", "he-il": "he", "iw": "he",  # iw = legacy Hebrew code
    "hu": "hu", "hu-hu": "hu",
    "el": "el", "el-gr": "el", "el-cy": "el",
    "ro": "ro", "ro-ro": "ro", "ro-md": "ro",
}

_BASE_DIR = Path(__file__).resolve().parent
_translations: dict[str, dict[str, str]] = {}


def _load() -> None:
    for lang in SUPPORTED_LANGS:
        path = _BASE_DIR / "locales" / lang / "messages.json"
        if path.exists():
            try:
                _translations[lang] = json.loads(path.read_text(encoding="utf-8"))
            except Exception as e:  # noqa: BLE001 — bad json never crashes the bot
                logger.warning("i18n: bad json for %s: %s", lang, e)
                _translations[lang] = {}
        else:
            _translations[lang] = {}
    en_keys = len(_translations.get(DEFAULT_LANG, {}))
    logger.info("i18n loaded: %d locales, %d keys in %s", len(_translations), en_keys, DEFAULT_LANG)


# Single-country languages → their dominant country. Used as a COARSE geo guess
# when a lead arrives via a plain t.me deep-link (no IP available). Multi-country
# languages (en, es, ar, pt, zh, …) are intentionally absent — guessing US for en
# is worse than leaving geo empty for the real-IP capture to fill later.
_LANG_COUNTRY: dict[str, str] = {
    "de": "DE", "fr": "FR", "it": "IT", "fa": "IR", "pl": "PL", "uk": "UA",
    "ru": "RU", "tr": "TR", "id": "ID", "hi": "IN", "vi": "VN", "ja": "JP",
    "ko": "KR", "nl": "NL", "sv": "SE", "cs": "CZ", "da": "DK", "fi": "FI",
    "ms": "MY",
    "el": "GR", "he": "IL", "th": "TH", "ro": "RO", "hu": "HU", "bg": "BG",
    "sk": "SK", "hr": "HR", "sr": "RS", "lt": "LT", "lv": "LV", "et": "EE",
    "ka": "GE", "hy": "AM", "az": "AZ", "kk": "KZ", "uz": "UZ", "mk": "MK",
    "sq": "AL", "bn": "BD", "ur": "PK", "am": "ET", "tl": "PH",
}


def country_from_lang_code(tg_lang_code: str | None) -> str | None:
    """COARSE country from a lead's Telegram language_code. A region subtag wins
    (`en-US` → US); otherwise map single-country languages only. None when the
    language maps to many countries — never guess. This fills an empty geo so a
    lead isn't stuck on the server-side PL; a real-IP capture later overrides it."""
    if not tg_lang_code:
        return None
    c = tg_lang_code.strip().lower()
    if "-" in c:
        region = c.rsplit("-", 1)[-1]
        if len(region) == 2 and region.isalpha():
            return region.upper()
    return _LANG_COUNTRY.get(c[:2])


def detect_lang(tg_lang_code: str | None) -> str:
    """Telegram language_code → локаль. ШЕФ 30.11: бот говорит на языке клиента лида — любой
    язык с готовым переводом (pt-pt → pt, es → es, ...). СНГ-языки → ru (uk → uk), en-NG → пиджин.
    Нет перевода → английский. Ручной выбор в настройках (lang_locked) имеет приоритет."""
    if not tg_lang_code:
        return DEFAULT_LANG
    code = tg_lang_code.lower().strip()
    lang = _LANG_MAP.get(code) or _LANG_MAP.get(code[:2], DEFAULT_LANG)
    return lang if _translations.get(lang) else "en"


# Гео → язык страны (ШЕФ 30.11: «всем на их локали»). Только страны с одним доминирующим
# языком. Англоязычные/многоязычные (US, GB, NG, IN, ZA, PH, KE, GH, CA, ...) — не здесь:
# там остаётся язык Telegram-клиента.
_COUNTRY_LANG: dict[str, str] = {
    "DE": "de", "AT": "de", "CH": "de", "LI": "de",
    "IL": "he",
    "ES": "es", "MX": "es", "AR": "es", "CO": "es", "CL": "es", "PE": "es", "VE": "es",
    "EC": "es", "GT": "es", "CU": "es", "BO": "es", "DO": "es", "HN": "es", "PY": "es",
    "SV": "es", "NI": "es", "CR": "es", "PA": "es", "UY": "es", "PR": "es", "GQ": "es",
    "PT": "pt", "BR": "pt", "AO": "pt", "MZ": "pt", "CV": "pt", "GW": "pt", "ST": "pt", "TL": "pt",
    "FR": "fr", "MC": "fr", "SN": "fr", "CI": "fr", "ML": "fr", "BF": "fr", "NE": "fr",
    "TG": "fr", "BJ": "fr", "GN": "fr", "GA": "fr", "CG": "fr", "CD": "fr", "MG": "fr",
    "SA": "ar", "AE": "ar", "EG": "ar", "IQ": "ar", "JO": "ar", "KW": "ar", "QA": "ar",
    "BH": "ar", "OM": "ar", "YE": "ar", "LB": "ar", "SY": "ar", "LY": "ar", "SD": "ar",
    "DZ": "ar", "MA": "ar", "TN": "ar", "PS": "ar",
    "IT": "it", "SM": "it", "PL": "pl", "CZ": "cs", "SE": "sv", "FI": "fi", "DK": "da",
    "NL": "nl", "JP": "ja", "KR": "ko", "TR": "tr", "VN": "vi", "TH": "th", "BD": "bn",
    "PK": "ur", "TZ": "sw", "IR": "fa", "AF": "fa", "ET": "am", "MK": "mk", "RS": "sr",
    "BA": "sr", "HR": "sr", "ME": "sr", "HU": "hu", "GR": "el", "CY": "el", "RO": "ro",
    "MD": "ro", "MY": "ms", "BN": "ms", "ID": "id", "UA": "uk",
    "RU": "ru", "BY": "ru", "KZ": "ru", "KG": "ru", "TJ": "ru", "UZ": "ru", "AM": "ru",
    "AZ": "ru", "TM": "ru", "GE": "ru",
}
_CIS = frozenset({"RU", "BY", "KZ", "KG", "TJ", "UZ", "AM", "AZ", "MD", "UA", "GE", "TM"})


def resolve_lang(tg_lang_code: str | None, country: str | None) -> str:
    """Итоговый язык лида (ШЕФ 30.11). Клиент Telegram на не-английском языке с переводом →
    он (лид сам так выбрал: испанец в DE остаётся es). Клиент английский/без перевода → язык
    страны по гео. ru-клиент вне СНГ → язык страны (или en)."""
    cc = (country or "").upper()
    tg = detect_lang(tg_lang_code)
    geo = _COUNTRY_LANG.get(cc)
    geo = geo if geo and _translations.get(geo) else None
    if tg == "ru":
        return "ru" if (not cc or cc in _CIS) else (geo or "en")
    if tg not in ("en", "en-NG"):
        return tg
    return geo or tg


def all_variants(key: str) -> set[str]:
    """Текст ключа во ВСЕХ загруженных локалях — для фильтров reply-кнопок:
    лид шлёт локализованную подпись, а сматчить надо независимо от его языка."""
    out = {t.get(key) for t in _translations.values() if t.get(key)}
    return {v for v in out if v}


def available_langs() -> list[str]:
    """Локали с непустым messages.json — именно их показывает кнопка «Язык».
    Порядок — как в SUPPORTED_LANGS (ru/uk/en первыми)."""
    return [l for l in SUPPORTED_LANGS if _translations.get(l)]


def _emoji_vars() -> dict[str, str]:
    """Готовые <tg-emoji> теги для подстановки в тексты по {E_*}-плейсхолдерам.
    Самодостаточны: премиум-рендер у владельца, обычный glyph у остальных.
    Ленивая сборка (импорт premium_emoji не на уровне модуля — избегаем циклов)."""
    global _EMOJI
    if _EMOJI is None:
        from bot.premium_emoji import (
            BOLT, BOLT_ALT, BRAIN, CHART_BARS, CHART_UP, DIAMOND, DOLLAR,
            FINGER_DOWN, FIRE, GAME, GIFT, GLOBE, GREEN, HOURGLASS, HOUSE, MINT,
            MONEY, MONEY_WINGS, QUESTION, RED, REFRESH, ROBOT, ROCKET, SLOT, TROPHY, emoji,
        )
        _EMOJI = {
            "E_ROCKET": emoji(ROCKET, "🚀"), "E_MONEY": emoji(MONEY, "💰"),
            "E_DIAMOND": emoji(DIAMOND, "💎"), "E_GAME": emoji(GAME, "🎮"),
            "E_GLOBE": emoji(GLOBE, "🌍"), "E_HOURGLASS": emoji(HOURGLASS, "⌛️"),
            "E_TROPHY": emoji(TROPHY, "🏆"), "E_QUESTION": emoji(QUESTION, "❓"),
            "E_GIFT": emoji(GIFT, "🧧"), "E_HOUSE": emoji(HOUSE, "🏠"),
            "E_MINT": emoji(MINT, "🔥"), "E_GREEN": emoji(GREEN, "🟢"),
            "E_RED": emoji(RED, "🔴"), "E_BOLT": emoji(BOLT, "⚡️"),
            "E_BRAIN": emoji(BRAIN, "🧠"), "E_FINGER": emoji(FINGER_DOWN, "👇"),
            "E_SLOT": emoji(SLOT, "🎰"),
            "E_ROBOT": emoji(ROBOT, "🤖"), "E_MONEY_WINGS": emoji(MONEY_WINGS, "💸"),
            "E_CHARTB": emoji(CHART_BARS, "📊"), "E_FIRE": emoji(FIRE, "🔥"),
            "E_REFRESH": emoji(REFRESH, "🔄"), "E_DOLLAR": emoji(DOLLAR, "💵"),
            "E_CHARTUP": emoji(CHART_UP, "📈"), "E_BOLT2": emoji(BOLT_ALT, "⚡️"),
            "E_CANDLE": emoji(CHART_BARS, "📊"),
        }
    return _EMOJI


_EMOJI: dict[str, str] | None = None


def t(key: str, lang: str | None = None, **kwargs) -> str:
    """Перевод ключа. lang не задан → язык текущего апдейта (ContextVar).
    Фолбэк: локаль → EN → сам ключ. В текст подставляются {E_*}-эмодзи и kwargs."""
    if lang is None:
        lang = _current_lang.get()
    text = _translations.get(lang, {}).get(key)
    if text is None:
        text = _translations.get(DEFAULT_LANG, {}).get(key, key)
    if "{" in text:
        try:
            text = text.format(**_emoji_vars(), **kwargs)
        except (KeyError, IndexError, ValueError) as e:
            logger.warning("i18n format failed for %r (%s): %s", key, lang, e)
    return text


_load()
