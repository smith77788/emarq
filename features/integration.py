"""Адаптеры, подключающие пакет features/ к базовой платформе BinoDex App.

Регистрируются один раз при старте (вызвать register_all() из run.py). Все
адаптеры терпимы к отсутствию данных и никогда не роняют торговую сессию:
guard при ошибке разрешает сделку (fail-open), карточный extra возвращает "".

Соответствие точек подключения — docs/INTEGRATION.md.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone

log = logging.getLogger("features.integration")


# ---------------------------------------------------------------- shared helpers
def _feature_conn() -> sqlite3.Connection:
    """Соединение к той же SQLite-базе, что и у платформы (config.DATABASE_PATH).

    Фичи хранят свои таблицы в общем файле; схемы аддитивны и создаются
    init_feature_schemas(). Короткий busy_timeout — чтобы не конфликтовать с базой.
    """
    import config

    conn = sqlite3.connect(config.DATABASE_PATH, timeout=5)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_feature_schemas(conn: sqlite3.Connection | None = None) -> None:
    """Создаёт таблицы всех фич (идемпотентно). Вызвать из run.py после db.init_db()."""
    close = conn is None
    conn = conn or _feature_conn()
    try:
        from features.battle_leagues import store as league_store
        from features.demo_shadow import resolver as shadow_resolver
        from features.demo_shadow import store as shadow_store
        from features.news_autostop import store as news_store
        from features.quiet_mode import store as quiet_store
        from features.risk_profile import store as rp_store
        from features.support_pool import store as pool_store
        from features.track_record import store as track_store
        from features.trust_wallet import store as trust_store

        for store in (quiet_store, rp_store, shadow_store, shadow_resolver, news_store,
                      track_store, league_store, trust_store, pool_store):
            store.init_schema(conn)
        log.info("features: schemas initialised")
    finally:
        if close:
            conn.close()


def guard_config_for(conn: sqlite3.Connection, user_id: int):
    """Потолки guard (#2) из риск-профиля пользователя (#6). Без опроса — conservative."""
    from features.risk_profile import service as rp

    return rp.current_profile(conn, user_id).to_guard_config()


def brand_from_config():
    """Собирает брендинг для карточек из config (features/ остаётся брендо-нейтральным)."""
    import config

    from features.presentation import Brand

    return Brand(
        name=getattr(config, "BRAND", ""),
        slogan=getattr(config, "SLOGAN", ""),
        unit_emoji=getattr(config, "UNIT_EMOJI", ""),
        risk_note="Торговля с плечом рискованна: возможны убытки.",
    )


async def route_user_notification(user_id: int, kind: str, text: str, send,
                                  severity: str = "info", payload: dict | None = None,
                                  conn: sqlite3.Connection | None = None):
    """Хук notify(): все пользовательские рассылки бота идут через тихий режим (#11).

    `send(user_id, text, silent)` — функция базы поверх bot.send_message(..., disable_notification=silent).
    """
    close = conn is None
    conn = conn or _feature_conn()
    try:
        from features.quiet_mode.prefs import Severity
        from features.quiet_mode.router import Event
        from features.quiet_mode.service import notify

        event = Event(kind, Severity(severity), payload or {})
        return await notify(conn, user_id, event, text, send)
    finally:
        if close:
            conn.close()

def decide_delivery(user_id: int, kind: str, severity: str = "info",
                    payload: dict | None = None, conn: sqlite3.Connection | None = None) -> tuple[bool, bool]:
    """Решение тихого режима (#11) для одного уведомления без обёртки send.

    Возвращает (отправлять_сейчас, без_звука). Когда режим велит отложить — кладёт
    событие в очередь дайджеста и возвращает (False, True). База сама отправляет
    сообщение (с нужной клавиатурой) при (True, ...). Критичные события (kill switch,
    авто-стоп, ошибка API) всегда дают (True, False). Fail-open: при любой ошибке — (True, False).
    """
    close = conn is None
    conn = conn or _feature_conn()
    try:
        from features.quiet_mode import store
        from features.quiet_mode.prefs import Severity
        from features.quiet_mode.router import Action, Event, route

        event = Event(kind, Severity(severity), payload or {})
        delivery = route(store.get_prefs(conn, user_id), event)
        if delivery.action is Action.SEND:
            return True, delivery.silent
        store.enqueue(conn, user_id, event)
        return False, delivery.silent
    except Exception:  # noqa: BLE001 — уведомления никогда не должны ронять сессию
        log.exception("decide_delivery failed; sending (fail-open)")
        return True, False
    finally:
        if close:
            conn.close()


def digest_due_users(conn: sqlite3.Connection) -> list[int]:
    """user_id всех, кто выбрал режим «дайджест» — планировщик проверяет только их."""
    rows = conn.execute("SELECT user_id FROM notification_prefs WHERE mode = 'digest'").fetchall()
    return [int(r[0]) for r in rows]


async def tick_digests(build_input, send, now=None) -> int:
    """Один проход планировщика дайджеста (#11). База зовёт раз в минуту.

    `build_input(user_id)` — функция базы, собирающая DigestInput из его данных
    (может быть корутиной); None → пропустить пользователя. `send(user_id, text, silent)`
    отправляет в Telegram. Возвращает число отправленных дайджестов.
    """
    import inspect

    from features.quiet_mode.service import send_digest_if_due

    conn = _feature_conn()
    sent = 0
    try:
        for uid in digest_due_users(conn):
            try:
                inp = build_input(uid)
                if inspect.isawaitable(inp):
                    inp = await inp
                if inp is None:
                    continue
                if await send_digest_if_due(conn, uid, inp, send, now):
                    sent += 1
            except Exception:  # noqa: BLE001 — один пользователь не ломает остальных
                log.exception("digest tick failed for user %s", uid)
    finally:
        conn.close()
    return sent


def _shadow_plan(pair: str, signal, level) -> dict | None:
    """TP/SL/размер для виртуального сигнала по тем же правилам, что реальный ордер (make_plan — чистая функция)."""
    import services.autotrader as at

    try:
        plan = at.make_plan(pair, signal.direction, float(signal.price), 10_000.0, level,
                            atr=(float(signal.atr) or None) if getattr(signal, "atr", 0) else None)
    except Exception:  # noqa: BLE001 — TradeError и пр.: сигнал просто не попадёт в очередь
        return None
    return {"entry": plan.entry, "sl": plan.sl, "tp": plan.tp, "size_usd": plan.notional}


async def tick_shadow_scanner(analyze, frame, now=None) -> int:
    """Один проход фоновой демо-тени (#9): доигрывает созревшие сигналы и ловит новые.

    `analyze(pair)` и `frame(pair, tf, limit)` — функции базы (market.analyze / market.frame).
    Работает только при наличии записанных на «Обучение» пользователей (иначе лишь чистит
    истёкшую очередь). Возвращает число новых пойманных сигналов.
    """
    import config

    from features.demo_shadow import resolver
    from features.demo_shadow.engine import Candle

    now = now or datetime.now(timezone.utc)
    conn = _feature_conn()
    try:
        enrolled = resolver.enrolled_users(conn)
        if not enrolled:
            resolver.resolve_matured(conn, lambda _p, _s: [], [], now)  # дренируем истёкшие
            return 0

        pending_pairs = {p["pair"] for p in resolver.all_pending(conn)}
        frames: dict[str, object] = {}
        for pair in pending_pairs:
            try:
                frames[pair] = await frame(pair, config.SCAN_TIMEFRAME, 200)
            except Exception:  # noqa: BLE001
                frames[pair] = None

        def get_candles(pair: str, since_iso: str):
            df = frames.get(pair)
            if df is None:
                return []
            try:
                since_dt = datetime.fromisoformat(since_iso)
            except ValueError:
                return []
            out = []
            for ts, r in df.iterrows():
                tsd = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
                if getattr(tsd, "tzinfo", None) is None:
                    tsd = tsd.replace(tzinfo=timezone.utc)
                if tsd <= since_dt:
                    continue
                out.append(Candle(high=float(r["high"]), low=float(r["low"]),
                                  close=float(r["close"]), ts=tsd.isoformat()))
            return out

        resolver.resolve_matured(conn, get_candles, enrolled, now)

        level = config.LEVELS[0]  # консервативный профиль для виртуального потока
        captured = 0
        for pair in config.PAIRS:
            try:
                sig = await analyze(pair)
            except Exception:  # noqa: BLE001
                continue
            if not getattr(sig, "qualified", False) or getattr(sig, "vol_blocked", False):
                continue
            if resolver.has_open_pending(conn, pair):
                continue
            plan = _shadow_plan(pair, sig, level)
            if plan is None:
                continue
            direction = "BUY" if sig.direction == "buy" else "SELL"
            if resolver.capture(conn, pair, direction, plan["entry"], plan["sl"], plan["tp"],
                                plan["size_usd"], now=now) is not None:
                captured += 1
        return captured
    except Exception:  # noqa: BLE001 — фоновый сканер не должен падать
        log.exception("tick_shadow_scanner failed")
        return 0
    finally:
        conn.close()


_MACD_BULL = ("bull",)  # "bullish cross" / "bullish turn"


def _is_bull(state: str) -> bool:
    return "bull" in (state or "").lower()


# ---------------------------------------------------------------- #2 / #7 guard
def news_guard_halt(user_id: int, pair: str) -> dict | None:
    """Решение авто-стопа на новостях (#7). Возвращает halt-словарь или None. Fail-open."""
    try:
        from features.news_autostop import service as news

        conn = _feature_conn()
        try:
            decision = news.guard_decision(conn, user_id, pair)
        finally:
            conn.close()
        if decision.blocks_new:
            return {"action": "halt", "reason": decision.reason}
        return None
    except Exception:  # noqa: BLE001 — news guard не должен ронять сессию
        log.exception("news_guard_halt failed; allowing (fail-open)")
        return None


async def pre_order_guard(state: dict, order: dict) -> dict:
    """pre_order_hook: объединяет news-autostop (#7) и risk-of-ruin (#2)."""
    try:
        from features.risk_of_ruin import AccountState, OrderRisk, Decision, evaluate
        import database.db as db

        # #7: окно новостей/событий блокирует новые сделки раньше расчёта risk-of-ruin.
        news_halt = news_guard_halt(state.get("user_id"), order.get("pair", ""))
        if news_halt is not None:
            return news_halt

        balance = float(state.get("balance") or 0)
        peak = float(state.get("peak") or balance)
        daily_pnl = float(state.get("daily_pnl") or 0)
        day_start = balance - daily_pnl

        history = await db.trade_history(state["user_id"], state.get("mode"), limit=200)
        r_multiples, streak, last_loss = [], 0, None
        counting = True
        for t in history:  # newest first
            risk = float(t.get("risk_usd") or 0)
            pnl = float(t.get("pnl") or 0)
            if risk > 0:
                r_multiples.append(pnl / risk)
            if counting and pnl <= 0:
                streak += 1
                if last_loss is None and t.get("closed_at"):
                    try:
                        last_loss = datetime.fromtimestamp(float(t["closed_at"]), tz=timezone.utc)
                    except (TypeError, ValueError, OSError):
                        last_loss = None
            elif counting:
                counting = False
        r_multiples.reverse()  # oldest -> newest

        sl = float(order.get("sl") or 0)
        entry = float(order.get("entry") or 0)
        tp = float(order.get("tp") or 0)
        sl_dist = abs(entry - sl)
        reward_risk = (abs(tp - entry) / sl_dist) if sl_dist > 0 else 1.5
        risk_per_trade = (float(order.get("risk_usd") or 0) / balance) if balance > 0 else 0.0
        if risk_per_trade <= 0:
            return {"action": "allow"}

        acct = AccountState(
            balance=balance, peak_equity=peak, day_start_balance=day_start,
            consecutive_losses=streak, last_loss_at=last_loss, r_multiples=tuple(r_multiples),
        )
        # Потолки риска берём из профиля пользователя (#6); без опроса — conservative.
        cfg = None
        try:
            fconn = _feature_conn()
            try:
                cfg = guard_config_for(fconn, state["user_id"])
            finally:
                fconn.close()
        except Exception:  # noqa: BLE001 — нет профиля/таблицы → дефолтные потолки guard
            cfg = None
        order_risk = OrderRisk(risk_per_trade=risk_per_trade, reward_risk=reward_risk)
        result = evaluate(acct, order_risk, cfg) if cfg is not None else evaluate(acct, order_risk)
        if result.decision is Decision.HALT:
            return {"action": "halt", "reason": result.reason}
        if result.decision is Decision.REDUCE:
            factor = result.risk_per_trade / risk_per_trade if risk_per_trade > 0 else 1.0
            return {"action": "reduce", "factor": max(0.0, min(1.0, factor)), "reason": result.reason}
        return {"action": "allow", "reason": result.reason}
    except Exception:  # noqa: BLE001 — guard никогда не должен ронять сессию
        log.exception("pre_order_guard failed; allowing trade (fail-open)")
        return {"action": "allow"}


# ---------------------------------------------------------------- #8 track record
async def record_closed_trade(trade: dict) -> None:
    """trade_closed_listener: добавляет закрытую сделку в hash-chain трек-рекорд (#8).

    Цепочка на добавление (ledger_entries), демо и реальные режимы — разные цепочки.
    Fail-safe: ошибка записи не влияет на закрытие сделки.
    """
    try:
        from features.track_record import TradeRecord
        from features.track_record import service as tr
        from features.track_record import store as tr_store

        def _iso(ts) -> str:
            try:
                return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
            except (TypeError, ValueError, OSError):
                return datetime.now(timezone.utc).isoformat()

        mode = str(trade.get("mode") or "demo")
        rec = TradeRecord(
            trade_id=str(trade.get("id")),
            pair=str(trade.get("pair") or ""),
            direction=str(trade.get("side") or trade.get("direction") or "BUY"),
            mode=mode,
            entry_price=float(trade.get("entry") or trade.get("entry_price") or 0),
            exit_price=float(trade.get("exit_price") or 0),
            size_usd=float(trade.get("notional") or 0),
            fee_usd=float(trade.get("fee") or 0),
            pnl_usd=float(trade.get("pnl") or 0),
            opened_at=_iso(trade.get("opened_at")),
            closed_at=_iso(trade.get("closed_at")),
            exchange_order_id=trade.get("exchange_order_id"),
        )
        user_id = int(trade.get("user_id") or 0)
        if user_id <= 0:
            return
        chain_id = tr.chain_id_for(user_id, mode)
        conn = _feature_conn()
        try:
            entry = tr_store.append(conn, chain_id, rec)
        finally:
            conn.close()
        if entry is not None:
            log.info("track_record: %s seq=%s hash=%s", chain_id, entry.seq, entry.hash[:12])
    except Exception:  # noqa: BLE001
        log.exception("record_closed_trade failed")


# ---------------------------------------------------------------- #4 battle leagues
# В зачёт лиг идут только реальные (mainnet) сделки — демо и testnet не соревнуются
# за живой рейтинг. Лига пользователя = его риск-профиль (#6); нет опроса → conservative.
LEAGUE_MODES = ("mainnet",)


def _parse_chain_id(chain_id: str) -> tuple[int, str] | None:
    """user:{id}:{mode} -> (id, mode); иначе None."""
    parts = chain_id.split(":")
    if len(parts) == 3 and parts[0] == "user":
        try:
            return int(parts[1]), parts[2]
        except ValueError:
            return None
    return None


def _cap_base(sizes: list[float], net: float, pnls: list[float]) -> float:
    """Капитал под риском: наибольшая одиночная позиция; запасной вариант — масштаб PnL."""
    cap = max((s for s in sizes if s > 0), default=0.0)
    if cap > 0:
        return cap
    return max([abs(net)] + [abs(p) for p in pnls] + [1.0])


def _equity_drawdown(cap_base: float, pnls: list[float]) -> float:
    """Макс. просадка эквити, доля: (пик до впадины − впадина) / пик до впадины (>= 0)."""
    cum = 0.0
    peak = cap_base
    max_dd = 0.0
    for p in pnls:
        cum += p
        eq = cap_base + cum
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)
    return max_dd


def _estimate_league_p_ruin(pnls: list[float], cap_base: float) -> float:
    """P(разорения) движком #2 по реальным сделкам. Fail-safe → 0.0 (без штрафа).

    1R = типичный (медианный) проигрыш — де-факто риск сделки, когда явный стоп в
    цепочке не сохранён. Без проигрышей или без матожидания R:R честной оценки нет.
    """
    try:
        from statistics import median

        from features.risk_of_ruin.engine import RiskParams, estimate_stats, simulate

        losses = [abs(p) for p in pnls if p <= 0]
        if not losses or cap_base <= 0:
            return 0.0
        risk_unit = median(losses)
        if risk_unit <= 0:
            return 0.0
        stats = estimate_stats([p / risk_unit for p in pnls])
        rr = stats.reward_risk
        if rr is None or rr <= 0:
            return 0.0
        params = RiskParams(
            risk_per_trade=min(0.99, max(1e-4, risk_unit / cap_base)),
            reward_risk=rr,
            win_rate=stats.win_rate_conservative,
            horizon=200,
        )
        return round(simulate(params, paths=2000).p_ruin, 4)
    except Exception:  # noqa: BLE001 — оценка риска не роняет пересчёт лиг
        return 0.0


def league_result_from_trades(strategy_id: int, league: str, sizes: list[float],
                              pnls: list[float]):
    """Строит StrategyResult (#4) из размеров и PnL реальных закрытых сделок. Пусто → None.

    Доход и просадка считаются на честной кривой эквити с капиталом под риском
    (cap_base = наибольшая позиция), p_ruin — Монте-Карло движком #2. Это адаптер:
    переводит данные трек-рекорда #8 в чистый вход рейтинга, сам рейтинг — в ranking.py.
    """
    from features.battle_leagues.ranking import League, StrategyResult

    n = len(pnls)
    if n == 0:
        return None
    net = sum(pnls)
    cap_base = _cap_base(sizes, net, pnls)
    return StrategyResult(
        strategy_id=strategy_id,
        league=League(league),
        trades=n,
        return_pct=round(net / cap_base, 6) if cap_base > 0 else 0.0,
        max_dd=round(_equity_drawdown(cap_base, pnls), 6),
        p_ruin=_estimate_league_p_ruin(pnls, cap_base),
    )


def league_result_from_chain(strategy_id: int, league: str, chain):
    """league_result_from_trades поверх цепочки трек-рекорда #8 (list[LedgerEntry])."""
    trades = [e.trade for e in chain]
    if not trades:
        return None
    return league_result_from_trades(strategy_id, league, [t.size_usd for t in trades],
                                     [t.pnl_usd for t in trades])


def recompute_leagues(conn: sqlite3.Connection | None = None,
                      now: datetime | None = None) -> dict:
    """Пересчитывает таблицы лиг (#4) из проверяемого трек-рекорда #8.

    Для каждой mainnet-цепочки строит StrategyResult (доход/просадка/p_ruin) и
    ранжирует по риск-скорректированному счёту. Активный сезон создаётся автоматически.
    Fail-safe: ошибка пересчёта не роняет вызывающий планировщик/листенер.
    """
    from features.battle_leagues import service as bl
    from features.risk_profile import service as rp
    from features.track_record import store as track_store

    own = conn is None
    conn = conn or _feature_conn()
    try:
        season = bl.ensure_current_season(conn, now)
        results = []
        for chain_id in track_store.chain_ids(conn):
            parsed = _parse_chain_id(chain_id)
            if parsed is None:
                continue
            user_id, mode = parsed
            if mode not in LEAGUE_MODES:
                continue
            league = rp.current_profile(conn, user_id).profile.value
            res = league_result_from_chain(user_id, league, track_store.load_chain(conn, chain_id))
            if res is not None:
                results.append(res)
        rows = bl.recompute_league(conn, season["id"], results, now)
        log.info("battle_leagues: season=%s strategies=%s ranked=%s",
                 season["id"], len(results), sum(1 for r in rows if r.get("rank")))
        return {"season_id": season["id"], "strategies": len(results), "entries": len(rows)}
    except Exception:  # noqa: BLE001
        log.exception("recompute_leagues failed")
        return {"season_id": None, "strategies": 0, "entries": 0}
    finally:
        if own:
            conn.close()


# ---------------------------------------------------------------- #10 trust wallet
def _monthly_returns(cap_base: float, trades) -> list[float]:
    """Доходность по месяцам (доля от капитала под риском), в порядке появления месяцев."""
    if cap_base <= 0:
        return []
    months: dict[str, float] = {}
    order: list[str] = []
    for t in trades:
        key = t.closed_at[:7]
        if key not in months:
            months[key] = 0.0
            order.append(key)
        months[key] += t.pnl_usd
    return [months[k] / cap_base for k in order]


def trust_history_from_chain(strategy_id, chain, declared_profile: str, is_demo: bool):
    """Строит StrategyHistory (#10) из цепочки трек-рекорда #8. Пусто → None."""
    from features.trust_wallet.trust import StrategyHistory

    trades = [e.trade for e in chain]
    if not trades:
        return None
    pnls = [t.pnl_usd for t in trades]
    sizes = [t.size_usd for t in trades]
    cap_base = _cap_base(sizes, sum(pnls), pnls)
    losses = [abs(p) for p in pnls if p <= 0]
    realized_max_risk = (max(losses) / cap_base) if (losses and cap_base > 0) else 0.0
    age_days = 0
    try:
        first = datetime.fromisoformat(trades[0].opened_at)
        last = datetime.fromisoformat(trades[-1].closed_at)
        age_days = max(0, (last - first).days)
    except (ValueError, TypeError):
        age_days = 0
    return StrategyHistory(
        strategy_id=str(strategy_id),
        age_days=age_days,
        trades=len(trades),
        monthly_returns=_monthly_returns(cap_base, trades),
        max_drawdown_pct=round(_equity_drawdown(cap_base, pnls), 6),
        p_ruin=_estimate_league_p_ruin(pnls, cap_base),
        declared_profile=declared_profile,
        realized_max_risk_per_trade=round(realized_max_risk, 6),
        is_demo=is_demo,
    )


def build_trust_history(conn: sqlite3.Connection, user_id: int, mode: str = "mainnet"):
    """StrategyHistory пользователя из его цепочки #8 и заявленного риск-профиля (#6)."""
    from features.risk_profile import service as rp
    from features.track_record import service as tr
    from features.track_record import store as track_store

    chain = track_store.load_chain(conn, tr.chain_id_for(user_id, mode))
    profile = rp.current_profile(conn, user_id).profile.value
    return trust_history_from_chain(user_id, chain, profile, is_demo=(mode != "mainnet"))


def recompute_trust(conn: sqlite3.Connection | None = None, now: datetime | None = None) -> dict:
    """Пересчитывает рейтинг доверия (#10) для всех mainnet-стратегий из трек-рекорда #8.

    Fail-safe: ошибка не роняет планировщик. Демо/testnet не рейтингуются как реальные.
    """
    from features.track_record import store as track_store
    from features.trust_wallet import service as tw

    own = conn is None
    conn = conn or _feature_conn()
    rated = 0
    try:
        for chain_id in track_store.chain_ids(conn):
            parsed = _parse_chain_id(chain_id)
            if parsed is None:
                continue
            user_id, mode = parsed
            if mode not in LEAGUE_MODES:
                continue
            history = build_trust_history(conn, user_id, mode)
            if history is not None:
                tw.compute_and_store_trust(conn, history, now)
                rated += 1
        log.info("trust_wallet: rated %s strategies", rated)
        return {"rated": rated}
    except Exception:  # noqa: BLE001
        log.exception("recompute_trust failed")
        return {"rated": rated}
    finally:
        if own:
            conn.close()


# ---------------------------------------------------------------- #5 support pool
def _window_drawdown(chain, now: datetime, days: int = 30) -> tuple[float, float]:
    """Просадка по эквити за последние `days` дней: (доля, убыток в $). Нет сделок → (0, 0)."""
    cutoff = now.timestamp() - days * 86400
    pnls, sizes = [], []
    for e in chain:
        try:
            ts = datetime.fromisoformat(e.trade.closed_at).timestamp()
        except (ValueError, TypeError):
            continue
        if ts >= cutoff:
            pnls.append(e.trade.pnl_usd)
            sizes.append(e.trade.size_usd)
    if not pnls:
        return 0.0, 0.0
    cap_base = _cap_base(sizes, sum(pnls), pnls)
    cum = 0.0
    peak = cap_base
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    for p in pnls:
        cum += p
        eq = cap_base + cum
        peak = max(peak, eq)
        dd = peak - eq
        if dd > max_dd_usd:
            max_dd_usd = dd
        if peak > 0:
            max_dd_pct = max(max_dd_pct, dd / peak)
    return round(max_dd_pct, 6), round(max_dd_usd, 2)


def pool_conduct(conn: sqlite3.Connection, user_id: int) -> dict:
    """Соблюдение правил риска для права на бонус #5 — из реальных настроек (#6/#7).

    guard_respected: нет записанных обходов риск-гарда (логов обхода нет → считаем да).
    within_profile_risk: фактический макс. риск на сделку ≤ потолок профиля (#6).
    news_stop_enabled: авто-стоп на новостях (#7) включён у пользователя.
    """
    from features.risk_profile import service as rp
    from features.track_record import service as tr
    from features.track_record import store as track_store

    profile = rp.current_profile(conn, user_id)
    ceil = profile.limits.max_risk_per_trade
    chain = track_store.load_chain(conn, tr.chain_id_for(user_id, "mainnet"))
    pnls = [e.trade.pnl_usd for e in chain]
    sizes = [e.trade.size_usd for e in chain]
    realized = 0.0
    if pnls:
        cap_base = _cap_base(sizes, sum(pnls), pnls)
        losses = [abs(p) for p in pnls if p <= 0]
        realized = (max(losses) / cap_base) if (losses and cap_base > 0) else 0.0
    row = conn.execute("SELECT enabled FROM news_stop_prefs WHERE user_id = ?", (user_id,)).fetchone()
    news_on = True if row is None else bool(row[0])   # по умолчанию авто-стоп включён (DDL default 1)
    return {
        "guard_respected": True,
        "within_profile_risk": realized <= ceil,
        "news_stop_enabled": news_on,
    }


def pool_claim_inputs(conn: sqlite3.Connection, user_id: int, now: datetime | None = None) -> dict:
    """Готовит вход для заявки #5 из реальных данных: просадка за 30 дней + conduct."""
    from features.track_record import service as tr
    from features.track_record import store as track_store

    now = now or datetime.now(timezone.utc)
    chain = track_store.load_chain(conn, tr.chain_id_for(user_id, "mainnet"))
    dd_pct, loss_usd = _window_drawdown(chain, now)
    return {"drawdown_pct": dd_pct, "loss_usd": loss_usd, "conduct": pool_conduct(conn, user_id)}


def record_pool_contribution(conn: sqlite3.Connection, user_id: int, spent_mints) -> dict | None:
    """Взнос в фонд #5: доля (10%) потраченных пользователем Orbis. Fail-safe → None.

    Вызывать при трате циклов (Orbis). Боевой хук на списание Orbis — за базой.
    """
    try:
        from features.support_pool import store as pool_store
        from features.support_pool.pool import contribution_from_spend

        amount = contribution_from_spend(spent_mints)
        if amount <= 0:
            return None
        return pool_store.record_contribution(conn, user_id, amount, "cycle")
    except Exception:  # noqa: BLE001
        log.exception("record_pool_contribution failed")
        return None


# ---------------------------------------------------------------- #9 demo shadow
def record_shadow_from_trade(user_id: int, trade: dict, *, user_action: str = "taken",
                             signal_id: int | None = None) -> int | None:
    """Пишет завершённый цикл автотрейда в демо-тень (#9) честным результатом.

    Берётся фактический исход реальной сделки (вход/выход/PnL) — тень не
    пересимулируется и никогда не противоречит тому, что увидел пользователь.
    Вызывать только для DEMO-режима: экран #9 помечен «виртуально/обучение».
    Fail-safe: при любой ошибке возвращает None и не роняет сессию.
    """
    try:
        from features.demo_shadow import store as shadow_store
        from features.demo_shadow.engine import Outcome, ShadowResult
        from features.demo_shadow.summary import UserAction

        entry = float(trade.get("entry") or trade.get("entry_price") or 0)
        exit_price = float(trade.get("exit_price") or 0)
        if entry <= 0 or exit_price <= 0:
            return None
        qty = float(trade.get("qty") or 0) or (float(trade.get("notional") or 0) / entry)
        size_usd = qty * entry if qty else float(trade.get("notional") or trade.get("stake") or 0)
        if size_usd <= 0:
            return None
        side = str(trade.get("side") or trade.get("direction") or "buy").lower()
        direction = "BUY" if side in ("buy", "long") else "SELL"
        reason = str(trade.get("close_reason") or "").lower()
        outcome = Outcome.TP if reason == "tp" else (Outcome.SL if reason in ("sl", "liquidation") else Outcome.TIMEOUT)
        pnl = float(trade.get("pnl") or 0)

        def _iso(ts) -> str:
            try:
                return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
            except (TypeError, ValueError, OSError):
                return datetime.now(timezone.utc).isoformat()

        result = ShadowResult(
            pair=str(trade.get("pair") or ""), direction=direction, entry=entry, entry_fill=entry,
            exit=exit_price, sl=float(trade.get("sl") or trade.get("init_sl") or 0),
            tp=float(trade.get("tp") or 0), size_usd=size_usd, qty=qty,
            fee_usd=float(trade.get("fee") or 0), pnl_usd=pnl,
            pnl_pct=(pnl / size_usd) if size_usd else 0.0, outcome=outcome, bars_held=0,
        )
        conn = _feature_conn()
        try:
            return shadow_store.record(
                conn, user_id, result, signal_id=signal_id,
                opened_at=_iso(trade.get("opened_at")), closed_at=_iso(trade.get("closed_at")),
                user_action=UserAction(user_action).value,
            )
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — демо-тень не должна ронять сессию
        log.exception("record_shadow_from_trade failed")
        return None


# ---------------------------------------------------------------- #3 explanation
def signal_explanation(signal, plan_info: dict) -> str:
    """signal_card_extra: добавляет блок «Почему этот вход» (#3) в карточку сигнала."""
    try:
        import config
        from features.trade_explainer import OrderPlan, Signal as ExSignal, explain

        price = float(getattr(signal, "price", 0) or plan_info.get("price") or 0)
        if price <= 0:
            return ""

        macd_state = getattr(signal, "macd_state", "") or ""
        macd_val = 1.0 if _is_bull(macd_state) else -1.0
        macd_signal = 0.0 if "cross" in macd_state.lower() else None

        # База даёт режим 4h (bull/bear) и положение цены относительно MA.
        regime = getattr(signal, "regime", "neutral")
        ma50 = ma200 = None
        if regime in ("bull", "bear"):
            if regime == "bull":
                ma50, ma200 = price * 0.995, price * 0.99
            else:
                ma50, ma200 = price * 1.005, price * 1.01
        ma50_state = (getattr(signal, "ma50_state", "") or "").lower()
        if "above" in ma50_state:
            ma50 = price * 0.995
        elif "below" in ma50_state:
            ma50 = price * 1.005

        ex_signal = ExSignal(
            pair=getattr(signal, "pair", ""),
            direction="BUY" if getattr(signal, "direction", "buy") == "buy" else "SELL",
            price=price,
            rsi=float(getattr(signal, "rsi", 0) or 0) or None,
            macd=macd_val, macd_signal=macd_signal,
            ma50=ma50, ma200=ma200,
            timeframe=getattr(config, "SCAN_TIMEFRAME", "15m"),
            atr_pct=(float(signal.atr) / price) if getattr(signal, "atr", 0) else None,
        )

        lv = None
        for level in getattr(config, "LEVELS", []):
            if level.name == plan_info.get("level"):
                lv = level
                break
        sl_pct = (lv.sl_pct / 100) if lv else 0.01
        tp_pct = (lv.tp_pct / 100) if lv else 0.015
        risk_per_trade = float(plan_info.get("risk_pct", (lv.risk_pct if lv else 0.5))) / 100

        plan = OrderPlan(balance=10_000, risk_per_trade=risk_per_trade, sl_pct=sl_pct, tp_pct=tp_pct)
        return explain(ex_signal, plan).to_telegram_html()
    except Exception:  # noqa: BLE001 — extra не должен ронять карточку
        log.exception("signal_explanation failed")
        return ""


def register_all() -> None:
    """Регистрирует все адаптеры в базовой платформе. Вызвать из run.py при старте."""
    import services.autotrader as at
    import bot.handlers as handlers

    if pre_order_guard not in at.pre_order_hooks:
        at.pre_order_hooks.append(pre_order_guard)
    if record_closed_trade not in at.trade_closed_listeners:
        at.trade_closed_listeners.append(record_closed_trade)
    if signal_explanation not in handlers.signal_card_extras:
        handlers.signal_card_extras.append(signal_explanation)
    log.info("features: integration hooks registered")
