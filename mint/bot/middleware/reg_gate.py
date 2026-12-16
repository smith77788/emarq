"""Шлагбаум единого пути (ШЕФ 23.11.2026): /start → разминка → мини-апка-рега → демо → реал.

Лид, который НИ РАЗУ не регался и не прошёл ни одного уровня разминки, не может
попасть ни в какой экран бота мимо разминки — даже кнопкой из старого сообщения,
пуша, карточки колеса (они живут в чате вечно). Любой такой клик → его шаг разминки.

Пропускаем: кнопки самой разминки (wu:*), «Главное меню» (trade:start → deliver_entry
сам отправит в разминку) и старые чат-рег кнопки (сами ведут в to_reg_app → разминку).
«reg:intro» (экран мини-апки-реги) — только после 1-го уровня (там по схеме эталона
уже есть «Пропустить → Открыть доступ»).
Зареганные / с бывшим аккаунтом / разминка выключена → гейт прозрачен.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject

from bot.config import settings
from bot.db.database import get_lead, warmup_get

logger = logging.getLogger(__name__)

_ALWAYS = frozenset({"trade:start", "reg:create", "reg:resend", "reg:change_email"})
_AFTER_LEVEL1 = frozenset({"reg:intro"})


class RegGate(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, CallbackQuery) or not event.from_user or not event.message:
            return await handler(event, data)
        cb = event.data or ""
        if cb.startswith("ps:"):
            from bot.admin_access import allowed
            if await allowed(event.from_user.id, "owner"):
                return await handler(event, data)
        if cb.startswith(("ed:", "ad:")):
            from bot.admin_access import allowed
            if await allowed(event.from_user.id):
                return await handler(event, data)
        if cb.startswith(("wu:", "sup:", "ibx:", "lg:", "fl:", "ip:", "ia:", "ap:", "rt:")) or cb in _ALWAYS:   # lg: — Мировой раунд открыт всем   # ibx: — кнопки инбокс-группы
            return await handler(event, data)
        from bot import warmup
        tg_id = event.from_user.id
        if not (warmup.LIVE or tg_id in settings.admin_ids):
            return await handler(event, data)
        lead = await get_lead(tg_id) or {}
        if lead.get("access_token_enc") or lead.get("binodex_user_id"):
            return await handler(event, data)
        st = await warmup_get(tg_id)
        level = int((st or {}).get("level_done") or 0)
        if cb in _AFTER_LEVEL1 and level >= 1:
            return await handler(event, data)
        logger.info("reg gate: tg=%s cb=%s level=%d → warmup", tg_id, cb, level)
        try:
            await event.answer()
        except Exception:  # noqa: BLE001 — протухший callback не критичен
            pass
        await warmup.entry(event.bot, event.message.chat.id, tg_id)
        return None
