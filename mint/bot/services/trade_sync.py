"""Сделки лидов (демо + реал) с Binodex → таблица ``trades`` (ШЕФ 26.11.2026).

Источник — GET /broker/user/trades?status=closed по токену лида: это ВСЯ торговля лида
на счёте (и движок MINT, и ручная на платформе). Ключ — id сделки брокера; сделка
привязана к Binodex-аккаунту (``buid``), не к tg: один аккаунт бывает у нескольких tg.

Фон: раз в ``SYNC_EVERY_S`` проходим все аккаунты с ЖИВЫМ токеном (refresh в фоне не
делаем — не гоняемся с движком за ротацией refresh-токена). Инкрементально: листаем
страницы от новых к старым, пока не упрёмся в уже известную сделку.
Точечно: ``sync_lead(tg_id)`` — перед карточкой лида в инбоксе (тут refresh можно,
лид активен прямо сейчас).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import aiosqlite
import httpx

from bot.db.database import _db_file
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.crypto import crypto

logger = logging.getLogger("binodex.trade_sync")

SYNC_EVERY_S = 10 * 60
PAGE = 100
MAX_PAGES = 60          # первый проход по аккаунту: до 6000 сделок на режим
# Лимит Binodex общий на IP: 600 запросов/мин (x-ratelimit-*), его же жрёт живой движок
# (открытие/поллинг сделок). Синк идёт гуськом, ≤~200/мин, и встаёт, если в окне осталось < RESERVE.
PACE_S = 0.3
RESERVE = 350
OWN_BUIDS = {127696}    # наш копитрейд-аккаунт (CONTEXT «СВОИ АККАУНТЫ») — не лидская торговля

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id          INTEGER PRIMARY KEY,     -- id сделки Binodex
    buid        INTEGER NOT NULL,        -- Binodex user id
    is_demo     INTEGER NOT NULL,
    amount      REAL NOT NULL,
    profit      REAL NOT NULL,           -- нетто: >0 плюс, <0 минус (= −amount), 0 возврат
    payout      REAL,
    asset_id    INTEGER,
    action      TEXT,
    open_ts     INTEGER,                 -- unix сек
    close_ts    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trades_buid ON trades(buid, is_demo, close_ts);
CREATE INDEX IF NOT EXISTS idx_trades_close ON trades(close_ts);
-- сделки, открытые движком MINT (id пишет trading_engine при открытии). Binodex источник не отдаёт:
-- сделка с open_ts >= mark_from и без записи тут = лид торговал РУКАМИ; до mark_from — «до разметки».
CREATE TABLE IF NOT EXISTS bot_trades (
    id          INTEGER PRIMARY KEY,
    tg_id       INTEGER,
    ts          INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_meta (k TEXT PRIMARY KEY, v TEXT);
"""
# Колонки, добавленные позже (старые БД получают их через ALTER): цены входа/выхода для
# таблицы сделок в карточках канала. Храним строкой, как пришло из API (без float).
LATE_COLUMNS = (
    ("open_price", "ALTER TABLE trades ADD COLUMN open_price TEXT"),
    ("close_price", "ALTER TABLE trades ADD COLUMN close_price TEXT"),
)

_ready = False
_mark_from: int | None = None


async def ensure_table() -> None:
    global _ready, _mark_from
    if _ready:
        return
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        await db.executescript(SCHEMA)
        async with db.execute("PRAGMA table_info(trades)") as cur:
            have = {r[1] for r in await cur.fetchall()}
        for col, ddl in LATE_COLUMNS:
            if col not in have:
                await db.execute(ddl)
        await db.execute("INSERT OR IGNORE INTO trade_meta (k, v) VALUES ('mark_from', ?)", (str(int(time.time())),))
        await db.commit()
        async with db.execute("SELECT v FROM trade_meta WHERE k='mark_from'") as cur:
            _mark_from = int((await cur.fetchone())[0])
    _ready = True


async def mark_bot(trade_id: Any, tg_id: int) -> None:
    """Движок открыл сделку → запомнить, что она ботовая. Сбой не трогает торговлю."""
    if not trade_id:
        return
    try:
        await ensure_table()
        async with aiosqlite.connect(_db_file(), timeout=30) as db:
            await db.execute("INSERT OR IGNORE INTO bot_trades (id, tg_id, ts) VALUES (?,?,?)",
                             (int(trade_id), tg_id, int(time.time())))
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("mark_bot trade=%s tg=%s failed: %s", trade_id, tg_id, exc)


def src_sql() -> str:
    """SQL-выражение источника сделки t.*: 'bot' / 'man' / 'old' (до разметки)."""
    return (f"CASE WHEN t.id IN (SELECT id FROM bot_trades) THEN 'bot' "
            f"WHEN t.open_ts >= {int(_mark_from or 0)} THEN 'man' ELSE 'old' END")


def _is_demo(r: dict[str, Any], asked: bool | None) -> bool:
    """Счёт сделки: поле is_demo строки; если API его не прислал — тот счёт, который мы запросили
    (``?is_demo=true/false`` отдаёт только этот счёт), а не «реальный» по умолчанию."""
    v = r.get("is_demo")
    if v is None:
        return bool(asked)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes")
    return bool(v)


def _row(buid: int, r: dict[str, Any], asked: bool | None = None) -> tuple | None:
    if r.get("close_price") is None or not r.get("close_timestamp"):
        return None
    return (int(r["id"]), buid, 1 if _is_demo(r, asked) else 0, float(r.get("amount") or 0),
            float(r.get("profit") or 0), float(r.get("payout") or 0), r.get("asset_id"),
            str(r.get("action") or ""), int((r.get("open_timestamp") or 0) // 1000),
            int(r["close_timestamp"] // 1000))


def _prices(r: dict[str, Any]) -> tuple | None:
    """(open_price, close_price, id) строками как в API — для UPDATE строк без цен."""
    if r.get("close_price") is None or r.get("id") is None:
        return None
    op = r.get("open_price")
    return (None if op is None else str(op), str(r["close_price"]), int(r["id"]))


class _Http:
    """Голый GET /broker/user/trades с учётом заголовков лимита (BrokerApi их не отдаёт)."""

    def __init__(self) -> None:
        self._c: httpx.AsyncClient | None = None
        self._base = ""

    async def __aenter__(self) -> "_Http":
        async with BrokerApi() as api:
            self._base = api._base
        self._c = httpx.AsyncClient(timeout=20, headers={"Accept": "application/json"})
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._c:
            await self._c.aclose()

    async def trades(self, token: str, **params: Any) -> dict[str, Any]:
        for _ in range(4):
            await asyncio.sleep(PACE_S)
            r = await self._c.get(f"{self._base}/broker/user/trades", params=params,
                                  headers={"Authorization": f"Bearer {token}"})
            left = int(r.headers.get("x-ratelimit-remaining") or 600)
            reset = int(r.headers.get("x-ratelimit-reset") or 0)
            if r.status_code == 429 or left < RESERVE:
                wait = max(int(r.headers.get("retry-after") or 0), reset - int(time.time()), 5)
                logger.info("trade sync: rate budget low (left=%s) → pause %ss", left, min(wait, 65))
                await asyncio.sleep(min(wait, 65))
                if r.status_code == 429:
                    continue
            if not r.is_success:
                raise BrokerError(f"trades HTTP {r.status_code}", status=r.status_code)
            return r.json()
        raise BrokerError("trades: rate limited")


async def _sync_account(api: Any, token: str, buid: int) -> int:
    """Новые закрытые сделки аккаунта (оба режима) → БД. Возвращает сколько добавлено."""
    added = 0
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        for flag in ("true", "false"):
            async with db.execute("SELECT COUNT(*) FROM trades WHERE buid=? AND is_demo=?",
                                  (buid, 1 if flag == "true" else 0)) as cur:
                have = (await cur.fetchone())[0]
            for page in range(MAX_PAGES):
                d = await api.trades(token, status="closed", is_demo=flag, limit=PAGE, offset=page * PAGE)
                rows = d.get("trades", d if isinstance(d, list) else []) or []
                batch = [x for x in (_row(buid, r, flag == "true") for r in rows) if x]
                if batch:
                    before = db.total_changes
                    await db.executemany(
                        "INSERT OR IGNORE INTO trades (id,buid,is_demo,amount,profit,payout,asset_id,"
                        "action,open_ts,close_ts) VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                    new = db.total_changes - before
                    added += new
                    # строки без is_demo, раньше записанные как реальные, — на запрошенный счёт
                    unlabeled = [(1 if flag == "true" else 0, int(r["id"]), buid) for r in rows
                                 if r.get("is_demo") is None and r.get("id") is not None]
                    if unlabeled:
                        await db.executemany("UPDATE trades SET is_demo=? WHERE id=? AND buid=?", unlabeled)
                    # цены — отдельным UPDATE (только где их ещё нет): не влияет на счёт «новых»
                    await db.executemany(
                        "UPDATE trades SET open_price=?, close_price=? WHERE id=? AND close_price IS NULL",
                        [x for x in (_prices(r) for r in rows) if x])
                    await db.commit()
                    # дошли до уже известных сделок (страница не целиком новая) → дальше всё старое
                    if have and new < len(batch):
                        break
                if len(rows) < PAGE:
                    break
    return added


async def _live_accounts() -> list[tuple[int, int, str]]:
    """(buid, tg_id, access_token) — по одному tg на аккаунт, токен ещё живой."""
    now = int(time.time())
    out: dict[int, tuple[int, int, str]] = {}
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        async with db.execute(
                "SELECT binodex_user_id, tg_id, access_token_enc, token_expires_at FROM leads "
                "WHERE binodex_user_id IS NOT NULL AND access_token_enc IS NOT NULL "
                "AND (token_expires_at IS NULL OR token_expires_at > ?) "
                "ORDER BY token_expires_at DESC", (now + 120,)) as cur:
            for buid, tg, enc, _exp in await cur.fetchall():
                if int(buid) in out:
                    continue
                try:
                    out[int(buid)] = (int(buid), int(tg), crypto.decrypt(enc))
                except Exception:  # noqa: BLE001 — битый токен: пропускаем
                    continue
    return list(out.values())


async def sync_all() -> tuple[int, int, int]:
    """Один проход по всем живым аккаунтам → (аккаунтов, новых сделок, ошибок)."""
    await ensure_table()
    accs = await _live_accounts()
    added = errs = 0
    async with _Http() as api:
        for buid, tg, tok in accs:   # гуськом: лимит общий с живым движком
            try:
                added += await _sync_account(api, tok, buid)
            except BrokerError as exc:
                errs += 1
                logger.debug("trade sync buid=%s tg=%s: %s", buid, tg, exc)
            except Exception as exc:  # noqa: BLE001 — один аккаунт не валит проход
                errs += 1
                logger.warning("trade sync buid=%s tg=%s failed: %s", buid, tg, exc)
    return len(accs), added, errs


async def sync_lead(tg_id: int) -> None:
    """Точечно добрать свежие сделки одного лида (с refresh токена). Тихо, без исключений."""
    try:
        from bot.db.database import get_lead
        from bot.services.auth import ensure_fresh_token
        await ensure_table()
        lead = await get_lead(tg_id) or {}
        buid = lead.get("binodex_user_id")
        if not buid:
            return
        tok = await ensure_fresh_token(tg_id)
        if not tok:
            return
        async with _Http() as api:
            await asyncio.wait_for(_sync_account(api, tok, int(buid)), timeout=20)
    except Exception as exc:  # noqa: BLE001 — карточка инбокса важнее
        logger.info("trade sync_lead tg=%s: %s", tg_id, exc)


async def lead_stats(tg_id: int) -> dict[str, Any] | None:
    """Сводка торговли лида: {'buid', 'own', 'demo': {...}, 'real': {...}} или None (не зареган)."""
    from bot.db.database import get_lead
    await ensure_table()
    lead = await get_lead(tg_id) or {}
    buid = lead.get("binodex_user_id")
    if not buid:
        return None
    day_ago = int(time.time()) - 86400
    out: dict[str, Any] = {"buid": int(buid), "own": int(buid) in OWN_BUIDS}
    async with aiosqlite.connect(_db_file(), timeout=30) as db:
        for key, demo in (("demo", 1), ("real", 0)):
            async with db.execute(
                    "SELECT COUNT(*), SUM(profit>0), SUM(profit<0), COALESCE(SUM(amount),0), "
                    "COALESCE(SUM(profit),0), MAX(close_ts), SUM(close_ts>=?), "
                    "SUM(close_ts>=? AND profit>0), SUM(close_ts>=? AND profit<0) "
                    "FROM trades WHERE buid=? AND is_demo=?",
                    (day_ago, day_ago, day_ago, int(buid), demo)) as cur:
                n, w, l, vol, pnl, last, n24, w24, l24 = await cur.fetchone()
            out[key] = {"n": n or 0, "w": w or 0, "l": l or 0, "vol": vol or 0.0, "pnl": pnl or 0.0,
                        "last": last, "n24": n24 or 0, "w24": w24 or 0, "l24": l24 or 0,
                        "src": {s: {"n": 0, "w": 0, "l": 0, "pnl": 0.0} for s in ("bot", "man", "old")}}
            async with db.execute(
                    f"SELECT {src_sql()} AS s, COUNT(*), SUM(profit>0), SUM(profit<0), COALESCE(SUM(profit),0) "
                    "FROM trades t WHERE buid=? AND is_demo=? GROUP BY s", (int(buid), demo)) as cur:
                for s, n, w, l, pnl in await cur.fetchall():
                    out[key]["src"][s] = {"n": n or 0, "w": w or 0, "l": l or 0, "pnl": pnl or 0.0}
    return out


def _wr(w: int, l: int) -> str:
    return f"{round(100 * w / (w + l))}%" if (w + l) else "—"


def _money(x: float) -> str:
    return f"{'+' if x >= 0 else '−'}${abs(x):,.2f}"


def _ago(ts: int | None) -> str:
    if not ts:
        return ""
    s = int(time.time()) - int(ts)
    if s < 3600:
        return f"{max(1, s // 60)}м назад"
    if s < 86400:
        return f"{s // 3600}ч назад"
    return f"{s // 86400}д назад"


def _bar(w: int, l: int) -> str:
    """WR полоской из 10 клеток: 🟩 плюс / 🟥 минус."""
    if not (w + l):
        return ""
    g = round(10 * w / (w + l))
    return "🟩" * g + "🟥" * (10 - g)


def _short_money(x: float) -> str:
    a = abs(x)
    v = f"{a / 1000:,.1f}k" if a >= 10000 else f"{a:,.0f}"
    return f"{'+' if x >= 0 else '−'}${v}"


def _verdict(st: dict[str, Any]) -> str:
    d, r = st["demo"], st["real"]
    if not d["n"] and not r["n"]:
        return "😴 <b>Ещё не торговал</b>"
    if not r["n"]:
        return "🎮 <b>Только демо</b> — на реал не перешёл"
    if r["pnl"] > 0:
        return f"🟢 <b>Реал в плюсе</b> {_money(r['pnl'])}"
    return f"🔴 <b>Реал в минусе</b> {_money(r['pnl'])}"


def _block(title: str, s: dict[str, Any], real: bool) -> str:
    if not s["n"]:
        return f"{title}\n<blockquote>сделок нет</blockquote>"
    avg = s["vol"] / s["n"] if s["n"] else 0
    pnl_icon = "💰" if s["pnl"] >= 0 else "💸"
    rows = [f"🎯 Win rate <b>{_wr(s['w'], s['l'])}</b>   ✅ {s['w']} · ❌ {s['l']}",
            _bar(s["w"], s["l"]),
            f"{pnl_icon} Итог <b>{_money(s['pnl'])}</b>",
            f"📈 Сделок <b>{s['n']}</b> · объём ${s['vol']:,.0f}" + (f" · ставка ~${avg:,.0f}" if real else "")]
    # ШЕФ 26.11: показываем только то, что точно. Бот/руками — лишь когда есть размеченные
    # сделки (с mark_from); старые неразмеченные не показываем вовсе.
    for k, lab in (("bot", "🤖 Ботом"), ("man", "✋ Руками")):
        x = s["src"][k]
        if x["n"]:
            rows.append(f"{lab}: <b>{x['n']}</b> сд · WR {_wr(x['w'], x['l'])} · {_money(x['pnl'])}")
    if s["n24"]:
        rows.append(f"⚡️ За 24ч: {s['n24']} сд · WR {_wr(s['w24'], s['l24'])}")
    rows.append(f"🕓 Последняя сделка {_ago(s['last'])}")
    return f"{title}\n<blockquote>" + "\n".join(r for r in rows if r) + "</blockquote>"


def card_lines(st: dict[str, Any] | None) -> str:
    """Карточка «Торговля лида» для закрепа/первой карточки темы (HTML)."""
    if st is None:
        return "📊 <b>ТОРГОВЛЯ ЛИДА</b>\n<blockquote>😶 Нет аккаунта Binodex — не зарегистрирован</blockquote>"
    head = "📊 <b>ТОРГОВЛЯ ЛИДА</b>"
    if st["own"]:
        head += "\n⚠️ <i>общий акк 127696 (копитрейд) — цифры не его личные</i>"
    return "\n\n".join([head, _verdict(st),
                        _block("💵 <b>РЕАЛ</b>", st["real"], True),
                        _block("🎮 <b>ДЕМО</b>", st["demo"], False)])


def short_tag(st: dict[str, Any] | None) -> str:
    """Строка под каждым сообщением лида: «💵 Реал 62% · 134 сд · +$58.1k  │  🎮 Демо 47% · 155 сд»."""
    if st is None:
        return ""
    r, d = st["real"], st["demo"]
    real = (f"{'🟢' if r['pnl'] >= 0 else '🔴'} Реал <b>{_wr(r['w'], r['l'])}</b> · {r['n']} сд · "
            f"{_short_money(r['pnl'])}") if r["n"] else "💵 Реал —"
    demo = f"🎮 Демо <b>{_wr(d['w'], d['l'])}</b> · {d['n']} сд" if d["n"] else "🎮 Демо —"
    tag = f"{real}  │  {demo}"
    real_m, demo_m = r["src"]["man"]["n"], d["src"]["man"]["n"]
    if real_m or demo_m:   # лид торгует сам — видно сразу
        tag += f"  │  ✋ руками: реал {real_m} · демо {demo_m}"
    return tag


async def scheduler_loop(bot: Any = None) -> None:  # noqa: ARG001 — сигнатура как у остальных лупов
    await asyncio.sleep(90)   # не толкаемся со стартом бота
    while True:
        t0 = time.time()
        try:
            n, added, errs = await sync_all()
            logger.info("trade sync: accounts=%s new_trades=%s errors=%s in %.0fs",
                        n, added, errs, time.time() - t0)
        except Exception as exc:  # noqa: BLE001
            logger.warning("trade sync pass failed: %s", exc)
        await asyncio.sleep(SYNC_EVERY_S)
