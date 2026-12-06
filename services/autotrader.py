"""Trading engine: account helpers, position lifecycle, autotrade sessions, copytrading.

The engine knows nothing about Telegram. The bot plugs in UI callbacks through
``SessionUI`` and the global hooks ``on_trade_closed`` / ``on_balance_changed``.

Deposit protection (enforced here, in the execution engine):
* risk per trade 0.5-1% of the deposit: size = deposit x risk / |entry - stop|;
* stop = 1.5 x ATR(1h) (clamped around the level stop), take-profit >= 2R;
* leverage 2-5x (hard cap MAX_LEVERAGE), isolated margin on Bybit, exchange-side TP/SL;
* total open risk <= MAX_OPEN_RISK_PCT, correlated same-direction positions refused;
* daily loss stop, risk halved at -10% from the equity peak, kill switch at -20%;
* volatility filter (no entries when ATR is above its 95th percentile);
* NO martingale / averaging down. Optional pyramiding adds only to a winning
  position after the stop is at breakeven, so total risk never grows.
"""
from __future__ import annotations

import asyncio
import logging
import json
import hashlib
import random
import time
import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Awaitable, Callable, Protocol

import config
from database import db
from services import invariants as inv
from services import market_data as md
from services import money, strategy_health
from services.market_data import ExchangeError, Signal, market
from services.tasks import spawn

log = logging.getLogger(__name__)

TAKER_FEE = 0.00055  # Bybit linear taker fee, applied to DEMO fills for realism

TradeHook = Callable[[dict], Awaitable[None]]
UserHook = Callable[[int], Awaitable[None]]

on_trade_closed: TradeHook | None = None
on_trade_opened: TradeHook | None = None
on_balance_changed: UserHook | None = None
on_risk_alert: Callable[[int, str, float], Awaitable[None]] | None = None
# (user_id, mainnet_balance) — fired once, when the first real deposit bonus is paid.
on_first_deposit: Callable[[int, float], Awaitable[None]] | None = None
# Operator alert for execution anomalies (orphan positions, unreconciled pending orders).
on_alert: Callable[[str], Awaitable[None]] | None = None


def _order_link_id(user_id: int) -> str:
    """A client order id (Bybit orderLinkId) that is unique and idempotent per send.

    Bybit caps orderLinkId at 36 chars; `bb-<uid>-<10 hex>` stays well under it.
    """
    return f"bb-{user_id}-{uuid.uuid4().hex[:10]}"


async def _alert(msg: str) -> None:
    log.error("ALERT: %s", msg)
    if on_alert:
        try:
            await on_alert(msg)
        except Exception:  # noqa: BLE001 - alerting must never break execution
            log.exception("alert hook failed")

# Extension points for optional add-on packages (e.g. features/). Each pre-order hook gets
# (state, order) dicts and may return {"action": "allow" | "reduce" | "halt", "factor": 0.5,
# "reason": "..."}; trade-closed listeners receive the closed trade row (pnl, risk_usd, r_multiple).
PreOrderHook = Callable[[dict, dict], Awaitable[dict | None]]
pre_order_hooks: list[PreOrderHook] = []
trade_closed_listeners: list[TradeHook] = []


async def _run_pre_order_hooks(user: dict, mode: str, plan: "Plan", balance: float, source: str) -> "Plan":
    if not pre_order_hooks:
        return plan
    rs = await risk_state(user, mode, balance)
    state = {"user_id": user["id"], "mode": mode, "balance": balance, **rs,
             "open_trades": await db.open_trades(user["id"], mode)}
    for hook in pre_order_hooks:
        order = {"pair": plan.pair, "side": plan.side, "entry": plan.entry, "sl": plan.sl, "tp": plan.tp,
                 "qty": plan.qty, "notional": plan.notional, "leverage": plan.leverage,
                 "risk_usd": plan.risk_usd, "source": source}
        decision = await hook(state, order) or {}
        action = decision.get("action", "allow")
        if action == "halt":
            raise TradeError(decision.get("reason") or "Сделка заблокирована риск-модулем")
        if action == "reduce":
            f = max(0.0, min(1.0, float(decision.get("factor", 0.5))))
            plan = Plan(plan.pair, plan.side, plan.entry, plan.tp, plan.sl, plan.notional * f, plan.margin * f,
                        plan.qty * f, plan.leverage, plan.risk_usd * f)
            if plan.notional < config.MIN_ORDER_USD:
                raise TradeError(decision.get("reason") or "Риск-модуль уменьшил объём ниже минимального")
    return plan


class TradeError(Exception):
    """Validation / risk error shown to the user."""


# --------------------------------------------------------------------- account
async def keys_for(user_id: int, mode: str) -> tuple[str, str] | None:
    if mode == config.MODE_DEMO:
        return None
    return await db.get_api_keys(user_id, mode)


async def ensure_key_safe(user_id: int, mode: str) -> None:
    """Re-check the stored key's permissions (no Withdraw) before real money moves."""
    from services import key_guard
    try:
        await key_guard.ensure_key_safe(user_id, mode)
    except key_guard.KeyPolicyError as exc:
        raise TradeError(str(exc)) from exc


async def locked_margin(user_id: int, mode: str) -> float:
    return sum(float(t["stake"]) for t in await db.open_trades(user_id, mode))


async def get_balance(user: dict, mode: str | None = None, refresh: bool = False) -> float:
    """DEMO balance from DB; real balance from Bybit (cached in DB on failure)."""
    mode = mode or user["mode"]
    if mode == config.MODE_DEMO:
        fresh = await db.get_user(user["id"])
        return round(float((fresh or user)["demo_balance"]), 2)
    cached = float(user.get("real_balance", {}).get(mode, 0) or 0)
    if not refresh:
        return cached
    keys = await keys_for(user["id"], mode)
    if not keys:
        return 0.0
    try:
        bal = await md.fetch_usdt_balance(mode, keys)
    except ExchangeError as exc:
        log.info("balance refresh failed for %s: %s", user["id"], exc)
        return cached
    await db.set_real_balance(user["id"], mode, bal)
    if mode == config.MODE_MAINNET:
        await _check_tier_bonus(user["id"], bal)
    return round(bal, 2)


def tier_for_balance(balance: float) -> int:
    """Number of deposit tiers reached (0..5)."""
    return sum(1 for lv in config.LEVELS if balance >= lv.min_deposit)


async def _check_tier_bonus(user_id: int, balance: float) -> None:
    user = await db.get_user(user_id)
    if not user:
        return
    reached = tier_for_balance(balance)
    if reached > int(user["tier_claimed"]):
        total = sum(lv.tier_bonus for lv in config.LEVELS[int(user["tier_claimed"]):reached])
        first = int(user["tier_claimed"]) == 0
        if not await db.claim_tier(user_id, int(user["tier_claimed"]), reached):
            return  # a concurrent balance refresh already paid this tier (audit P1-4)
        await db.add_mints(user_id, total, f"tier:{reached}")
        if first and config.FIRST_DEPOSIT_BONUS > 0:
            await db.add_mints(user_id, config.FIRST_DEPOSIT_BONUS, "first_deposit")
            await db.add_notification(user_id, f"🎁 Бонус за первый депозит: +{config.units(config.FIRST_DEPOSIT_BONUS)}",
                                      "bonus")
            if on_first_deposit:
                try:
                    await on_first_deposit(user_id, balance)
                except Exception:  # noqa: BLE001 — a congratulation must never break balance refresh
                    log.exception("first deposit hook failed")
        lv = config.get_level(reached)
        await db.add_notification(user_id, f"🏆 Достигнут уровень {lv.tier_emoji} {lv.tier}: +{config.units(total)}", "bonus")
        if user.get("ref_by") and not user["ref_funded_paid"] and await db.claim_referral_funded(user_id):
            await db.add_mints(user["ref_by"], config.REFERRAL_FUNDED_BONUS, f"referral_funded:{user_id}")
            await db.add_notification(user["ref_by"], f"🎁 Ваш друг подключил реальный счёт: "
                                                      f"+{config.units(config.REFERRAL_FUNDED_BONUS)}", "bonus")


async def unlocked_levels(user: dict, mode: str | None = None) -> int:
    """How many levels (1..5) the user may trade in the given mode."""
    mode = mode or user["mode"]
    if mode == config.MODE_DEMO:
        if user.get("is_system") and user["id"] < 0:
            return len(config.LEVELS)
        return min(len(config.LEVELS), int(user["demo_progress"]) + 1)
    if mode == config.MODE_TESTNET:
        return len(config.LEVELS)  # testnet funds are free, everything is open for testing
    return max(1, tier_for_balance(await get_balance(user, mode)))


async def progress_line(user: dict) -> str:
    """Text of the pinned status message: one quiet line, levels as a filled/empty track."""
    mode = user["mode"]
    total = len(config.LEVELS)
    passed = int(user["demo_progress"]) if mode == config.MODE_DEMO else await unlocked_levels(user, mode)
    passed = max(0, min(total, passed))
    track = "✓" * passed + "○" * (total - passed)
    bal = await get_balance(user, mode)
    return f"Прогресс: {track} · ${bal:,.2f} · {config.MODE_LABELS[mode]}"


# ---------------------------------------------------------------- position sizing
@dataclass
class Plan:
    pair: str
    side: str
    entry: float
    tp: float
    sl: float
    notional: float
    margin: float
    qty: float
    leverage: int
    risk_usd: float


def stop_distance(level: config.Level, price: float, atr: float | None) -> float:
    """Stop distance as a fraction of price: 1.5 x ATR, clamped to [0.5, 2] x level stop."""
    base = level.sl_pct / 100
    if not atr or atr <= 0:
        return base
    return min(max(config.ATR_SL_MULT * atr / price, base * 0.5), base * 2)


def make_plan(pair: str, side: str, price: float, balance: float, level: config.Level,
              stake: float | None = None, atr: float | None = None, risk_mult: float = 1.0) -> Plan:
    if side not in ("buy", "sell"):
        raise TradeError("Направление должно быть BUY или SELL")
    if price <= 0:
        raise TradeError("Нет цены")
    sl_d = stop_distance(level, price, atr)
    tp_d = max(level.tp_pct / 100, config.MIN_REWARD_RISK * sl_d)
    if side == "buy":
        tp, sl = price * (1 + tp_d), price * (1 - sl_d)
    else:
        tp, sl = price * (1 - tp_d), price * (1 + sl_d)
    lev = max(1, min(level.leverage, config.MAX_LEVERAGE))
    max_risk = balance * min(level.risk_pct, config.MAX_RISK_PCT) / 100 * risk_mult
    if stake is None:
        notional = min(max_risk / sl_d, balance * lev)
    else:
        if stake > balance * config.MANUAL_MAX_STAKE_PCT / 100:
            raise TradeError(f"Сумма сделки не может превышать {config.MANUAL_MAX_STAKE_PCT:g}% баланса")
        notional = stake * lev
        if notional * sl_d > max_risk * 1.0001:
            allowed = max_risk / sl_d / lev
            raise TradeError(f"Риск сделки превышает {min(level.risk_pct, config.MAX_RISK_PCT) * risk_mult:g}% "
                             f"депозита. Максимальная сумма сейчас: ${allowed:,.2f}")
    margin = notional / lev
    if notional < config.MIN_ORDER_USD:
        raise TradeError(f"Минимальный объём позиции ${config.MIN_ORDER_USD:g}. Пополните баланс или увеличьте сумму.")
    return Plan(pair, side, price, tp, sl, notional, margin, notional / price, lev, notional * sl_d)


def pnl_of(side: str, entry: money.Num, exit_price: money.Num, qty: money.Num) -> float:
    """Net PnL after round-trip taker fees, computed exactly in Decimal (float only for display callers).

    The settlement path (finalize_trade) uses money.net_pnl directly and quantizes once.
    """
    return float(money.net_pnl(side, entry, exit_price, qty, TAKER_FEE))


_SLIP = Decimal(config.SLIPPAGE_BPS) / 10000


def demo_stop_fill(side: str, sl: money.Num, last: money.Num) -> Decimal:
    """DEMO stop-market fill: the worse of the stop and the observed price, minus slippage.

    A ticker that gaps through the stop must not be filled at the stop (that overstated demo
    results). Bybit's stop is a market order once triggered, so it pays slippage too.
    """
    s, x = money.D(sl), money.D(last)
    return min(s, x) * (1 - _SLIP) if side == "buy" else max(s, x) * (1 + _SLIP)


def demo_market_exit(side: str, last: money.Num) -> Decimal:
    """DEMO market close (expiry / manual): the observed price minus slippage."""
    x = money.D(last)
    return x * (1 - _SLIP) if side == "buy" else x * (1 + _SLIP)


def exit_reason(trade: dict, exit_price: money.Num) -> str:
    """Classify an exchange-side close by which trigger the exit is nearest to.

    The old rule ("pnl >= 0 -> tp") labelled every breakeven stop-out a take-profit.
    """
    tp, sl = trade.get("tp"), trade.get("sl")
    if not tp or not sl:
        return "exchange"
    x = money.D(exit_price)
    return "tp" if abs(x - money.D(tp)) <= abs(x - money.D(sl)) else "sl"


def trade_risk(t: dict) -> float:
    """Money lost if the trade's current stop is hit (0 once the stop is at breakeven or better)."""
    if not t.get("sl"):
        return 0.0
    loss = (t["entry"] - t["sl"]) * t["qty"] if t["side"] == "buy" else (t["sl"] - t["entry"]) * t["qty"]
    return max(0.0, loss)


# ---------------------------------------------------------------- deposit guard
def _k(name: str, mode: str) -> str:
    return f"{name}_{mode}"


async def risk_state(user: dict, mode: str, balance: float | None = None) -> dict:
    """Peak equity, drawdown, risk multiplier, kill switch and daily stop for an account."""
    if balance is None:
        balance = await get_balance(user, mode)
    st = user.get("settings") or {}
    equity = money.D(balance)
    if mode == config.MODE_DEMO:
        positions = await db.open_trades(user["id"], mode)
        if positions:
            quotes = await market.tickers()
            for t in positions:
                last = (quotes.get(t["pair"]) or {}).get("last")
                if last:
                    equity += money.net_pnl(t["side"], t["entry"], last, t["qty"], TAKER_FEE)
    initial = config.DEMO_START_BALANCE if mode == config.MODE_DEMO else balance
    peak = max(money.D(st.get(_k("peak", mode)) or initial), equity)
    dd = (peak - equity) / peak * 100 if peak > 0 else money.ZERO
    day = await db.daily_pnl(user["id"], mode)
    daily_limit = -money.D(balance) * money.D(config.DAILY_LOSS_LIMIT_PCT) / 100
    return {
        "balance": balance, "equity": money.usd(equity), "peak": money.usd(peak), "drawdown": money.usd(dd),
        "risk_mult": 0.5 if dd >= money.D(config.DRAWDOWN_HALVE_PCT) else 1.0,
        "killed": bool(st.get(_k("kill", mode))) or dd >= money.D(config.KILL_SWITCH_PCT),
        "daily_pnl": round(day, 2), "daily_stop": money.D(day) <= daily_limit < 0,
        "daily_limit": money.usd(daily_limit),
    }



async def update_equity(user_id: int, mode: str) -> None:
    """Track the equity peak and trip the kill switch on a deep drawdown."""
    user = await db.get_user(user_id)
    if not user:
        return
    st = user["settings"]
    rs = await risk_state(user, mode)
    peak, dd = rs["peak"], rs["drawdown"]
    updates: dict = {}
    if peak != st.get(_k("peak", mode)):
        updates[_k("peak", mode)] = peak
    if dd >= config.KILL_SWITCH_PCT and not st.get(_k("kill", mode)):
        updates[_k("kill", mode)] = True
        await db.add_notification(user_id, f"🛑 Kill switch: просадка {dd:.1f}% от пика на счёте "
                                           f"{config.MODE_LABELS[mode]}. Торговля остановлена. Проверьте стратегию "
                                           "и сбросьте блокировку в настройках, если готовы продолжить.", "warning")
        if on_risk_alert:
            spawn(_safe(on_risk_alert(user_id, mode, dd)))
    if updates:
        await db.update_settings(user_id, **updates)


async def reset_kill_switch(user_id: int, mode: str) -> None:
    user = await db.get_user(user_id)
    if not user:
        return
    bal = await get_balance(user, mode)
    await db.update_settings(user_id, **{_k("kill", mode): False, _k("peak", mode): bal})


async def guard(user: dict, mode: str, plan: Plan, balance: float) -> None:
    """Hard deposit-protection checks for a NEW position (raise TradeError to refuse)."""
    rs = await risk_state(user, mode, balance)
    if rs["killed"]:
        raise TradeError(f"🛑 Kill switch: просадка от пика превысила {config.KILL_SWITCH_PCT:g}%. "
                         "Торговля на этом счёте остановлена до ручного сброса в настройках.")
    if rs["daily_stop"]:
        raise TradeError(f"Дневной стоп: убыток за сутки достиг {config.DAILY_LOSS_LIMIT_PCT:g}% депозита. "
                         "Новые сделки — завтра.")
    opened = [t for t in await db.open_trades(user["id"], mode)]
    open_risk = sum(trade_risk(t) for t in opened)
    if open_risk + plan.risk_usd > balance * config.MAX_OPEN_RISK_PCT / 100 + 1e-9:
        raise TradeError(f"Суммарный открытый риск превысит {config.MAX_OPEN_RISK_PCT:g}% депозита. "
                         "Дождитесь закрытия позиций.")
    for t in opened:
        if t["side"] != plan.side or t.get("parent_id"):
            continue
        if t["pair"] == plan.pair:
            raise TradeError(f"По {plan.pair} уже открыта позиция в эту сторону — добавлять к ней можно только "
                             "пирамидингом после безубытка.")
        try:
            corr = await market.correlation(t["pair"], plan.pair)
        except Exception:  # noqa: BLE001 - correlation is a safety check, do not fail open silently
            corr = 1.0 if t["pair"] == plan.pair else 0.0
        if corr > config.CORRELATION_LIMIT:
            raise TradeError(f"{plan.pair} сильно коррелирует с открытой позицией {t['pair']} "
                             f"(ρ={corr:.2f}). Это была бы одна и та же ставка — вход отклонён.")


# ---------------------------------------------------------------- open / close
_trade_events: dict[int, asyncio.Event] = {}


def expiration_seconds(mode: str, expiration: str) -> int:
    """Seconds until a position is force-closed at market if neither TP nor SL is hit.

    P0-5: on real accounts never shorter than REAL_MIN_EXPIRATION_S. A sub-horizon expiry closes
    trades near break-even and drains taker fees with no edge; DEMO keeps the chosen value (it pays
    no fees/slippage)."""
    base = config.EXPIRATIONS.get(expiration, 900)
    if mode != config.MODE_DEMO:
        return max(base, config.REAL_MIN_EXPIRATION_S)
    return base


async def open_trade(user_id: int, *, pair: str, side: str, level_id: int, expiration: str,
                     source: str, mode: str | None = None, stake: float | None = None,
                     session_id: int | None = None, cycle: int | None = None,
                     leader_id: int | None = None, signal: Signal | None = None,
                     atr: float | None = None, leverage: int | None = None,
                     tp=None, sl=None, client_order_id: str | None = None) -> dict:
    user = await db.get_user(user_id)
    if not user:
        raise TradeError("Пользователь не найден")
    mode = mode or user["mode"]
    async with _user_lock(user_id, mode):
        halted = await db.trading_halted()
        if halted:
            raise TradeError(f"Торговля остановлена: {halted}")
        if client_order_id:
            existing = await db.fetchone("SELECT * FROM trades WHERE user_id = ? AND order_link_id = ?",
                                        (user_id, client_order_id))
            if existing:
                if existing["status"] == "open":
                    return existing
                raise TradeError("Заявка уже обработана или ожидает сверки с биржей")
        if source in ("auto", "copy") and not user.get("is_system"):
            health = await strategy_health.report(user_id, mode)
            if health["blocked"]:
                raise TradeError(health["reason"])
        if not user.get("settings", {}).get(_k("peak", mode)):
            await update_equity(user_id, mode)
        if pair not in market.pairs:
            raise TradeError("Неизвестная пара")
        level = config.get_level(level_id)
        if level.id > await unlocked_levels(user, mode):
            raise TradeError(f"Уровень {level.name} ещё не открыт для этого счёта")
        if leverage is not None:
            if not 1 <= leverage <= min(level.leverage, config.MAX_LEVERAGE):
                raise TradeError(f"Допустимое плечо для уровня: 1–{min(level.leverage, config.MAX_LEVERAGE)}x")
            level = replace(level, leverage=leverage)
        opened = await db.open_trades(user_id)
        if len(opened) >= config.MAX_OPEN_POSITIONS:
            raise TradeError(f"Максимум {config.MAX_OPEN_POSITIONS} открытых позиций")
        if mode != config.MODE_DEMO and any(t["pair"] == pair and t["mode"] == mode for t in opened):
            raise TradeError(f"По {pair} уже есть открытая позиция")
        exp_s = expiration_seconds(mode, expiration)
        if source in ("auto", "copy"):
            exp_s = max(exp_s, config.EXPIRATIONS["4h"])
        if atr is None:
            atr = signal.atr if signal else None
        if atr is None:
            try:
                sig = await market.analyze(pair)
                atr = sig.atr
                if sig.vol_blocked:
                    raise TradeError(f"Волатильность {pair} экстремальная (ATR выше "
                                     f"{config.ATR_PERCENTILE_LIMIT:g} перцентиля) — новые входы запрещены.")
            except md.ExchangeError:
                atr = None
        elif signal and signal.vol_blocked:
            raise TradeError("Волатильность экстремальная — новые входы запрещены.")

        signal_key = None
        if source == "auto" and signal and signal.extra.get("entry_candle"):
            signal_key = f"entry:{user_id}:{mode}:{pair}:{side}:{signal.extra['entry_candle']}"
            client_order_id = "signal-" + hashlib.sha256(signal_key.encode()).hexdigest()[:24]
            previous = await db.fetchone("SELECT id FROM trades WHERE order_link_id = ?", (client_order_id,))
            if previous or await db.get_state(signal_key):
                raise TradeError("Этот сигнал уже исполнен; ожидаем новую закрытую свечу")
        common = dict(
            user_id=user_id, mode=mode, pair=pair, side=side, source=source,
            session_id=session_id, cycle=cycle, leader_id=leader_id,
            signal=json.dumps(signal.as_dict(), ensure_ascii=False) if signal else None,
            opened_at=time.time(), expires_at=time.time() + exp_s,
        )
        if mode == config.MODE_DEMO:
            equity = await get_balance(user, mode)
            free = equity - await locked_margin(user_id, mode)
            price = await market.price(pair)
            slip = price * config.SLIPPAGE_BPS / 10000
            price = price + slip if side == "buy" else price - slip
            rs = await risk_state(user, mode, equity)
            plan = make_plan(pair, side, price, equity, level, stake, atr, rs["risk_mult"])
            if plan.margin > free:
                raise TradeError("Недостаточно свободного демо-баланса")
            plan = _custom_protection(plan, tp, sl)
            await guard(user, mode, plan, equity)
            plan = await _run_pre_order_hooks(user, mode, plan, equity, source)
            _gate_plan(plan, equity, level, rs["risk_mult"])
            trade_id = await db.create_trade(
                **common, status="open", stake=round(plan.margin, 4), qty=plan.qty,
                leverage=plan.leverage, entry=plan.entry, tp=plan.tp, sl=plan.sl,
                order_id=None, order_link_id=client_order_id, init_sl=plan.sl, risk_usd=round(plan.risk_usd, 4),
            )
        else:
            if mode == config.MODE_MAINNET and market.source != "bybit":
                raise TradeError("Нет живых котировок Bybit — реальные сделки приостановлены")
            keys = await keys_for(user_id, mode)
            if not keys:
                raise TradeError("Подключите API-ключи Bybit для этого режима")
            await ensure_key_safe(user_id, mode)
            balance = await get_balance(user, mode, refresh=True)
            price = await market.price(pair) if mode == config.MODE_MAINNET else 0.0
            if not price:
                price = await _testnet_price(keys, pair)
            rs = await risk_state(user, mode, balance)
            plan = make_plan(pair, side, price, balance, level, stake, atr, rs["risk_mult"])
            plan = _custom_protection(plan, tp, sl)
            await guard(user, mode, plan, balance)
            plan = await _run_pre_order_hooks(user, mode, plan, balance, source)
            _gate_plan(plan, balance, level, rs["risk_mult"])
            # P0-3: record the trade as `pending` with a client order id BEFORE sending, so a
            # timeout or crash after the exchange accepts the order never leaves an orphan.
            link = client_order_id or _order_link_id(user_id)
            trade_id = await db.create_trade(
                **common, status="pending", order_link_id=link, stake=round(plan.margin, 4),
                qty=plan.qty, leverage=plan.leverage, entry=plan.entry, tp=plan.tp, sl=plan.sl,
                order_id=None, init_sl=plan.sl, risk_usd=round(plan.risk_usd, 4),
            )
            try:
                res = await md.open_position(mode, keys, pair, side, plan.notional,
                                             plan.leverage, plan.tp, plan.sl, link=link)
                entry, qty, order_id = res["entry"], res["qty"], res["order_id"]
            except ExchangeError as exc:
                # The send failed, but the exchange may already hold the order. Look it up by
                # link id: if it is live, adopt it; only if it was never placed do we fail.
                info = None
                try:
                    info = await md.order_by_link(mode, keys, pair, link)
                except Exception:  # noqa: BLE001
                    log.exception("order_by_link reconcile failed for trade %s", trade_id)
                if info and info["live"]:
                    entry = info["entry"] or plan.entry
                    qty = info["qty"] or plan.qty
                    order_id = info["order_id"]
                    await _alert(f"Ордер {link} (сделка {trade_id}, {pair} {mode}) принят биржей, "
                                 f"но ответ потерян — взят под управление по orderLinkId.")
                else:
                    await db.fail_trade(trade_id, "send_failed")
                    raise TradeError(str(exc)) from exc
            await db.promote_trade(trade_id, entry=entry, qty=qty, order_id=order_id)
            # re-anchor 1R to the actual fill, so r_multiple and open-risk use real money at risk
            await db.update_trade(trade_id, risk_usd=money.usd(abs(money.D(entry) - money.D(plan.sl))
                                                               * money.D(qty)))

        if signal_key:
            await db.set_state(signal_key, str(trade_id))
        _trade_events[trade_id] = asyncio.Event()
        trade = await db.get_trade(trade_id)
        if on_trade_opened and trade:
            spawn(_safe(on_trade_opened(trade)))
        # copytrading: mirror manual/auto trades of public profiles to their followers
        if source not in ("copy", "training") and user["public_profile"]:
            spawn(_safe(mirror_to_followers(user_id, pair, side, level.id, signal, trade_id)))
        return trade  # type: ignore[return-value]


def _custom_protection(plan: Plan, tp, sl) -> Plan:
    if tp is None and sl is None:
        return plan
    t, s = money.D(tp if tp is not None else plan.tp), money.D(sl if sl is not None else plan.sl)
    e, q = money.D(plan.entry), money.D(plan.qty)
    try:
        md.check_tpsl(plan.side, e, t, s)
    except md.ExchangeError as exc:
        raise TradeError(str(exc)) from exc
    risk = abs(e - s) * q
    if abs(t - e) < money.D(config.MIN_REWARD_RISK) * abs(e - s):
        raise TradeError(f"TP должен быть не ближе {config.MIN_REWARD_RISK:g}R")
    return replace(plan, tp=money.usd(t), sl=money.usd(s), risk_usd=money.usd(risk))


def _gate_plan(plan: Plan, balance: money.Num, level: config.Level, risk_mult: float) -> None:
    """Executable barrier: refuse any order whose plan violates a financial invariant."""
    problems = inv.check_plan(plan.side, plan.entry, plan.tp, plan.sl, plan.qty, plan.notional, plan.margin,
                              plan.leverage, plan.risk_usd, balance,
                              min(level.risk_pct, config.MAX_RISK_PCT) * risk_mult)
    if problems:
        log.error("plan invariant violated for %s %s: %s", plan.pair, plan.side, problems)
        raise TradeError("Сделка отклонена проверкой финансовых инвариантов: " + "; ".join(problems))


async def _testnet_price(keys, pair: str) -> float:
    ex = md.private_client(config.MODE_TESTNET, *keys)
    try:
        return float((await ex.fetch_ticker(md.to_swap(pair)))["last"])
    except Exception as exc:  # noqa: BLE001
        raise TradeError("Не удалось получить цену с Bybit Testnet") from exc
    finally:
        await ex.close()


async def _real_mark_price(mode, keys, pair):
    """P1-14: price a real position on the venue it actually lives on. A TESTNET position must be
    managed on the TESTNET ticker, never the MAINNET public feed — otherwise breakeven, expiry and
    exit fire on a foreign price and testnet can't validate behaviour before MAINNET. MAINNET keeps
    the public feed, the same price its order routes against."""
    if mode == config.MODE_TESTNET:
        return await _testnet_price(keys, pair)
    return await market.price(pair)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception:  # noqa: BLE001
        log.exception("background hook failed")


async def finalize_trade(trade: dict, exit_price: money.Num, reason: str,
                         pnl: money.Num | None = None) -> dict | None:
    exit_d = money.D(exit_price)
    if pnl is None:
        pnl = money.net_pnl(trade["side"], trade["entry"], exit_d, trade["qty"], TAKER_FEE)
    pnl = money.q_usd(pnl)  # ONE quantized value: stored on the trade AND applied to the balance
    if trade["mode"] == config.MODE_DEMO and trade.get("stake"):
        # isolated margin: a gap through the stop can liquidate the margin, never more
        floor = -money.q_usd(trade["stake"])
        if pnl < floor:
            pnl, reason = floor, "liquidation"
    pnl_pct = money.pnl_pct(pnl, trade["stake"] or 0)
    # str(): exact decimal text; SQLite's REAL affinity stores it as the nearest double.
    if not await db.close_trade(trade["id"], str(exit_d), str(pnl), pnl_pct, reason):
        return None  # already closed elsewhere
    if trade["mode"] == config.MODE_DEMO:
        await db.adjust_demo_balance(trade["user_id"], pnl, "trade", f"trade:{trade['id']}")
    else:
        user = await db.get_user(trade["user_id"])
        if user:
            await get_balance(user, trade["mode"], refresh=True)
    await update_equity(trade["user_id"], trade["mode"])
    closed = await db.get_trade(trade["id"])
    ev = _trade_events.pop(trade["id"], None)
    if ev:
        ev.set()
    if closed and on_trade_closed and trade["user_id"] > 0:
        spawn(_safe(on_trade_closed(closed)))
    if closed and closed.get("source") not in ("training", "synthetic"):
        risk = float(closed.get("risk_usd") or 0)
        closed["r_multiple"] = round(float(closed["pnl"] or 0) / risk, 3) if risk > 0 else None
        for listener in trade_closed_listeners:
            spawn(_safe(listener(closed)))
    if on_balance_changed and trade["user_id"] > 0:
        spawn(_safe(on_balance_changed(trade["user_id"])))
    return closed


async def close_trade(user_id: int, trade_id: int, reason: str = "manual") -> dict:
    trade = await db.get_trade(trade_id)
    if not trade or trade["user_id"] != user_id:
        raise TradeError("Сделка не найдена")
    if trade["status"] != "open":
        raise TradeError("Сделка уже закрыта")
    pnl = None
    if trade["mode"] == config.MODE_DEMO:
        price = demo_market_exit(trade["side"], await market.price(trade["pair"]))
    else:
        keys = await keys_for(user_id, trade["mode"])
        if not keys:
            raise TradeError("Нет API-ключей для закрытия позиции")
        try:
            price = await md.close_position(trade["mode"], keys, trade["pair"], trade["side"], trade["qty"])
        except ExchangeError as exc:
            raise TradeError(str(exc)) from exc
        price, pnl = await _exchange_settlement(trade, keys, price)
    closed = await finalize_trade(trade, price, reason, pnl=pnl)
    if not closed:
        raise TradeError("Сделка уже закрыта")
    return closed


async def _exchange_settlement(trade: dict, keys,
                               fallback_price: money.Num) -> tuple[money.Num, money.Num | None]:
    """Prefer Bybit's realised closedPnl (actual fees/funding) over our fee estimate.

    Returns (exit_price, pnl or None to estimate). Falls back silently: a missing record only
    means the estimate is used, which is still recomputable from the stored fill prices.
    """
    try:
        rec = await md.last_closed_pnl(trade["mode"], keys, trade["pair"], int(trade["opened_at"] * 1000))
    except Exception:  # noqa: BLE001 - settlement lookup must not block a close
        log.warning("closedPnl lookup failed for trade %s", trade["id"])
        return fallback_price, None
    if rec and rec.get("exit"):
        return rec["exit"], rec["pnl"]
    return fallback_price, None


async def wait_trade(trade_id: int, timeout: float) -> dict | None:
    ev = _trade_events.get(trade_id)
    if ev:
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except asyncio.TimeoutError:
            pass
    return await db.get_trade(trade_id)


# --------------------------------------------------------------- position monitor
UNMANAGED_ALERT_INTERVAL_S = 600
class PositionMonitor:
    """Closes DEMO positions on TP/SL/expiry and reconciles real positions with Bybit."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._last_real_check = 0.0
        self._last_reconcile = 0.0
        self._unmanaged_alerted: dict[int, float] = {}

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._run(), name="position-monitor")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("position monitor tick failed")
            await asyncio.sleep(1.0)

    async def tick(self) -> None:
        now = time.time()
        # periodic reconciliation (pending orders + orphan exchange positions) — runs even with
        # no tracked trades, since an orphan is precisely a position missing from the DB.
        if now - self._last_reconcile >= config.RECONCILE_INTERVAL_S:
            self._last_reconcile = now
            await reconcile_positions()
        from services import trading_controls
        if not trading_controls._ticket_lock.locked():
            spawn(_safe(trading_controls.process_tickets()))
        trades = await db.open_trades()
        if not trades:
            return
        demo = [t for t in trades if t["mode"] == config.MODE_DEMO]
        if demo:
            tickers = await market.tickers()
            for t in demo:
                if t["id"] not in _trade_events:
                    _trade_events[t["id"]] = asyncio.Event()
                last = (tickers.get(t["pair"]) or {}).get("last")
                if not last:
                    continue
                last = float(last)
                buy = t["side"] == "buy"
                await self._manage_winner(t, last)
                t = await db.get_trade(t["id"]) or t
                if t["status"] != "open":
                    continue
                if (buy and last >= t["tp"]) or (not buy and last <= t["tp"]):
                    await finalize_trade(t, t["tp"], "tp")  # resting limit: fills at the level
                elif (buy and last <= t["sl"]) or (not buy and last >= t["sl"]):
                    await finalize_trade(t, demo_stop_fill(t["side"], t["sl"], last), "sl")
                elif t["expires_at"] and now >= t["expires_at"]:
                    await finalize_trade(t, demo_market_exit(t["side"], last), "expiry")
        real = [t for t in trades if t["mode"] != config.MODE_DEMO]
        if real and now - self._last_real_check >= 3:
            self._last_real_check = now
            results = await asyncio.gather(*(self._check_real(t, now) for t in real), return_exceptions=True)
            for t, res in zip(real, results):
                if isinstance(res, BaseException) and not isinstance(res, asyncio.CancelledError):
                    log.error("real position check %s raised", t["id"], exc_info=res)

    async def _manage_winner(self, t: dict, last: float) -> None:
        """Breakeven at +1R; optional pyramiding (DEMO) once the stop is at breakeven."""
        init_sl = t.get("init_sl") or t["sl"]
        r = abs(t["entry"] - init_sl)
        if r <= 0 or t.get("parent_id"):
            return
        gain_r = ((last - t["entry"]) if t["side"] == "buy" else (t["entry"] - last)) / r
        if not t["be_moved"] and gain_r >= config.BREAKEVEN_AT_R:
            # breakeven plus round-trip fees (and, in DEMO, the stop's simulated slippage),
            # so a stop-out there is not a loss (tests/test_money_invariants.py)
            pad_rate = TAKER_FEE * 2.2 + (config.SLIPPAGE_BPS / 10000 * 1.2 if t["mode"] == config.MODE_DEMO else 0)
            fee_pad = t["entry"] * pad_rate
            be = t["entry"] + fee_pad if t["side"] == "buy" else t["entry"] - fee_pad
            if t["mode"] != config.MODE_DEMO:
                keys = await keys_for(t["user_id"], t["mode"])
                if not keys:
                    return
                try:
                    await md.set_stop_loss(t["mode"], keys, t["pair"], be)
                except ExchangeError as exc:
                    log.warning("breakeven failed for %s: %s", t["id"], exc)
                    return
            await db.update_trade(t["id"], sl=be, be_moved=1)
            t = {**t, "sl": be, "be_moved": 1}
        if (t["be_moved"] and not t["pyramided"] and t["mode"] == config.MODE_DEMO and t["source"] == "auto"
                and gain_r >= config.PYRAMID_AT_R):
            user = await db.get_user(t["user_id"])
            if not user or not user["settings"].get("pyramiding"):
                return
            await db.update_trade(t["id"], pyramided=1)
            qty = t["qty"] * config.PYRAMID_SIZE
            # add-on stop at the original entry: its risk is half of what the parent no longer carries
            add_sl = t["entry"]
            stake = qty * last / t["leverage"]
            free = float(user["demo_balance"]) - await locked_margin(user["id"], config.MODE_DEMO)
            if stake > free or qty * last < config.MIN_ORDER_USD:
                return
            child_id = await db.create_trade(
                user_id=t["user_id"], mode=t["mode"], pair=t["pair"], side=t["side"], stake=round(stake, 4),
                qty=qty, leverage=t["leverage"], entry=last, tp=t["tp"], sl=add_sl, init_sl=add_sl,
                source="auto", session_id=t["session_id"], cycle=t["cycle"], parent_id=t["id"],
                signal="pyramid", opened_at=time.time(), expires_at=t["expires_at"],
                risk_usd=money.usd(money.D(qty) * abs(money.D(last) - money.D(add_sl))))
            _trade_events[child_id] = asyncio.Event()

    async def _check_real(self, t: dict, now: float) -> None:
        if t["mode"] == config.MODE_MAINNET and market.source != "bybit":
            return  # never move stops or close a real position on a synthetic price
        if t["id"] not in _trade_events:
            _trade_events[t["id"]] = asyncio.Event()
        try:
            keys = await keys_for(t["user_id"], t["mode"])
        except Exception as exc:  # noqa: BLE001 — e.g. ENCRYPTION_KEY changed: keys can't be decrypted
            await self._alert_unmanaged(t, f"не удаётся прочитать API-ключи ({exc})")
            return
        if not keys:
            # Never invent a close (exit=entry, pnl=0) for a position that may still be open on
            # Bybit: that is a fabricated result and leaves the real position unmanaged.
            await self._alert_unmanaged(t, "API-ключи этого счёта удалены")
            return
        try:
            last = await _real_mark_price(t["mode"], keys, t["pair"])
            await self._manage_winner(t, last)
            size = await md.position_size(t["mode"], keys, t["pair"])
            if size == 0:
                closed = await md.last_closed_pnl(t["mode"], keys, t["pair"], int(t["opened_at"] * 1000))
                if closed and closed["exit"]:
                    await finalize_trade(t, closed["exit"], exit_reason(t, closed["exit"]), pnl=closed["pnl"])
                else:
                    price = await _real_mark_price(t["mode"], keys, t["pair"])
                    await _alert(f"Сделка {t['id']} ({t['pair']} {t['mode']}) закрыта на бирже без записи "
                                 "closedPnl — PnL оценён по текущей цене, требуется сверка.")
                    await finalize_trade(t, price, "exchange")
            elif t["expires_at"] and now >= t["expires_at"]:
                price = await md.close_position(t["mode"], keys, t["pair"], t["side"], t["qty"])
                price, pnl = await _exchange_settlement(t, keys, price)
                await finalize_trade(t, price, "expiry", pnl=pnl)
        except (ExchangeError, TradeError) as exc:
            # transient: exchange/testnet-price fetch failed this tick — retry next tick, don't
            # flag the position as unmanaged (it is still fine, we just lacked a fresh price).
            log.warning("real position check %s failed: %s", t["id"], exc)
        except Exception as exc:  # noqa: BLE001 — anything else silently stopped managing the position
            log.exception("real position check %s crashed", t["id"])
            await self._alert_unmanaged(t, f"сбой проверки позиции ({type(exc).__name__}: {exc})")
        else:
            self._unmanaged_alerted.pop(t["id"], None)

    async def _alert_unmanaged(self, t: dict, why: str) -> None:
        """Alert admins that a real position is not being managed; at most once per interval per trade."""
        now = time.time()
        if now - self._unmanaged_alerted.get(t["id"], 0.0) < UNMANAGED_ALERT_INTERVAL_S:
            return
        self._unmanaged_alerted[t["id"]] = now
        await _alert(f"Позиция {t['id']} ({t['pair']} {t['mode']}, user {t['user_id']}) НЕ обслуживается: "
                     f"{why}. Проверьте позицию на Bybit вручную.")


async def reconcile_pending() -> None:
    """Resolve pending orders from a crash/timeout: adopt if live on Bybit, else mark failed."""
    stale = await db.pending_trades(older_than=time.time() - 5)  # let an in-flight send settle
    for t in stale:
        link = t.get("order_link_id")
        keys = await keys_for(t["user_id"], t["mode"])
        if not keys or not link:
            await db.fail_trade(t["id"], "no_keys" if not keys else "no_link")
            continue
        try:
            info = await md.order_by_link(t["mode"], keys, t["pair"], link)
        except Exception:  # noqa: BLE001
            log.exception("reconcile_pending lookup failed for trade %s", t["id"])
            continue
        if info and info["live"]:
            await db.promote_trade(t["id"], entry=info["entry"] or t["entry"],
                                   qty=info["qty"] or t["qty"], order_id=info["order_id"])
            await _alert(f"Сделка {t['id']} ({t['pair']} {t['mode']}) восстановлена из pending "
                         f"по orderLinkId {link}.")
        else:
            await db.fail_trade(t["id"], "not_on_exchange")


async def reconcile_orphans() -> None:
    """Alert on real positions open on Bybit that the bot does not track in the DB."""
    tracked: dict[tuple[int, str], set[str]] = {}
    for t in (await db.open_trades()) + (await db.pending_trades()):
        if t["mode"] != config.MODE_DEMO:
            tracked.setdefault((t["user_id"], t["mode"]), set()).add(t["pair"])
    # only accounts that currently have tracked trades are checked (keeps API calls bounded)
    for (uid, mode), pairs in tracked.items():
        if mode == config.MODE_MAINNET and market.source != "bybit":
            continue
        keys = await keys_for(uid, mode)
        if not keys:
            continue
        try:
            on_exchange = await md.open_position_pairs(mode, keys)
        except ExchangeError as exc:
            log.warning("reconcile_orphans fetch failed for user %s/%s: %s", uid, mode, exc)
            continue
        for pair in on_exchange - pairs:
            await _alert(f"Неизвестная позиция на бирже: {pair} ({mode}, пользователь {uid}) — "
                         f"нет открытой сделки в базе. Требуется проверка оператором.")


async def reconcile_positions() -> None:
    """One reconciliation pass: resolve pending orders, then flag orphan exchange positions."""
    try:
        await reconcile_pending()
        await reconcile_orphans()
    except Exception:  # noqa: BLE001 - reconciliation must never crash the caller
        log.exception("position reconciliation failed")


monitor = PositionMonitor()


# ------------------------------------------------------------------ sessions
class SessionUI(Protocol):
    """Callbacks implemented by the Telegram layer."""

    async def scanning(self, scanned: int, total: int) -> None: ...
    async def signal_found(self, signal: Signal, cycle: int) -> None: ...
    async def no_setup(self, best: Signal, cycle: int) -> None: ...
    async def session_started(self, signal: Signal, plan_info: dict) -> None: ...
    async def cycle_done(self, cycle: dict) -> None: ...
    async def finished(self, summary: dict) -> None: ...
    async def failed(self, message: str) -> None: ...


@dataclass
class RunningSession:
    session_id: int
    user_id: int
    task: asyncio.Task | None = None
    stop_requested: bool = False
    skipped: int = 0
    cycles: list[dict] = field(default_factory=list)
    progress: dict = field(default_factory=dict)


_user_locks: dict[tuple[int, str], asyncio.Lock] = {}


def _user_lock(user_id: int, mode: str) -> asyncio.Lock:
    """One lock per (user, mode) so a double-tap cannot open two positions past risk limits."""
    key = (user_id, mode)
    lock = _user_locks.get(key)
    if lock is None:
        lock = _user_locks[key] = asyncio.Lock()
    return lock


_sessions: dict[int, RunningSession] = {}


# Fast training uses live prices and a short holding window, never accelerated real orders.
DEMO_CYCLE_SECONDS = 8


def session_progress(user_id: int) -> dict:
    rs = _sessions.get(user_id)
    return dict(rs.progress) if rs else {"running": False}


async def _progress(rs: RunningSession, ui: SessionUI, cycle: int, total: int,
                    step: int, detail: str, percent: int = 0) -> None:
    rs.progress = {"running": True, "session_id": rs.session_id, "cycle": cycle, "total": total,
                   "step": step, "detail": detail, "percent": percent, "updated_at": time.time()}
    callback = getattr(ui, "progress", None)
    if callback:
        try:
            await callback(rs.progress)
        except Exception:  # noqa: BLE001 - notification delivery must not abandon an open trade
            log.exception("progress delivery failed")


def is_running(user_id: int) -> bool:
    s = _sessions.get(user_id)
    return bool(s and s.task and not s.task.done())


def request_stop(user_id: int) -> bool:
    s = _sessions.get(user_id)
    if not s or not s.task or s.task.done():
        return False
    s.stop_requested = True
    return True


async def preflight(user: dict) -> tuple[config.Level, float]:
    """Validate that a session can start; returns (level, balance)."""
    mode = user["mode"]
    if is_running(user["id"]):
        raise TradeError("Сессия уже запущена")
    if not (mode == config.MODE_DEMO and int(user["demo_progress"]) < 5):
        health = await strategy_health.report(user["id"], mode)
        if health["blocked"]:
            raise TradeError(health["reason"])
    if user["mints"] < config.MINTS_PER_CYCLE:
        raise TradeError(f"{config.NO_UNITS_TEXT} Крутите Колесо Фортуны, приглашайте друзей или "
                         "пополните Orbis.")
    if mode != config.MODE_DEMO and not await keys_for(user["id"], mode):
        raise TradeError("Для режима Bybit подключите API-ключи в Mini App → «Пополнить / API».")
    if mode != config.MODE_DEMO:
        await ensure_key_safe(user["id"], mode)
    # Never open a real position on synthetic prices: if the live Bybit feed is unreachable the
    # entry/TP/SL would be computed from the offline fallback. DEMO may use the offline feed.
    if mode != config.MODE_DEMO and not await market.live_feed_ok():
        raise TradeError("Биржевой фид Bybit сейчас недоступен — реальная торговля на паузе, чтобы "
                         "не открыть сделку по неактуальной цене. Повторите чуть позже.")
    unlocked = await unlocked_levels(user, mode)
    level = config.get_level(min(int(user["level"]), unlocked))
    balance = await get_balance(user, mode, refresh=mode != config.MODE_DEMO)
    if balance <= 0:
        raise TradeError("Баланс счёта равен нулю. Пополните счёт Bybit.")
    rs = await risk_state(user, mode, balance)
    if rs["killed"]:
        raise TradeError(f"🛑 Kill switch: просадка от пика превысила {config.KILL_SWITCH_PCT:g}%. "
                         "Автотрейд остановлен до ручного сброса в настройках Mini App.")
    if rs["daily_stop"]:
        raise TradeError(f"Достигнут дневной стоп {config.DAILY_LOSS_LIMIT_PCT:g}% депозита. "
                         "Автотрейд снова будет доступен завтра.")
    return level, balance


async def start_session(user_id: int, ui: SessionUI) -> int:
    user = await db.get_user(user_id)
    if not user:
        raise TradeError("Пользователь не найден")
    async with _user_lock(user_id, user["mode"]):
        if is_running(user_id):
            raise TradeError("Сессия уже запущена")
        level, balance = await preflight(user)
        user = dict(user)
        if user["mode"] != config.MODE_DEMO or int(user["demo_progress"]) >= 5:
            if config.EXPIRATIONS.get(user["expiration"], 0) < 14400:
                user["expiration"] = "4h"
        session_id = await db.create_session(user_id, user["mode"], level.id, level.cycles, balance, user["expiration"])
        rs = RunningSession(session_id, user_id)
        _sessions[user_id] = rs
        rs.task = asyncio.create_task(_run_session(rs, user, level, balance, ui), name=f"session-{session_id}")
        return session_id


async def _scan_with_progress(ui: SessionUI, progress: dict | None = None) -> Signal:
    total = len(market.pairs)
    done = 0
    results: list[Signal] = []

    async def one(pair: str):
        nonlocal done
        try:
            results.append(await asyncio.wait_for(market.analyze(pair), timeout=20))
        finally:
            done += 1

    tasks = [asyncio.create_task(one(p)) for p in market.pairs]
    last_report = -1
    heartbeat_at = 0.0
    while not all(t.done() for t in tasks):
        await asyncio.sleep(0.6)
        if done != last_report or time.monotonic() - heartbeat_at >= 2:
            last_report = done
            heartbeat_at = time.monotonic()
            if progress is not None:
                progress.update(detail=f"Сканирование контрактов {done}/{total}", updated_at=time.time())
            await _safe(ui.scanning(done, total))
    await asyncio.gather(*tasks, return_exceptions=True)
    await _safe(ui.scanning(total, total))
    if not results:
        raise TradeError("Не удалось получить рыночные данные")
    results.sort(key=lambda s: (s.qualified, s.score), reverse=True)
    return results[0]


async def _run_session(rs: RunningSession, user: dict, level: config.Level, start_balance: float,
                       ui: SessionUI) -> None:
    user_id, mode = user["id"], user["mode"]
    training = mode == config.MODE_DEMO and int(user["demo_progress"]) < 5
    exp_s = DEMO_CYCLE_SECONDS if training else expiration_seconds(mode, user["expiration"])
    total_pnl, wins, losses = money.ZERO, 0, 0
    status, note = "finished", None
    first_signal: Signal | None = None
    try:
        for cycle in range(1, level.cycles + 1):
            if rs.stop_requested:
                status, note = "stopped", "user"
                break
            if not await db.spend_mint(user_id, config.MINTS_PER_CYCLE, f"cycle:{rs.session_id}:{cycle}"):
                status, note = "stopped", "no_mints"
                break
            t0 = time.time()
            await _progress(rs, ui, cycle, level.cycles, 1, "Сканирование доступных контрактов")
            try:
                signal = await _scan_with_progress(ui, rs.progress)
            except BaseException:
                await db.add_mints(user_id, config.MINTS_PER_CYCLE, f"refund_scan:{rs.session_id}:{cycle}")
                raise
            if rs.stop_requested:
                await db.add_mints(user_id, config.MINTS_PER_CYCLE, f"refund_stop:{rs.session_id}:{cycle}")
                status, note = "stopped", "user"
                break
            if not signal.qualified and (not training or signal.vol_blocked):
                # no valid setup: do not force a trade, give the Orbis back
                await db.add_mints(user_id, config.MINTS_PER_CYCLE, f"refund_nosetup:{rs.session_id}:{cycle}")
                await _safe(ui.no_setup(signal, cycle))
                rs.skipped += 1
                continue
            await _progress(rs, ui, cycle, level.cycles, 2, "Сигнал и проверка риска")
            await _safe(ui.signal_found(signal, cycle))
            if first_signal is None:
                first_signal = signal
            try:
                trade = await open_trade(user_id, pair=signal.pair, side=signal.direction, level_id=level.id,
                                         expiration=user["expiration"], source="training" if training else "auto", mode=mode,
                                         session_id=rs.session_id, cycle=cycle, signal=signal)
            except TradeError:
                await db.add_mints(user_id, config.MINTS_PER_CYCLE, f"refund:{rs.session_id}:{cycle}")
                raise
            if training:
                await db.update_trade(trade["id"], expires_at=time.time() + exp_s)
            await _progress(rs, ui, cycle, level.cycles, 3, "Позиция открыта; TP/SL под контролем")
            if cycle == 1:
                await _safe(ui.session_started(signal, {"stake": trade["stake"], "leverage": trade["leverage"],
                                                  "expiration": user["expiration"], "level": level}))
            # wait for TP / SL / expiry; honour stop requests by closing early
            deadline = time.time() + exp_s + (2 if mode == config.MODE_DEMO else 45)
            opened_at = time.time()
            closed = None
            while time.time() < deadline:
                elapsed = time.time() - opened_at
                await _progress(rs, ui, cycle, level.cycles, 4,
                                f"Контроль TP/SL · прошло {int(elapsed)} с · осталось {max(0, int(exp_s - elapsed))} с",
                                min(100, int(elapsed / exp_s * 100)))
                closed = await wait_trade(trade["id"], 1.0)
                if closed and closed["status"] == "closed":
                    break
                if rs.stop_requested:
                    try:
                        closed = await close_trade(user_id, trade["id"], "stop")
                    except TradeError:
                        closed = await db.get_trade(trade["id"])
                    break
            if not closed or closed["status"] != "closed":
                closed = await close_trade(user_id, trade["id"], "expiry")
            await _progress(rs, ui, cycle, level.cycles, 5, "Позиция закрыта; сохраняю результат", 100)
            children = await db.child_trades(trade["id"])
            for ch in children:
                if ch["status"] == "open":
                    done = await wait_trade(ch["id"], max(1.0, (ch["expires_at"] or time.time()) - time.time() + 5))
                    if not done or done["status"] != "closed":
                        try:
                            await close_trade(user_id, ch["id"], "stop" if rs.stop_requested else "expiry")
                        except TradeError:
                            pass
            children = await db.child_trades(trade["id"])
            pnl_d = money.total([closed["pnl"], *(c["pnl"] for c in children)])
            total_pnl += pnl_d
            pnl = float(pnl_d)
            wins += pnl > 0
            losses += pnl <= 0
            steps = _cycle_steps(signal, closed, time.time() - t0)
            if children:
                steps.append(f"7. Пирамидинг: +{len(children)} позиц. в профит, итог "
                             f"{'+' if pnl >= 0 else '-'}${abs(pnl):.2f}")
            if closed.get("be_moved"):
                steps.append("• Стоп перенесён в безубыток на +1R")
            info = {"cycle": cycle, "pnl": pnl, "trade": closed, "signal": signal, "steps": steps,
                    "trades": [closed, *children]}
            rs.cycles.append(info)
            await db.update_session(rs.session_id, cycles_done=cycle, wins=wins, losses=losses,
                                    pnl=float(total_pnl))
            await _safe(ui.cycle_done(info))
            if rs.stop_requested:
                status, note = "stopped", "user"
                break
    except TradeError as exc:
        status, note = "error", str(exc)
        await _safe(ui.failed(str(exc)))
    except asyncio.CancelledError:
        status, note = "stopped", "cancelled"
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("session %s crashed", rs.session_id)
        status, note = "error", "internal"
        await ui.failed(f"Внутренняя ошибка сессии: {type(exc).__name__}")
    finally:
        fresh = await db.get_user(user_id) or user
        end_balance = await get_balance(fresh, mode, refresh=mode != config.MODE_DEMO)
        await db.update_session(rs.session_id, status=status, note=note, end_balance=end_balance,
                                finished_at=time.time())
        _sessions.pop(user_id, None)

    if not rs.cycles:
        if note == "no_mints":
            await ui.failed(config.NO_UNITS_TEXT)
        elif status == "finished" and rs.skipped:
            await ui.failed("За сессию не нашлось ни одного сетапа, прошедшего фильтры. Сделки не открывались, "
                            "Orbis возвращены. Это нормально: бот не торгует «через силу».")
        return

    level_passed = False
    bonus = 0
    if status == "finished" and mode == config.MODE_DEMO and level.id == int(fresh["demo_progress"]) + 1:
        await db.update_user(user_id, demo_progress=level.id)
        level_passed = True
    if total_pnl > 0 and status == "finished":
        streak = int(fresh["streak"]) + 1
        if streak >= config.STREAK_SESSIONS:
            bonus = config.STREAK_BONUS
            await db.add_mints(user_id, bonus, "streak")
            streak = 0
        await db.update_user(user_id, streak=streak)
    elif status == "finished":
        await db.update_user(user_id, streak=0)

    fresh = await db.get_user(user_id) or fresh
    n = wins + losses
    summary = {
        "session_id": rs.session_id, "status": status, "note": note, "level": level, "mode": mode,
        "cycles": rs.cycles, "pnl": float(total_pnl), "wins": wins, "losses": losses,
        "accuracy": round(wins / n * 100) if n else 0, "start_balance": start_balance,
        "end_balance": end_balance, "mints_left": fresh["mints"], "level_passed": level_passed,
        "streak_bonus": bonus, "expiration": f"{exp_s}s (учебное демо)" if training else user["expiration"], "skipped": rs.skipped,
        "pair": first_signal.pair if first_signal else "", "direction": first_signal.direction if first_signal else "buy",
    }
    await _safe(ui.finished(summary))
    if on_balance_changed:
        await _safe(on_balance_changed(user_id))


REASONS = {"tp": "Take-Profit ✅", "sl": "Stop-Loss ⛔", "expiry": "по экспирации ⌛", "manual": "вручную",
           "stop": "остановлено пользователем", "exchange": "на бирже", "error": "ошибка",
           "liquidation": "ликвидация маржи ⚠️"}


def _fmt_price(p: float) -> str:
    return f"{p:,.2f}" if p >= 100 else (f"{p:.4f}" if p >= 1 else f"{p:.6f}")


def _cycle_steps(signal: Signal, t: dict, elapsed: float) -> list[str]:
    arrow = "BUY 🟢" if t["side"] == "buy" else "SELL 🔴"
    return [
        f"1. Скан {len(market.pairs)} пар → {signal.pair} (сила сетапа {signal.score:.0f}/100)",
        f"2. Режим 4h {signal.regime} · RSI 1h {signal.rsi:.1f} · MACD {signal.macd_state} · ATR rank {signal.atr_rank:.0f}%",
        f"3. Вход {arrow} @ {_fmt_price(t['entry'])} · маржа ${t['stake']:.2f} · плечо {t['leverage']}x",
        f"4. TP {_fmt_price(t['tp'])} · SL {_fmt_price(t['sl'])}",
        f"5. Выход @ {_fmt_price(t['exit_price'] or 0)} — {REASONS.get(t['close_reason'], t['close_reason'])}",
        f"6. Результат: {'+' if (t['pnl'] or 0) >= 0 else '-'}${abs(t['pnl'] or 0):.2f} за {elapsed:.0f}с",
    ]


# ---------------------------------------------------------------- copytrading
_copy_locks: dict[tuple[int, int], asyncio.Lock] = {}


async def copy_one(follower_id: int, leader_id: int, example: dict) -> dict:
    """One follower execution per leader entry, including concurrent follow/worker requests."""
    key = (follower_id, int(example["id"]))
    async with _copy_locks.setdefault(key, asyncio.Lock()):
        receipt = await db.fetchone("SELECT trade_id FROM copy_receipts WHERE follower_id = ? AND leader_trade_id = ?", key)
        if receipt:
            return await db.get_trade(receipt["trade_id"])
        leader, follower = await db.get_user(leader_id), await db.get_user(follower_id)
        if not leader or not follower:
            raise TradeError("Трейдер не найден")
        if leader.get("is_system") and follower["mode"] != config.MODE_DEMO:
            raise TradeError("Демо-стратегии копируются только на DEMO")
        if example["pair"] not in market.pairs:
            raise TradeError("Контракт из примера больше не торгуется")
        if not await db.spend_mint(follower_id, config.MINTS_PER_CYCLE, f"copy:{leader_id}:{example['id']}"):
            raise TradeError("Копитрейдинг на паузе: закончились Orbis")
        lvl = min(int(leader["level"]), await unlocked_levels(follower), int(follower["level"]))
        try:
            trade = await open_trade(follower_id, pair=example["pair"], side=example["side"], level_id=lvl,
                expiration=config.COPY_EXPIRATION, source="copy", leader_id=leader_id,
                client_order_id=f"copy-{follower_id}-{example['id']}")
            await db.execute("INSERT OR IGNORE INTO copy_receipts (follower_id, leader_trade_id, trade_id) VALUES (?, ?, ?)",
                             (*key, trade["id"]))
            return trade
        except Exception:
            await db.add_mints(follower_id, config.MINTS_PER_CYCLE, f"refund_copy:{leader_id}:{example['id']}")
            raise


async def mirror_to_followers(leader_id: int, pair: str, side: str, level_id: int,
                              signal: Signal | None, leader_trade_id: int | None = None) -> None:
    if leader_trade_id is None:
        rows = await db.open_trades(leader_id)
        example = next((t for t in rows if t["pair"] == pair and t["side"] == side), None)
    else:
        example = await db.get_trade(leader_trade_id)
    if not example:
        return
    for follower_id in await db.followers_of(leader_id):
        try:
            await copy_one(follower_id, leader_id, example)
        except (TradeError, ExchangeError) as exc:
            await db.add_notification(follower_id, f"⚠️ Копирование {pair}: {exc}", "warning")


class CopyWorker:
    """Runs the built-in AI strategies (system leaders) on DEMO and mirrors them to followers."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._run(), name="copy-worker")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _run(self) -> None:
        await asyncio.sleep(10)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("copy worker tick failed")
            await asyncio.sleep(config.COPY_SCAN_INTERVAL)

    async def tick(self) -> None:
        if config.DEMO_TRADERS:
            from services import sample_traders
            await sample_traders.live_tick(config.COPY_SCAN_INTERVAL)
        _, signals = await market.scan()
        if not signals:
            return
        for uid, _name, level_id in db.SYSTEM_STRATEGIES:
            if await db.open_trades(uid):
                continue
            level = config.get_level(level_id)
            # higher levels are pickier: they need a stronger signal
            threshold = 10 + level_id * 8
            candidates = [s for s in signals if s.qualified and s.score >= threshold]
            if not candidates:
                continue
            # different strategies prefer different pairs to diversify
            sig = candidates[min(len(candidates) - 1, (level_id - 1) % len(candidates))]
            user = await db.get_user(uid)
            if user and user["demo_balance"] < 100:
                await db.set_demo_balance(uid, config.DEMO_START_BALANCE, "topup")
            try:
                await open_trade(uid, pair=sig.pair, side=sig.direction, level_id=level.id,
                                 expiration=config.COPY_EXPIRATION, source="auto", mode=config.MODE_DEMO,
                                 signal=sig)
            except TradeError as exc:
                log.info("system strategy %s skipped: %s", uid, exc)


copy_worker = CopyWorker()


# ------------------------------------------------------------------ wheel
def spin_wheel() -> tuple[int, int]:
    """Returns (sector_index, mints)."""
    idx = random.randrange(len(config.WHEEL_SECTORS))
    return idx, config.WHEEL_SECTORS[idx]


async def try_spin(user_id: int) -> dict:
    user = await db.get_user(user_id)
    if not user:
        raise TradeError("Пользователь не найден")
    cooldown = config.WHEEL_COOLDOWN_HOURS * 3600
    wait = user["last_wheel_at"] + cooldown - time.time()
    if wait > 0:
        return {"ok": False, "wait": int(wait)}
    # check-then-write was racy: N parallel taps paid N prizes (audit P1-4)
    if not await db.claim_wheel(user_id, cooldown):
        fresh = await db.get_user(user_id) or user
        return {"ok": False, "wait": max(1, int(fresh["last_wheel_at"] + cooldown - time.time()))}
    idx, prize = spin_wheel()
    total = await db.add_mints(user_id, prize, "wheel")
    return {"ok": True, "sector": idx, "prize": prize, "mints": total, "sectors": config.WHEEL_SECTORS}

