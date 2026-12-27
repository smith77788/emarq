"""i18n-middleware: на каждый апдейт выставляет язык лида в ContextVar.

Источник языка (по приоритету):
  1. lead.lang — явный выбор лида в настройках (кнопка «Язык»);
  2. detect_lang(telegram language_code) — если лид ещё не выбирал.
Так t() по всему коду отдаёт текст на нужном языке без проброса lang вручную.
Запись выбора в БД — в cmd_start (первый detect) и в cb_set_lang (ручная смена),
здесь только чтение — апдейтов много, лишние write не нужны.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User

from bot.db.database import get_lead, set_pref
from bot.i18n import detect_lang, resolve_lang, set_current_lang

logger = logging.getLogger("binodex.i18n")

# Русский оставляем только СНГ. Telegram может отдать ru-код лиду из Индии/Нигерии (ШЕФ 24.11:
# индус с английским TG получил русскую разминку и платёжку) — если реальный IP-гео уже известен
# и он не СНГ, ru → en.
_RU_GEO = frozenset({"RU", "BY", "KZ", "KG", "TJ", "UZ", "AM", "AZ", "MD", "UA", "GE", "TM"})


class I18nMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        lang = "en"  # мир по умолчанию EN; ru только для СНГ (через detect_lang/lead)
        if user is not None:
            try:
                lead = await get_lead(user.id)
                saved = (lead or {}).get("lang")
                lang = saved or detect_lang(user.language_code)
                cc = str((lead or {}).get("country") or "").upper()
                # ШЕФ 30.11: каждому — его локаль (язык TG-клиента, иначе язык страны по гео).
                # Ручной выбор (lang_locked) не трогаем. Пишем в БД — пуши читают lead.lang.
                if lead and not lead.get("lang_locked") and user.language_code:
                    want = resolve_lang(user.language_code, cc)
                    if want != saved:
                        await set_pref(user.id, "lang", want)
                        lang = want
                if lang == "ru" and cc and cc not in _RU_GEO and not (lead or {}).get("lang_locked"):
                    lang = "en"
            except Exception as exc:  # noqa: BLE001 — never block the update over i18n
                logger.debug("i18n middleware lookup failed: %s", exc)
                lang = detect_lang(user.language_code)
        set_current_lang(lang)
        return await handler(event, data)
