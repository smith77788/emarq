"""#7 Авто-стоп на новостях.

Перед событиями высокой волатильности (экономкалендарь, листинги, разблокировки)
и при аномальном всплеске волатильности движок перестаёт открывать сделки,
а по настройке затягивает стопы или уводит в кэш.

Чистая стандартная библиотека. Источник событий (календарь, Bybit announcements)
наполняет список MarketEvent; реактивный фильтр получает VolatilitySnapshot из
services.market_data. См. docs/specs/07-news-autostop.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Sequence

_IMPACT_ORDER = {"low": 0, "medium": 1, "high": 2}


class Action(str, Enum):
    ALLOW = "allow"            # окно свободно
    BLOCK_NEW = "block_new"    # не открывать новые сделки
    TIGHTEN_SL = "tighten_sl"  # затянуть стопы по открытым позициям
    FLATTEN = "flatten"        # уйти в кэш


@dataclass(frozen=True)
class MarketEvent:
    event_id: str
    source: str               # calendar | listing | unlock
    kind: str                 # FOMC | CPI | NFP | listing | ...
    title: str
    impact: str               # low | medium | high
    event_time: datetime      # должен быть tz-aware (UTC)
    symbols: tuple[str, ...] = ()   # пусто = касается всего рынка
    window_before_min: int = 30
    window_after_min: int = 60

    def __post_init__(self) -> None:
        if self.impact not in _IMPACT_ORDER:
            raise ValueError(f"impact должен быть low/medium/high, не {self.impact!r}")
        if self.event_time.tzinfo is None:
            raise ValueError("event_time должен быть timezone-aware (UTC)")

    def window(self) -> tuple[datetime, datetime]:
        return (self.event_time - timedelta(minutes=self.window_before_min),
                self.event_time + timedelta(minutes=self.window_after_min))

    def covers_symbol(self, symbol: str) -> bool:
        return not self.symbols or symbol in self.symbols


@dataclass(frozen=True)
class VolatilitySnapshot:
    """Реактивный фильтр: сравнение текущей волатильности с нормой."""

    atr: float
    median_atr: float          # медиана ATR за ~30 дней
    move_5m_pct: float = 0.0   # абсолютное движение цены за 5 минут, доля

    @property
    def atr_ratio(self) -> float:
        return self.atr / self.median_atr if self.median_atr > 0 else float("inf")


@dataclass(frozen=True)
class AutoStopConfig:
    enabled: bool = True
    action: Action = Action.BLOCK_NEW   # действие на окно события
    min_impact: str = "high"            # реагировать на события этого импакта и выше
    atr_ratio_limit: float = 2.5        # всплеск ATR, при котором пауза
    move_5m_limit: float = 0.03         # резкое движение за 5 мин
    calendar_available: bool = True     # если календарь не получен — честно сообщаем


@dataclass(frozen=True)
class AutoStopDecision:
    action: Action
    reason: str
    event: MarketEvent | None = None
    until: datetime | None = None
    calendar_degraded: bool = False     # работаем только на реактивном фильтре

    @property
    def blocks_new(self) -> bool:
        return self.action in (Action.BLOCK_NEW, Action.FLATTEN)

    def to_dict(self) -> dict:
        return {
            "action": self.action.value,
            "reason": self.reason,
            "event_id": self.event.event_id if self.event else None,
            "event_title": self.event.title if self.event else None,
            "until": self.until.isoformat() if self.until else None,
            "calendar_degraded": self.calendar_degraded,
        }


def _impact_ok(event_impact: str, minimum: str) -> bool:
    return _IMPACT_ORDER[event_impact] >= _IMPACT_ORDER[minimum]


def _active_event(events: Sequence[MarketEvent], symbol: str, cfg: AutoStopConfig,
                  now: datetime) -> MarketEvent | None:
    """Ближайшее по окончанию активное событие, затрагивающее символ."""
    hits = []
    for e in events:
        if not _impact_ok(e.impact, cfg.min_impact):
            continue
        if not e.covers_symbol(symbol):
            continue
        start, end = e.window()
        if start <= now <= end:
            hits.append((end, e))
    if not hits:
        return None
    hits.sort(key=lambda x: x[0])
    return hits[0][1]


def evaluate_autostop(symbol: str, events: Sequence[MarketEvent],
                      vol: VolatilitySnapshot | None, cfg: AutoStopConfig = AutoStopConfig(),
                      now: datetime | None = None) -> AutoStopDecision:
    """Главная точка: решает, можно ли торговать символом прямо сейчас."""
    now = now or datetime.now(timezone.utc)
    degraded = not cfg.calendar_available

    if not cfg.enabled:
        return AutoStopDecision(Action.ALLOW, "Авто-стоп выключен пользователем",
                                calendar_degraded=degraded)

    # 1. Событие из календаря
    event = _active_event(events, symbol, cfg, now) if cfg.calendar_available else None
    if event is not None:
        _, end = event.window()
        hhmm = event.event_time.astimezone(timezone.utc).strftime("%H:%M UTC")
        return AutoStopDecision(
            action=cfg.action,
            reason=f"Событие: {event.title} в {hhmm} ({event.impact}). "
                   f"Пауза до {end.strftime('%H:%M UTC')}.",
            event=event,
            until=end,
            calendar_degraded=degraded,
        )

    # 2. Реактивный фильтр волатильности (работает всегда, в т.ч. без календаря)
    if vol is not None:
        if vol.atr_ratio >= cfg.atr_ratio_limit:
            return AutoStopDecision(
                Action.BLOCK_NEW,
                f"Волатильность {vol.atr_ratio:.1f}× выше нормы — пауза до нормализации.",
                calendar_degraded=degraded,
            )
        if abs(vol.move_5m_pct) >= cfg.move_5m_limit:
            return AutoStopDecision(
                Action.BLOCK_NEW,
                f"Резкое движение {vol.move_5m_pct:+.1%} за 5 минут — пауза.",
                calendar_degraded=degraded,
            )

    if degraded:
        return AutoStopDecision(
            Action.ALLOW,
            "Календарь событий недоступен — защита работает только по волатильности.",
            calendar_degraded=True,
        )
    return AutoStopDecision(Action.ALLOW, "Опасных событий в ближайшем окне нет",
                            calendar_degraded=False)


def upcoming_windows(events: Sequence[MarketEvent], cfg: AutoStopConfig = AutoStopConfig(),
                     now: datetime | None = None, horizon_hours: int = 24,
                     symbol: str | None = None) -> list[dict]:
    """Для GET /api/events/upcoming: ближайшие окна блокировки."""
    now = now or datetime.now(timezone.utc)
    limit = now + timedelta(hours=horizon_hours)
    out = []
    for e in sorted(events, key=lambda x: x.event_time):
        if not _impact_ok(e.impact, cfg.min_impact):
            continue
        if symbol is not None and not e.covers_symbol(symbol):
            continue
        start, end = e.window()
        if end < now or start > limit:
            continue
        out.append({
            "event_id": e.event_id, "title": e.title, "kind": e.kind,
            "impact": e.impact, "event_time": e.event_time.isoformat(),
            "window_start": start.isoformat(), "window_end": end.isoformat(),
            "symbols": list(e.symbols), "active_now": start <= now <= end,
        })
    return out
