"""Guard перед сделкой: ALLOW / REDUCE / HALT.

Подключается в services/autotrader.py перед отправкой ордера:

    result = evaluate(state, OrderRisk(risk_per_trade=0.02, reward_risk=1.5), cfg)
    if result.decision is Decision.HALT: остановить сессию, показать result.reason
    elif result.decision is Decision.REDUCE: пересчитать размер под result.risk_per_trade
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Sequence

from .engine import RiskParams, RiskReport, TradeStats, estimate_stats, simulate


class Decision(str, Enum):
    ALLOW = "allow"
    REDUCE = "reduce"
    HALT = "halt"


@dataclass(frozen=True)
class GuardConfig:
    # Дефолты защиты депозита (docs/ROADMAP.md)
    max_risk_per_trade: float = 0.005   # потолок профиля (#6)
    min_risk_per_trade: float = 0.001   # ниже торговать бессмысленно → HALT
    kill_switch: float = 0.15           # просадка от пика
    daily_stop: float = 0.03            # убыток за день от баланса на начало дня
    max_consecutive_losses: int = 5
    cooldown_hours: int = 12
    pause_on_loss_streak: bool = False  # продуктовое решение: без принудительной паузы после серии убытков
    p_ruin_reduce: float = 0.05
    ruin_level: float = 0.5
    horizon: int = 200
    min_sample: int = 30
    paths: int = 4000
    search_paths: int = 1500


@dataclass(frozen=True)
class OrderRisk:
    risk_per_trade: float
    reward_risk: float
    fee_r: float = 0.0
    martingale_multiplier: float = 1.0


@dataclass(frozen=True)
class AccountState:
    balance: float
    peak_equity: float
    day_start_balance: float
    consecutive_losses: int = 0
    last_loss_at: datetime | None = None
    r_multiples: Sequence[float] = field(default_factory=tuple)  # закрытые сделки, в R


@dataclass(frozen=True)
class GuardResult:
    decision: Decision
    risk_per_trade: float      # разрешённый риск (0 при HALT)
    reason: str
    report: RiskReport | None = None
    stats: TradeStats | None = None
    halt_until: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "risk_per_trade": self.risk_per_trade,
            "reason": self.reason,
            "report": self.report.to_dict() if self.report else None,
            "sample_size": self.stats.sample_size if self.stats else 0,
            "reliable": self.stats.reliable if self.stats else False,
            "halt_until": self.halt_until.isoformat() if self.halt_until else None,
        }


def _halt(reason: str, stats: TradeStats | None = None, report: RiskReport | None = None,
          until: datetime | None = None) -> GuardResult:
    return GuardResult(Decision.HALT, 0.0, reason, report, stats, until)


def _build_params(order: OrderRisk, stats: TradeStats, cfg: GuardConfig, risk: float) -> RiskParams:
    rr = order.reward_risk
    if stats.reliable and stats.reward_risk:
        rr = stats.reward_risk  # фактический R:R важнее заявленного
    if stats.sample_size > 0:
        win_rate = stats.win_rate_conservative
    else:
        # Нет истории — перевес не доказан: считаем винрейт безубыточности без комиссии.
        win_rate = 1 / (rr + 1)
    return RiskParams(
        risk_per_trade=risk,
        reward_risk=rr,
        win_rate=win_rate,
        fee_r=order.fee_r,
        horizon=cfg.horizon,
        ruin_level=cfg.ruin_level,
        kill_switch=cfg.kill_switch,
        martingale_multiplier=order.martingale_multiplier,
    )


def _safe_risk(order: OrderRisk, stats: TradeStats, cfg: GuardConfig, hi: float) -> float | None:
    """Наибольший риск в [min, hi], при котором P(разорения) < порога REDUCE."""
    lo = cfg.min_risk_per_trade
    if lo > hi:
        return None
    def ok(r: float) -> bool:
        rep = simulate(_build_params(order, stats, cfg, r), paths=cfg.search_paths)
        return rep.p_ruin < cfg.p_ruin_reduce
    if not ok(lo):
        return None
    for _ in range(10):
        mid = (lo + hi) / 2
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return round(lo, 5)


def evaluate(state: AccountState, order: OrderRisk, cfg: GuardConfig = GuardConfig(),
             now: datetime | None = None) -> GuardResult:
    now = now or datetime.now(timezone.utc)

    # 1. Kill switch по просадке от пика
    if state.peak_equity > 0:
        dd = 1 - state.balance / state.peak_equity
        if dd >= cfg.kill_switch:
            return _halt(f"Kill switch: просадка {dd:.1%} от пика (лимит {cfg.kill_switch:.0%}). "
                         "Торговля остановлена до ручной проверки.")

    # 2. Дневной стоп
    if state.day_start_balance > 0:
        day_loss = 1 - state.balance / state.day_start_balance
        if day_loss >= cfg.daily_stop:
            tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            return _halt(f"Дневной стоп: −{day_loss:.1%} за день (лимит {cfg.daily_stop:.0%}). "
                         "Продолжим завтра.", until=tomorrow)

    # 3. Серия убытков: НЕ ставим принудительную паузу (продуктовое решение — автотрейд
    #    не встаёт на кулдаун после серии убытков). Предупреждение остаётся видимым, но
    #    торговлю не блокирует; размер сделки по-прежнему оценивается риском ниже.
    streak_note = ""
    if cfg.pause_on_loss_streak and state.consecutive_losses >= cfg.max_consecutive_losses:
        since = state.last_loss_at or now
        until = since + timedelta(hours=cfg.cooldown_hours)
        if now < until:
            return _halt(f"{state.consecutive_losses} убытков подряд — пауза {cfg.cooldown_hours} ч, "
                         "чтобы не отыгрываться на эмоциях.", until=until)
    elif state.consecutive_losses >= cfg.max_consecutive_losses:
        streak_note = f" {state.consecutive_losses} убытков подряд — будьте внимательны."

    stats = estimate_stats(state.r_multiples, cfg.min_sample)

    # 4. Нет перевеса на достаточной выборке
    if stats.reliable:
        observed = _build_params(order, stats, cfg, cfg.min_risk_per_trade)
        observed = replace(observed, win_rate=stats.win_rate_observed)
        if observed.ev_r <= 0:
            return _halt(f"По {stats.sample_size} сделкам у стратегии нет перевеса "
                         f"(матожидание {observed.ev_r:+.2f}R на сделку). Торговля остановлена.",
                         stats=stats)

    # 5. Потолок профиля
    requested = order.risk_per_trade
    capped = min(requested, cfg.max_risk_per_trade)
    report = simulate(_build_params(order, stats, cfg, capped), paths=cfg.paths)
    data_note = "" if stats.reliable else f" Данных мало (n={stats.sample_size}), оценка консервативная."
    data_note += streak_note

    if report.p_ruin < cfg.p_ruin_reduce:
        if capped < requested:
            return GuardResult(Decision.REDUCE, capped,
                               f"Риск {requested:.2%} выше потолка профиля, снижен до {capped:.2%}. "
                               f"Вероятность потерять {cfg.ruin_level:.0%} депозита: {report.p_ruin:.1%}."
                               + data_note, report, stats)
        return GuardResult(Decision.ALLOW, capped,
                           f"Вероятность потерять {cfg.ruin_level:.0%} депозита за {cfg.horizon} сделок: "
                           f"{report.p_ruin:.1%}." + data_note, report, stats)

    # 6. Риск опасен — ищем безопасный уровень
    safe = _safe_risk(order, stats, cfg, capped)
    if safe is None:
        reason = (f"Вероятность потерять {cfg.ruin_level:.0%} депозита: {report.p_ruin:.0%} "
                  "даже при минимальной ставке.")
        if order.martingale_multiplier > 1:
            reason += f" Причина — мартингейл ×{order.martingale_multiplier:g}: удвоение после убытков быстро съедает депозит."
        return _halt(reason + data_note, stats=stats, report=report)
    safe_report = simulate(_build_params(order, stats, cfg, safe), paths=cfg.paths)
    return GuardResult(Decision.REDUCE, safe,
                       f"При риске {capped:.2%} вероятность разорения {report.p_ruin:.0%}. "
                       f"Снижено до {safe:.2%} (≈{safe_report.p_ruin:.1%})." + data_note,
                       safe_report, stats)
