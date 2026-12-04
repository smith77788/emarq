"""Пуши «подпишись на канал» (ШЕФ 22.11.2026).

Пуш = ФОТО (скрин канала MINT TRADING) + капшн + 2 кнопки:
  «Подписаться на канал» — зелёная (success, 📣) → URL канала
  «Написать менеджеру»   — синяя (primary, 👤)   → URL менеджера ("mgr", как в warm_push)

Тексты — ШЕФа (RU-источник ниже, опечатки поправлены по его просьбе), переводы всех
36 локалей — bot/i18n/channel_push_locales.json. Подпись кнопки менеджера берётся из
calibration_locales.json (единая формулировка во всех пушах).

⚠️ Бонус +25 Минтов за подписку бот пока НЕ начисляет — механика (бот админ канала →
getChatMember → разово +25) строится вместе с подключением в планировщик. Расписание
отправки не задано — ждёт решения ШЕФа (схема: день 1 = цепочки шага, со 2-го дня — слои).
"""
from __future__ import annotations

import json
from pathlib import Path

from bot.premium_emoji import CHECK_CHANNEL, MEGAPHONE, MINT, PERSON, SMIRK, emoji

from bot.config import settings



def channel_url() -> str:
    """Ссылка на канал — читается при каждом пуше (меняется из админки, bot_links)."""
    return settings.community_url


SUBSCRIBE_BONUS_MINTS = 25

_ROOT = Path(__file__).resolve().parent.parent.parent
_LOCALE_FILE = _ROOT / "bot" / "i18n" / "channel_push_locales.json"
_CALIB_FILE = _ROOT / "bot" / "i18n" / "calibration_locales.json"


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return {}


_LOCALES: dict = _load(_LOCALE_FILE)
_CALIB: dict = _load(_CALIB_FILE)

# Фото пушей (скрины канала, прислал ШЕФ 22.11). Индекс = номер пуша.
PHOTOS: dict[int, Path] = {
    1: _ROOT / "bot" / "assets" / "channel_push" / "push_1.jpg",  # copy trading
    2: _ROOT / "bot" / "assets" / "channel_push" / "push_2.jpg",  # GTA VI
}

# RU-источник (verbatim ШЕФа + правка опечаток 22.11)
TEXTS: dict[int, str] = {
    1: ("{check}Не забудь подписаться на наш телеграм-канал — {url}\n\n"
        "Каждому подписчику мы дарим +{bonus} {mint} минтов и VIP-саппорт от меня лично 😉👇"),
    2: ("Не забудь, что в моём телеграм-канале ты получишь не только полезные скиллы по трейдингу {smirk}\n\n"
        "Также я часто раздаю бонусы и подарки — таким и должно быть идеальное комьюнити, что скажешь? 😌👇"),
}

# label, url-key ("channel"|"mgr"), style, icon
BTN: dict[str, tuple[str, str, str, str]] = {
    "channel": ("Подписаться на канал", "channel", "success", MEGAPHONE),
    "manager": ("Написать менеджеру", "mgr", "primary", PERSON),
}


def _fields() -> dict[str, str | int]:
    return {"check": emoji(CHECK_CHANNEL, "✅"), "smirk": emoji(SMIRK, "😏"),
            "mint": emoji(MINT, "🪙"), "url": channel_url(), "bonus": SUBSCRIBE_BONUS_MINTS}


def push(idx: int, *, lang: str = "ru") -> dict[str, object] | None:
    """Пуш-канала №idx на языке лида: {idx, photo, text, btns}. None — нет перевода
    (предохранитель: иностранцу RU не уйдёт)."""
    if idx not in TEXTS:
        return None
    loc = _LOCALES.get(lang)
    if loc is None and lang != "ru":
        return None
    tpl = (loc or {}).get("texts", {}).get(str(idx), TEXTS[idx])
    btns: list[tuple[str, str, str, str]] = []
    for key, (label, url_key, style, icon) in BTN.items():
        if key == "channel" and loc:
            label = loc.get("buttons", {}).get("channel", label)
        if key == "manager":
            label = _CALIB.get(lang, {}).get("buttons", {}).get("manager", label)
        btns.append((label, url_key, style, icon))
    return {"idx": idx, "photo": PHOTOS[idx], "text": tpl.format(**_fields()), "btns": btns}
