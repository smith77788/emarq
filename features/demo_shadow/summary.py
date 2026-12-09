"""Экран «Получено / Упущено» и статистика совпадений для режима «урок» (#9)."""
from __future__ import annotations

import html
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Sequence

from features import presentation as p
from features.presentation import NEUTRAL, Brand


class UserAction(str, Enum):
    TAKEN = "taken"            # пользователь реально вошёл
    SKIPPED = "skipped"        # пропустил
    WOULD_TAKE = "would_take"  # в «уроке» ответил, что вошёл бы
    WOULD_SKIP = "would_skip"  # ответил, что пропустил бы


@dataclass(frozen=True)
class ShadowTradeRow:
    pair: str
    direction: str
    outcome: str               # tp | sl | timeout
    pnl_usd: float
    user_action: str | None = None

    @property
    def profitable(self) -> bool:
        return self.pnl_usd > 0


@dataclass(frozen=True)
class SideStats:
    count: int
    wins: int
    losses: int
    pnl_usd: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ShadowSummary:
    period: str
    total: int
    received: SideStats        # сигналы, по которым пользователь торговал
    missed: SideStats          # пропущенные сигналы и их фактический исход
    missed_losses_avoided: int # сколько убыточных сделок пользователь не взял
    match_rate: float | None   # доля совпадений ответа в «уроке» с итогом
    answered: int
    currency: str = "USDT"
    disclaimer: str = "Это виртуальная торговля для обучения. Реальные деньги не участвуют."

    def to_dict(self) -> dict:
        d = asdict(self)
        d["received"] = self.received.to_dict()
        d["missed"] = self.missed.to_dict()
        return d

    def to_telegram_html(self, brand: Brand = NEUTRAL) -> str:
        cur = self.currency

        def block(title: str, s: SideStats) -> list[str]:
            total = f"{p.indicator(s.pnl_usd)} {p.money(s.pnl_usd, cur)}".strip()
            return [p.label(title),
                    f"{s.count} сделок · {s.wins} в плюс / {s.losses} в минус · итог {total}"]

        lines = [p.label("Обучение · демо"), ""]
        lines += block("Получено", self.received)
        lines += block("Упущено (в т.ч. убытки)", self.missed)
        if self.missed_losses_avoided:
            lines.append(f"Из упущенного вы избежали {self.missed_losses_avoided} убыточных сделок.")
        if self.match_rate is not None:
            lines.append(f"Вы совпали с итогом в {self.match_rate:.0%} случаев (n={self.answered}).")
        lines += ["", f"<i>{html.escape(self.disclaimer)}</i>"]
        foot = brand.footer_html()
        if foot:
            lines += ["", foot]
        return "\n".join(lines)


def _side(rows: Sequence[ShadowTradeRow]) -> SideStats:
    wins = sum(r.profitable for r in rows)
    pnl = sum(r.pnl_usd for r in rows)
    return SideStats(len(rows), wins, len(rows) - wins, round(pnl, 2))


def _is_match(action: str, profitable: bool) -> bool:
    """Ответ в «уроке» совпал с итогом: вошёл бы в прибыльную или пропустил бы убыточную."""
    if action == UserAction.WOULD_TAKE.value:
        return profitable
    if action == UserAction.WOULD_SKIP.value:
        return not profitable
    return False


def build_summary(rows: Sequence[ShadowTradeRow], period: str = "7d",
                  currency: str = "USDT") -> ShadowSummary:
    taken = [r for r in rows if r.user_action == UserAction.TAKEN.value]
    missed = [r for r in rows if r.user_action == UserAction.SKIPPED.value]
    answered = [r for r in rows if r.user_action in (UserAction.WOULD_TAKE.value, UserAction.WOULD_SKIP.value)]
    matches = sum(_is_match(r.user_action, r.profitable) for r in answered)
    summary = ShadowSummary(
        period=period, total=len(rows), received=_side(taken), missed=_side(missed),
        missed_losses_avoided=sum(not r.profitable for r in missed),
        match_rate=(matches / len(answered)) if answered else None, answered=len(answered),
        currency=currency,
    )
    return summary
