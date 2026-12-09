"""Лог КАЖДОГО действия лида: нажатая кнопка (callback_data), команда, тип сообщения.

Цель — видеть по каждому лиду, что он жал и после какой кнопки пропал
(`/journey <tg_id>`, `/drops`). Содержимое сообщений не храним (там email/OTP) —
только тип: email / code / text / photo / ... Сбой записи никогда не ломает хендлер.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

import aiosqlite
from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.db.database import log_action
from bot.services.lead_msg_alert import learn_support, notify as notify_lead_msg
from bot.services.track_url import set_current_tg

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^\s*\d{4,8}\s*$")


_EMAIL_RE = re.compile(r"[^\s@]{1,64}@[^\s@.]{1,63}(?:\.[^\s@.]{1,63})+")   # ограничено: без бэктрекинга
_DIGITS_RE = re.compile(r"\d{4,}")
_TOKENISH_RE = re.compile(r"\b[A-Za-z0-9_\-]{24,}\b")
_TAIL_RUN_RE = re.compile(r"[^\s]+$")   # обрубок последнего слова после среза


def _redact(text: str | None) -> str | None:
    if not text:
        return None
    # Кап против DoS + срез хвостового обрубка: секрет, разрезанный на границе,
    # стал бы короче порогов регулярок и утёк бы в лог.
    s = _TAIL_RUN_RE.sub("", text[:1024]) if len(text) > 1024 else text
    s = _EMAIL_RE.sub("[email]", s)
    s = _DIGITS_RE.sub("[digits]", s)
    s = _TOKENISH_RE.sub("[token]", s)
    return s[:200]


def _classify(message: Message) -> tuple[str, str]:
    text = message.text or ""
    if text.startswith("/"):
        cmd, _, rest = text.partition(" ")
        cmd = cmd.split("@")[0]
        # payload /start (ref_/src-метка) полезен для атрибуции; у прочих команд — отбрасываем
        return "cmd", f"{cmd} {rest.strip()}".strip() if cmd == "/start" else cmd
    if message.web_app_data:
        return "msg", "web_app_data"
    if text:
        if "@" in text and "." in text:
            return "msg", "email"
        if _CODE_RE.match(text):
            return "msg", "code"
        return "msg", "text"
    return "msg", str(message.content_type)


_LETTER_RE = re.compile(r"[^\W\d_]{2,}")


def _is_free_form(message: Message) -> bool:
    """Лид в шаге FSM (ждём почту/код/сумму) написал не ответ на шаг, а своё: слова или медиа.
    Почту и коды lead_msg_alert отсекает сам; чистые числа (сумма ставки) — штатный ответ."""
    text = message.text or ""
    if text:
        return bool(_LETTER_RE.search(text))
    return bool(message.photo or message.voice or message.video or message.video_note
                or message.document or message.audio)


def _can_notify_lead(message: Message, state: str | None) -> bool:
    """Authentication prompts never feed the lead alert pipeline."""
    if state in {"Reg:email", "Reg:code"}:
        return False
    return not state or _is_free_form(message)


class ActionLog(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        uid = getattr(getattr(event, "from_user", None), "id", None)
        if uid:
            set_current_tg(uid)   # url-кнопки, собранные в этом хендлере, пойдут через /out (трекер)
        try:
            if isinstance(event, CallbackQuery) and event.from_user:
                await log_action(event.from_user.id, "cb", event.data or "-")
            elif isinstance(event, Message) and event.from_user and event.chat.type == "private":
                kind, action = _classify(event)
                # Текст лида — только обезличенный: e-mail и цифры ≥4 маскируются, OTP-коды
                # не храним вовсе (только тип). Трекеру нужен смысл фразы, а не данные.
                detail = _redact(event.text) if kind == "msg" and action == "text" else None
                learn_support(event)
                await log_action(event.from_user.id, kind, action, detail)
                # raw_state != None → лид отвечает на вопрос бота (сумма/код/почта): штатный шаг, не обращение.
                # Но живой текст/медиа посреди шага — это вопрос лида: алертим (ШЕФ 09.12).
                if kind == "msg" and _can_notify_lead(event, data.get("raw_state")):
                    notify_lead_msg(event)   # ШЕФУ в личку: что лид написал/прислал
        except (aiosqlite.Error, ValueError) as exc:
            logger.warning("action log failed: %s", exc)
        return await handler(event, data)
