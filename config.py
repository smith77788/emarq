"""Central configuration: environment, trading levels, pairs, risk limits, unit economy (Orbis)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    return _env(name, "1" if default else "0").lower() in {"1", "true", "yes", "on"}


# --------------------------------------------------------------------------- env
BOT_TOKEN = _env("BOT_TOKEN")

# Coloured buttons (Bot API 9.4 "style"). Old Telegram clients just show them grey.
BUTTON_STYLES = _env_bool("BUTTON_STYLES", True)


def _premium_emoji() -> dict[str, str]:
    """PREMIUM_EMOJI='{"rocket": "5368324170671202286", ...}' — custom emoji ids for button icons.
    Telegram shows them only if the bot owner has Telegram Premium; leave empty otherwise."""
    import json
    raw = _env("PREMIUM_EMOJI")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return {str(k): str(v) for k, v in data.items() if str(v).isdigit()}
    except (ValueError, AttributeError):
        return {}


PREMIUM_EMOJI = _premium_emoji()
# On Railway the public domain and the volume path are provided automatically.
_RAILWAY_DOMAIN = _env("RAILWAY_PUBLIC_DOMAIN")
_RAILWAY_VOLUME = _env("RAILWAY_VOLUME_MOUNT_PATH")
WEBAPP_URL = _env("WEBAPP_URL", f"https://{_RAILWAY_DOMAIN}" if _RAILWAY_DOMAIN else "http://localhost:8080").rstrip("/")
ENCRYPTION_KEY = _env("ENCRYPTION_KEY")
DATABASE_PATH = _env("DATABASE_PATH", str(Path(_RAILWAY_VOLUME) / "mint.db") if _RAILWAY_VOLUME
                     else str(BASE_DIR / "data" / "mint.db"))
# Running on Railway (any of these is injected into every Railway service).
ON_RAILWAY = any(os.getenv(k) for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PROJECT_ID"))
DB_ON_VOLUME = bool(_RAILWAY_VOLUME) and str(Path(DATABASE_PATH).resolve()).startswith(
    str(Path(_RAILWAY_VOLUME).resolve())) if _RAILWAY_VOLUME else False
ALLOW_EPHEMERAL_DB = _env_bool("ALLOW_EPHEMERAL_DB", False)  # only for throwaway preview environments
# Local online backups of the SQLite file (protect against corruption / a bad migration; ship
# them off-box too — a copy on the same volume does not survive losing the volume).
BACKUP_DIR = _env("BACKUP_DIR")                      # default: <db dir>/backups
BACKUP_INTERVAL = _env_int("BACKUP_INTERVAL", 3600)  # seconds; 0 disables the scheduler
BACKUP_KEEP = _env_int("BACKUP_KEEP", 48)
# Emergency stop for every account without touching the database (see also /halt).
TRADING_HALTED = _env_bool("TRADING_HALTED", False)
HOST = _env("HOST", "0.0.0.0")
PORT = _env_int("PORT", 8080)
SUPPORT_USERNAME = _env("SUPPORT_USERNAME", "")  # e.g. my_support (without @)
ADMIN_IDS = {int(x) for x in _env("ADMIN_IDS").replace(" ", "").split(",") if x.isdigit()}
# Allows opening the Mini App in a normal browser (?dev_uid=123). Never enable in production.
DEV_MODE = _env_bool("DEV_MODE", False)
# When Bybit public API is unreachable, DEMO falls back to a synthetic price feed.
ALLOW_OFFLINE_FEED = _env_bool("ALLOW_OFFLINE_FEED", True)
LOG_LEVEL = _env("LOG_LEVEL", "INFO")
LOG_FORMAT = _env("LOG_FORMAT", "text").lower()  # "json" for structured Railway logs
# Telegram initData lifetime. A leaked initData is a bearer token for the whole account, so keep
# it short; money/risk actions (keys, MAINNET, kill reset, transfers) need a fresher one.
INIT_DATA_MAX_AGE = _env_int("INIT_DATA_MAX_AGE", 4 * 3600)
SENSITIVE_AUTH_MAX_AGE = _env_int("SENSITIVE_AUTH_MAX_AGE", 15 * 60)
# Stored Bybit keys are re-checked for Withdraw rights before real trades / transfers at most
# this often; if Bybit is unreachable a past OK check covers the key for KEY_RECHECK_GRACE.
KEY_RECHECK_INTERVAL = _env_int("KEY_RECHECK_INTERVAL", 3600)
KEY_RECHECK_GRACE = _env_int("KEY_RECHECK_GRACE", 24 * 3600)
# Behind Railway's proxy the client IP comes from X-Forwarded-For (rightmost public hop).
TRUST_FORWARDED_FOR = _env_bool("TRUST_FORWARDED_FOR", ON_RAILWAY)

# ----------------------------------------------------------------------- brand
BRAND = "BinoDex App"
SLOGAN = "Записывает всё. Не врёт никогда."
COLORS = {  # mint theme per docs/DESIGN-SPEC.md §5; "accent" is the brand mint, "up"/"red" are PnL
    "bg": "#0b0e13",        # deep near-black with a green undertone
    "card": "#141615",
    "accent": "#7ef3af",    # mint key light / brand accent (no orange anywhere)
    "on_accent": "#0e3b24", # dark text on a mint fill
    "up": "#78f0a9",        # profit / positive
    "red": "#ff6b7a",       # loss / negative
    "text": "#e6e8eb",
    "muted": "#9ca2a0",
    "gold": "#f5c451",      # money only
}

# Internal unit that pays for autotrade cycles: Orbis (1 Orbis = 1 cycle). Code, DB columns and
# callback data keep the historical identifier "mints"; only the user-facing name lives here
# (see docs/REBRAND.md). "Orbis" is not declined in Russian: "1 Orbis", "25 Orbis".
UNIT_NAME = "Orbis"
UNIT_EMOJI = "🔹"  # blue token marker — brand palette is navy/mint/gold, no orange
UNIT_TITLE = UNIT_NAME
NO_UNITS_TEXT = f"Нет {UNIT_NAME} — сделки на паузе."


def units(n: int) -> str:
    """'25 Orbis'."""
    return f"{n} {UNIT_NAME}"


# ---------------------------------------------------------------- account modes
MODE_DEMO = "demo"
MODE_TESTNET = "testnet"
MODE_MAINNET = "mainnet"
MODES = (MODE_DEMO, MODE_TESTNET, MODE_MAINNET)
MODE_LABELS = {MODE_DEMO: "DEMO", MODE_TESTNET: "TESTNET", MODE_MAINNET: "MAINNET"}
DEMO_START_BALANCE = 10_000.0

# ----------------------------------------------------------------- trading pairs
PAIRS = [
    "BTC/USDT", "ETH/USDT", "SOL/USDT", "GRAM/USDT", "XRP/USDT",
    "DOGE/USDT", "AVAX/USDT", "LINK/USDT", "ADA/USDT", "NEAR/USDT",
    "SUI/USDT", "APT/USDT", "ARB/USDT", "OP/USDT", "DOT/USDT",
]
TIMEFRAMES = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d"]
SCAN_TIMEFRAME = "1h"


@dataclass(frozen=True)
class Level:
    id: int
    code: str
    name: str
    emoji: str
    risk_pct: float      # % of balance risked per trade (loss at SL)
    tp_pct: float        # take-profit distance, % of entry price
    sl_pct: float        # stop-loss distance, % of entry price
    cycles: int          # cycles per autotrade session
    leverage: int        # max leverage used on Bybit linear perpetuals
    min_deposit: float   # real-account balance (USDT) that unlocks this level
    tier: str            # deposit tier name shown in "Уровни"
    tier_emoji: str
    tier_bonus: int      # one-time unit bonus when the tier is first reached
    tagline: str

    @property
    def title(self) -> str:
        return f"{self.name} {self.emoji}"


LEVELS: list[Level] = [
    # risk_pct is the loss at the stop, as % of the deposit. Leverage never exceeds MAX_LEVERAGE.
    Level(1, "newbie", "NEWBIE", "⚔️", 0.5, 1.5, 1.0, 3, 2, 20, "BEGINNER", "🟢", 20,
          "Стартовая стратегия: минимальный риск, плавное наращивание."),
    Level(2, "scalper", "SCALPER", "⚡", 0.6, 2.0, 1.2, 3, 3, 100, "MASTER", "🔵", 100,
          "Быстрые входы на импульсе, короткие цели."),
    Level(3, "balanced", "BALANCED", "⚖️", 0.75, 2.5, 1.5, 4, 3, 400, "GURU", "🟣", 400,
          "Надёжно и стабильно — умеренное наращивание, сбалансированный риск."),
    Level(4, "precision", "PRECISION STRIKE", "🎯", 0.9, 3.0, 1.8, 4, 4, 1000, "VIP", "🟡", 1000,
          "Строгие условия входа — только лучшие сетапы."),
    Level(5, "high_profit", "HIGH-PROFIT", "🏆", 1.0, 4.0, 2.0, 5, 5, 2500, "VIP ELITE", "🔴", 2500,
          "Финал: самая дальняя цель на сделку при максимальном (1%) риске."),
]
LEVELS_BY_ID = {lv.id: lv for lv in LEVELS}


def get_level(level_id: int) -> Level:
    return LEVELS_BY_ID.get(int(level_id or 1), LEVELS[0])


# Cycle duration ("экспирация"): how long a position may stay open before it is
# closed at market if neither TP nor SL was hit.
EXPIRATIONS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400}
DEFAULT_EXPIRATION = "15m"
# P0-5: entries are built on closed 1h candles with a 1.5*ATR(1h) stop and a >=2R target, which
# need hours to resolve. A forced expiration of 1/5/15 min closes real positions near break-even
# and bleeds two taker fees (~0.11% of notional) plus slippage every cycle with no edge — a slow,
# predictable drain of a real deposit. On real accounts never force-close before the signal
# horizon; DEMO keeps the user's chosen (short) expiration since it pays no fees/slippage.
# Default 4h = the audit floor; the exact value (or dropping forced expiration for TP/SL+trailing)
# is pending a backtest on real Bybit data with fees/slippage (P0-12) and owner confirmation.
REAL_MIN_EXPIRATION_S = _env_int("REAL_MIN_EXPIRATION_S", 4 * 3600)

# ------------------------------------------------------------- risk management
# Deposit protection comes first. These limits are enforced in the execution
# engine (services/autotrader.py), not only in the UI.
MAX_RISK_PCT = 1.0             # hard cap on risk per trade, % of deposit
MAX_LEVERAGE = 5               # absolute leverage ceiling (default per level is 2-5x)
MAX_OPEN_RISK_PCT = 5.0        # total risk of all open positions, % of deposit
MAX_OPEN_POSITIONS = 5         # per user, across all sources
RECONCILE_INTERVAL_S = _env_int("RECONCILE_INTERVAL_S", 60)  # pending-order + orphan-position sweep
CORRELATION_LIMIT = 0.8        # same-direction positions on pairs correlated above this are refused
MIN_ORDER_USD = 5.0            # minimal notional for any order
MANUAL_MAX_STAKE_PCT = 20.0    # manual trade margin cap, % of balance
DAILY_LOSS_LIMIT_PCT = 3.0     # trading pauses until the next UTC day after this daily loss
DRAWDOWN_HALVE_PCT = 10.0      # drawdown from the equity peak that halves risk per trade
KILL_SWITCH_PCT = 20.0         # drawdown from the peak that stops all trading until the user resets it
ATR_PERCENTILE_LIMIT = 95.0    # no new entries when ATR(14, 1h) is above this percentile of its history
ATR_SL_MULT = 1.5              # stop = 1.5 x ATR(1h), clamped to [0.5, 2] x level stop
MIN_REWARD_RISK = 2.0          # take-profit at least 2R
BREAKEVEN_AT_R = 1.0           # move the stop to breakeven once price is +1R
PYRAMID_AT_R = 1.0             # optional pyramiding: add once the position is +1R ...
PYRAMID_SIZE = 0.5             # ... with half the original size, stop at the original entry
REGIME_TIMEFRAME = "4h"        # trend regime: MA50 vs MA200
ENTRY_TIMEFRAME = "1h"         # entries: RSI pullback + MACD histogram turn on closed candles
MONEY_QUANT = "0.00000001"     # stored precision of every USD amount (Bybit settles USDT to 1e-8)
SLIPPAGE_BPS = 3               # DEMO / backtest slippage, basis points

# ------------------------------------------------------------------ unit economy (Orbis)
MINTS_ON_REGISTER = 25
MINTS_PER_CYCLE = 1
REFERRAL_JOIN_BONUS = 10        # friend started the bot
REFERRAL_FUNDED_BONUS = 250     # friend connected a funded real account (>= BEGINNER tier)
STREAK_SESSIONS = 3             # profitable sessions in a row ...
STREAK_BONUS = 10               # ... give this many units
WHEEL_COOLDOWN_HOURS = 24
# One-time gift when the real (MAINNET) account first reaches the BEGINNER tier ($20).
FIRST_DEPOSIT_BONUS = _env_int("FIRST_DEPOSIT_BONUS", 100)
# Warm-up funnel (bot/funnel.py): reminders that lead from /start to a demo run, then to a
# real deposit and the first real session. Set FUNNEL_ENABLED=0 to switch it off.
FUNNEL_ENABLED = _env_bool("FUNNEL_ENABLED", True)
FUNNEL_TICK_S = _env_int("FUNNEL_TICK_S", 600)
FUNNEL_MIN_GAP_H = _env_int("FUNNEL_MIN_GAP_H", 12)        # at most one reminder per this many hours
FUNNEL_TZ = _env("FUNNEL_TZ", "Europe/Moscow")             # used when the user has no own timezone
FUNNEL_QUIET_HOURS = (23, 9)                               # no reminders at night (local time)
WHEEL_SECTORS = [1, 2, 1, 3, 1, 2, 5, 1, 2, 4]  # weighted by repetition

# Unit packages purchasable with Telegram Stars (XTR). Units are not money and cannot be withdrawn.
MINT_PACKAGES = [
    {"id": "m25", "mints": 25, "stars": 50, "bonus": 0},
    {"id": "m100", "mints": 100, "stars": 180, "bonus": 10},
    {"id": "m500", "mints": 500, "stars": 800, "bonus": 75},
]

# ------------------------------------------------------------------- deposits
# "chain" is the chainType Bybit expects in get-deposit-address / query-coin-info. It must match
# exactly what the exchange accepts (see the error list Bybit returns: TRC20, BEP20, TON,
# ARBITRUM, ...). The earlier values ("TRX", "BSC", "ARBONE") were rejected by Bybit.
DEPOSIT_NETWORKS = {
    "TRC20": {"label": "USDT TRC20 (Tron)", "ccxt": "TRC20"},
    "BEP20": {"label": "USDT BEP20 (BSC)", "ccxt": "BEP20"},
    "TON": {"label": "USDT TON", "ccxt": "TON"},
    "ARBITRUM": {"label": "USDT Arbitrum One", "ccxt": "ARBITRUM"},
}

# ---------------------------------------------------------------- copytrading
COPY_SCAN_INTERVAL = _env_int("COPY_SCAN_INTERVAL", 300)  # seconds between system-strategy scans
COPY_EXPIRATION = "1h"
# Demo traders on the copytrading board (badge «Демо», history simulated on real quotes,
# copying allowed on DEMO only) — see services/sample_traders.py
DEMO_TRADERS = _env_bool("DEMO_TRADERS", True)

