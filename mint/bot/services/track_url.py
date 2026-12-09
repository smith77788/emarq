"""Трекаемые ссылки: url/web_app-кнопки Telegram боту не репортит, поэтому ведём их через
наш редирект /out/<kind>, который пишет клик в lead_actions и форвардит на цель (ШЕФ 23.11:
«видеть каждый пук»). Подпись HMAC — чтобы нельзя было слать чужой tg_id в трекер.

tg_id берётся явно или из contextvar (его ставит ActionLog-middleware на каждый апдейт, а
фоновые пуши — перед сборкой клавиатуры). Нет tg_id → прямая ссылка (fail-open, кнопка живая)."""
from __future__ import annotations

import contextvars
import hashlib
import hmac

from bot.config import settings

KINDS = ("mgr", "plat")
_cur_tg: contextvars.ContextVar[int | None] = contextvars.ContextVar("track_tg", default=None)


def set_current_tg(tg_id: int | None) -> None:
    _cur_tg.set(tg_id)


def target(kind: str) -> str:
    if kind == "mgr":
        # Менеджер задаётся в «Администрирование → Ссылки» (bot_links). Пусто/ссылка на самого
        # бота → прежний запасной вариант (бот), чтобы url-кнопка не ломала клавиатуру; экран
        # оплаты в этом случае кнопку «Помощь с оплатой» вообще не показывает.
        from bot.services.bot_links import manager_url
        return manager_url() or settings.bot_public_url
    if kind == "plat":
        # «Платформа» видна только зарегистрированным (set_platform_menu) → сразу терминал.
        # Реф-ссылка вела на лендинг с «Начать торговать» — лишний шаг для уже нашего лида.
        return settings.platform_app_url or f"{settings.broker_platform_url.rstrip('/')}/trade"
    return ""


def _secret() -> bytes:
    return (settings.token_encryption_secret or settings.postback_secret or "mint-out").encode()


def sign(tg_id: int, kind: str) -> str:
    return hmac.new(_secret(), f"{tg_id}:{kind}".encode(), hashlib.sha256).hexdigest()[:16]


def verify(tg_id: int, kind: str, sig: str) -> bool:
    return hmac.compare_digest(sign(tg_id, kind), sig or "")


def tracked(kind: str, tg_id: int | None = None) -> str:
    """URL кнопки: через /out/<kind> если знаем лида, иначе прямая цель."""
    dst = target(kind)
    if kind == "mgr":
        # ШЕФ 24.11: через наш /out/mgr кнопка открывалась как ССЫЛКА в браузере Telegram, а не чат
        # менеджера. t.me-кнопка открывает диалог нативно — лид сразу в чате. Клик не трекаем.
        return dst
    tg = tg_id or _cur_tg.get()
    if kind == "plat" and dst and settings.webapp_base:
        # Платформу всегда открываем через /out/plat: клик пишется в трекер и 302 на терминал —
        # он открывается прямо в окне мини-аппа бота (King 09.12). Без лида — без трекинга.
        base = f"{settings.webapp_base.rstrip('/')}/out/plat"
        return f"{base}?u={tg}&h={sign(tg, kind)}" if tg else base
    if not tg or not dst:
        return dst
    return f"{settings.webapp_base.rstrip('/')}/out/{kind}?u={tg}&h={sign(tg, kind)}"
