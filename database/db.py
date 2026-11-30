"""SQLite storage: schema, Fernet encryption of exchange API keys, CRUD helpers.

A single shared aiosqlite connection is used by the bot, the web API and the
background workers (they all run in one asyncio loop, see run.py).
"""
from __future__ import annotations

import asyncio
import json
from decimal import ROUND_HALF_EVEN, Decimal
import logging
import os
import time
from pathlib import Path
from typing import Any, Iterable

import re

import aiosqlite
from cryptography.fernet import Fernet, InvalidToken

import config

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY,           -- Telegram user id (negative = system strategy)
    username        TEXT,
    first_name      TEXT,
    nickname        TEXT,
    ref_by          INTEGER,
    mints           INTEGER NOT NULL DEFAULT 0,
    mode            TEXT NOT NULL DEFAULT 'demo',
    level           INTEGER NOT NULL DEFAULT 1,    -- selected level / strategy
    demo_progress   INTEGER NOT NULL DEFAULT 0,    -- number of demo levels passed (0..5)
    demo_balance    REAL NOT NULL DEFAULT 10000,
    expiration      TEXT NOT NULL DEFAULT '1m',
    lang            TEXT NOT NULL DEFAULT 'ru',
    timezone        TEXT NOT NULL DEFAULT 'UTC',
    theme           TEXT NOT NULL DEFAULT 'dark',
    settings        TEXT NOT NULL DEFAULT '{}',
    chat_id         INTEGER,
    pinned_msg_id   INTEGER,
    last_wheel_at   REAL NOT NULL DEFAULT 0,
    streak          INTEGER NOT NULL DEFAULT 0,
    public_profile  INTEGER NOT NULL DEFAULT 0,
    tier_claimed    INTEGER NOT NULL DEFAULT 0,    -- highest deposit tier bonus already paid
    ref_funded_paid INTEGER NOT NULL DEFAULT 0,
    real_balance    TEXT NOT NULL DEFAULT '{}',    -- cached {"testnet": x, "mainnet": y}
    is_system       INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    user_id     INTEGER NOT NULL,
    mode        TEXT NOT NULL,                     -- testnet | mainnet
    key_enc     TEXT NOT NULL,
    secret_enc  TEXT NOT NULL,
    info        TEXT NOT NULL DEFAULT '{}',
    created_at  REAL NOT NULL,
    PRIMARY KEY (user_id, mode)
);

CREATE TABLE IF NOT EXISTS sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    mode          TEXT NOT NULL,
    level         INTEGER NOT NULL,
    status        TEXT NOT NULL DEFAULT 'running',  -- running | finished | stopped | error
    cycles        INTEGER NOT NULL,
    cycles_done   INTEGER NOT NULL DEFAULT 0,
    wins          INTEGER NOT NULL DEFAULT 0,
    losses        INTEGER NOT NULL DEFAULT 0,
    pnl           REAL NOT NULL DEFAULT 0,
    start_balance REAL NOT NULL DEFAULT 0,
    end_balance   REAL,
    expiration    TEXT NOT NULL,
    note          TEXT,
    created_at    REAL NOT NULL,
    finished_at   REAL
);

CREATE TABLE IF NOT EXISTS trades (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    mode         TEXT NOT NULL,
    pair         TEXT NOT NULL,
    side         TEXT NOT NULL,                     -- buy | sell
    stake        REAL NOT NULL,                     -- margin used, USD
    qty          REAL NOT NULL,
    leverage     INTEGER NOT NULL DEFAULT 1,
    entry        REAL NOT NULL,
    tp           REAL,
    sl           REAL,
    exit_price   REAL,
    pnl          REAL,
    pnl_pct      REAL,
    status       TEXT NOT NULL DEFAULT 'open',     -- open | closed
    source       TEXT NOT NULL DEFAULT 'manual',   -- manual | auto | copy
    session_id   INTEGER,
    cycle        INTEGER,
    leader_id    INTEGER,
    signal       TEXT,
    order_id     TEXT,
    order_link_id TEXT,                              -- client order id for idempotent sends
    close_reason TEXT,
    init_sl      REAL,                              -- original stop (1R reference)
    risk_usd     REAL,                              -- money at risk at entry (1R in USD)
    be_moved     INTEGER NOT NULL DEFAULT 0,        -- stop moved to breakeven
    pyramided    INTEGER NOT NULL DEFAULT 0,        -- pyramid add-on already opened
    parent_id    INTEGER,                           -- pyramid add-on of this trade
    opened_at    REAL NOT NULL,
    expires_at   REAL,
    closed_at    REAL
);
CREATE INDEX IF NOT EXISTS ix_trades_user ON trades(user_id, status);
CREATE INDEX IF NOT EXISTS ix_trades_open ON trades(status);

CREATE TABLE IF NOT EXISTS copy_follows (
    follower_id INTEGER NOT NULL,
    leader_id   INTEGER NOT NULL,
    created_at  REAL NOT NULL,
    PRIMARY KEY (follower_id, leader_id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'info',
    text       TEXT NOT NULL,
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS support_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    sender     TEXT NOT NULL,                       -- user | support
    category   TEXT,
    text       TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    package    TEXT NOT NULL,
    stars      INTEGER NOT NULL,
    mints      INTEGER NOT NULL,
    charge_id  TEXT UNIQUE,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
    key        TEXT PRIMARY KEY,                    -- global switches, e.g. trading_halted
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,                             -- who acted (NULL = system)
    action     TEXT NOT NULL,                       -- keys.save, mode.set, kill.reset, admin.halt ...
    payload    TEXT NOT NULL DEFAULT '{}',
    ip         TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_audit_user ON audit_log(user_id, id);

-- Append-only journal of every DEMO balance change (trade settlement, top-up, reset).
-- Invariant (services/invariants.py): balance_after[i] = balance_after[i-1] + applied, and the
-- last balance_after equals users.demo_balance. `requested` != `applied` only when the 0-floor
-- clamped a loss, so every difference is explained in the row itself.
CREATE TABLE IF NOT EXISTS demo_ledger (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    requested     TEXT NOT NULL,                    -- exact Decimal strings, quantized to MONEY_QUANT
    applied       TEXT NOT NULL,
    balance_after TEXT NOT NULL,
    reason        TEXT NOT NULL,                    -- trade | reset | topup
    ref           TEXT,                             -- trade:<id> (unique: settle once)
    created_at    INTEGER NOT NULL                  -- epoch seconds
);
CREATE INDEX IF NOT EXISTS ix_demo_ledger_user ON demo_ledger(user_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_demo_ledger_ref ON demo_ledger(ref) WHERE ref IS NOT NULL;

CREATE TABLE IF NOT EXISTS mint_ledger (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    delta      INTEGER NOT NULL,
    reason     TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

SYSTEM_STRATEGIES = [
    (-1, "AI NEWBIE", 1),
    (-2, "AI SCALPER", 2),
    (-3, "AI BALANCED", 3),
    (-4, "AI PRECISION", 4),
    (-5, "AI HIGH-PROFIT", 5),
]


# ------------------------------------------------------------------ encryption
def _load_fernet() -> Fernet:
    key = config.ENCRYPTION_KEY
    if not key and config.ON_RAILWAY:
        # A generated key would live on the same volume as the database: anyone with the
        # volume or a backup could decrypt every stored exchange key. Refuse to start.
        raise RuntimeError("ENCRYPTION_KEY is required in production (Railway). Generate one with: "
                           "python -c \"from cryptography.fernet import Fernet; "
                           "print(Fernet.generate_key().decode())\" and set it in the service variables.")
    if not key:
        key_file = Path(config.DATABASE_PATH).parent / ".fernet.key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        if key_file.exists():
            key = key_file.read_text().strip()
        else:
            key = Fernet.generate_key().decode()
            key_file.write_text(key)
            key_file.chmod(0o600)
        log.warning("ENCRYPTION_KEY is not set: using a generated key stored in %s. "
                    "Set ENCRYPTION_KEY in .env for production.", key_file)
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("ENCRYPTION_KEY is not a valid Fernet key. Generate one with: "
                           "python -c \"from cryptography.fernet import Fernet; "
                           "print(Fernet.generate_key().decode())\"") from exc


_fernet: Fernet | None = None


def fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = _load_fernet()
    return _fernet


def encrypt(value: str) -> str:
    return fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError("Cannot decrypt API key: ENCRYPTION_KEY changed?") from exc


# ------------------------------------------------------------------ connection
_conn: aiosqlite.Connection | None = None
_lock = asyncio.Lock()


def _check_storage() -> None:
    """On Railway the database must sit on a mounted volume, otherwise every deploy wipes it."""
    if config.ON_RAILWAY and not config.DB_ON_VOLUME and not config.ALLOW_EPHEMERAL_DB:
        raise RuntimeError(
            f"Database path {config.DATABASE_PATH} is not on a Railway volume: users, Orbis, payments and "
            "open real positions would be lost on the next deploy. Attach a volume to the service "
            "(RAILWAY_VOLUME_MOUNT_PATH) or set ALLOW_EPHEMERAL_DB=1 for a throwaway environment.")


def _schema_columns() -> dict[str, list[tuple[str, str]]]:
    """{table: [(column, definition), ...]} parsed from SCHEMA (used to add missing columns)."""
    out: dict[str, list[tuple[str, str]]] = {}
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", SCHEMA, re.S):
        cols = []
        for line in m.group(2).splitlines():
            line = line.split("--", 1)[0].strip().rstrip(",")
            if not line or line.upper().startswith(("PRIMARY KEY", "UNIQUE", "FOREIGN", "CHECK")):
                continue
            name, _, definition = line.partition(" ")
            cols.append((name, definition.strip()))
        out[m.group(1)] = cols
    return out


async def _add_missing_columns(c: aiosqlite.Connection) -> list[str]:
    """CREATE TABLE IF NOT EXISTS never alters an existing table; add new SCHEMA columns here."""
    added = []
    for table, cols in _schema_columns().items():
        async with c.execute(f"PRAGMA table_info({table})") as cur:  # guard: allow (whitelisted identifiers)
            have = {r[1] for r in await cur.fetchall()}
        if not have:  # table does not exist (yet): CREATE TABLE handles it
            continue
        for name, definition in cols:
            if name in have:
                continue
            # SQLite cannot ADD a PRIMARY KEY / UNIQUE column, and NOT NULL needs a default.
            d = re.sub(r"\b(PRIMARY KEY|AUTOINCREMENT|UNIQUE)\b", "", definition, flags=re.I).strip()
            if "NOT NULL" in d.upper() and "DEFAULT" not in d.upper():
                d = re.sub(r"NOT NULL", "", d, flags=re.I).strip()
            await c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {d}")  # guard: allow (whitelisted identifiers)
            added.append(f"{table}.{name}")
    return added


# Versioned, forward-only migrations: (version, description, SQL statements). Never edit an
# applied entry — append a new one. Each must stay compatible with the previous release so a
# Railway rollback of the code keeps working on the migrated database.
MIGRATIONS: list[tuple[int, str, list[str]]] = [
    (1, "index for daily PnL / history queries", [
        "CREATE INDEX IF NOT EXISTS ix_trades_closed ON trades(user_id, mode, status, closed_at)",
    ]),
    (2, "lookup of real orders by client id (orderLinkId)", [
        "CREATE INDEX IF NOT EXISTS ix_trades_link ON trades(order_link_id)",
    ]),
    (3, "demo balance journal (financial invariants)", [
        "CREATE TABLE IF NOT EXISTS demo_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
        "requested TEXT NOT NULL, applied TEXT NOT NULL, balance_after TEXT NOT NULL, reason TEXT NOT NULL, "
        "ref TEXT, created_at INTEGER NOT NULL)",
        "CREATE INDEX IF NOT EXISTS ix_demo_ledger_user ON demo_ledger(user_id, id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_demo_ledger_ref ON demo_ledger(ref) WHERE ref IS NOT NULL",
    ]),
    (4, "persistent trigger tickets and copy execution receipts", [
        "CREATE TABLE IF NOT EXISTS order_tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
        "mode TEXT NOT NULL, pair TEXT NOT NULL, side TEXT NOT NULL, kind TEXT NOT NULL, trigger_price TEXT NOT NULL, "
        "payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'waiting', trade_id INTEGER, error TEXT, "
        "created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL)",
        "CREATE INDEX IF NOT EXISTS ix_tickets_user ON order_tickets(user_id, status)",
        "CREATE TABLE IF NOT EXISTS copy_receipts (follower_id INTEGER NOT NULL, leader_trade_id INTEGER NOT NULL, "
        "trade_id INTEGER NOT NULL, PRIMARY KEY (follower_id, leader_trade_id))",
    ]),
    # NB: a UNIQUE index on open real trades per pair was considered and rejected: it would make
    # the INSERT fail AFTER the exchange already filled the order, turning a duplicate into an
    # untracked position. The per-(user, mode) lock in services/autotrader.open_trade prevents it.
]
SCHEMA_VERSION = MIGRATIONS[-1][0] if MIGRATIONS else 0


async def _migrate(c: aiosqlite.Connection) -> None:
    async with c.execute("PRAGMA user_version") as cur:
        current = int((await cur.fetchone())[0])
    pending = [m for m in MIGRATIONS if m[0] > current]
    if not pending:
        return
    has_data = Path(config.DATABASE_PATH).exists() and Path(config.DATABASE_PATH).stat().st_size > 0
    if has_data and current > 0:
        try:
            path = await backup(tag=f"pre-v{pending[0][0]}")
            log.info("pre-migration backup: %s", path)
        except Exception:  # noqa: BLE001 - a failed backup must not block startup, but say so loudly
            log.exception("pre-migration backup failed")
    for version, desc, statements in pending:
        try:
            for sql in statements:
                await c.execute(sql)
        except aiosqlite.IntegrityError:
            # existing rows violate a new constraint: keep running, an operator must clean the data
            log.error("migration v%s (%s) skipped: existing data violates it", version, desc)
        await c.execute(f"PRAGMA user_version = {int(version)}")  # guard: allow (whitelisted identifiers)
        await c.commit()
        log.info("migration v%s applied: %s", version, desc)


async def init_db() -> None:
    global _conn, _lock, _trade_cols
    _check_storage()
    _lock = asyncio.Lock()  # bound to the running loop (tests and restarts create new loops)
    _trade_cols = None  # re-read after migrations
    Path(config.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    _conn = await aiosqlite.connect(config.DATABASE_PATH)
    _conn.row_factory = aiosqlite.Row
    await _conn.execute("PRAGMA journal_mode=WAL")
    # features/ opens its own sqlite3 connections to the same file: wait for their locks
    # instead of failing a trade close with "database is locked".
    await _conn.execute("PRAGMA busy_timeout=10000")
    await _conn.execute("PRAGMA synchronous=NORMAL")
    await _conn.execute("PRAGMA foreign_keys=ON")
    await _conn.executescript(SCHEMA)
    added = await _add_missing_columns(_conn)
    if added:
        log.warning("schema: added missing columns %s", ", ".join(added))
    await _conn.commit()
    await _migrate(_conn)
    fernet()  # fail fast on a bad key
    now = time.time()
    for uid, name, level in SYSTEM_STRATEGIES:
        await _conn.execute(
            "INSERT OR IGNORE INTO users (id, nickname, first_name, level, is_system, public_profile, "
            "demo_balance, mints, created_at) VALUES (?, ?, ?, ?, 1, 1, ?, 0, ?)",
            (uid, name, name, level, config.DEMO_START_BALANCE, now),
        )
    await _conn.commit()
    log.info("Database ready at %s (schema v%s)", config.DATABASE_PATH, SCHEMA_VERSION)


# --------------------------------------------------------------------- backups
def backup_dir() -> Path:
    return Path(config.BACKUP_DIR) if config.BACKUP_DIR else Path(config.DATABASE_PATH).parent / "backups"


async def backup(tag: str = "auto", keep: int | None = None) -> Path:
    """Consistent online copy of the live database (SQLite backup API, safe under WAL)."""
    dest_dir = backup_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    dest = dest_dir / f"mint-{stamp}-{tag}.db"
    async with aiosqlite.connect(dest) as target:
        await conn().backup(target)
    try:
        dest.chmod(0o600)
    except OSError:
        pass
    keep = config.BACKUP_KEEP if keep is None else keep
    old = sorted(dest_dir.glob("mint-*.db"))
    for f in old[:-keep] if keep > 0 else []:
        try:
            f.unlink()
        except OSError:
            pass
    return dest


async def verify_backup(path: Path) -> bool:
    """A backup counts only if it opens and passes integrity_check."""
    async with aiosqlite.connect(path) as c:
        async with c.execute("PRAGMA integrity_check") as cur:
            row = await cur.fetchone()
    return bool(row) and row[0] == "ok"


async def close_db() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


def conn() -> aiosqlite.Connection:
    if _conn is None:
        raise RuntimeError("Database is not initialised; call init_db() first")
    return _conn


async def fetchone(sql: str, params: Iterable[Any] = ()) -> dict | None:
    async with conn().execute(sql, tuple(params)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def fetchall(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    async with conn().execute(sql, tuple(params)) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def execute(sql: str, params: Iterable[Any] = ()) -> int:
    async with _lock:
        cur = await conn().execute(sql, tuple(params))
        await conn().commit()
        return cur.lastrowid or cur.rowcount


# ----------------------------------------------------------------------- users
def _decode_user(row: dict | None) -> dict | None:
    if not row:
        return None
    row["settings"] = json.loads(row.get("settings") or "{}")
    row["real_balance"] = json.loads(row.get("real_balance") or "{}")
    return row


async def get_user(user_id: int) -> dict | None:
    return _decode_user(await fetchone("SELECT * FROM users WHERE id = ?", (user_id,)))


async def create_user(user_id: int, username: str | None, first_name: str | None,
                      ref_by: int | None = None) -> tuple[dict, bool]:
    """Return (user, created)."""
    existing = await get_user(user_id)
    if existing:
        if username != existing.get("username") or first_name != existing.get("first_name"):
            await execute("UPDATE users SET username = ?, first_name = ? WHERE id = ?",
                          (username, first_name, user_id))
        return existing, False
    if ref_by == user_id or (ref_by is not None and not await get_user(ref_by)):
        ref_by = None
    await execute(
        "INSERT INTO users (id, username, first_name, ref_by, mints, demo_balance, expiration, created_at) "
        "VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
        (user_id, username, first_name, ref_by, config.DEMO_START_BALANCE,
         config.DEFAULT_EXPIRATION, time.time()),
    )
    await add_mints(user_id, config.MINTS_ON_REGISTER, "register")
    if ref_by:
        await add_mints(ref_by, config.REFERRAL_JOIN_BONUS, f"referral_join:{user_id}")
        await add_notification(ref_by, f"🎁 По вашей ссылке присоединился новый пользователь: "
                                       f"+{config.units(config.REFERRAL_JOIN_BONUS)}", "bonus")
    return await get_user(user_id), True  # type: ignore[return-value]


USER_FIELDS = {
    "username", "first_name", "nickname", "mode", "level", "demo_progress", "demo_balance",
    "expiration", "lang", "timezone", "theme", "chat_id", "pinned_msg_id", "last_wheel_at",
    "streak", "public_profile", "tier_claimed", "ref_funded_paid",
}


async def update_user(user_id: int, **fields: Any) -> None:
    bad = set(fields) - USER_FIELDS
    if bad:
        raise ValueError(f"Unknown user fields: {bad}")
    if "demo_balance" in fields:
        # the DEMO balance changes only through the journal, or journal == balance breaks
        await set_demo_balance(user_id, fields.pop("demo_balance"), reason="set")
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    await execute(f"UPDATE users SET {cols} WHERE id = ?", (*fields.values(), user_id))  # guard: allow (whitelisted identifiers)


async def _merge_json(column: str, user_id: int, values: dict) -> dict:
    """Read-modify-write of a JSON column under the write lock, so concurrent updates
    (e.g. the kill-switch flag and a sound toggle) can't overwrite each other."""
    assert column in ("settings", "real_balance")
    async with _lock:
        async with conn().execute(f"SELECT {column} FROM users WHERE id = ?", (user_id,)) as cur:  # guard: allow (whitelisted identifiers)
            row = await cur.fetchone()
        if row is None:
            return {}
        data = json.loads(row[0] or "{}")
        data.update(values)
        await conn().execute(f"UPDATE users SET {column} = ? WHERE id = ?", (json.dumps(data), user_id))  # guard: allow (whitelisted identifiers)
        await conn().commit()
        return data


async def update_settings(user_id: int, **values: Any) -> dict:
    return await _merge_json("settings", user_id, values)


async def set_real_balance(user_id: int, mode: str, balance: float) -> None:
    await _merge_json("real_balance", user_id, {mode: round(float(balance), 4)})


_USD_Q = Decimal(config.MONEY_QUANT)


def _q(x) -> Decimal:
    """Exact USD amount (via str, so a float keeps the value it prints as), quantized."""
    d = x if isinstance(x, Decimal) else Decimal(str(x))
    if not d.is_finite():
        raise ValueError(f"non-finite amount: {x!r}")
    return d.quantize(_USD_Q, rounding=ROUND_HALF_EVEN)


async def _journal_demo(user_id: int, compute, reason: str, ref: str | None) -> Decimal | None:
    """Atomically change users.demo_balance and append the matching demo_ledger row.

    `compute(old: Decimal) -> (requested: Decimal, new_balance: Decimal)`. Exact Decimal math;
    the journal stores exact strings. Returns the new balance, or None if `ref` was already
    settled (idempotent).
    """
    async with _lock:
        c = conn()
        async with c.execute("SELECT demo_balance FROM users WHERE id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            return Decimal(0)
        old = _q(row["demo_balance"])
        requested, new = compute(old)
        requested, new = _q(requested), _q(new)
        try:
            await c.execute(
                "INSERT INTO demo_ledger (user_id, requested, applied, balance_after, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, str(requested), str(new - old), str(new), reason, ref, int(time.time())))
        except aiosqlite.IntegrityError:
            await c.rollback()
            return None  # this ref (e.g. trade:<id>) is already settled
        await c.execute("UPDATE users SET demo_balance = ? WHERE id = ?", (str(new), user_id))
        await c.commit()
        return new


async def adjust_demo_balance(user_id: int, delta: Decimal, reason: str = "trade",
                              ref: str | None = None) -> Decimal:
    """Add `delta` to the DEMO balance (floored at 0) and journal it. Idempotent per `ref`."""
    d = _q(delta)
    new = await _journal_demo(user_id, lambda old: (d, max(Decimal(0), old + d)), reason, ref)
    if new is None:
        row = await fetchone("SELECT demo_balance FROM users WHERE id = ?", (user_id,))
        return _q(row["demo_balance"]) if row else Decimal(0)
    return new


async def set_demo_balance(user_id: int, value: Decimal, reason: str = "reset") -> Decimal:
    """Set the DEMO balance to `value` through the journal (reset / system top-up)."""
    v = _q(value)
    if v < 0:
        raise ValueError("demo balance cannot be negative")
    new = await _journal_demo(user_id, lambda old: (v - old, v), reason, None)
    return new if new is not None else v


async def demo_ledger(user_id: int) -> list[dict]:
    return await fetchall("SELECT * FROM demo_ledger WHERE user_id = ? ORDER BY id", (user_id,))


async def count_users() -> int:
    row = await fetchone("SELECT COUNT(*) AS n FROM users WHERE is_system = 0")
    return int(row["n"]) if row else 0


async def count_referrals(user_id: int) -> int:
    row = await fetchone("SELECT COUNT(*) AS n FROM users WHERE ref_by = ?", (user_id,))
    return int(row["n"]) if row else 0


# ----------------------------------------------------------------------- mints
async def add_mints(user_id: int, delta: int, reason: str) -> int:
    """Credit (or debit) Orbis. The ledger records the delta actually applied: a debit larger than
    the balance is clamped at zero, and the ledger must still sum to the balance."""
    async with _lock:
        async with conn().execute("SELECT mints FROM users WHERE id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
        if row is None:
            return 0
        before = int(row[0])
        after = max(0, before + int(delta))
        if after != before:
            await conn().execute("UPDATE users SET mints = ? WHERE id = ?", (after, user_id))
            await conn().execute("INSERT INTO mint_ledger (user_id, delta, reason, created_at) VALUES (?, ?, ?, ?)",
                                 (user_id, after - before, reason, time.time()))
            await conn().commit()
    return after


async def spend_mint(user_id: int, amount: int = 1, reason: str = "cycle") -> bool:
    """Atomically take Orbis units (column `mints`); False when the balance is insufficient."""
    async with _lock:
        cur = await conn().execute("UPDATE users SET mints = mints - ? WHERE id = ? AND mints >= ?",
                                   (amount, user_id, amount))
        if cur.rowcount != 1:
            await conn().commit()
            return False
        await conn().execute("INSERT INTO mint_ledger (user_id, delta, reason, created_at) VALUES (?, ?, ?, ?)",
                             (user_id, -amount, reason, time.time()))
        await conn().commit()
    return True


async def claim_wheel(user_id: int, cooldown_s: float, now: float | None = None) -> bool:
    """Atomically take the wheel spin: True for exactly one of N concurrent requests."""
    now = time.time() if now is None else now
    async with _lock:
        cur = await conn().execute("UPDATE users SET last_wheel_at = ? WHERE id = ? AND last_wheel_at <= ?",
                                   (now, user_id, now - cooldown_s))
        await conn().commit()
        return cur.rowcount == 1


async def claim_tier(user_id: int, expected: int, reached: int) -> bool:
    """Atomically advance tier_claimed from `expected` to `reached`. Balance refreshes run
    concurrently (monitor, API, bot); only the one that wins this update may pay the tier bonus."""
    async with _lock:
        cur = await conn().execute("UPDATE users SET tier_claimed = ? WHERE id = ? AND tier_claimed = ?",
                                   (reached, user_id, expected))
        await conn().commit()
        return cur.rowcount == 1


async def claim_referral_funded(user_id: int) -> bool:
    """Atomically mark the referrer's "friend funded" bonus as paid: True exactly once."""
    async with _lock:
        cur = await conn().execute("UPDATE users SET ref_funded_paid = 1 WHERE id = ? AND ref_funded_paid = 0",
                                   (user_id,))
        await conn().commit()
        return cur.rowcount == 1


async def credit_purchase(user_id: int, package: str, stars: int, mints: int, charge_id: str) -> int | None:
    """Record a Stars payment and credit its Orbis in ONE transaction.

    Returns the new Orbis balance, or None when this charge_id was already credited
    (Telegram may deliver successful_payment more than once)."""
    now = time.time()
    async with _lock:
        try:
            await conn().execute("INSERT INTO payments (user_id, package, stars, mints, charge_id, created_at) "
                                 "VALUES (?, ?, ?, ?, ?, ?)", (user_id, package, stars, mints, charge_id, now))
        except aiosqlite.IntegrityError:
            await conn().rollback()
            return None
        await conn().execute("UPDATE users SET mints = mints + ? WHERE id = ?", (mints, user_id))
        await conn().execute("INSERT INTO mint_ledger (user_id, delta, reason, created_at) VALUES (?, ?, ?, ?)",
                             (user_id, mints, f"purchase:{package}:{charge_id}", now))
        await conn().commit()
    row = await fetchone("SELECT mints FROM users WHERE id = ?", (user_id,))
    return int(row["mints"]) if row else 0


async def mints_earned(user_id: int) -> int:
    row = await fetchone("SELECT COALESCE(SUM(delta), 0) AS s FROM mint_ledger WHERE user_id = ? AND delta > 0",
                         (user_id,))
    return int(row["s"]) if row else 0


# -------------------------------------------------------------------- api keys
async def save_api_keys(user_id: int, mode: str, api_key: str, api_secret: str, info: dict) -> None:
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise ValueError("API keys are only stored for testnet/mainnet")
    await execute(
        "INSERT INTO api_keys (user_id, mode, key_enc, secret_enc, info, created_at) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(user_id, mode) DO UPDATE SET key_enc = excluded.key_enc, secret_enc = excluded.secret_enc, "
        "info = excluded.info, created_at = excluded.created_at",
        (user_id, mode, encrypt(api_key.strip()), encrypt(api_secret.strip()), json.dumps(info), time.time()),
    )


async def get_api_keys(user_id: int, mode: str) -> tuple[str, str] | None:
    row = await fetchone("SELECT key_enc, secret_enc FROM api_keys WHERE user_id = ? AND mode = ?", (user_id, mode))
    if not row:
        return None
    return decrypt(row["key_enc"]), decrypt(row["secret_enc"])


async def api_key_status(user_id: int) -> dict:
    rows = await fetchall("SELECT mode, key_enc, info, created_at FROM api_keys WHERE user_id = ?", (user_id,))
    out: dict[str, Any] = {}
    for r in rows:
        try:
            key = decrypt(r["key_enc"])
            masked = key[:4] + "…" + key[-4:] if len(key) > 8 else "••••"
        except RuntimeError:
            masked = "invalid"
        out[r["mode"]] = {"key": masked, "info": json.loads(r["info"] or "{}"), "created_at": r["created_at"]}
    return out


async def get_api_key_info(user_id: int, mode: str) -> dict | None:
    row = await fetchone("SELECT info FROM api_keys WHERE user_id = ? AND mode = ?", (user_id, mode))
    if not row:
        return None
    try:
        info = json.loads(row["info"] or "{}")
    except (TypeError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


async def update_api_key_info(user_id: int, mode: str, patch: dict) -> None:
    """Merge ``patch`` into the key's info JSON (None values remove the field)."""
    async with _lock:
        async with conn().execute("SELECT info FROM api_keys WHERE user_id = ? AND mode = ?",
                                  (user_id, mode)) as cur:
            row = await cur.fetchone()
        if row is None:
            return
        try:
            info = json.loads(row[0] or "{}")
        except (TypeError, ValueError):
            info = {}
        if not isinstance(info, dict):
            info = {}
        for k, v in patch.items():
            if v is None:
                info.pop(k, None)
            else:
                info[k] = v
        await conn().execute("UPDATE api_keys SET info = ? WHERE user_id = ? AND mode = ?",
                             (json.dumps(info), user_id, mode))
        await conn().commit()


async def delete_api_keys(user_id: int, mode: str) -> None:
    await execute("DELETE FROM api_keys WHERE user_id = ? AND mode = ?", (user_id, mode))


# ---------------------------------------------------------------------- trades
_trade_cols: frozenset[str] | None = None


async def trade_columns() -> frozenset[str]:
    """Insertable trade columns, taken from the live schema (so additive migrations need no edit here)."""
    global _trade_cols
    if _trade_cols is None:
        async with conn().execute("PRAGMA table_info(trades)") as cur:
            _trade_cols = frozenset(r[1] for r in await cur.fetchall()) - {"id"}
    return _trade_cols


async def create_trade(**t: Any) -> int:
    bad = set(t) - await trade_columns()
    if bad:
        raise ValueError(f"Unknown trade fields: {sorted(bad)}")
    t.setdefault("opened_at", time.time())
    cols = ", ".join(t)
    marks = ", ".join("?" for _ in t)
    return await execute(f"INSERT INTO trades ({cols}) VALUES ({marks})", tuple(t.values()))  # guard: allow (whitelisted identifiers)


async def close_trade(trade_id: int, exit_price: float, pnl: float, pnl_pct: float, reason: str) -> bool:
    async with _lock:
        cur = await conn().execute(
            "UPDATE trades SET status = 'closed', exit_price = ?, pnl = ?, pnl_pct = ?, close_reason = ?, "
            "closed_at = ? WHERE id = ? AND status = 'open'",
            (exit_price, pnl, pnl_pct, reason, time.time(), trade_id),
        )
        await conn().commit()
        return cur.rowcount == 1


async def promote_trade(trade_id: int, *, entry: float, qty: float, order_id: str | None) -> bool:
    """Flip a freshly-sent order from 'pending' to 'open' with its real fill. Idempotent."""
    async with _lock:
        cur = await conn().execute(
            "UPDATE trades SET status = 'open', entry = ?, qty = ?, order_id = ? "
            "WHERE id = ? AND status = 'pending'",
            (entry, qty, order_id, trade_id),
        )
        await conn().commit()
        return cur.rowcount == 1


async def fail_trade(trade_id: int, reason: str = "failed") -> None:
    """Mark a pending order that never reached the exchange as failed (keeps the audit row)."""
    async with _lock:
        await conn().execute(
            "UPDATE trades SET status = 'failed', close_reason = ?, closed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (reason, time.time(), trade_id),
        )
        await conn().commit()


async def pending_trades(older_than: float = 0.0) -> list[dict]:
    """Pending orders (optionally only those opened before `older_than` epoch seconds)."""
    sql = "SELECT * FROM trades WHERE status = 'pending'"
    params: list[Any] = []
    if older_than:
        sql += " AND opened_at <= ?"
        params.append(older_than)
    return await fetchall(sql + " ORDER BY id", params)


async def update_trade(trade_id: int, **fields: Any) -> None:
    allowed = {"sl", "tp", "expires_at", "be_moved", "pyramided", "risk_usd"}
    if set(fields) - allowed:
        raise ValueError("bad trade fields")
    cols = ", ".join(f"{k} = ?" for k in fields)
    await execute(f"UPDATE trades SET {cols} WHERE id = ?", (*fields.values(), trade_id))  # guard: allow (whitelisted identifiers)


async def transition_ticket(order_id: int, user_id: int, expected: str, new_status: str) -> bool:
    async with _lock:
        cur = await conn().execute("UPDATE order_tickets SET status = ? WHERE id = ? AND user_id = ? AND status = ?",
                                   (new_status, order_id, user_id, expected))
        await conn().commit()
        return cur.rowcount == 1


async def child_trades(parent_id: int) -> list[dict]:
    return await fetchall("SELECT * FROM trades WHERE parent_id = ? ORDER BY id", (parent_id,))


async def get_trade(trade_id: int) -> dict | None:
    return await fetchone("SELECT * FROM trades WHERE id = ?", (trade_id,))


async def open_trades(user_id: int | None = None, mode: str | None = None) -> list[dict]:
    sql, params = "SELECT * FROM trades WHERE status = 'open'", []
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(user_id)
    if mode is not None:
        sql += " AND mode = ?"
        params.append(mode)
    return await fetchall(sql + " ORDER BY opened_at DESC", params)


async def trade_history(user_id: int, mode: str | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
    sql, params = "SELECT * FROM trades WHERE user_id = ? AND status = 'closed'", [user_id]
    if mode:
        sql += " AND mode = ?"
        params.append(mode)
    sql += " ORDER BY closed_at DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    return await fetchall(sql, params)


async def session_trades(session_id: int) -> list[dict]:
    return await fetchall("SELECT * FROM trades WHERE session_id = ? ORDER BY id", (session_id,))


async def user_stats(user_id: int, since: float = 0, mode: str | None = None) -> dict:
    sql = ("SELECT COUNT(*) AS n, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins, COALESCE(SUM(pnl), 0) AS pnl, "
           "COALESCE(MAX(pnl), 0) AS best FROM trades WHERE user_id = ? AND status = 'closed' AND closed_at >= ?")
    params: list[Any] = [user_id, since]
    if mode:
        sql += " AND mode = ?"
        params.append(mode)
    row = await fetchone(sql, params) or {}
    n = int(row.get("n") or 0)
    wins = int(row.get("wins") or 0)
    return {"trades": n, "wins": wins, "winrate": round(wins / n * 100, 1) if n else 0.0,
            "pnl": round(float(row.get("pnl") or 0), 2), "best": round(float(row.get("best") or 0), 2)}


async def daily_pnl(user_id: int, mode: str) -> float:
    since = time.time() - 86400
    row = await fetchone("SELECT COALESCE(SUM(pnl), 0) AS s FROM trades WHERE user_id = ? AND mode = ? "
                         "AND status = 'closed' AND closed_at >= ?", (user_id, mode, since))
    return float(row["s"]) if row else 0.0


# -------------------------------------------------------------------- sessions
async def create_session(user_id: int, mode: str, level: int, cycles: int, start_balance: float,
                         expiration: str) -> int:
    return await execute(
        "INSERT INTO sessions (user_id, mode, level, cycles, start_balance, expiration, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, mode, level, cycles, start_balance, expiration, time.time()),
    )


async def update_session(session_id: int, **fields: Any) -> None:
    allowed = {"status", "cycles_done", "wins", "losses", "pnl", "end_balance", "note", "finished_at"}
    if set(fields) - allowed:
        raise ValueError("bad session fields")
    cols = ", ".join(f"{k} = ?" for k in fields)
    await execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*fields.values(), session_id))  # guard: allow (whitelisted identifiers)


async def get_session(session_id: int) -> dict | None:
    return await fetchone("SELECT * FROM sessions WHERE id = ?", (session_id,))


async def running_session(user_id: int) -> dict | None:
    return await fetchone("SELECT * FROM sessions WHERE user_id = ? AND status = 'running' ORDER BY id DESC LIMIT 1",
                          (user_id,))


async def mark_stale_sessions() -> None:
    """Sessions left 'running' after a restart cannot be resumed."""
    await execute("UPDATE sessions SET status = 'stopped', note = 'restart', finished_at = ? WHERE status = 'running'",
                  (time.time(),))


# ----------------------------------------------------------------- copytrading
async def follow(follower_id: int, leader_id: int) -> None:
    await execute("INSERT OR IGNORE INTO copy_follows (follower_id, leader_id, created_at) VALUES (?, ?, ?)",
                  (follower_id, leader_id, time.time()))


async def unfollow(follower_id: int, leader_id: int) -> None:
    await execute("DELETE FROM copy_follows WHERE follower_id = ? AND leader_id = ?", (follower_id, leader_id))


async def followers_of(leader_id: int) -> list[int]:
    rows = await fetchall("SELECT follower_id FROM copy_follows WHERE leader_id = ?", (leader_id,))
    return [r["follower_id"] for r in rows]


async def following(follower_id: int) -> list[int]:
    rows = await fetchall("SELECT leader_id FROM copy_follows WHERE follower_id = ?", (follower_id,))
    return [r["leader_id"] for r in rows]


async def leaderboard(since: float, search: str = "", limit: int = 20) -> list[dict]:
    """Public profiles ranked by realised PnL in the period (all numbers come from the trades table)."""
    sql = (
        "SELECT u.id, COALESCE(u.nickname, u.username, u.first_name, 'trader') AS name, u.is_system, u.level, "
        "COUNT(t.id) AS trades, SUM(CASE WHEN t.pnl > 0 THEN 1 ELSE 0 END) AS wins, "
        "COALESCE(SUM(t.pnl), 0) AS pnl, COALESCE(MAX(t.pnl), 0) AS best, "
        "(SELECT COUNT(*) FROM copy_follows f WHERE f.leader_id = u.id) AS followers "
        "FROM users u LEFT JOIN trades t ON t.user_id = u.id AND t.status = 'closed' AND t.closed_at >= ? "
        "AND t.source != 'copy' WHERE u.public_profile = 1"
    )
    params: list[Any] = [since]
    if search:
        sql += " AND (LOWER(COALESCE(u.nickname, u.username, u.first_name, '')) LIKE ?)"
        params.append(f"%{search.lower()}%")
    sql += " GROUP BY u.id ORDER BY (COUNT(t.id) > 0) DESC, pnl DESC, trades DESC LIMIT ?"
    params.append(limit)
    rows = await fetchall(sql, params)
    for r in rows:
        n = int(r["trades"] or 0)
        r["winrate"] = round((r["wins"] or 0) / n * 100, 1) if n else 0.0
        r["pnl"] = round(float(r["pnl"] or 0), 2)
        r["best"] = round(float(r["best"] or 0), 2)
    return rows


async def trader_profile(user_id: int, since: int, recent: int = 12) -> dict | None:
    """Public trader card: stats, cumulative PnL by day and the latest closed trades, all from `trades`."""
    u = await fetchone(
        "SELECT id, COALESCE(nickname, username, first_name, 'trader') AS name, is_system, level, created_at "
        "FROM users WHERE id = ? AND public_profile = 1", (user_id,))
    if not u:
        return None
    where = "user_id = ? AND status = 'closed' AND closed_at >= ? AND source != 'copy'"
    st = await fetchone(
        "SELECT COUNT(*) AS trades, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins, "
        f"COALESCE(SUM(pnl), 0) AS pnl, COALESCE(MAX(pnl), 0) AS best, COALESCE(MIN(pnl), 0) AS worst FROM trades WHERE {where}",
        (user_id, since))
    days = await fetchall(
        "SELECT CAST(closed_at / 86400 AS INTEGER) AS day, SUM(pnl) AS pnl, COUNT(*) AS n "
        f"FROM trades WHERE {where} GROUP BY day ORDER BY day", (user_id, since))
    last = await fetchall(
        "SELECT pair, side, leverage, pnl, pnl_pct, close_reason, opened_at, closed_at "
        f"FROM trades WHERE {where} ORDER BY closed_at DESC LIMIT ?", (user_id, since, recent))
    followers = await fetchone("SELECT COUNT(*) AS n FROM copy_follows WHERE leader_id = ?", (user_id,))
    n = int(st["trades"] or 0)
    curve, run = [], 0
    for d in days:
        run += d["pnl"] or 0
        curve.append({"day": d["day"] * 86400, "pnl": round(d["pnl"] or 0, 2), "cum": round(run, 2), "n": d["n"]})
    return {
        **u, "trades": n, "wins": int(st["wins"] or 0),
        "winrate": round((st["wins"] or 0) / n * 100, 1) if n else 0,
        "pnl": round(st["pnl"] or 0, 2), "best": round(st["best"] or 0, 2), "worst": round(st["worst"] or 0, 2),
        "followers": int(followers["n"] if followers else 0), "curve": curve, "recent": last,
    }


# --------------------------------------------------------------- notifications
async def add_notification(user_id: int, text: str, kind: str = "info") -> None:
    await execute("INSERT INTO notifications (user_id, kind, text, created_at) VALUES (?, ?, ?, ?)",
                  (user_id, kind, text, time.time()))


async def list_notifications(user_id: int, limit: int = 50) -> list[dict]:
    return await fetchall("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit))


async def mark_notifications_read(user_id: int) -> None:
    await execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user_id,))


async def unread_count(user_id: int) -> int:
    row = await fetchone("SELECT COUNT(*) AS n FROM notifications WHERE user_id = ? AND is_read = 0", (user_id,))
    return int(row["n"]) if row else 0


# --------------------------------------------------------------------- support
async def add_support_message(user_id: int, sender: str, text: str, category: str | None = None) -> int:
    return await execute("INSERT INTO support_messages (user_id, sender, category, text, created_at) "
                         "VALUES (?, ?, ?, ?, ?)", (user_id, sender, category, text, time.time()))


async def support_thread(user_id: int, limit: int = 100) -> list[dict]:
    rows = await fetchall("SELECT * FROM support_messages WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                          (user_id, limit))
    return list(reversed(rows))


# -------------------------------------------------------------------- payments
async def record_payment(user_id: int, package: str, stars: int, mints: int, charge_id: str) -> bool:
    try:
        await execute("INSERT INTO payments (user_id, package, stars, mints, charge_id, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?)", (user_id, package, stars, mints, charge_id, time.time()))
        return True
    except aiosqlite.IntegrityError:
        return False


# ------------------------------------------------------------------- app state
async def get_state(key: str, default: str | None = None) -> str | None:
    row = await fetchone("SELECT value FROM app_state WHERE key = ?", (key,))
    return row["value"] if row else default


async def set_state(key: str, value: str) -> None:
    await execute("INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                  (key, value, time.time()))


async def trading_halted() -> str | None:
    """Reason text when the operator halted all new trading, else None (env TRADING_HALTED wins)."""
    if config.TRADING_HALTED:
        return "остановлено оператором (TRADING_HALTED)"
    raw = await get_state("trading_halted")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return "остановлено оператором"
    return (data.get("reason") or "остановлено оператором") if data.get("on") else None


async def set_trading_halted(on: bool, reason: str = "", by: int | None = None) -> None:
    await set_state("trading_halted", json.dumps({"on": bool(on), "reason": reason, "by": by, "at": time.time()}))
    await audit(by, "admin.halt" if on else "admin.resume", {"reason": reason})


# ------------------------------------------------------------------- audit log
async def audit(user_id: int | None, action: str, payload: dict | None = None, ip: str | None = None) -> None:
    """Append-only record of actions that move money or change risk (never store secrets here)."""
    try:
        await execute("INSERT INTO audit_log (user_id, action, payload, ip, created_at) VALUES (?, ?, ?, ?, ?)",
                      (user_id, action, json.dumps(payload or {}, ensure_ascii=False, default=str)[:4000], ip,
                       time.time()))
    except Exception:  # noqa: BLE001 - auditing must never break the action itself
        log.exception("audit write failed: %s", action)


async def audit_tail(user_id: int | None = None, limit: int = 50) -> list[dict]:
    if user_id is None:
        return await fetchall("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
    return await fetchall("SELECT * FROM audit_log WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit))


async def find_key_owner(mode: str, uid: str) -> int | None:
    """Telegram user that already has this Bybit UID connected in this mode (if any)."""
    if not uid:
        return None
    row = await fetchone("SELECT user_id FROM api_keys WHERE mode = ? AND CAST(json_extract(info, '$.uid') AS TEXT) = ? LIMIT 1",
                         (mode, str(uid)))
    return int(row["user_id"]) if row else None

