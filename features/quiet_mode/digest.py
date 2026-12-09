"""Ежедневный дайджест: спокойный итог дня без эмоций и обещаний.

Пример итоговой фразы:
«День закрыт с −0.4%. Это в пределах обычных колебаний стратегии (p95 дневного результата −1.8%).»
"""
from __future__ import annotations

import html
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Sequence

from features import presentation as p
from features.presentation import NEUTRAL, Brand
from features.trade_explainer import find_forbidden_claims

MIN_DAYS_FOR_BAND = 20   # меньше дней истории — не сравниваем с «обычными колебаниями»

_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
           "августа", "сентября", "октября", "ноября", "декабря"]

# Слова и символы, которых не должно быть в спокойных сообщениях.
_EMOTIONAL = [
    r"🔥", r"🚀", r"💰", r"💸", r"🤑", r"😱", r"📉", r"📈", r"‼", r"!",
    r"\bсрочно", r"паник", r"катастроф", r"обвал", r"крах", r"ужас", r"провал",
    r"\bракет", r"\bиксы\b", r"to the moon", r"\bлуна\b", r"взрыв", r"шок",
]
_EMOTIONAL_RE = [re.compile(p, re.IGNORECASE) for p in _EMOTIONAL]


def find_emotional_words(text: str) -> list[str]:
    found = []
    for rx in _EMOTIONAL_RE:
        m = rx.search(text)
        if m:
            found.append(m.group(0))
    return found


def _pct(x: float) -> str:
    s = f"{abs(x) * 100:.1f}%"
    if round(abs(x) * 100, 1) == 0:
        return "0.0%"
    return ("+" if x > 0 else "−") + s


def _money(x: float) -> str:
    s = f"{abs(x):,.2f}".replace(",", " ")
    return ("+" if x > 0 else "−" if x < 0 else "") + s


def quantile(values: Sequence[float], q: float) -> float:
    """Линейная интерполяция квантиля (как numpy, method='linear')."""
    xs = sorted(values)
    if not xs:
        raise ValueError("пустая выборка")
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


@dataclass(frozen=True)
class ClosedTrade:
    pair: str
    pnl: float          # в валюте счёта, с комиссиями


@dataclass(frozen=True)
class DigestInput:
    day: date
    balance_start: float
    balance_end: float
    trades: Sequence[ClosedTrade] = field(default_factory=tuple)
    daily_returns_history: Sequence[float] = field(default_factory=tuple)  # прошлые дни, доли
    p_ruin: float | None = None          # из #2 (GuardResult.report.p_ruin)
    ruin_level: float = 0.5
    risk_reliable: bool = False          # GuardResult.stats.reliable
    queued_count: int = 0                # сколько уведомлений ушло в дайджест
    currency: str = "USDT"


@dataclass(frozen=True)
class Digest:
    title: str
    day_change: float
    balance_end: float
    trades_count: int
    best: ClosedTrade | None
    worst: ClosedTrade | None
    p95_daily_loss: float | None
    risk_line: str | None
    summary: str
    queued_count: int
    currency: str

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    def to_telegram_html(self, brand: Brand = NEUTRAL) -> str:
        e = html.escape
        cur = self.currency
        lines = [p.label(self.title), ""]
        lines.append(f"Баланс: <b>{p.money(self.balance_end, cur, signed=False)}</b>")
        chg = f"{p.indicator(self.day_change)} {p.pct(self.day_change)}".strip()
        lines.append(f"За день: {chg}")
        lines.append(f"Сделок закрыто: {self.trades_count}")
        if self.best is not None and self.trades_count > 1:
            lines.append(f"{p.indicator(self.best.pnl)} Лучшая: {e(self.best.pair)} "
                         f"{p.money(self.best.pnl, cur)}".strip())
            lines.append(f"{p.indicator(self.worst.pnl)} Худшая: {e(self.worst.pair)} "
                         f"{p.money(self.worst.pnl, cur)}".strip())
        elif self.best is not None:
            lines.append(f"{p.indicator(self.best.pnl)} Сделка: {e(self.best.pair)} "
                         f"{p.money(self.best.pnl, cur)}".strip())
        if self.risk_line:
            lines.append(f"{p.WARN} {e(self.risk_line)}")
        if self.queued_count:
            lines.append(f"Уведомлений за день: {self.queued_count}, подробности в приложении.")
        lines += ["", e(self.summary)]
        foot = brand.footer_html()
        if foot:
            lines += ["", foot]
        return "\n".join(lines)


def _summary(change: float, n_trades: int, p95: float | None, days: int) -> str:
    if n_trades == 0 and abs(change) < 0.0005:
        return "Сегодня сделок не было, баланс без изменений."
    head = f"День закрыт с {_pct(change)}."
    if p95 is None:
        return (f"{head} Истории пока мало ({days} дн.), чтобы сравнивать с обычными колебаниями. "
                "Один день мало говорит о стратегии.")
    band = f"p95 дневного результата {_pct(p95)}"
    if change >= 0:
        return f"{head} Один день мало говорит о стратегии, ориентир — результат за месяц ({band})."
    if change >= p95:
        return f"{head} Это в пределах обычных колебаний стратегии ({band})."
    return (f"{head} Это хуже обычных колебаний стратегии ({band}). "
            "Лимиты риска пересчитаны автоматически, дневной стоп и kill switch действуют.")


def build_digest(inp: DigestInput) -> Digest:
    if inp.balance_start <= 0:
        raise ValueError("balance_start должен быть > 0")
    change = inp.balance_end / inp.balance_start - 1
    trades = list(inp.trades)
    best = max(trades, key=lambda t: t.pnl) if trades else None
    worst = min(trades, key=lambda t: t.pnl) if trades else None

    hist = list(inp.daily_returns_history)
    p95 = quantile(hist, 0.05) if len(hist) >= MIN_DAYS_FOR_BAND else None
    if p95 is not None and p95 > 0:
        p95 = 0.0  # «худший обычный день» не может быть прибылью — не рисуем ложную безопасность

    risk_line = None
    if inp.p_ruin is not None:
        risk_line = (f"Риск-движок: вероятность потерять {inp.ruin_level:.0%} депозита ≈ {inp.p_ruin:.1%}.")
        if not inp.risk_reliable:
            risk_line += " Сделок пока мало, оценка консервативная."

    title = f"Итоги дня, {inp.day.day} {_MONTHS[inp.day.month - 1]}"
    digest = Digest(
        title=title, day_change=change, balance_end=inp.balance_end, trades_count=len(trades),
        best=best, worst=worst, p95_daily_loss=p95, risk_line=risk_line,
        summary=_summary(change, len(trades), p95, len(hist)),
        queued_count=inp.queued_count, currency=inp.currency,
    )
    text = digest.to_telegram_html()
    bad = find_emotional_words(text) + find_forbidden_claims(text)
    if bad:  # защита от регрессий в шаблонах
        raise AssertionError(f"дайджест содержит недопустимые слова: {bad}")
    return digest


def push_title(digest: Digest) -> str:
    """Заголовок пуша: без цифр результата, чтобы минус не бил по глазам на экране блокировки."""
    return digest.title


def pinned_status_text(balance: float, day_change: float, mode: str, next_digest_local: str | None,
                       currency: str = "USDT") -> str:
    """Текст закреплённого сообщения; база редактирует его с disable_notification=True."""
    parts = [f"Баланс: {balance:,.2f} {currency} ({_pct(day_change)} сегодня)".replace(",", " ")]
    labels = {"live": "все уведомления", "calm": "спокойный", "digest": "дайджест раз в день"}
    parts.append(f"Режим уведомлений: {labels.get(mode, mode)}")
    if next_digest_local:
        parts.append(f"Следующий дайджест: {next_digest_local}")
    return "\n".join(parts)
