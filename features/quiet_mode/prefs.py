"""Настройки уведомлений пользователя (#11 Тихий режим)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace
from enum import Enum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Mode(str, Enum):
    LIVE = "live"      # как сейчас: каждое событие сразу
    CALM = "calm"      # только итоги сессий + критичное
    DIGEST = "digest"  # раз в день дайджест + критичное


class Severity(str, Enum):
    INFO = "info"
    IMPORTANT = "important"
    CRITICAL = "critical"


MAX_TILT_LOCK_HOURS = 72
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


@dataclass(frozen=True)
class NotificationPrefs:
    user_id: int
    mode: Mode = Mode.LIVE
    digest_time: str = "21:00"
    timezone: str = "Europe/Moscow"
    tilt_lock_hours: int = 0   # 0 = выключено

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", Mode(self.mode))
        if not _TIME_RE.match(self.digest_time):
            raise ValueError("digest_time должен быть в формате HH:MM")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"неизвестный часовой пояс: {self.timezone}") from exc
        if not 0 <= int(self.tilt_lock_hours) <= MAX_TILT_LOCK_HOURS:
            raise ValueError(f"tilt_lock_hours должен быть от 0 до {MAX_TILT_LOCK_HOURS}")
        object.__setattr__(self, "tilt_lock_hours", int(self.tilt_lock_hours))

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def digest_hm(self) -> tuple[int, int]:
        h, m = self.digest_time.split(":")
        return int(h), int(m)

    def updated(self, **changes) -> "NotificationPrefs":
        allowed = {"mode", "digest_time", "timezone", "tilt_lock_hours"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"неизвестные поля: {', '.join(sorted(unknown))}")
        return replace(self, **changes)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["mode"] = self.mode.value
        return d
