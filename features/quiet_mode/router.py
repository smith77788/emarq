"""Маршрутизация уведомлений: отправить сейчас (со звуком / тихо) или в очередь дайджеста.

Хук `notify(user, event)` базовой платформы вызывает `route()` и:
  - SEND  → bot.send_message(..., disable_notification=delivery.silent)
  - QUEUE → сохраняет событие в notification_queue (store.enqueue), оно попадёт в дайджест
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum

from .prefs import Mode, NotificationPrefs, Severity

# Виды событий, которые базовая платформа шлёт через notify().
SESSION_SUMMARY = "session_summary"   # итог торговой сессии
CYCLE_CARD = "cycle_card"             # карточка каждого цикла сканера
TRADE_OPENED = "trade_opened"
TRADE_CLOSED = "trade_closed"
GUARD_HALT = "guard_halt"             # HALT от #2
NEWS_AUTOSTOP = "news_autostop"       # авто-стоп #7
EXCHANGE_API_ERROR = "exchange_api_error"
PINNED_STATUS = "pinned_status"       # обновление закреплённого сообщения

# Эти виды всегда критичны, даже если отправитель забыл указать severity.
ALWAYS_CRITICAL = frozenset({GUARD_HALT, NEWS_AUTOSTOP, EXCHANGE_API_ERROR})


class Action(str, Enum):
    SEND = "send"
    QUEUE = "queue"


@dataclass(frozen=True)
class Event:
    kind: str
    severity: Severity = Severity.INFO
    payload: dict = field(default_factory=dict)
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        sev = Severity(self.severity)
        if self.kind in ALWAYS_CRITICAL:
            sev = Severity.CRITICAL
        object.__setattr__(self, "severity", sev)
        if self.created_at is None:
            object.__setattr__(self, "created_at", datetime.now(timezone.utc))


@dataclass(frozen=True)
class Delivery:
    action: Action
    silent: bool          # disable_notification для Telegram
    reason: str


def route(prefs: NotificationPrefs, event: Event) -> Delivery:
    if event.severity is Severity.CRITICAL:
        return Delivery(Action.SEND, silent=False, reason="критичное событие доставляется всегда")
    if event.kind == PINNED_STATUS:
        # Закреплённое сообщение редактируется молча в любом режиме.
        return Delivery(Action.SEND, silent=True, reason="тихое обновление закреплённого сообщения")
    if prefs.mode is Mode.LIVE:
        return Delivery(Action.SEND, silent=event.severity is Severity.INFO, reason="режим live")
    if prefs.mode is Mode.CALM and event.kind == SESSION_SUMMARY:
        return Delivery(Action.SEND, silent=True, reason="итог сессии в режиме calm")
    return Delivery(Action.QUEUE, silent=True, reason=f"режим {prefs.mode.value}: в дайджест")


def next_digest_at(prefs: NotificationPrefs, now: datetime) -> datetime:
    """Ближайший момент отправки дайджеста (в UTC) строго после `now`."""
    local = now.astimezone(prefs.tz)
    h, m = prefs.digest_hm
    target = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= local:
        target = (local + timedelta(days=1)).replace(hour=h, minute=m, second=0, microsecond=0)
    return target.astimezone(timezone.utc)


def is_digest_due(prefs: NotificationPrefs, now: datetime, last_sent_at: datetime | None) -> bool:
    """Пора ли слать дайджест. Планировщик базы вызывает раз в минуту для пользователей в режиме digest."""
    if prefs.mode is not Mode.DIGEST:
        return False
    local = now.astimezone(prefs.tz)
    h, m = prefs.digest_hm
    today_slot = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if local < today_slot:
        return False
    return last_sent_at is None or last_sent_at.astimezone(prefs.tz) < today_slot


def tilt_lock_until(prefs: NotificationPrefs, consecutive_losses: int,
                    last_loss_at: datetime | None, threshold: int = 3) -> datetime | None:
    """«Не смотреть на график»: до какого момента скрыть экран торговли после убыточной серии.

    Торговля при этом не останавливается (это делает guard #2) — скрывается только экран,
    чтобы не было соблазна вмешиваться руками.
    """
    if prefs.tilt_lock_hours <= 0 or consecutive_losses < threshold or last_loss_at is None:
        return None
    return last_loss_at + timedelta(hours=prefs.tilt_lock_hours)


def is_screen_locked(lock_until: datetime | None, now: datetime) -> bool:
    return lock_until is not None and now < lock_until
