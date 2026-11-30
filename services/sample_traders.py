"""Clearly labelled synthetic/demo traders for the copytrading training board.

Honesty rules (owner decision 29.11, "Профили с бейджем"):
- every profile is flagged ``is_system = 2`` and shown with a «Демо» badge in the Mini App;
- historical training trades are explicitly SYNTHETIC and include wins and losses;
- new demo positions execute against the current price feed;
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
from services import money
from services.market_data import BASE_PRICES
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
    """Explicit synthetic training history; deterministic, fee-aware, no exchange I/O.

    Versioned per profile, additive and idempotent. Existing genuine demo executions stay intact.
    This data is NEVER used to place or rank live-account executions as verified performance.
    """
    written = 0
    now = time.time()
    for i, (_nick, style, stake, lev, per_day) in enumerate(PROFILES):
        uid = profile_id(i)
        version = f"synthetic_history_v2:{uid}"
        if await db.get_state(version):
            continue
        rnd = _rng(uid, "synthetic-v2")
        n = max(30, int(per_day * days))
        pairs = market.pairs or ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
        for j in range(n):
            # Every profile has fresh 24h examples and a different distribution, including losses.
            closed_at = now - (n - 1 - j) * days * 86400 / n - 30
            side = "buy" if rnd.randrange(2) else "sell"
            pair = pairs[(i + j) % len(pairs)]
            sign = 1 if side == "buy" else -1
            entry = money.D(BASE_PRICES.get(pair, 100)) * money.D(str(rnd.uniform(0.85, 1.15)))
            margin = money.q_usd(money.D(stake) * money.D(str(rnd.uniform(0.6, 1.3))))
            qty = margin * lev / entry
            win = rnd.randrange(100) < 42 + i % 24
            movement = money.D("0.018") if win else money.D("-0.009")
            movement *= money.D(str(rnd.uniform(0.6, 1.4)))
            exit_ = entry * (1 + sign * movement)
            tp, sl = entry * (1 + sign * money.D("0.03")), entry * (1 - sign * money.D("0.015"))
            pnl = money.q_usd(money.net_pnl(side, entry, exit_, qty, "0.00055"))
            link = f"synthetic-v2-{uid}-{j}"
            if await db.fetchone("SELECT id FROM trades WHERE order_link_id = ?", (link,)):
                continue
            await db.create_trade(user_id=uid, mode=config.MODE_DEMO, pair=pair, side=side,
                order_link_id=link,
                stake=str(margin), qty=str(qty), leverage=lev, entry=str(entry), tp=str(tp), sl=str(sl),
                init_sl=str(sl), exit_price=str(exit_), pnl=str(pnl), pnl_pct=money.pnl_pct(pnl, margin),
                status="closed", source="synthetic", close_reason="simulation", opened_at=closed_at - 900,
                closed_at=closed_at, expires_at=closed_at,
                signal=json.dumps({"synthetic": True, "version": 2, "style": style}),
                risk_usd=str(money.q_usd(abs(entry - sl) * qty)))
            written += 1
        await db.set_state(version, "complete")
        await asyncio.sleep(0)
    log.info("demo traders: wrote %d explicitly synthetic training trades", written)
    return written


async def entry_signal(leader_id: int) -> dict:
    """Fresh demo entry based on the profile's latest training example, with current pricing."""
    row = await db.fetchone("SELECT * FROM trades WHERE user_id = ? AND status = 'closed' "
                           "ORDER BY closed_at DESC LIMIT 1", (leader_id,))
    if not row:
        raise ValueError("У демо-трейдера пока нет торговой истории")
    if row["pair"] not in market.pairs:
        row["pair"] = next(iter(market.pairs), "BTC/USDT")
    return row


async def live_tick(interval_s: float) -> None:
    """Opens real DEMO trades for a few demo traders so the board keeps moving and copying works."""
    from services import autotrader as at  # local import: autotrader imports this module's caller

    for i, (_nick, style, stake, _lev, per_day) in enumerate(PROFILES):
        followed = await db.followers_of(profile_id(i))
        if not followed and random.random() > per_day * interval_s / 86400:
            continue
        uid = profile_id(i)
        if await db.open_trades(uid):
            continue
        rnd = random.Random()
        pair = rnd.choice(market.pairs)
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

