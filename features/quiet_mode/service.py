"""Тонкий слой для базы: хук notify(), обработчики API и меню /quiet.

Ничего не импортирует из aiogram / FastAPI — база оборачивает эти функции в свои роуты:

    GET  /api/notifications/prefs           -> api_get_prefs(conn, user_id)
    PUT  /api/notifications/prefs           -> api_put_prefs(conn, user_id, body)
    GET  /api/notifications/digest/preview  -> api_digest_preview(conn, user_id, digest_input)
"""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from typing import Awaitable, Callable

from . import store
from .digest import DigestInput, build_digest, push_title
from .prefs import Mode, NotificationPrefs, Severity
from .router import Action, Delivery, Event, is_digest_due, next_digest_at, route

# send(user_id, text, silent) — функция базы, отправляющая сообщение в Telegram.
Sender = Callable[[int, str, bool], Awaitable[None]]


async def notify(conn: sqlite3.Connection, user_id: int, event: Event, text: str,
                 send: Sender) -> Delivery:
    """Хук `notify(user, event)` из ROADMAP: все рассылки бота идут через него."""
    prefs = store.get_prefs(conn, user_id)
    delivery = route(prefs, event)
    if delivery.action is Action.SEND:
        await send(user_id, text, delivery.silent)
    else:
        store.enqueue(conn, user_id, event)
    return delivery


async def send_digest_if_due(conn: sqlite3.Connection, user_id: int, inp: DigestInput,
                             send: Sender, now: datetime | None = None) -> bool:
    """Вызывается планировщиком базы (раз в минуту). Возвращает True, если дайджест отправлен."""
    now = now or datetime.now(timezone.utc)
    prefs = store.get_prefs(conn, user_id)
    if not is_digest_due(prefs, now, store.last_digest_at(conn, user_id)):
        return False
    queued = len(store.pending(conn, user_id))
    digest = build_digest(replace(inp, queued_count=queued))
    await send(user_id, digest.to_telegram_html(), True)   # дайджест приходит без звука
    store.record_digest_sent(conn, user_id, now)
    return True


# ---------- API ----------

def api_get_prefs(conn: sqlite3.Connection, user_id: int, now: datetime | None = None) -> dict:
    prefs = store.get_prefs(conn, user_id)
    out = prefs.to_dict()
    nxt = next_digest_at(prefs, now or datetime.now(timezone.utc))
    out["next_digest_at"] = nxt.isoformat() if prefs.mode is Mode.DIGEST else None
    out["modes"] = MODE_CARDS
    return out


def api_put_prefs(conn: sqlite3.Connection, user_id: int, body: dict) -> dict:
    """Валидирует и сохраняет. ValueError → база отвечает 422."""
    prefs = store.get_prefs(conn, user_id).updated(**body)
    store.save_prefs(conn, prefs)
    return prefs.to_dict()


def api_digest_preview(conn: sqlite3.Connection, user_id: int, inp: DigestInput) -> dict:
    queued = len(store.pending(conn, user_id))
    digest = build_digest(replace(inp, queued_count=queued))
    return {"push_title": push_title(digest), "html": digest.to_telegram_html(), "digest": digest.to_dict()}


# ---------- UI: карточки режимов и меню /quiet ----------

MODE_CARDS = [
    {
        "mode": Mode.LIVE.value,
        "title": "Все уведомления",
        "description": "Каждая сделка и цикл сканера сразу. Мелкие события без звука.",
        "example": "Открыта позиция BTC/USDT, риск 0.5% депозита.",
    },
    {
        "mode": Mode.CALM.value,
        "title": "Спокойный",
        "description": "Только итоги торговых сессий и важные остановки.",
        "example": "Сессия завершена: 4 сделки, результат −0.2%.",
    },
    {
        "mode": Mode.DIGEST.value,
        "title": "Дайджест раз в день",
        "description": "Одно сообщение в выбранное время. Остановки и ошибки биржи приходят сразу.",
        "example": "День закрыт с −0.4%. Это в пределах обычных колебаний стратегии "
                   "(p95 дневного результата −1.8%).",
    },
]

CRITICAL_NOTE = ("Kill switch, дневной стоп, авто-стоп на новостях и ошибки API биржи "
                 "приходят всегда, в любом режиме.")


def quiet_menu(prefs: NotificationPrefs) -> tuple[str, list[list[tuple[str, str]]]]:
    """Текст и inline-кнопки для команды /quiet: [(label, callback_data)]."""
    lines = ["<b>Уведомления</b>", ""]
    for card in MODE_CARDS:
        mark = "● " if card["mode"] == prefs.mode.value else "○ "
        lines.append(f"{mark}<b>{card['title']}</b> — {card['description']}")
    if prefs.mode is Mode.DIGEST:
        lines.append(f"\nДайджест в {prefs.digest_time} ({prefs.timezone}).")
    lines += ["", CRITICAL_NOTE]
    buttons = [[(c["title"], f"quiet:mode:{c['mode']}")] for c in MODE_CARDS]
    buttons.append([(t, f"quiet:time:{t}") for t in ("09:00", "18:00", "21:00")])
    lock = prefs.tilt_lock_hours
    buttons.append([("Не смотреть на график после серии убытков: " + (f"{lock} ч" if lock else "выкл"),
                     "quiet:tilt:cycle")])
    return "\n".join(lines), buttons


_TILT_CYCLE = [0, 4, 12, 24]


def handle_quiet_callback(conn: sqlite3.Connection, user_id: int, data: str) -> NotificationPrefs:
    """Обрабатывает callback_data из quiet_menu и сохраняет настройки."""
    _, what, value = data.split(":", 2)
    prefs = store.get_prefs(conn, user_id)
    if what == "mode":
        prefs = prefs.updated(mode=Mode(value))
    elif what == "time":
        prefs = prefs.updated(digest_time=value, mode=Mode.DIGEST)
    elif what == "tilt":
        cur = prefs.tilt_lock_hours
        nxt = _TILT_CYCLE[(_TILT_CYCLE.index(cur) + 1) % len(_TILT_CYCLE)] if cur in _TILT_CYCLE else 0
        prefs = prefs.updated(tilt_lock_hours=nxt)
    else:
        raise ValueError(f"неизвестная команда: {data}")
    store.save_prefs(conn, prefs)
    return prefs
