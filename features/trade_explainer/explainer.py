"""Объяснение сделки: почему вход, какие факторы за/против, что под риском.

MVP — детерминированные правила. «Согласованность сигнала» — доля
индикаторов, согласных с направлением, а не вероятность прибыли.
LLM-слой (v1) получает только Explanation.to_dict() и проверяется
find_forbidden_claims() перед отправкой пользователю.
"""
from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, field
from enum import Enum


class Stance(str, Enum):
    SUPPORTS = "supports"
    AGAINST = "against"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class Signal:
    pair: str
    direction: str            # BUY | SELL
    price: float
    rsi: float | None = None
    macd: float | None = None
    macd_signal: float | None = None
    ma50: float | None = None
    ma200: float | None = None
    timeframe: str = "15m"
    atr_pct: float | None = None  # ATR как доля цены, 0.008 = 0.8%

    def __post_init__(self) -> None:
        if self.direction.upper() not in ("BUY", "SELL"):
            raise ValueError("direction должен быть BUY или SELL")
        object.__setattr__(self, "direction", self.direction.upper())


@dataclass(frozen=True)
class OrderPlan:
    balance: float
    sl_pct: float                         # стоп как доля цены, 0.01 = 1%
    tp_pct: float
    risk_per_trade: float | None = None   # доля баланса под риском
    position_usd: float | None = None     # либо явный размер позиции
    leverage: float = 1.0
    fee_pct: float = 0.00055              # taker Bybit за одну сторону

    def __post_init__(self) -> None:
        if self.sl_pct <= 0 or self.tp_pct <= 0:
            raise ValueError("sl_pct и tp_pct должны быть > 0")
        if (self.risk_per_trade is None) == (self.position_usd is None):
            raise ValueError("укажите ровно одно: risk_per_trade или position_usd")


@dataclass(frozen=True)
class Factor:
    key: str
    stance: Stance
    text: str


@dataclass(frozen=True)
class RiskBlock:
    position_usd: float
    margin_usd: float
    risk_usd: float
    risk_pct_balance: float
    potential_profit_usd: float
    fees_usd: float
    reward_risk: float
    breakeven_win_rate: float
    p_ruin: float | None = None


@dataclass(frozen=True)
class Explanation:
    pair: str
    direction: str
    timeframe: str
    factors: list[Factor]
    agreement: str              # strong | moderate | weak
    agreement_ratio: float
    supports_count: int
    decided_count: int
    risk: RiskBlock
    warnings: list[str] = field(default_factory=list)
    disclaimer: str = (
        "Это разбор логики сигнала, а не прогноз. Индикаторы описывают прошлое движение цены; "
        "сделка может закрыться по стопу. Прибыль не гарантируется."
    )
    source: str = "rules"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["factors"] = [{"key": f.key, "stance": f.stance.value, "text": f.text} for f in self.factors]
        return d

    def to_telegram_html(self) -> str:
        icon = {Stance.SUPPORTS: "✅", Stance.AGAINST: "⚠️", Stance.NEUTRAL: "▫️"}
        label = {"strong": "сильная", "moderate": "умеренная", "weak": "слабая"}[self.agreement]
        arrow = "🟢" if self.direction == "BUY" else "🔴"
        r = self.risk
        lines = [
            f"<b>🧠 Почему {self.direction} {arrow} {html.escape(self.pair)}</b> · {html.escape(self.timeframe)}",
            f"Согласованность индикаторов: <b>{label}</b> ({self.supports_count} из {self.decided_count} за)",
            "",
        ]
        lines += [f"{icon[f.stance]} {html.escape(f.text)}" for f in self.factors]
        lines += [
            "",
            "<b>🛡 Риск</b>",
            f"Под риском: <b>${r.risk_usd:,.2f}</b> ({r.risk_pct_balance:.2%} баланса)",
            f"Цель: +${r.potential_profit_usd:,.2f} · R:R 1:{r.reward_risk:.2f} · комиссии ${r.fees_usd:,.2f}",
            f"Для безубыточности нужен винрейт ≥ {r.breakeven_win_rate:.0%}",
        ]
        if r.p_ruin is not None:
            lines.append(f"Вероятность потерять половину депозита при таких настройках: {r.p_ruin:.1%}")
        if self.warnings:
            lines += ["", "<b>Что может пойти не так</b>"]
            lines += [f"• {html.escape(w)}" for w in self.warnings]
        lines += ["", f"<i>{html.escape(self.disclaimer)}</i>"]
        return "\n".join(lines)


def _rsi_factor(s: Signal) -> Factor | None:
    if s.rsi is None:
        return None
    buy = s.direction == "BUY"
    if s.rsi <= 30:
        stance = Stance.SUPPORTS if buy else Stance.AGAINST
        return Factor("rsi", stance, f"RSI {s.rsi:.0f} — зона перепроданности, возможен отскок вверх")
    if s.rsi >= 70:
        stance = Stance.AGAINST if buy else Stance.SUPPORTS
        return Factor("rsi", stance, f"RSI {s.rsi:.0f} — зона перекупленности, возможен откат вниз")
    return Factor("rsi", Stance.NEUTRAL, f"RSI {s.rsi:.0f} — нейтральная зона, явного перекоса нет")


def _macd_factors(s: Signal) -> list[Factor]:
    out: list[Factor] = []
    if s.macd is None:
        return out
    buy = s.direction == "BUY"
    if s.macd_signal is not None:
        bullish = s.macd > s.macd_signal
        out.append(Factor(
            "macd_cross",
            Stance.SUPPORTS if bullish == buy else Stance.AGAINST,
            "MACD выше сигнальной линии — импульс растёт" if bullish
            else "MACD ниже сигнальной линии — импульс слабеет",
        ))
    if s.macd != 0:
        above = s.macd > 0
        out.append(Factor(
            "macd_zero",
            Stance.SUPPORTS if above == buy else Stance.AGAINST,
            "MACD выше нуля — краткосрочный тренд вверх" if above
            else "MACD ниже нуля — краткосрочный тренд вниз",
        ))
    return out


def _ma_factors(s: Signal) -> list[Factor]:
    out: list[Factor] = []
    buy = s.direction == "BUY"
    if s.ma50 is not None and s.ma200 is not None:
        up = s.ma50 > s.ma200
        out.append(Factor(
            "ma_trend",
            Stance.SUPPORTS if up == buy else Stance.AGAINST,
            "MA50 выше MA200 — долгосрочный тренд восходящий" if up
            else "MA50 ниже MA200 — долгосрочный тренд нисходящий",
        ))
    if s.ma50 is not None:
        above = s.price > s.ma50
        out.append(Factor(
            "price_ma50",
            Stance.SUPPORTS if above == buy else Stance.AGAINST,
            "Цена выше MA50" if above else "Цена ниже MA50",
        ))
    return out


def _risk_block(plan: OrderPlan, p_ruin: float | None) -> RiskBlock:
    if plan.position_usd is not None:
        position = plan.position_usd
    else:
        position = plan.balance * plan.risk_per_trade / plan.sl_pct
    fees = position * plan.fee_pct * 2
    risk_usd = position * plan.sl_pct + fees
    profit = position * plan.tp_pct - fees
    fee_share = plan.fee_pct * 2
    breakeven = (plan.sl_pct + fee_share) / (plan.tp_pct + plan.sl_pct)
    return RiskBlock(
        position_usd=round(position, 2),
        margin_usd=round(position / max(plan.leverage, 1e-9), 2),
        risk_usd=round(risk_usd, 2),
        risk_pct_balance=risk_usd / plan.balance if plan.balance > 0 else 1.0,
        potential_profit_usd=round(profit, 2),
        fees_usd=round(fees, 2),
        reward_risk=plan.tp_pct / plan.sl_pct,
        breakeven_win_rate=breakeven,
        p_ruin=p_ruin,
    )


def explain(signal: Signal, plan: OrderPlan, p_ruin: float | None = None) -> Explanation:
    """Строит разбор сигнала. p_ruin — из features.risk_of_ruin, если посчитан."""
    factors: list[Factor] = []
    rsi = _rsi_factor(signal)
    if rsi:
        factors.append(rsi)
    factors += _macd_factors(signal)
    factors += _ma_factors(signal)

    supports = sum(f.stance is Stance.SUPPORTS for f in factors)
    against = sum(f.stance is Stance.AGAINST for f in factors)
    decided = supports + against
    ratio = supports / decided if decided else 0.0
    if ratio >= 0.75 and supports >= 3:
        agreement = "strong"
    elif ratio >= 0.5 and supports >= 1:
        agreement = "moderate"
    else:
        agreement = "weak"

    risk = _risk_block(plan, p_ruin)
    warnings = [f.text for f in factors if f.stance is Stance.AGAINST]
    if decided == 0:
        warnings.append("Недостаточно данных индикаторов для оценки сигнала")
    if risk.risk_pct_balance > 0.01:
        warnings.append(f"Под риском {risk.risk_pct_balance:.1%} баланса — выше рекомендуемых 0.5–1%")
    if risk.reward_risk < 1:
        warnings.append("Потенциальная прибыль меньше возможного убытка (R:R < 1)")
    if signal.atr_pct is not None and signal.atr_pct >= plan.sl_pct:
        warnings.append(f"Обычное колебание цены ({signal.atr_pct:.2%}) не меньше стопа "
                        f"({plan.sl_pct:.2%}) — стоп может сработать от шума")
    if plan.leverage > 3:
        warnings.append(f"Плечо {plan.leverage:g}x выше рекомендуемых 1–3x")
    if p_ruin is not None and p_ruin >= 0.05:
        warnings.append(f"Вероятность разорения при текущих настройках {p_ruin:.0%}")

    return Explanation(
        pair=signal.pair,
        direction=signal.direction,
        timeframe=signal.timeframe,
        factors=factors,
        agreement=agreement,
        agreement_ratio=ratio,
        supports_count=supports,
        decided_count=decided,
        risk=risk,
        warnings=warnings,
    )


_FORBIDDEN = [
    r"(?<!не\s)гарантир", r"без\s+риска", r"безрисков", r"100\s*%", r"точно\s+(вырастет|упад[её]т|сработает)",
    r"не\s+может\s+проиграть", r"беспроигрыш", r"верн(ый|ая|ое)\s+(сигнал|сделка|заработок)",
    r"guarantee", r"risk[-\s]?free", r"can'?t\s+lose", r"sure\s+(win|profit)",
]
_FORBIDDEN_RE = [re.compile(p, re.IGNORECASE) for p in _FORBIDDEN]


def find_forbidden_claims(text: str) -> list[str]:
    """Находит обещания прибыли в тексте (для проверки LLM-ответа и маркетинговых строк)."""
    found: list[str] = []
    for rx in _FORBIDDEN_RE:
        m = rx.search(text)
        if m:
            found.append(m.group(0))
    return found
