"""Demo traders for the copytrading leaderboard while the platform has no real public traders.

Honesty rules (owner decision 29.11, "Профили с бейджем"):
- every profile is flagged ``is_system = 2`` and shown with a «Демо» badge in the Mini App;
- their history is not invented: each trade is simulated on real historical quotes (Bybit candles,
  or the offline feed when Bybit is unreachable) with a fixed, simple rule per trader style,
  so wins and losses are whatever the market gave;
- following a demo trader is allowed only on the DEMO account (enforced in the API and when
  mirroring trades).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time

import config
from database import db
from services.market_data import market

log = logging.getLogger(__name__)

SAMPLE_FLAG = 2  # users.is_system value for demo traders
HISTORY_DAYS = 30
TF = "15m"
TF_S = 900

# (nickname, style, stake $, leverage, trades per day). Styles: trend | revert | mixed.
PROFILES: list[tuple[str, str, float, int, float]] = [
    ("CryptoVolk", "trend", 400, 4, 5),
    ("satoshi_fan_88", "mixed", 150, 3, 7),
    ("Алексей К.", "trend", 900, 3, 3),
    ("ma_ra_trade", "revert", 250, 4, 6),
    ("MoonWalker🚀", "trend", 120, 5, 9),
    ("trend_hunter", "trend", 600, 3, 4),
    ("Дмитрий_BTC", "mixed", 300, 2, 3),
    ("LunaSol", "revert", 200, 4, 5),
    ("张伟交易", "trend", 1200, 3, 2),
    ("李娜Crypto", "mixed", 350, 4, 4),
    ("Ahmed.Fx", "revert", 500, 3, 4),
    ("محمد_تريد", "trend", 280, 4, 5),
    ("Kenji_Scalp", "revert", 180, 5, 10),
    ("サクラ投資", "mixed", 700, 2, 2),
    ("Olena_UA", "trend", 220, 3, 4),
    ("Тимур 777", "mixed", 90, 5, 8),
    ("BTCbaron", "trend", 2000, 2, 2),
    ("quietbull", "trend", 450, 3, 3),
    ("Marco.Rossi", "revert", 380, 3, 4),
    ("ana_lucia_fx", "mixed", 160, 4, 6),
    ("Hans_K", "trend", 800, 2, 2),
    ("Vova_ETH", "revert", 140, 4, 7),
    ("Nadia⚡", "trend", 260, 4, 5),
    ("SOLsurfer", "trend", 330, 5, 6),
    ("ДиванныйАналитик", "revert", 75, 3, 5),
    ("Ivan_Petrov", "mixed", 520, 3, 3),
    ("Kim.MinJun", "trend", 640, 3, 3),
    ("김트레이더", "revert", 210, 4, 6),
    ("ZenTrader", "mixed", 1000, 2, 1.5),
    ("lisa_eth", "trend", 190, 4, 5),
    ("Emre Yılmaz", "revert", 420, 3, 4),
    ("Bogdan_Swing", "trend", 760, 2, 2),
    ("Рустам", "mixed", 110, 4, 6),
    ("alpha_seeker", "trend", 560, 3, 4),
    ("Priya.Trades", "revert", 240, 3, 5),
    ("Guilherme_BR", "mixed", 300, 4, 4),
    ("xX_Scalper_Xx", "revert", 60, 5, 12),
    ("OldSchoolTA", "trend", 1500, 2, 1.5),
    ("Света_трейд", "mixed", 170, 3, 4),
    ("nomad.capital", "trend", 880, 3, 2.5),
]
BASE_ID = -100  # ids -101 … -140; system AI strategies use -1 … -5


def profile_id(i: int) -> int:
    return BASE_ID - 1 - i


def avatar_for(user_id: int) -> int:
    """Stable avatar index 1..24 for a demo trader."""
    return int(hashlib.md5(str(user_id).encode(), usedforsecurity=False).hexdigest()[:4], 16) % 24 + 1


def _rng(*parts) -> random.Random:
    return random.Random(int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16))


def _side(style: str, closes: list[float], rnd: random.Random) -> str:
    mom = closes[-1] / closes[0] - 1
    trend = "buy" if mom >= 0 else "sell"
    if style == "trend":
        return trend
    if style == "revert":
        return "sell" if trend == "buy" else "buy"
    return trend if rnd.random() < 0.6 else ("sell" if trend == "buy" else "buy")


def simulate(rows: list[list[float]], i: int, side: str, hold: int) -> tuple[float, float, float, float, str, float]:
    """Walks candles after index ``i``. Returns (entry, exit, tp, sl, reason, exit_ts)."""
    entry = rows[i][4]
    rng = [abs(r[2] - r[3]) / r[4] for r in rows[max(0, i - 14):i + 1]]
    sl_pct = max(0.002, 1.5 * sum(rng) / len(rng))
    tp_pct = 2 * sl_pct
    sgn = 1 if side == "buy" else -1
    tp, sl = entry * (1 + sgn * tp_pct), entry * (1 - sgn * sl_pct)
    for k in range(i + 1, min(len(rows), i + 1 + hold)):
        _, _o, hi, lo, _c, *_ = rows[k]
        hit_sl = lo <= sl if side == "buy" else hi >= sl
        hit_tp = hi >= tp if side == "buy" else lo <= tp
        if hit_sl:  # conservative: a bar touching both counts as a stop
            return entry, sl, tp, sl, "sl", rows[k][0] / 1000 + TF_S
        if hit_tp:
            return entry, tp, tp, sl, "tp", rows[k][0] / 1000 + TF_S
    k = min(len(rows) - 1, i + hold)
    return entry, rows[k][4], tp, sl, "expiry", rows[k][0] / 1000 + TF_S


async def _history(pair: str, days: int) -> list[list[float]]:
    need = days * 86400 // TF_S
    rows: list[list[float]] = []
    end = time.time()
    while len(rows) < need:
        page = await market.ohlcv(pair, TF, 1000, end_ts=end)
        if not page:
            break
        older = [r for r in page if not rows or r[0] < rows[0][0]]
        if not older:
            break
        rows = older + rows
        end = older[0][0] / 1000 - 1
    return rows[-need:]


async def seed_profiles() -> None:
    now = time.time()
    for i, (nick, _style, _stake, _lev, _tpd) in enumerate(PROFILES):
        uid = profile_id(i)
        created = now - _rng(uid, "age").uniform(40, 400) * 86400
        await db.execute(
            "INSERT OR IGNORE INTO users (id, nickname, first_name, level, is_system, public_profile, demo_progress, "
            "demo_balance, mints, created_at) VALUES (?, ?, ?, ?, ?, 1, 5, ?, 0, ?)",
            (uid, nick, nick, 1 + i % 5, SAMPLE_FLAG, config.DEMO_START_BALANCE, created))


async def backfill(days: int = HISTORY_DAYS) -> int:
    """Simulated history on real quotes for demo traders that have none yet. Returns trades written."""
    pending = []
    for i, prof in enumerate(PROFILES):
        uid = profile_id(i)
        row = await db.fetchone("SELECT COUNT(*) AS n FROM trades WHERE user_id = ?", (uid,))
        if not row or not row["n"]:
            pending.append((i, prof))
    if not pending:
        return 0
    cache: dict[str, list[list[float]]] = {}
    written = 0
    for i, (nick, style, stake, lev, per_day) in pending:
        uid = profile_id(i)
        rnd = _rng(uid, "hist")
        pairs = rnd.sample(config.PAIRS, k=min(len(config.PAIRS), rnd.randint(2, 5)))
        n = max(5, int(per_day * days * rnd.uniform(0.7, 1.1)))
        for _ in range(n):
            pair = rnd.choice(pairs)
            if pair not in cache:
                try:
                    cache[pair] = await _history(pair, days)
                except Exception:  # noqa: BLE001 — history is best-effort
                    log.exception("demo traders: history for %s failed", pair)
                    cache[pair] = []
            rows = cache[pair]
            if len(rows) < 60:
                continue
            idx = rnd.randint(20, len(rows) - 20)
            side = _side(style, [r[4] for r in rows[idx - 8:idx + 1]], rnd)
            hold = rnd.randint(2, 16)
            entry, exit_, tp, sl, reason, closed_at = simulate(rows, idx, side, hold)
            margin = round(stake * rnd.uniform(0.6, 1.3), 2)
            notional = margin * lev
            qty = notional / entry
            ret = (exit_ - entry) / entry * (1 if side == "buy" else -1)
            pnl = round(notional * ret - notional * 0.00055 * 2, 2)
            opened_at = rows[idx][0] / 1000 + TF_S
            await db.create_trade(
                user_id=uid, mode=config.MODE_DEMO, pair=pair, side=side, stake=margin, qty=qty, leverage=lev,
                entry=entry, tp=tp, sl=sl, init_sl=sl, exit_price=exit_, pnl=pnl,
                pnl_pct=round(pnl / margin * 100, 2), status="closed", source="auto", close_reason=reason,
                signal=json.dumps({"demo_trader": True, "style": style}), opened_at=opened_at,
                expires_at=opened_at + hold * TF_S, closed_at=min(closed_at, time.time()),
                risk_usd=round(abs(entry - sl) * qty, 2))
            written += 1
        await asyncio.sleep(0)
    log.info("demo traders: wrote %d simulated trades on real quotes", written)
    return written


async def live_tick(interval_s: float) -> None:
    """Opens real DEMO trades for a few demo traders so the board keeps moving and copying works."""
    from services import autotrader as at  # local import: autotrader imports this module's caller

    for i, (_nick, style, stake, _lev, per_day) in enumerate(PROFILES):
        if random.random() > per_day * interval_s / 86400:
            continue
        uid = profile_id(i)
        if await db.open_trades(uid):
            continue
        rnd = random.Random()
        pair = rnd.choice(config.PAIRS)
        try:
            rows = await market.ohlcv(pair, TF, 12)
            side = _side(style, [r[4] for r in rows[-9:]], rnd)
            exp = rnd.choice([k for k in config.EXPIRATIONS if config.EXPIRATIONS[k] >= 300] or list(config.EXPIRATIONS))
            await at.open_trade(uid, pair=pair, side=side, level_id=1 + i % 5, expiration=exp, source="auto",
                                mode=config.MODE_DEMO, stake=round(stake * rnd.uniform(0.6, 1.3), 2))
        except Exception as exc:  # noqa: BLE001 — a skipped demo trade is fine
            log.info("demo trader %s skipped: %s", uid, exc)


async def ensure() -> None:
    if not config.DEMO_TRADERS:
        return
    try:
        await seed_profiles()
        await backfill()
    except Exception:  # noqa: BLE001 — never block startup
        log.exception("demo traders seeding failed")
