"""SQLite storage: schema, Fernet encryption of exchange API keys, CRUD helpers.

A single shared aiosqlite connection is used by the bot, the web API and the
background workers (they all run in one asyncio loop, see run.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Iterable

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


async def init_db() -> None:
    global _conn
    Path(config.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    _conn = await aiosqlite.connect(config.DATABASE_PATH)
    _conn.row_factory = aiosqlite.Row
    await _conn.execute("PRAGMA journal_mode=WAL")
    await _conn.execute("PRAGMA foreign_keys=ON")
    await _conn.executescript(SCHEMA)
    await _conn.commit()
    await _migrate()
    fernet()  # fail fast on a bad key
    now = time.time()
    for uid, name, level in SYSTEM_STRATEGIES:
        await _conn.execute(
            "INSERT OR IGNORE INTO users (id, nickname, first_name, level, is_system, public_profile, "
            "demo_balance, mints, created_at) VALUES (?, ?, ?, ?, 1, 1, ?, 0, ?)",
            (uid, name, name, level, config.DEMO_START_BALANCE, now),
        )
    await _conn.commit()
    log.info("Database ready at %s", config.DATABASE_PATH)


async def _migrate() -> None:
    """Idempotent, additive migrations for a DB created before a column existed.

    CREATE TABLE IF NOT EXISTS never adds a column to an existing table, so new
    columns are applied here. Safe to run on every start.
    """
    async with conn().execute("PRAGMA table_info(trades)") as cur:
        cols = {r["name"] for r in await cur.fetchall()}
    if "order_link_id" not in cols:
        await conn().execute("ALTER TABLE trades ADD COLUMN order_link_id TEXT")
    await conn().execute("CREATE INDEX IF NOT EXISTS ix_trades_link ON trades(order_link_id)")
    await conn().commit()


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
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    await execute(f"UPDATE users SET {cols} WHERE id = ?", (*fields.values(), user_id))


async def update_settings(user_id: int, **values: Any) -> dict:
    user = await get_user(user_id)
    settings = dict(user["settings"]) if user else {}
    settings.update(values)
    await execute("UPDATE users SET settings = ? WHERE id = ?", (json.dumps(settings), user_id))
    return settings


async def set_real_balance(user_id: int, mode: str, balance: float) -> None:
    user = await get_user(user_id)
    if not user:
        return
    cache = dict(user["real_balance"])
    cache[mode] = round(float(balance), 4)
    await execute("UPDATE users SET real_balance = ? WHERE id = ?", (json.dumps(cache), user_id))


async def adjust_demo_balance(user_id: int, delta: float) -> float:
    async with _lock:
        await conn().execute("UPDATE users SET demo_balance = MAX(0, demo_balance + ?) WHERE id = ?",
                             (delta, user_id))
        await conn().commit()
    row = await fetchone("SELECT demo_balance FROM users WHERE id = ?", (user_id,))
    return float(row["demo_balance"]) if row else 0.0


async def count_users() -> int:
    row = await fetchone("SELECT COUNT(*) AS n FROM users WHERE is_system = 0")
    return int(row["n"]) if row else 0


async def count_referrals(user_id: int) -> int:
    row = await fetchone("SELECT COUNT(*) AS n FROM users WHERE ref_by = ?", (user_id,))
    return int(row["n"]) if row else 0


# ----------------------------------------------------------------------- mints
async def add_mints(user_id: int, delta: int, reason: str) -> int:
    async with _lock:
        await conn().execute("UPDATE users SET mints = MAX(0, mints + ?) WHERE id = ?", (delta, user_id))
        await conn().execute("INSERT INTO mint_ledger (user_id, delta, reason, created_at) VALUES (?, ?, ?, ?)",
                             (user_id, delta, reason, time.time()))
        await conn().commit()
    row = await fetchone("SELECT mints FROM users WHERE id = ?", (user_id,))
    return int(row["mints"]) if row else 0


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


async def delete_api_keys(user_id: int, mode: str) -> None:
    await execute("DELETE FROM api_keys WHERE user_id = ? AND mode = ?", (user_id, mode))


# ---------------------------------------------------------------------- trades
async def create_trade(**t: Any) -> int:
    t.setdefault("opened_at", time.time())
    cols = ", ".join(t)
    marks = ", ".join("?" for _ in t)
    return await execute(f"INSERT INTO trades ({cols}) VALUES ({marks})", tuple(t.values()))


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
    allowed = {"sl", "be_moved", "pyramided"}
    if set(fields) - allowed:
        raise ValueError("bad trade fields")
    cols = ", ".join(f"{k} = ?" for k in fields)
    await execute(f"UPDATE trades SET {cols} WHERE id = ?", (*fields.values(), trade_id))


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
    await execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*fields.values(), session_id))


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
    sql += " GROUP BY u.id ORDER BY pnl DESC, trades DESC LIMIT ?"
    params.append(limit)
    rows = await fetchall(sql, params)
    for r in rows:
        n = int(r["trades"] or 0)
        r["winrate"] = round((r["wins"] or 0) / n * 100, 1) if n else 0.0
        r["pnl"] = round(float(r["pnl"] or 0), 2)
        r["best"] = round(float(r["best"] or 0), 2)
    return rows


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
