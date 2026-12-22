"""Состояние планировщиков рассылок в памяти процесса — для /pushdiag.

Каждый планировщик пушей и автопостов крутится через ``runtime_flags.guarded``; там же
пишется, когда был последний круг, сколько ушло и какая была последняя ошибка. Ошибки
внутри круга (одному лиду не ушло, диспетчер на паузе) движки отмечают сами через
``note_error``. Ничего не хранится в БД и никому не отправляется: после рестарта пусто.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class EngineState:
    ticks: int = 0
    last_tick_at: float = 0.0
    last_sent: int = 0
    sent_total: int = 0
    errors: int = 0
    last_error: str = ""
    last_error_at: float = 0.0
    notes: dict[str, str] = field(default_factory=dict)


_engines: dict[str, EngineState] = {}
STARTED_AT = time.time()


def engine_name(tick) -> str:
    """bot.services.warm_push._tick → warm_push."""
    return (getattr(tick, "__module__", "") or "unknown").rsplit(".", 1)[-1]


def state(name: str) -> EngineState:
    return _engines.setdefault(name, EngineState())


def _count(result) -> int:
    if isinstance(result, bool):
        return int(result)
    if isinstance(result, int):
        return result
    if isinstance(result, (list, tuple)):  # channel_posts.tick: [(kind, status), …]
        return sum(1 for item in result
                   if isinstance(item, tuple) and len(item) > 1 and item[1] == "posted")
    return 0


def note_tick(name: str, result, now: float | None = None) -> None:
    st = state(name)
    st.ticks += 1
    st.last_tick_at = time.time() if now is None else now
    st.last_sent = _count(result)
    st.sent_total += st.last_sent


def note_error(name: str, error: str, now: float | None = None) -> None:
    st = state(name)
    st.errors += 1
    st.last_error = (error or "").strip()[:300]
    st.last_error_at = time.time() if now is None else now


def note(name: str, key: str, value: str) -> None:
    """Свободная отметка движка (например, «пауза до 04:20»), показывается в /pushdiag."""
    state(name).notes[key] = value[:200]


def snapshot() -> dict[str, EngineState]:
    return dict(_engines)


def reset() -> None:  # тесты
    _engines.clear()
