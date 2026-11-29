"""Risk-of-ruin движок: честная оценка вероятности потери депозита.

Модель: последовательность независимых сделок с бинарным исходом
(TP = +reward_risk R, SL = -1 R), комиссия в долях R, ставка — доля
текущего баланса (сложный процент). Опционально мартингейл: после каждого
убытка ставка умножается на `martingale_multiplier`, после выигрыша сбрасывается.

Оценка — нижняя граница реального риска: рынок не стационарен, сделки
коррелированы, бывают гэпы мимо стопа. Это сообщается пользователю.
"""
from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Iterable, Sequence


class RiskStatus(str, Enum):
    OK = "ok"            # P(разорения) < 1%
    CAUTION = "caution"  # < 5%
    DANGER = "danger"    # < 20%
    HALT = "halt"        # >= 20%


def status_for(p_ruin: float) -> RiskStatus:
    if p_ruin < 0.01:
        return RiskStatus.OK
    if p_ruin < 0.05:
        return RiskStatus.CAUTION
    if p_ruin < 0.20:
        return RiskStatus.DANGER
    return RiskStatus.HALT


def wilson_lower_bound(wins: int, n: int, z: float = 0.8416) -> float:
    """Нижняя граница доверительного интервала Уилсона (по умолчанию 80% односторонний)."""
    if n <= 0:
        return 0.0
    p = wins / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - margin) / denom)


@dataclass(frozen=True)
class TradeStats:
    """Статистика по реальным закрытым сделкам, в R (1R = риск сделки)."""

    sample_size: int
    wins: int
    win_rate_observed: float
    win_rate_conservative: float  # то, что идёт в расчёт
    avg_win_r: float | None
    avg_loss_r: float | None
    reliable: bool                # sample_size >= min_sample

    @property
    def reward_risk(self) -> float | None:
        if self.avg_win_r and self.avg_loss_r:
            return self.avg_win_r / self.avg_loss_r
        return None


def estimate_stats(r_multiples: Iterable[float], min_sample: int = 30) -> TradeStats:
    """Оценивает винрейт и R:R по результатам сделок в R (с комиссиями).

    Используется консервативная (нижняя) граница винрейта, чтобы малая
    удачная выборка не рисовала ложную безопасность.
    """
    rs = [float(r) for r in r_multiples]
    n = len(rs)
    wins = [r for r in rs if r > 0]
    losses = [-r for r in rs if r <= 0]
    observed = len(wins) / n if n else 0.0
    return TradeStats(
        sample_size=n,
        wins=len(wins),
        win_rate_observed=observed,
        win_rate_conservative=wilson_lower_bound(len(wins), n) if n else 0.0,
        avg_win_r=sum(wins) / len(wins) if wins else None,
        avg_loss_r=(sum(losses) / len(losses)) if losses and sum(losses) > 0 else None,
        reliable=n >= min_sample,
    )


@dataclass(frozen=True)
class RiskParams:
    risk_per_trade: float            # доля текущего баланса под риском, 0.005 = 0.5%
    reward_risk: float               # TP / SL, например 1.5
    win_rate: float                  # 0..1
    fee_r: float = 0.0               # комиссия+проскальзывание за круг, в R
    horizon: int = 200               # число сделок
    ruin_level: float = 0.5          # потеря этой доли стартового баланса = разорение
    kill_switch: float = 0.15        # просадка от пика, при которой срабатывает kill switch
    martingale_multiplier: float = 1.0
    max_stake_fraction: float = 1.0  # потолок ставки как доли баланса (биржа не даст больше)

    def __post_init__(self) -> None:
        if not 0 < self.risk_per_trade <= 1:
            raise ValueError("risk_per_trade должен быть в (0, 1]")
        if self.reward_risk <= 0:
            raise ValueError("reward_risk должен быть > 0")
        if not 0 <= self.win_rate <= 1:
            raise ValueError("win_rate должен быть в [0, 1]")
        if not 0 < self.ruin_level < 1:
            raise ValueError("ruin_level должен быть в (0, 1)")
        if self.horizon < 1:
            raise ValueError("horizon должен быть >= 1")
        if self.martingale_multiplier < 1:
            raise ValueError("martingale_multiplier должен быть >= 1")

    @property
    def ev_r(self) -> float:
        """Матожидание сделки в R с учётом комиссии."""
        p = self.win_rate
        return p * (self.reward_risk - self.fee_r) - (1 - p) * (1 + self.fee_r)

    @property
    def breakeven_win_rate(self) -> float:
        return (1 + self.fee_r) / (self.reward_risk + 1)

    @property
    def kelly_fraction(self) -> float:
        """Доля Келли для ставки (в долях риска R). <= 0 значит перевеса нет."""
        b = self.reward_risk - self.fee_r
        if b <= 0:
            return 0.0
        q_loss = 1 + self.fee_r
        return (self.win_rate * b - (1 - self.win_rate) * q_loss) / (b * q_loss)


@dataclass(frozen=True)
class RiskReport:
    p_ruin: float
    p_kill_switch: float
    max_drawdown_median: float
    max_drawdown_p95: float
    final_return_median: float
    final_return_p05: float
    ev_r: float
    kelly_fraction: float
    breakeven_win_rate: float
    status: RiskStatus
    paths: int
    params: RiskParams

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1)))))
    return sorted_values[idx]


def simulate(params: RiskParams, paths: int = 5000, seed: int | None = 42) -> RiskReport:
    """Monte Carlo оценка. Фиксированный seed делает результат воспроизводимым."""
    rng = random.Random(seed)
    rand = rng.random
    p_win = params.win_rate
    win_gain = params.reward_risk - params.fee_r
    loss_cost = 1 + params.fee_r
    ruin_balance = 1 - params.ruin_level
    mult = params.martingale_multiplier
    base = params.risk_per_trade
    cap = params.max_stake_fraction

    ruined = 0
    killed = 0
    max_dds: list[float] = []
    finals: list[float] = []

    for _ in range(paths):
        balance = 1.0
        peak = 1.0
        max_dd = 0.0
        stake_frac = base
        hit_kill = False
        for _t in range(params.horizon):
            risk_amount = balance * min(stake_frac, cap)
            if rand() < p_win:
                balance += risk_amount * win_gain
                stake_frac = base
            else:
                balance -= risk_amount * loss_cost
                stake_frac = stake_frac * mult if mult > 1 else base
            if balance > peak:
                peak = balance
            dd = 1 - balance / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
                if dd >= params.kill_switch:
                    hit_kill = True
            if balance <= ruin_balance:
                ruined += 1
                max_dd = max(max_dd, 1 - max(balance, 0.0) / peak)
                break
        killed += hit_kill
        max_dds.append(max_dd)
        finals.append(balance - 1)

    max_dds.sort()
    finals.sort()
    p_ruin = ruined / paths
    return RiskReport(
        p_ruin=p_ruin,
        p_kill_switch=killed / paths,
        max_drawdown_median=_quantile(max_dds, 0.5),
        max_drawdown_p95=_quantile(max_dds, 0.95),
        final_return_median=_quantile(finals, 0.5),
        final_return_p05=_quantile(finals, 0.05),
        ev_r=params.ev_r,
        kelly_fraction=params.kelly_fraction,
        breakeven_win_rate=params.breakeven_win_rate,
        status=status_for(p_ruin),
        paths=paths,
        params=params,
    )
