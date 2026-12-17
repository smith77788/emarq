"""SQLite storage shared by the bot and the OAuth callback app (aiosqlite).

Tables:
  leads        — one row per Telegram user, holds encrypted Binodex tokens.
  oauth_state  — short-lived CSRF/link state mapping a callback back to a lead.
"""
from __future__ import annotations

import logging
import re
import secrets
import time
from pathlib import Path
from typing import Any

import aiosqlite

from bot.config import settings

logger = logging.getLogger(__name__)

_STATE_TTL_S = 15 * 60  # authorize link valid for 15 minutes

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    tg_id                 INTEGER PRIMARY KEY,
    binodex_user_id       INTEGER,
    email                 TEXT,
    status                TEXT NOT NULL DEFAULT 'new',
    access_token_enc      TEXT,
    refresh_token_enc     TEXT,
    token_expires_at      INTEGER,
    tokens                INTEGER NOT NULL DEFAULT 0,
    welcome_granted       INTEGER NOT NULL DEFAULT 0,
    win_streak            INTEGER NOT NULL DEFAULT 0,
    ref_by                INTEGER,
    ref_rewarded          INTEGER NOT NULL DEFAULT 0,
    root_message_id       INTEGER,
    src                   TEXT,
    country               TEXT,
    created_at            INTEGER NOT NULL,
    updated_at            INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_state (
    state       TEXT PRIMARY KEY,
    tg_id       INTEGER NOT NULL,
    purpose     TEXT NOT NULL DEFAULT 'oauth',
    created_at  INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL,
    used_at     INTEGER
);
CREATE TABLE IF NOT EXISTS postbacks (
    txid        TEXT PRIMARY KEY,        -- affiliate transaction id → dedup
    tg_id       INTEGER,
    usd         REAL,
    event       TEXT,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_postbacks_tg ON postbacks(tg_id, created_at);
CREATE TABLE IF NOT EXISTS result_push_fired (
    bucket      TEXT NOT NULL,          -- таймзона лида (IANA), напр. America/Los_Angeles
    day         TEXT NOT NULL,          -- local-дата бакета YYYY-MM-DD
    slot        INTEGER NOT NULL,       -- 0 утро / 1 вечер
    fired_at    INTEGER NOT NULL,
    PRIMARY KEY (bucket, day, slot)
);
CREATE TABLE IF NOT EXISTS funnel_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id       INTEGER NOT NULL,       -- лид
    step        TEXT NOT NULL,          -- подшаг воронки A1..D4
    ts          INTEGER NOT NULL        -- когда вошёл в шаг (для аналитики «где залипают»)
);
CREATE INDEX IF NOT EXISTS idx_funnel_events_step ON funnel_events(step, ts);
CREATE TABLE IF NOT EXISTS lead_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id       INTEGER NOT NULL,       -- лид
    kind        TEXT NOT NULL,          -- cb (кнопка) / cmd (команда) / msg (сообщение)
    action      TEXT NOT NULL,          -- callback_data / '/start payload' / тип сообщения (без содержимого)
    ts          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lead_actions_lead ON lead_actions(tg_id, ts);
CREATE INDEX IF NOT EXISTS idx_lead_actions_ts ON lead_actions(ts);
CREATE TABLE IF NOT EXISTS warmup (
    tg_id       INTEGER PRIMARY KEY,    -- лид (разминка ДО регистрации, bot/warmup.py)
    level_done  INTEGER NOT NULL DEFAULT 0,   -- сколько уровней пройдено (0..5)
    balance     REAL NOT NULL DEFAULT 500,    -- виртуальный баланс разминки
    mints       INTEGER NOT NULL DEFAULT 0,   -- Минты «в копилке» (выдаются при реге)
    pin_mid     INTEGER,                      -- message_id закреплённого прогресса
    updated_at  INTEGER NOT NULL
);
"""

# Порядок подшагов воронки — для монотонного продвижения (не регрессируем назад).
FUNNEL_ORDER: tuple[str, ...] = (
    "A1", "W0", "W1", "W2", "W3", "W4", "W5",  # W = разминка до реги (bot/warmup.py)
    "A2", "A3", "B1", "B2", "B3", "B4", "B5", "B6", "C1", "C2",
    "D0",   # задепал, но копилка < порога разлока ($20 номинал) → бот не стартует (ШЕФ 23.11)
    "D1", "D2", "D3", "D4",
)


def _db_file() -> str:
    p = Path(settings.db_path)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent.parent.parent / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)


async def init_db() -> None:
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA)
        # Migrations: add columns to pre-existing leads tables (ignore if present).
        for stmt in (
            "ALTER TABLE leads ADD COLUMN email TEXT",
            "ALTER TABLE lead_actions ADD COLUMN detail TEXT",  # текст сообщения лида (только админ /journey)
            "ALTER TABLE leads ADD COLUMN tokens INTEGER NOT NULL DEFAULT 250",
            "ALTER TABLE leads ADD COLUMN ref_by INTEGER",
            "ALTER TABLE leads ADD COLUMN root_message_id INTEGER",
            "ALTER TABLE leads ADD COLUMN ref_rewarded INTEGER NOT NULL DEFAULT 0",
            # Existing leads predate the welcome bonus → mark them granted (DEFAULT 1)
            # so the migration never double-credits them. New leads INSERT an explicit 0.
            "ALTER TABLE leads ADD COLUMN welcome_granted INTEGER NOT NULL DEFAULT 1",
            # FTD gift (+100 за первый депозит). Existing leads → DEFAULT 1, чтобы не
            # выдать задним числом тем, кто уже депал. New leads INSERT an explicit 0.
            "ALTER TABLE leads ADD COLUMN ftd_gift_granted INTEGER NOT NULL DEFAULT 1",
            # Отложенный подарок-popup: постбэк (депозит/FTD/реф) кладёт сюда текст,
            # он выскакивает alert'ом при первом же callback лида (Telegram не даёт
            # форсить popup вне нажатия кнопки). NULL = нечего показывать.
            "ALTER TABLE leads ADD COLUMN pending_popup TEXT",
            "ALTER TABLE leads ADD COLUMN win_streak INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN mode TEXT NOT NULL DEFAULT 'demo'",
            "ALTER TABLE leads ADD COLUMN strategy TEXT NOT NULL DEFAULT 'newbie'",
            "ALTER TABLE leads ADD COLUMN expiration INTEGER",
            "ALTER TABLE leads ADD COLUMN autotrade_mode TEXT NOT NULL DEFAULT 'auto'",
            "ALTER TABLE leads ADD COLUMN lang TEXT NOT NULL DEFAULT 'ru'",
            "ALTER TABLE leads ADD COLUMN src TEXT",
            "ALTER TABLE leads ADD COLUMN country TEXT",
            # Разлок реала (как phantom access_lock): липкий флаг + копилка депов,
            # пришедших пока замок закрыт. Детект по СУММЕ депа с поправкой на комиссию
            # (деп $20 после комиссии ≈ $17), НЕ по текущему балансу.
            "ALTER TABLE leads ADD COLUMN live_unlocked INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN pending_live_deposit REAL NOT NULL DEFAULT 0",
            "ALTER TABLE oauth_state ADD COLUMN purpose TEXT NOT NULL DEFAULT 'oauth'",
            # Воронка: текущий подшаг лида + когда вошёл + индекс прогрев-цепочки + имя.
            "ALTER TABLE leads ADD COLUMN funnel_step TEXT",
            "ALTER TABLE leads ADD COLUMN step_since INTEGER",
            "ALTER TABLE leads ADD COLUMN warm_idx INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN first_name TEXT",
            # Калибровка: сколько ДЕМО-сессий лид довёл до конца (1→33% … 4+→потолок).
            "ALTER TABLE leads ADD COLUMN demo_sessions INTEGER NOT NULL DEFAULT 0",
            # Когда ушёл последний прогрев-пуш (анти-пачка: минимальный интервал между пушами).
            "ALTER TABLE leads ADD COLUMN warm_last_at INTEGER NOT NULL DEFAULT 0",
            # Колесо Фортуны: когда лид крутил в последний раз (кулдаун между спинами).
            "ALTER TABLE leads ADD COLUMN wheel_last_at INTEGER NOT NULL DEFAULT 0",
            # Пуш «Фортуна снова открыта»: = wheel_last_at, о котором уже уведомили (1 пуш на заряд).
            "ALTER TABLE leads ADD COLUMN wheel_notified_at INTEGER NOT NULL DEFAULT 0",
            # Разовый анонс «появилось Колесо Фортуны»: когда ушёл (0 = ещё нет, -1 = в процессе).
            "ALTER TABLE leads ADD COLUMN wheel_announced_at INTEGER NOT NULL DEFAULT 0",
            # Калибровка-ПУШ (ШЕФ 21.11): ушла не сразу, а через 7 мин тишины после демо-результата.
            # 0 = не запланирован; >0 = UTC-epoch, когда слать.
            "ALTER TABLE leads ADD COLUMN calib_due_at INTEGER NOT NULL DEFAULT 0",
            # Пуш-цепочка «зависания» (ШЕФ 23.11): stake / low / broke — см. stuck_push.py
            "ALTER TABLE leads ADD COLUMN stuck_kind TEXT",
            "ALTER TABLE leads ADD COLUMN stuck_since INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN stuck_idx INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN stuck_last_at INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN stuck_bal REAL",
            # Перезапуск на новую версию бота (ШЕФ 23.11): 0 = в очереди не был, >0 = ушло (epoch),
            # -1 = навсегда не доставить (заблочил/удалён). relaunch_q = 1 → стоит в очереди.
            "ALTER TABLE leads ADD COLUMN relaunch_q INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN relaunch_at INTEGER NOT NULL DEFAULT 0",
            # Пуши задепавшим (ШЕФ 23.11, dep_push.py): 3 дня тишины → 1 пуш/день ×3.
            # dep_idx = сколько ушло в текущем цикле тишины, dep_last_push = epoch последнего.
            "ALTER TABLE leads ADD COLUMN dep_idx INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN dep_last_push INTEGER NOT NULL DEFAULT 0",
            # «Минты тают» (stuck mintslow): когда ушёл последний такой пуш — не чаще 1/сутки
            "ALTER TABLE leads ADD COLUMN mints_low_at INTEGER NOT NULL DEFAULT 0",
            # «Лео-фидбек» (ШЕФ 25.11, silent_push.py): 24ч+1мин тишины и ни разу не писал боту →
            # 3 сообщения разово. 0 = не слали, >0 = epoch отправки, -1 = недоставляем.
            "ALTER TABLE leads ADD COLUMN silent_push_at INTEGER NOT NULL DEFAULT 0",
            # Диспетчер пушей (ШЕФ 26.11, push_dispatch.py): last_push_at — epoch ЛЮБОГО
            # последнего пуша лиду (зазор 4ч для основы); base_* — ротация основы;
            # chan_push_n — сколько пушей «подпишись на канал» ушло; wheel_mint_flag —
            # колесо уже пушнули на этом эпизоде Минтов ('low'/'zero'); chan_bonus_at — +25 за канал.
            "ALTER TABLE leads ADD COLUMN last_push_at INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN base_last TEXT",
            "ALTER TABLE leads ADD COLUMN base_day TEXT",
            "ALTER TABLE leads ADD COLUMN base_results INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN chan_push_n INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN wheel_mint_flag TEXT",
            "ALTER TABLE leads ADD COLUMN chan_bonus_at INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE leads ADD COLUMN promo_n INTEGER NOT NULL DEFAULT 0",   # промо основы (base_push_texts)
            # 1 = язык выбран вручную/менеджером → /start не синкает его с языком ТГ.
            "ALTER TABLE leads ADD COLUMN lang_locked INTEGER NOT NULL DEFAULT 0",
            "CREATE TABLE IF NOT EXISTS push_log (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "tg_id INTEGER NOT NULL, kind TEXT NOT NULL, ts INTEGER NOT NULL)",
            "CREATE INDEX IF NOT EXISTS ix_push_log_tg ON push_log (tg_id, ts)",
        ):
            try:
                await db.execute(stmt)
            except aiosqlite.OperationalError:
                pass
        await db.commit()
    logger.info("db ready at %s", _db_file())


_ENSURE_LEAD_SQL = (
    "INSERT INTO leads (tg_id, tokens, welcome_granted, ftd_gift_granted, "
    "lang, created_at, updated_at) VALUES (?, 0, 0, 0, ?, ?, ?) "
    "ON CONFLICT(tg_id) DO NOTHING"
)


async def ensure_lead(tg_id: int, lang: str | None = None) -> None:
    """Создать запись лида при первом контакте. Язык ставим ТУТ, из TG-локали лида
    (СНГ→ru, остальной мир→свой/en), чтобы мир не залипал на русском дефолте колонки.
    ON CONFLICT DO NOTHING — у вернувшегося лида его выбранный язык не трогаем."""
    now = int(time.time())
    lang = lang or "en"
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(_ENSURE_LEAD_SQL, (tg_id, lang, now, now))
        await db.commit()


async def is_live_unlocked(tg_id: int) -> bool:
    """Разлочен ли реал (липкий флаг, ставится депозитом — не падает при просадке)."""
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT live_unlocked FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return bool(row and row["live_unlocked"])


async def unlock_live_on_deposit(tg_id: int, amount: float, detect_usd: float) -> bool:
    """Депозит пришёл → копим в pending_live_deposit; копилка ≥ detect → разлок (как
    phantom on_deposit). Детект с поправкой на комиссию ($20-деп доходит ~$17). Два
    мелких депа подряд суммируются и тоже разлочат. Возвращает True, если ИМЕННО этот
    деп открыл замок (чтобы уведомить лида один раз). Идемпотентно: уже открыт → False.
    """
    if amount <= 0:
        return False
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT COALESCE(live_unlocked,0) AS u, COALESCE(pending_live_deposit,0) AS p "
            "FROM leads WHERE tg_id = ?", (tg_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return False
        if row["u"]:
            return False  # уже разлочен — редеп замок не трогает
        pending = float(row["p"]) + float(amount)
        if pending >= detect_usd:
            cur2 = await db.execute(
                "UPDATE leads SET live_unlocked = 1, pending_live_deposit = ?, updated_at = ? "
                "WHERE tg_id = ? AND COALESCE(live_unlocked,0) = 0",
                (pending, now, tg_id),
            )
            await db.commit()
            unlocked = (cur2.rowcount or 0) > 0
            if unlocked:
                logger.info("live UNLOCK tg=%s pending=$%.2f >= $%.2f", tg_id, pending, detect_usd)
            return unlocked
        await db.execute(
            "UPDATE leads SET pending_live_deposit = ?, updated_at = ? WHERE tg_id = ?",
            (pending, now, tg_id),
        )
        await db.commit()
    logger.info("live still locked tg=%s pending=$%.2f < $%.2f", tg_id, pending, detect_usd)
    return False


async def grant_welcome(tg_id: int, amount: int) -> int | None:
    """Credit the one-time welcome Mints the first time we meet a lead.

    Idempotent via the ``welcome_granted`` guard — a lead can be granted only
    once, no matter how many times /start fires. Returns the new balance when
    the bonus was actually credited, else None (already granted / no row).
    """
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET tokens = tokens + ?, welcome_granted = 1, updated_at = ? "
            "WHERE tg_id = ? AND welcome_granted = 0",
            (int(amount), now, tg_id),
        )
        await db.commit()
        if cur.rowcount == 0:
            return None
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (tg_id,)) as c2:
            row = await c2.fetchone()
    return int(row["tokens"]) if row else None


async def grant_ftd_gift(tg_id: int, amount: int) -> int | None:
    """Credit the one-time FTD gift (+100 Mints) on a lead's FIRST deposit.

    Idempotent via the ``ftd_gift_granted`` guard — paid exactly once, no matter
    how many deposit postbacks arrive (ftd + deposit for the same first payment).
    Returns the new balance when the gift was actually credited, else None.
    """
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET tokens = tokens + ?, ftd_gift_granted = 1, updated_at = ? "
            "WHERE tg_id = ? AND ftd_gift_granted = 0",
            (int(amount), now, tg_id),
        )
        await db.commit()
        if cur.rowcount == 0:
            return None
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (tg_id,)) as c2:
            row = await c2.fetchone()
    return int(row["tokens"]) if row else None


async def create_oauth_state(tg_id: int, purpose: str = "oauth",
                             ttl_s: int | None = None) -> str:
    """One-time state bound to a purpose ('oauth' | 'deposit' | 'withdraw' |
    'wd_nonce'), so a state issued for one flow can't be consumed by another.
    ``ttl_s`` overrides the default lifetime (short for the withdraw nonce)."""
    await ensure_lead(tg_id)
    state = secrets.token_urlsafe(16)
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "INSERT INTO oauth_state (state, tg_id, purpose, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (state, tg_id, purpose, now, now + (ttl_s or _STATE_TTL_S)),
        )
        await db.commit()
    return state


async def take_oauth_state(state: str, purpose: str = "oauth") -> int | None:
    """tg_id for a valid, unused, unexpired state OF THIS PURPOSE; mark it used."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id, expires_at, used_at FROM oauth_state WHERE state = ? AND purpose = ?",
            (state, purpose),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        tg_id, expires_at, used_at = row
        if used_at is not None or now > expires_at:
            return None
        await db.execute("UPDATE oauth_state SET used_at = ? WHERE state = ?", (now, state))
        await db.commit()
        return int(tg_id)


async def state_owner(state: str, purpose: str) -> int | None:
    """tg_id of a state of this purpose EVEN IF EXPIRED — only to route an old chat
    button to the initData re-issue page; never grants access by itself."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id FROM oauth_state WHERE state = ? AND purpose = ?", (state, purpose),
        ) as cur:
            row = await cur.fetchone()
    return int(row[0]) if row else None


async def peek_oauth_state(state: str, purpose: str = "deposit") -> int | None:
    """tg_id for a valid, unexpired state OF THIS PURPOSE, WITHOUT consuming it.

    Used by the deposit widget page: one state backs both the page load and the
    repeated /api/widget-session calls the pay-SDK makes while it's open, so it
    must stay reusable within its TTL (unlike the single-use OAuth callback).
    Purpose-scoped so a deposit state can never be replayed into /oauth/callback.
    """
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id, expires_at FROM oauth_state WHERE state = ? AND purpose = ?",
            (state, purpose),
        ) as cur:
            row = await cur.fetchone()
    if row is None or now > row[1]:
        return None
    return int(row[0])


async def save_tokens(
    tg_id: int,
    access_token_enc: str,
    refresh_token_enc: str,
    token_expires_at: int | None,
    binodex_user_id: int | None,
    email: str | None = None,
    *,
    create_if_missing_lang: str | None = None,
) -> None:
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        if create_if_missing_lang is not None:
            # An admitted fresh WebView may not have run /start. In the same
            # transaction as the token write, create its row without replacing one.
            await db.execute(_ENSURE_LEAD_SQL, (tg_id, create_if_missing_lang, now, now))
        await db.execute(
            "UPDATE leads SET access_token_enc=?, refresh_token_enc=?, token_expires_at=?, "
            "binodex_user_id=COALESCE(?, binodex_user_id), email=COALESCE(?, email), "
            "status='connected', updated_at=? WHERE tg_id=?",
            (access_token_enc, refresh_token_enc, token_expires_at, binodex_user_id, email, now, tg_id),
        )
        await db.commit()
    # Регистрация завершена (binodex_user_id пришёл — не рефреш токена) → воронка B1,
    # прогрев участка A останавливается.
    if binodex_user_id is not None:
        await set_funnel_step(tg_id, "B1")


async def spend_tokens(tg_id: int, n: int) -> int:
    """Deduct ``n`` product tokens from a lead (floored at 0); return the new balance."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET tokens = MAX(0, tokens - ?), updated_at = ? WHERE tg_id = ?",
            (max(0, int(n)), int(time.time()), tg_id),
        )
        await db.commit()
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return int(row["tokens"]) if row else 0


async def add_tokens(tg_id: int, n: int) -> int:
    """Credit ``n`` product tokens to a lead; return the new balance."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET tokens = tokens + ?, updated_at = ? WHERE tg_id = ?",
            (max(0, int(n)), int(time.time()), tg_id),
        )
        await db.commit()
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return int(row["tokens"]) if row else 0


async def minti_met(tg_id: int, *, mark: bool = False) -> bool:
    """Лид уже знаком с Минти? Знакомство = Минти показался ему в мини-апке (рега / Фортуна /
    депозит / вывод) — пишем маркер 'minti:met' в lead_actions; крутил Фортуну раньше маркера —
    тоже знаком. mark=True — после ответа отметить знакомство (вызывать там, где Минти показан)."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT 1 FROM lead_actions WHERE tg_id=? AND action='minti:met' LIMIT 1", (tg_id,)
        ) as cur:
            met = await cur.fetchone() is not None
        if not met:
            async with db.execute("SELECT wheel_last_at FROM leads WHERE tg_id=?", (tg_id,)) as cur:
                row = await cur.fetchone()
            met = bool(row and row[0])
        if mark and not met:
            await db.execute("INSERT INTO lead_actions (tg_id, kind, action, ts) VALUES (?, 'app', 'minti:met', ?)",
                             (tg_id, int(time.time())))
            await db.commit()
    return met


async def get_wheel_last_at(tg_id: int) -> int:
    """Когда лид крутил Колесо Фортуны в последний раз (0 = ни разу)."""
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT wheel_last_at FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return int(row["wheel_last_at"]) if row and row["wheel_last_at"] else 0


async def set_wheel_last_at(tg_id: int, ts: int) -> None:
    """Зафиксировать время спина — старт кулдауна Колеса Фортуны."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET wheel_last_at = ?, updated_at = ? WHERE tg_id = ?",
            (int(ts), int(time.time()), tg_id),
        )
        await db.commit()


async def claim_wheel_spin(tg_id: int, cooldown_sec: int) -> bool:
    """Атомарно «застолбить» спин ДО ролла/анимации (анти-TOCTOU/анти-фарм).

    Кулдаун-гейт и выставление времени — ОДНИМ conditional UPDATE: претендент
    проходит только если прошлый спин был раньше чем (now - cooldown). Параллельные
    тапы в окне анимации (6–8с) все, кроме первого, получат rowcount=0 → крутить
    нельзя → минты не начисляются дважды. Возвращает True, если спин застолблён.
    """
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET wheel_last_at = ?, updated_at = ? "
            "WHERE tg_id = ? AND COALESCE(wheel_last_at, 0) <= ?",
            (now, now, tg_id, now - int(cooldown_sec)),
        )
        await db.commit()
        return (cur.rowcount or 0) > 0


async def leads_wheel_recharged(cooldown_sec: int, limit: int = 300) -> list[tuple]:
    """Лиды, у которых колесо ДОЗАРЯДИЛОСЬ и о ЭТОМ заряде ещё не пушили.

    Только те, кто уже крутил (wheel_last_at>0). Возвращает (tg_id, lang, country, wheel_last_at).
    """
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id, lang, country, wheel_last_at FROM leads "
            "WHERE wheel_last_at > 0 AND wheel_last_at <= ? AND access_token_enc IS NOT NULL "
            "AND COALESCE(wheel_notified_at, 0) <> wheel_last_at "
            # ШЕФ 24.11: депозиторам при пользовании — ничего; фейки/заблочившие — не шлём
            "AND COALESCE(live_unlocked,0)=0 AND COALESCE(pending_live_deposit,0)=0 "
            "AND COALESCE(status,'') <> 'bot' AND COALESCE(relaunch_at,0) <> -1 "
            "ORDER BY wheel_last_at LIMIT ?",
            (now - int(cooldown_sec), int(limit)),
        ) as cur:
            return [tuple(r) for r in await cur.fetchall()]


async def claim_wheel_push(tg_id: int, last_at: int) -> bool:
    """Атомарно застолбить пуш о КОНКРЕТНОМ заряде (wheel_last_at=last_at). Повторный
    тик/рестарт/второй процесс получат rowcount=0 → один пуш на заряд, без дублей."""
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET wheel_notified_at = ? WHERE tg_id = ? AND wheel_last_at = ? "
            "AND COALESCE(wheel_notified_at, 0) <> ?",
            (int(last_at), tg_id, int(last_at), int(last_at)),
        )
        await db.commit()
        return (cur.rowcount or 0) > 0


async def relaunch_due(limit: int = 200) -> list[tuple]:
    """Очередь перезапуска: (tg_id, lang, country), свежие лиды первыми. Перед отправкой каждого
    ещё раз проверяется, что он не зарегистрирован и не видел разминку (мог прийти сам)."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id, lang, country FROM leads WHERE relaunch_q = 1 AND relaunch_at = 0 "
            "ORDER BY created_at DESC LIMIT ?", (int(limit),),
        ) as cur:
            return [tuple(r) for r in await cur.fetchall()]


async def claim_relaunch(tg_id: int) -> bool:
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET relaunch_at = ? WHERE tg_id = ? AND relaunch_q = 1 AND relaunch_at = 0",
            (int(time.time()), tg_id))
        await db.commit()
        return (cur.rowcount or 0) > 0


async def set_relaunch_at(tg_id: int, value: int) -> None:
    """0 — вернуть в очередь (транзиентный сбой), -1 — не доставить (заблочил)."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET relaunch_at = ? WHERE tg_id = ?", (int(value), tg_id))
        await db.commit()


async def lead_fresh_for_relaunch(tg_id: int) -> bool:
    """Всё ещё незарегистрирован и ни разу не видел новую разминку?"""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT 1 FROM leads l WHERE tg_id = ? AND access_token_enc IS NULL "
            "AND binodex_user_id IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM funnel_events f WHERE f.tg_id = l.tg_id AND f.step LIKE 'W%') "
            "AND NOT EXISTS (SELECT 1 FROM lead_actions a WHERE a.tg_id = l.tg_id "
            "                AND (a.kind = 'wu' OR a.action LIKE 'wu:%'))", (tg_id,),
        ) as cur:
            return await cur.fetchone() is not None


async def was_foreign_reset(tg_id: int) -> bool:
    """Лида отвязали от чужого аккаунта Binodex (и он ещё не зарегался заново)?"""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT 1 FROM leads l WHERE tg_id = ? AND access_token_enc IS NULL AND EXISTS "
            "(SELECT 1 FROM lead_actions a WHERE a.tg_id = l.tg_id AND a.kind = 'sys' "
            " AND a.action = 'foreign_reset')", (tg_id,),
        ) as cur:
            return await cur.fetchone() is not None


async def disconnect_foreign(tg_id: int) -> int | None:
    """Отвязать чужой (не нашей партнёрки) аккаунт Binodex: лид снова незарегистрирован.
    Старый binodex id пишется в lead_actions (sys:foreign_reset) — след остаётся."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT binodex_user_id FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
        if not row or row[0] is None:
            return None
        await db.execute(
            "UPDATE leads SET access_token_enc = NULL, refresh_token_enc = NULL, token_expires_at = NULL, "
            "binodex_user_id = NULL, email = NULL, status = 'new', live_unlocked = 0, mode = 'demo', "
            "updated_at = ? WHERE tg_id = ?", (int(time.time()), tg_id))
        await db.execute(
            "INSERT INTO lead_actions (tg_id, ts, kind, action, detail) VALUES (?, ?, 'sys', 'foreign_reset', ?)",
            (tg_id, int(time.time()), str(row[0])))
        await db.commit()
        return int(row[0])


async def leads_wheel_announce_due(limit: int = 300) -> list[tuple]:
    """Кому ещё не ушёл разовый анонс колеса. Кто уже крутил — колесо знает, пропускаем.
    Возвращает (tg_id, lang, country)."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id, lang, country FROM leads "
            # только зарегистрированным: колесо → карточка «Запустить автотрейд» вела
            # незарегистрированного в рег-через-чат в обход разминки (ШЕФ 23.11)
            "WHERE COALESCE(wheel_announced_at, 0) = 0 AND COALESCE(wheel_last_at, 0) = 0 "
            "AND access_token_enc IS NOT NULL "
            "ORDER BY tg_id LIMIT ?",
            (int(limit),),
        ) as cur:
            return [tuple(r) for r in await cur.fetchall()]


async def claim_wheel_announce(tg_id: int) -> bool:
    """Атомарно застолбить анонс (0 → now). Рестарт/второй тик дубль не пошлют."""
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET wheel_announced_at = ? WHERE tg_id = ? AND COALESCE(wheel_announced_at, 0) = 0",
            (int(time.time()), tg_id),
        )
        await db.commit()
        return (cur.rowcount or 0) > 0


async def release_wheel_announce(tg_id: int) -> None:
    """Транзиентный сбой → вернуть в очередь."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET wheel_announced_at = 0 WHERE tg_id = ?", (tg_id,))
        await db.commit()


async def release_wheel_push(tg_id: int, last_at: int) -> None:
    """Транзиентный сбой отправки → снять отметку, чтобы следующий тик повторил."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET wheel_notified_at = 0 WHERE tg_id = ? AND wheel_notified_at = ?",
            (tg_id, int(last_at)),
        )
        await db.commit()


async def get_tokens(tg_id: int) -> int:
    """Current Mint balance for a lead (0 if unknown)."""
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return int(row["tokens"]) if row else 0


async def try_spend_token(tg_id: int, n: int = 1) -> tuple[bool, int]:
    """Atomically spend ``n`` Mints, but only if the balance covers it.

    One Mint = one AI trading cycle (ШЕФ: «нет минтов — нет сделок»). The
    gate and the debit are a single UPDATE (``WHERE tokens >= n``), so a lead
    can never go into debt or be charged for a cycle that never started, even
    under concurrent sessions. Returns ``(spent, balance_after)``.
    """
    n = int(n)
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET tokens = tokens - ?, updated_at = ? "
            "WHERE tg_id = ? AND tokens >= ?",
            (n, int(time.time()), tg_id, n),
        )
        await db.commit()
        spent = cur.rowcount > 0
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (tg_id,)) as c2:
            row = await c2.fetchone()
    return spent, (int(row["tokens"]) if row else 0)


async def bump_win_streak(tg_id: int, won: bool, streak_len: int,
                          bonus: int) -> tuple[int, int]:
    """Advance a lead's profitable-session streak and pay the milestone bonus.

    A win increments the streak; every ``streak_len``-th win in a row credits
    ``bonus`` Mints and the streak rolls over. A loss resets it to 0. Returns
    ``(streak_after, bonus_paid)`` — bonus_paid is 0 unless the milestone hit.
    """
    now = int(time.time())
    if streak_len <= 0:
        return 0, 0
    async with aiosqlite.connect(_db_file()) as db:
        if not won:
            await db.execute(
                "UPDATE leads SET win_streak = 0, updated_at = ? WHERE tg_id = ? AND win_streak != 0",
                (now, tg_id))
            await db.commit()
            return 0, 0
        # Atomic: increment the streak and, on every streak_len-th win in a row,
        # credit the bonus and roll the streak over — all from the row's ORIGINAL
        # value (SQLite evaluates every SET expr against pre-update values), so no
        # TOCTOU window between read and write.
        cur = await db.execute(
            "UPDATE leads SET "
            "tokens = tokens + CASE WHEN (win_streak + 1) % ? = 0 THEN ? ELSE 0 END, "
            "win_streak = CASE WHEN (win_streak + 1) % ? = 0 THEN 0 ELSE win_streak + 1 END, "
            "updated_at = ? WHERE tg_id = ? RETURNING win_streak",
            (streak_len, int(bonus), streak_len, now, tg_id),
        )
        row = await cur.fetchone()  # post-update value, same statement → no TOCTOU
        await db.commit()
    if row is None:
        return 0, 0
    streak_after = int(row[0])
    bonus_paid = int(bonus) if streak_after == 0 else 0
    return streak_after, bonus_paid


async def count_referrals(tg_id: int) -> int:
    """How many leads this user has referred."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT COUNT(*) FROM leads WHERE ref_by = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return int(row[0]) if row else 0


async def referral_stats(tg_id: int) -> tuple[int, int]:
    """(invited, joined) — leads this user referred, and how many of them reached
    registration (ref_rewarded=1 → the 250-Mint flat bonus was paid for them)."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT COUNT(*), COALESCE(SUM(ref_rewarded), 0) FROM leads WHERE ref_by = ?",
            (tg_id,),
        ) as cur:
            row = await cur.fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)


async def reward_referrer(tg_id: int, bonus: int) -> tuple[int, int] | None:
    """Credit this lead's referrer ONCE. Returns (referrer_tg_id, new_balance),
    or None if there's no referrer or the bonus was already paid.

    The ``ref_rewarded`` guard (UPDATE … WHERE ref_rewarded=0) makes it idempotent
    even under concurrent calls — the bonus is paid on the first win only.
    """
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT ref_by, ref_rewarded FROM leads WHERE tg_id = ?", (tg_id,)
        ) as cur:
            row = await cur.fetchone()
        if not row or row[0] is None or row[1]:
            return None
        ref_by = int(row[0])
        cur2 = await db.execute(
            "UPDATE leads SET ref_rewarded = 1, updated_at = ? WHERE tg_id = ? AND ref_rewarded = 0",
            (now, tg_id),
        )
        if cur2.rowcount != 1:  # someone already claimed it
            await db.commit()
            return None
        await db.execute(
            "UPDATE leads SET tokens = tokens + ?, updated_at = ? WHERE tg_id = ?",
            (max(0, int(bonus)), now, ref_by),
        )
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT tokens FROM leads WHERE tg_id = ?", (ref_by,)) as cur3:
            r = await cur3.fetchone()
        await db.commit()
    return ref_by, (int(r["tokens"]) if r else 0)


async def queue_popup(tg_id: int, text: str) -> None:
    """Queue a gift popup to show on the lead's next callback (deposit/FTD/ref).
    Накапливается: если уже что-то ждёт показа — дописываем новым абзацем, чтобы
    два подарка подряд не затёрли друг друга."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET pending_popup = "
            "CASE WHEN pending_popup IS NULL OR pending_popup = '' THEN ? "
            "ELSE pending_popup || char(10) || char(10) || ? END, updated_at = ? "
            "WHERE tg_id = ?",
            (text, text, now, tg_id),
        )
        await db.commit()


async def pop_popup(tg_id: int) -> str | None:
    """Atomically read-and-clear the lead's pending gift popup. Returns its text,
    or None if nothing is queued."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT pending_popup FROM leads WHERE tg_id = ?", (tg_id,)
        ) as cur:
            row = await cur.fetchone()
        text = row["pending_popup"] if row else None
        if not text:
            return None
        await db.execute(
            "UPDATE leads SET pending_popup = NULL, updated_at = ? WHERE tg_id = ?",
            (now, tg_id),
        )
        await db.commit()
    return text


async def tg_by_binodex_user_id(uid: int) -> int | None:
    """Map a Binodex trader id (from a postback) back to our Telegram lead."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id FROM leads WHERE binodex_user_id = ?", (int(uid),)
        ) as cur:
            row = await cur.fetchone()
    return int(row[0]) if row else None


async def get_ref_by(tg_id: int) -> int | None:
    """Who referred this lead (None if organic)."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT ref_by FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return int(row[0]) if row and row[0] is not None else None


async def record_postback(txid: str, tg_id: int | None, usd: float, event: str) -> bool:
    """Register a postback by its affiliate txid. Returns True if it is NEW
    (caller should credit), False if already processed — makes deposit credits
    idempotent against affiliate retries/duplicates. Doubles as the per-lead
    event log (register / ftd / deposit / withdraw) for the funnel timeline."""
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO postbacks (txid, tg_id, usd, event, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (str(txid), tg_id, float(usd), event, int(time.time())),
        )
        await db.commit()
        return cur.rowcount > 0


async def lead_event_history(tg_id: int) -> list[dict[str, Any]]:
    """Ordered event log for one lead (register / ftd / deposit / withdraw) from
    the postbacks table — the raw material for the card's funnel timeline."""
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT event, usd, created_at FROM postbacks WHERE tg_id = ? "
            "ORDER BY created_at ASC, rowid ASC", (tg_id,),
        ) as cur:
            rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def set_country(tg_id: int, country: str) -> None:
    """Persist the lead's geo from whichever postback carries it (registration),
    so later cards whose payload omits country still show the flag. First non-empty
    value wins — a later blank never clears it."""
    country = (country or "").strip()[:2].upper()
    if not country:
        return
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET country = ?, updated_at = ? "
            "WHERE tg_id = ? AND (country IS NULL OR country = '')",
            (country, int(time.time()), tg_id),
        )
        await db.commit()


async def set_country_ip(tg_id: int, country: str) -> None:
    """Geo resolved from the LEAD's own IP (pay/widget web-tap, ip-api lookup).
    This is the ONLY trustworthy geo: the registration postback reports PL for
    everyone because accounts are created from our Warsaw server IP, so the
    lead's own browser IP overrides it unconditionally. A blank never clears."""
    country = (country or "").strip()[:2].upper()
    if not country or not country.isalpha():
        return
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET country = ?, updated_at = ? WHERE tg_id = ?",
            (country, int(time.time()), tg_id),
        )
        await db.commit()


async def set_src(tg_id: int, src: str) -> None:
    """Store the lead's first-touch traffic tag (buyer / campaign from the start
    deep-link). First tag wins — a later start never overwrites attribution."""
    if not src:
        return
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET src = ?, updated_at = ? "
            "WHERE tg_id = ? AND (src IS NULL OR src = '')",
            (src[:128], int(time.time()), tg_id),
        )
        await db.commit()


async def set_ref_by(tg_id: int, ref_by: int) -> None:
    """Record who referred this lead — only if not already attributed."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET ref_by = ?, updated_at = ? WHERE tg_id = ? AND ref_by IS NULL",
            (ref_by, int(time.time()), tg_id),
        )
        await db.commit()


async def set_status(tg_id: int, status: str) -> None:
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET status = ?, updated_at = ? WHERE tg_id = ?",
            (status, int(time.time()), tg_id),
        )
        await db.commit()


async def set_mode(tg_id: int, mode: str) -> None:
    """Persist the lead's account view mode: 'demo' | 'real'."""
    await set_pref(tg_id, "mode", mode)


_PREF_FIELDS = {"mode", "strategy", "expiration", "autotrade_mode", "lang", "lang_locked"}


async def set_pref(tg_id: int, field: str, value: object) -> None:
    """Persist a single whitelisted lead preference column."""
    if field not in _PREF_FIELDS:
        raise ValueError(f"unknown pref field: {field}")
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            f"UPDATE leads SET {field} = ?, updated_at = ? WHERE tg_id = ?",  # noqa: S608 — field whitelisted
            (value, int(time.time()), tg_id),
        )
        await db.commit()


async def update_access(tg_id: int, access_token_enc: str, refresh_token_enc: str,
                        token_expires_at: int | None) -> None:
    """Update only the token columns after a refresh — status untouched."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET access_token_enc=?, refresh_token_enc=?, token_expires_at=?, "
            "updated_at=? WHERE tg_id=?",
            (access_token_enc, refresh_token_enc, token_expires_at, int(time.time()), tg_id),
        )
        await db.commit()


async def save_root_id(tg_id: int, message_id: int) -> None:
    """Remember the lead's root (single-navigation) message id."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET root_message_id = ?, updated_at = ? WHERE tg_id = ?",
            (message_id, int(time.time()), tg_id),
        )
        await db.commit()


async def get_root_id(tg_id: int) -> int | None:
    """The lead's root message id, or None if unset / no row."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT root_message_id FROM leads WHERE tg_id = ?", (tg_id,)
        ) as cur:
            row = await cur.fetchone()
    return int(row[0]) if row and row[0] is not None else None


async def get_lead(tg_id: int) -> dict[str, Any] | None:
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return dict(row) if row else None


async def leads_for_result_push() -> list[tuple[int, str, str | None, str]]:
    """(tg_id, lang, country, segment) по всем лидам — для сквозного result-пуша.

    country (ISO alpha-2) нужен для резолва таймзоны лида (рассылка по local-времени).
    Сегмент:
      • unreg       — аккаунт Binodex не создан (binodex_user_id IS NULL)
      • reg_no_ftd  — зарегался, депа нет (live_unlocked = 0)
      • dormant     — задепал (live_unlocked = 1): реактивация/удержание
    """
    sql = (
        "SELECT tg_id, COALESCE(NULLIF(lang,''),'en') AS lang, country, "
        "CASE WHEN binodex_user_id IS NULL THEN 'unreg' "
        "     WHEN COALESCE(live_unlocked,0)=0 THEN 'reg_no_ftd' "
        "     ELSE 'dormant' END AS segment "
        # фейки (status='bot') и недоставляемые (заблочили бота, relaunch_at=-1) — не шлём
        "FROM leads WHERE COALESCE(status,'') <> 'bot' AND COALESCE(relaunch_at,0) <> -1"
    )
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql) as cur:
            rows = await cur.fetchall()
    return [(int(r[0]), r[1], r[2], r[3]) for r in rows]


async def set_funnel_step(tg_id: int, step: str, *, first_name: str | None = None) -> None:
    """Перевести лида на подшаг воронки (монотонно — назад не откатываем).

    Если шаг реально сменился → обновляем funnel_step/step_since, СБРАСЫВАЕМ warm_idx
    (новая тема прогрева) и пишем событие в funnel_events (аналитика «где залипают»).
    first_name сохраняем всегда, если передан (для персонализации пушей)."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT funnel_step FROM leads WHERE tg_id=?", (tg_id,)) as cur:
            row = await cur.fetchone()
        if row is None:
            return  # лид ещё не создан (ensure_lead вызывается отдельно)
        current = row[0]
        if first_name:
            await db.execute(
                "UPDATE leads SET first_name=COALESCE(?, first_name) WHERE tg_id=?",
                (first_name.strip()[:64], tg_id))
        # монотонность: не регрессируем на более ранний подшаг
        if current in FUNNEL_ORDER and step in FUNNEL_ORDER \
                and FUNNEL_ORDER.index(step) <= FUNNEL_ORDER.index(current):
            await db.commit()
            return
        if current != step:
            await db.execute(
                "UPDATE leads SET funnel_step=?, step_since=?, warm_idx=0, updated_at=? WHERE tg_id=?",
                (step, now, now, tg_id))
            await db.execute(
                "INSERT INTO funnel_events (tg_id, step, ts) VALUES (?, ?, ?)",
                (tg_id, step, now))
        await db.commit()


async def schedule_calibration(tg_id: int, delay_s: int) -> None:
    """Запланировать калибровка-пуш через delay_s (перезаписывает прежний срок)."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET calib_due_at = ? WHERE tg_id = ?", (now + delay_s, tg_id))
        await db.commit()


async def cancel_calibration(tg_id: int) -> None:
    """Лид запустил новую сессию — пуш не нужен (новый результат перепланирует)."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET calib_due_at = 0 WHERE tg_id = ? AND calib_due_at > 0",
                         (tg_id,))
        await db.commit()


async def postpone_calibration(tg_id: int, delay_s: int) -> None:
    """Лид проявил активность (жмёт «на реал») — тишину отсчитываем заново, если пуш ждёт."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET calib_due_at = ? WHERE tg_id = ? AND calib_due_at > 0",
                         (now + delay_s, tg_id))
        await db.commit()


async def calibration_due() -> list[tuple[int, int, int, str, str | None, str | None, int]]:
    """Созревшие калибровка-пуши: (tg_id, due, demo_sessions, lang, first_name, funnel_step,
    warm_idx). Задепавшие (live_unlocked=1) не нужны — их снимаем в движке."""
    now = int(time.time())
    sql = ("SELECT tg_id, calib_due_at, demo_sessions, COALESCE(NULLIF(lang,''),'en'), first_name, "
           "funnel_step, COALESCE(warm_idx,0), COALESCE(live_unlocked,0) "
           "FROM leads WHERE calib_due_at > 0 AND calib_due_at <= ?")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql, (now,)) as cur:
            rows = await cur.fetchall()
    return [(int(r[0]), int(r[1]), int(r[2]), r[3], r[4], r[5], int(r[6]), int(r[7])) for r in rows]


async def claim_calibration(tg_id: int, due: int) -> bool:
    """Атомарно забрать пуш (calib_due_at=due → 0). False — его уже забрали/перепланировали."""
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute("UPDATE leads SET calib_due_at = 0 WHERE tg_id = ? AND calib_due_at = ?",
                               (tg_id, due))
        await db.commit()
        return cur.rowcount == 1


async def mark_calibration_sent(tg_id: int, replaces_b6_first: bool) -> None:
    """После калибровка-пуша: warm_last_at=now (прогрев-цепочка держит ≥2ч паузы), и если лид
    на B6 с idx0 — калибровка И ЕСТЬ первый пуш B6, сдвигаем цепочку на idx1."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        if replaces_b6_first:
            await db.execute("UPDATE leads SET warm_idx = 1, warm_last_at = ? "
                             "WHERE tg_id = ? AND funnel_step = 'B6' AND COALESCE(warm_idx,0) = 0",
                             (now, tg_id))
        await db.execute("UPDATE leads SET warm_last_at = ? WHERE tg_id = ?", (now, tg_id))
        await db.commit()


async def bump_demo_sessions(tg_id: int) -> tuple[int, str | None]:
    """Инкремент счётчика завершённых демо-сессий. Возврат: (новое_число, first_name).
    Нужен калибровке (этап = f(число демо): 1→33% / 2→67% / 3→100% / 4+→потолок)."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "UPDATE leads SET demo_sessions = demo_sessions + 1, updated_at = ? WHERE tg_id = ?",
            (now, tg_id))
        await db.commit()
        async with db.execute(
            "SELECT demo_sessions, first_name FROM leads WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
    if row is None:
        return 0, None
    return int(row["demo_sessions"]), row["first_name"]


async def advance_warm_idx(tg_id: int) -> None:
    """Сдвинуть индекс прогрев-цепочки на +1 (после отправки очередного пуша)."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET warm_idx = warm_idx + 1, warm_last_at = ? WHERE tg_id=?",
            (int(time.time()), tg_id))
        await db.commit()


async def leads_for_warm() -> list[tuple[int, str, int, int, str, str | None, str | None]]:
    """(tg_id, step, step_since, warm_idx, lang, country, first_name) — лиды с активным
    подшагом воронки (прогрев-кандидаты). Фильтр по warmable-шагу и таймингу — в движке."""
    sql = (
        "SELECT tg_id, funnel_step, COALESCE(step_since,0), COALESCE(warm_idx,0), "
        "COALESCE(NULLIF(lang,''),'en'), country, first_name, COALESCE(warm_last_at,0) "
        "FROM leads WHERE funnel_step IS NOT NULL "
        "AND COALESCE(status,'') <> 'bot' AND COALESCE(relaunch_at,0) <> -1 "   # фейки / заблочили
        # задепал → прогрев молчит (закон ШЕФа 22.11); задепавших ведёт dep_push.py
        "AND COALESCE(live_unlocked,0) = 0"
    )
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql) as cur:
            rows = await cur.fetchall()
    return [(int(r[0]), r[1], int(r[2]), int(r[3]), r[4], r[5], r[6], int(r[7])) for r in rows]


async def dep_push_candidates() -> list[dict]:
    """Задепавшие (live_unlocked=1) для dep_push: последняя активность в боте (нажатие /
    сообщение) и время первого депа — от них считается тишина."""
    sql = ("SELECT l.tg_id, COALESCE(NULLIF(l.lang,''),'en'), l.first_name, l.dep_idx, l.dep_last_push, "
           "(SELECT MAX(a.ts) FROM lead_actions a WHERE a.tg_id=l.tg_id), "
           "(SELECT MIN(p.created_at) FROM postbacks p WHERE p.tg_id=l.tg_id AND p.usd>0 "
           "  AND p.event IN ('deposit','dep','ftd','redeposit','rd')) "
           "FROM leads l WHERE COALESCE(l.live_unlocked,0)=1 "
           "AND COALESCE(l.status,'')<>'bot' AND COALESCE(l.relaunch_at,0)<>-1")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql) as cur:
            rows = await cur.fetchall()
    return [{"tg_id": int(r[0]), "lang": r[1], "name": r[2], "idx": int(r[3] or 0),
             "last_push": int(r[4] or 0), "last_act": int(r[5] or 0), "first_dep": int(r[6] or 0)}
            for r in rows]


async def silent_push_candidates(silence_s: int, limit: int, created_before: int) -> list[dict]:
    """silent_push: ни разу не писал боту (своё сообщение: текст/медиа; ввод email/кода и
    служебные PINNED не в счёт), молчит ≥ silence_s (последнее действие лида или старт),
    не заблочил, не фейк, не задепал, ещё не получал. Старые — первыми."""
    cutoff = int(time.time()) - silence_s
    sql = ("SELECT l.tg_id, COALESCE(NULLIF(l.lang,''),'en') FROM leads l "
           "WHERE l.silent_push_at=0 AND COALESCE(l.relaunch_at,0)<>-1 "
           "AND COALESCE(l.status,'')<>'bot' AND COALESCE(l.live_unlocked,0)=0 "
           "AND NOT EXISTS (SELECT 1 FROM lead_actions a WHERE a.tg_id=l.tg_id AND a.kind='msg' "
           "  AND a.action NOT LIKE '%PINNED%' AND a.action NOT IN ('code','email')) "
           "AND COALESCE((SELECT MAX(a.ts) FROM lead_actions a WHERE a.tg_id=l.tg_id "
           "  AND a.action NOT LIKE '%PINNED%'), CAST(l.created_at AS INTEGER)) < ? "
           "AND CAST(l.created_at AS INTEGER) < ? "
           "ORDER BY CAST(l.created_at AS INTEGER) LIMIT ?")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql, (cutoff, created_before, limit)) as cur:
            rows = await cur.fetchall()
    return [{"tg_id": int(r[0]), "lang": r[1]} for r in rows]


async def silent_push_new_leads(created_from: int, min_age_s: int) -> list[dict]:
    """silent_push, режим «новые» (ШЕФ 25.11 22:09): стартанул ≥ min_age_s назад, НЕТ депа,
    ещё не получал. + метки последних пушей цепочек, чтобы не слать впритык."""
    sql = ("SELECT l.tg_id, COALESCE(NULLIF(l.lang,''),'en'), l.country, CAST(l.created_at AS INTEGER), "
           "MAX(COALESCE(l.warm_last_at,0), COALESCE(l.stuck_last_at,0), COALESCE(l.dep_last_push,0), "
           "    COALESCE(l.wheel_notified_at,0), COALESCE(l.wheel_announced_at,0), COALESCE(l.mints_low_at,0)) "
           "FROM leads l WHERE l.silent_push_at=0 AND COALESCE(l.relaunch_at,0)<>-1 "
           "AND COALESCE(l.status,'')<>'bot' AND COALESCE(l.live_unlocked,0)=0 "
           "AND CAST(l.created_at AS INTEGER) >= ? AND CAST(l.created_at AS INTEGER) < ? "
           "AND NOT EXISTS (SELECT 1 FROM postbacks p WHERE p.tg_id=l.tg_id AND p.usd>0 "
           "  AND p.event IN ('deposit','dep','ftd','redeposit','rd'))")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql, (created_from, int(time.time()) - min_age_s)) as cur:
            rows = await cur.fetchall()
    return [{"tg_id": int(r[0]), "lang": r[1], "country": r[2], "created": int(r[3]),
             "last_push": int(r[4] or 0)} for r in rows]


async def set_silent_push(tg_id: int, value: int) -> None:
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET silent_push_at=? WHERE tg_id=?", (value, tg_id))
        await db.commit()


async def set_dep_push(tg_id: int, idx: int, last_push: int | None = None) -> None:
    """dep_push: записать индекс цикла (и время пуша, если ушёл)."""
    async with aiosqlite.connect(_db_file()) as db:
        if last_push is None:
            await db.execute("UPDATE leads SET dep_idx=? WHERE tg_id=?", (idx, tg_id))
        else:
            await db.execute("UPDATE leads SET dep_idx=?, dep_last_push=? WHERE tg_id=?",
                             (idx, last_push, tg_id))
        await db.commit()


async def pending_live_deposit(tg_id: int) -> float:
    """Копилка депов (нетто, $) лида, ещё не открывшая реал."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT COALESCE(pending_live_deposit,0) FROM leads WHERE tg_id=?",
                              (tg_id,)) as cur:
            row = await cur.fetchone()
    return float(row[0]) if row else 0.0


async def chain_active_ids(live_steps: frozenset[str] | set[str], chain_pushes: int,
                           window_s: int = 86400) -> set[int]:
    """Лиды, у которых СЕЙЧАС идёт тематическая цепочка (прогрев шага или зависание).
    Им result-пуши (основа) молчат: сначала 3 пуша по теме, потом основа (ШЕФ 23.11).
    window_s — страховка: цепочка, не дошедшая до конца за сутки (сбой/нет перевода),
    не держит лида вне основы вечно."""
    if not live_steps:
        return set()
    since = int(time.time()) - window_s
    marks = ",".join("?" * len(live_steps))
    sql = (f"SELECT tg_id FROM leads WHERE COALESCE(live_unlocked,0)=0 AND ("
           f"(funnel_step IN ({marks}) AND COALESCE(warm_idx,0) < ? AND COALESCE(step_since,0) > ?) "
           f"OR (stuck_kind IS NOT NULL AND stuck_idx < ? AND COALESCE(stuck_since,0) > ?))")
    params = (*live_steps, chain_pushes, since, STUCK_CHAIN_LEN, since)
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql, params) as cur:
            return {int(r[0]) for r in await cur.fetchall()}


# ── Диспетчер пушей (ШЕФ 26.11) ────────────────────────────────────────────────
_DEP_EVENTS = "('deposit','dep','ftd','redeposit','rd')"


async def note_push(tg_id: int, kind: str) -> None:
    """Каждый ушедший лиду пуш (любой движок) → last_push_at + строка в push_log."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET last_push_at=? WHERE tg_id=?", (now, tg_id))
        await db.execute("INSERT INTO push_log (tg_id, kind, ts) VALUES (?, ?, ?)", (tg_id, kind, now))
        await db.commit()


async def base_candidates(gap_s: int, limit: int) -> list[dict]:
    """Кандидаты основы: живые (не фейк, не заблочил), без пуша ≥ gap_s, без ожидающей
    калибровки. Цепочки (прогрев/зависание) отсекает движок через chain_active_ids."""
    now = int(time.time())
    sql = ("SELECT l.tg_id, COALESCE(NULLIF(l.lang,''),'en'), l.country, "
           "l.binodex_user_id IS NOT NULL, l.access_token_enc IS NOT NULL, COALESCE(l.tokens,0), "
           "COALESCE(l.wheel_last_at,0), l.wheel_mint_flag, COALESCE(l.silent_push_at,0), "
           "CAST(l.created_at AS INTEGER), COALESCE(l.chan_push_n,0), l.base_last, l.base_day, "
           "COALESCE(l.base_results,0), COALESCE(l.dep_idx,0), "
           "(COALESCE(l.live_unlocked,0)=1 OR COALESCE(l.pending_live_deposit,0)>0 OR EXISTS("
           f"  SELECT 1 FROM postbacks p WHERE p.tg_id=l.tg_id AND p.usd>0 AND p.event IN {_DEP_EVENTS})), "
           "EXISTS(SELECT 1 FROM channel_joins j WHERE j.tg_id=l.tg_id AND j.approved_at IS NOT NULL "
           "  AND j.left_at IS NULL), COALESCE(l.live_unlocked,0), COALESCE(l.promo_n,0), "
           "COALESCE((SELECT w.level_done FROM warmup w WHERE w.tg_id=l.tg_id),0), "
           "COALESCE(l.last_push_at,0), "
           "COALESCE((SELECT MAX(a.ts) FROM lead_actions a WHERE a.tg_id=l.tg_id "
           "  AND a.action NOT LIKE '%PINNED%' AND a.kind <> 'sys'),0) "
           "FROM leads l WHERE COALESCE(l.status,'')<>'bot' AND COALESCE(l.relaunch_at,0)<>-1 "
           "AND COALESCE(l.last_push_at,0) <= ? AND COALESCE(l.calib_due_at,0)=0 "
           "ORDER BY COALESCE(l.last_push_at,0) LIMIT ?")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql, (now - gap_s, limit)) as cur:
            rows = await cur.fetchall()
    return [{"tg_id": int(r[0]), "lang": r[1], "country": r[2], "registered": bool(r[3]),
             "has_token": bool(r[4]), "tokens": int(r[5]), "wheel_last_at": int(r[6]),
             "wheel_flag": r[7], "silent_at": int(r[8]), "created": int(r[9] or 0),
             "chan_n": int(r[10]), "base_last": r[11], "base_day": r[12], "base_results": int(r[13]),
             "dep_idx": int(r[14]), "depositor": bool(r[15]), "joined": bool(r[16]),
             "unlocked": bool(r[17]), "promo_n": int(r[18]), "wu_level": int(r[19] or 0),
             "last_push_at": int(r[20] or 0), "last_act": int(r[21] or 0)} for r in rows]


async def set_base(tg_id: int, kind: str, day: str, results: int) -> None:
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET base_last=?, base_day=?, base_results=? WHERE tg_id=?",
                         (kind, day, results, tg_id))
        await db.commit()


async def set_lead_fields(tg_id: int, **fields: object) -> None:
    """Точечный UPDATE служебных полей диспетчера (whitelist колонок)."""
    allowed = {
        "chan_push_n": "UPDATE leads SET chan_push_n=? WHERE tg_id=?",
        "wheel_mint_flag": "UPDATE leads SET wheel_mint_flag=? WHERE tg_id=?",
        "chan_bonus_at": "UPDATE leads SET chan_bonus_at=? WHERE tg_id=?",
        "last_push_at": "UPDATE leads SET last_push_at=? WHERE tg_id=?",
        "promo_n": "UPDATE leads SET promo_n=? WHERE tg_id=?",
    }
    cols = [k for k in fields if k in allowed]
    if not cols:
        return
    async with aiosqlite.connect(_db_file()) as db:
        for col in cols:
            await db.execute(allowed[col], (fields[col], tg_id))
        await db.commit()


async def grant_channel_bonus(tg_id: int, mints: int) -> bool:
    """+mints за подписку на канал — разово на лида (атомарный claim по chan_bonus_at)."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        cur = await db.execute(
            "UPDATE leads SET chan_bonus_at=?, tokens=COALESCE(tokens,0)+? "
            "WHERE tg_id=? AND COALESCE(chan_bonus_at,0)=0", (now, mints, tg_id))
        await db.commit()
        return cur.rowcount > 0


async def funnel_counts() -> dict[str, int]:
    """Сколько лидов СЕЙЧАС на каждом подшаге (по funnel_step). Для /funnel-отчёта."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT funnel_step, COUNT(*) FROM leads WHERE funnel_step IS NOT NULL GROUP BY funnel_step"
        ) as cur:
            rows = await cur.fetchall()
    return {r[0]: int(r[1]) for r in rows}


async def funnel_macro() -> dict[str, int]:
    """Макро-воронка по текущим колонкам (вся база, вкл. легаси без funnel_step).
    total / registered / deposited / tracked (есть funnel_step)."""
    async with aiosqlite.connect(_db_file()) as db:
        async def one(sql: str) -> int:
            async with db.execute(sql) as cur:
                return int((await cur.fetchone())[0])
        total = await one("SELECT COUNT(*) FROM leads")
        registered = await one(
            "SELECT COUNT(*) FROM leads WHERE binodex_user_id IS NOT NULL "
            "OR status IN ('connected','active')")
        deposited = await one("SELECT COUNT(*) FROM leads WHERE COALESCE(live_unlocked,0)=1")
        tracked = await one("SELECT COUNT(*) FROM leads WHERE funnel_step IS NOT NULL")
    return {"total": total, "registered": registered, "deposited": deposited, "tracked": tracked}


async def result_push_fired(bucket: str, day: str, slot: int) -> bool:
    """Уже слали этот (таймзона-бакет, local-день, слот)? Дедуп рассылки."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT 1 FROM result_push_fired WHERE bucket=? AND day=? AND slot=?",
            (bucket, day, slot),
        ) as cur:
            return await cur.fetchone() is not None


async def result_push_mark_fired(bucket: str, day: str, slot: int) -> None:
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "INSERT OR IGNORE INTO result_push_fired (bucket, day, slot, fired_at) "
            "VALUES (?, ?, ?, ?)",
            (bucket, day, slot, int(time.time())),
        )
        await db.commit()


# ─────────────── разминка до регистрации (bot/warmup.py) ───────────────

async def warmup_get(tg_id: int) -> dict[str, Any] | None:
    async with aiosqlite.connect(_db_file()) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM warmup WHERE tg_id=?", (tg_id,)) as cur:
            row = await cur.fetchone()
    return dict(row) if row else None


async def warmup_save(tg_id: int, *, level_done: int, balance: float, mints: int,
                      pin_mid: int | None) -> None:
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "INSERT INTO warmup (tg_id, level_done, balance, mints, pin_mid, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(tg_id) DO UPDATE SET "
            "level_done=excluded.level_done, balance=excluded.balance, mints=excluded.mints, "
            "pin_mid=excluded.pin_mid, updated_at=excluded.updated_at",
            (tg_id, level_done, round(balance, 2), mints, pin_mid, int(time.time())))
        await db.commit()


# ─────────────── лог действий лида (каждый клик / команда / сообщение) ───────────────

_DIGITS_RE = re.compile(r"[0-9]+")


async def log_action(
    tg_id: int, kind: str, action: str, detail: str | None = None, *, sqlite_timeout_s: float | None = None,
) -> None:
    """Записать одно действие лида. `detail` — текст сообщения (≤200), виден только
    админу в /journey; в публичный funnel-live (колонка action) НЕ попадает."""
    options = {} if sqlite_timeout_s is None else {"timeout": sqlite_timeout_s}
    async with aiosqlite.connect(_db_file(), **options) as db:
        await db.execute(
            "INSERT INTO lead_actions (tg_id, kind, action, ts, detail) VALUES (?, ?, ?, ?, ?)",
            (tg_id, kind, action[:96], int(time.time()), detail[:200] if detail else None))
        # ШЕФ 24.11: лид что-то нажал/написал → значит разблокировал бота: снимаем метку
        # «недоставляем» (1 = «пришёл сам» — relaunch его не дублирует), пуши снова идут
        await db.execute("UPDATE leads SET relaunch_at = 1 WHERE tg_id = ? AND relaunch_at = -1", (tg_id,))
        await db.commit()


async def purge_blocked_lead(tg_id: int) -> bool:
    """Лид заблокировал бота → стираем его из базы (ШЕФ 26.11). Лидов с депами НЕ трогаем (только метка).
    Оставляем postbacks (журнал партнёрки/дедуп) и channel_joins (стата канала). True = стёрт."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT 1 FROM postbacks WHERE tg_id=? AND event IN ('ftd','redeposit') LIMIT 1",
                              (tg_id,)) as cur:
            if await cur.fetchone():
                await db.execute("UPDATE leads SET relaunch_at = -1 WHERE tg_id = ?", (tg_id,))
                await db.commit()
                return False
        for query in (
            "DELETE FROM funnel_events WHERE tg_id = ?",
            "DELETE FROM lead_actions WHERE tg_id = ?",
            "DELETE FROM warmup WHERE tg_id = ?",
            "DELETE FROM oauth_state WHERE tg_id = ?",
            "DELETE FROM push_log WHERE tg_id = ?",
        ):
            await db.execute(query, (tg_id,))
        await db.execute("DELETE FROM fsm WHERE k LIKE ?", (f"%:{tg_id}:{tg_id}:%",))
        await db.execute("DELETE FROM leads WHERE tg_id = ?", (tg_id,))
        await db.commit()
    return True


async def mark_blocked(tg_id: int) -> None:
    """Лид заблокировал бота (Forbidden) → relaunch_at=-1: все рассылки его пропускают,
    пока он сам не вернётся (log_action снимет метку)."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET relaunch_at = -1 WHERE tg_id = ?", (tg_id,))
        await db.commit()


async def lead_journey(tg_id: int, limit: int = 60) -> list[tuple[int, str, str, str | None]]:
    """Хронология лида: действия + входы в подшаги воронки, последние `limit`.
    4-й элемент — текст сообщения лида (detail) или None."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT ts, kind, action, detail FROM ("
            "  SELECT ts, id, kind, action, detail FROM lead_actions WHERE tg_id=?"
            "  UNION ALL SELECT ts, id, 'step', step, NULL FROM funnel_events WHERE tg_id=?"
            ") ORDER BY ts DESC, id DESC LIMIT ?", (tg_id, tg_id, limit)) as cur:
            rows = await cur.fetchall()
    return [(int(r[0]), str(r[1]), str(r[2]), r[3]) for r in reversed(rows)]


def norm_action(kind: str, action: str) -> str:
    """Схлопнуть варианты одной кнопки: цифры → #, payload /start → тип метки."""
    if kind == "cmd" and action.startswith("/start"):
        p = action[6:].strip()
        if not p:
            return "/start"
        return "/start " + (p.split("_", 1)[0] + "_…" if "_" in p else "<src>")
    return f"{kind}:{_DIGITS_RE.sub('#', action)}"


async def drop_report(idle_sec: int, since_ts: int, *,
                      exclude: frozenset[int] = frozenset()) -> tuple[int, list[tuple[str, int, int]]]:
    """«После какой кнопки пропал»: по каждому действию (нормализованному) —
    сколько лидов его сделали и у скольких оно стало ПОСЛЕДНИМ (тишина ≥ idle_sec).
    Возвращает (лидов_всего, [(action, сделали, ушли_после)]) по убыванию ушедших."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(
            "SELECT tg_id, kind, action, ts FROM lead_actions WHERE ts >= ? ORDER BY ts, id",
            (since_ts,)) as cur:
            rows = await cur.fetchall()
    did: dict[str, set[int]] = {}
    last: dict[int, tuple[str, int]] = {}
    for tg_id, kind, action, ts in rows:
        if int(tg_id) in exclude:
            continue
        key = norm_action(str(kind), str(action))
        did.setdefault(key, set()).add(int(tg_id))
        last[int(tg_id)] = (key, int(ts))
    left: dict[str, int] = {}
    for key, ts in last.values():
        if now - ts >= idle_sec:
            left[key] = left.get(key, 0) + 1
    out = [(k, len(v), left.get(k, 0)) for k, v in did.items()]
    out.sort(key=lambda x: (-x[2], -x[1]))
    return len(last), out


# ── Пуш-цепочка «зависания» (stuck_push.py) ─────────────────────────────────
STUCK_CHAIN_LEN = 3  # пушей на одно зависание (10 мин тишины → +1 ч → +4 ч)


async def set_stuck(tg_id: int, kind: str, bal: float | None = None) -> None:
    """Лид упёрся в kind ('stake'|'low'|'broke'). Тот же kind повторно — таймер/цепочку
    не сбрасываем (иначе каждый тап перезапускал бы пуши); другой kind — новая цепочка."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            # тот же kind и цепочка ещё идёт → продолжаем; иначе (новый kind / прошлая
            # цепочка дошла до конца) — новый эпизод с нуля
            "UPDATE leads SET stuck_bal=?, "
            "stuck_idx=CASE WHEN stuck_kind IS ? AND stuck_idx < ? THEN stuck_idx ELSE 0 END, "
            "stuck_last_at=CASE WHEN stuck_kind IS ? AND stuck_idx < ? THEN stuck_last_at ELSE 0 END, "
            "stuck_since=CASE WHEN stuck_kind IS ? AND stuck_idx < ? THEN stuck_since ELSE ? END, "
            "stuck_kind=? WHERE tg_id=?",
            (bal, kind, STUCK_CHAIN_LEN, kind, STUCK_CHAIN_LEN, kind, STUCK_CHAIN_LEN, now, kind, tg_id))
        await db.commit()


MINTS_LOW_MAX = 5            # «тают»: осталось ≤ стольких Минтов (меньше одной демо-сессии)
MINTS_LOW_COOLDOWN_S = 86400  # пуш «тают» — не чаще раза в сутки


async def set_stuck_mintslow(tg_id: int) -> None:
    """«Минты тают» (ШЕФ 24.11): один пуш, когда лид вышел. Не перебивает идущую цепочку
    другого зависания и не повторяется чаще MINTS_LOW_COOLDOWN_S."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute(
            "UPDATE leads SET stuck_kind='mintslow', stuck_idx=0, stuck_last_at=0, stuck_since=?, "
            "stuck_bal=NULL WHERE tg_id=? AND mints_low_at < ? "
            "AND (stuck_kind IS NULL OR stuck_idx >= ?)",
            (now, tg_id, now - MINTS_LOW_COOLDOWN_S, STUCK_CHAIN_LEN))
        await db.commit()


async def finish_stuck_mintslow(tg_id: int) -> None:
    """Пуш «тают» ушёл (или слот сожжён) → эпизод закрыт, кулдаун пошёл."""
    now = int(time.time())
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET stuck_idx=?, stuck_last_at=?, mints_low_at=? "
                         "WHERE tg_id=? AND stuck_kind='mintslow'", (STUCK_CHAIN_LEN, now, now, tg_id))
        await db.commit()


async def clear_stuck(tg_id: int) -> None:
    """Зависание снято (лид реально запустил серию) → цепочка гаснет."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET stuck_kind=NULL, stuck_idx=0, stuck_last_at=0 "
                         "WHERE tg_id=? AND stuck_kind IS NOT NULL", (tg_id,))
        await db.commit()


async def stuck_active_ids() -> set[int]:
    """Лиды с идущей цепочкой зависания — прогрев/калибровка им молчат (без дублей)."""
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT tg_id FROM leads WHERE stuck_kind IS NOT NULL AND stuck_idx < ?",
                              (STUCK_CHAIN_LEN,)) as cur:
            return {int(r[0]) for r in await cur.fetchall()}


async def stuck_candidates() -> list[dict]:
    """Активные зависания + момент последнего действия лида (для «тишины»)."""
    sql = ("SELECT l.tg_id, l.stuck_kind, l.stuck_since, l.stuck_idx, l.stuck_last_at, l.stuck_bal, "
           "COALESCE(NULLIF(l.lang,''),'en'), "
           "(SELECT MAX(a.ts) FROM lead_actions a WHERE a.tg_id=l.tg_id), l.country, "
           "l.first_name, l.tokens, l.live_unlocked, COALESCE(l.pending_live_deposit,0) "
           "FROM leads l WHERE l.stuck_kind IS NOT NULL AND l.stuck_idx < ?")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute(sql, (STUCK_CHAIN_LEN,)) as cur:
            rows = await cur.fetchall()
    return [{"tg_id": int(r[0]), "kind": r[1], "since": int(r[2] or 0), "idx": int(r[3] or 0),
             "last_push": int(r[4] or 0), "bal": r[5], "lang": r[6], "last_act": int(r[7] or 0),
             "country": r[8], "first_name": r[9], "tokens": int(r[10] or 0),
             "depositor": bool(r[11]) or float(r[12] or 0) > 0}
            for r in rows]


async def advance_stuck(tg_id: int, kind: str) -> None:
    """Пуш ушёл (или слот сожжён) → следующий индекс. kind в WHERE — гонка с новым зависанием."""
    async with aiosqlite.connect(_db_file()) as db:
        await db.execute("UPDATE leads SET stuck_idx=stuck_idx+1, stuck_last_at=? "
                         "WHERE tg_id=? AND stuck_kind=?", (int(time.time()), tg_id, kind))
        await db.commit()
