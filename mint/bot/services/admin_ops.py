"""Действия визуальной админки, которые меняют данные или пишут лидам (пачка 2 из «100 функций»).

- Минты: начисление/списание с обязательной причиной, атомарно, с журналом mint_adjust (66).
- Заметки менеджера на лиде (12), бан/разбан через antispam (15).
- Сообщение одному лиду (44) и рассылка по сегменту с тестом себе, историей и стоп-краном (31, 32, 45).
- Выгрузка лидов CSV (7) и резервная копия БД (92) — файлом в личку владельцу.
Всё вызывается только из web/admin_app.py после проверки роли «владелец»."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import tempfile
import time
from pathlib import Path

import aiosqlite

from bot.config import settings
from bot.editor.store import connection

logger = logging.getLogger("binodex.admin_ops")

MAX_MINT_ADJUST = 10_000
MAX_TEXT = 3500
SEND_DELAY_S = 0.05          # ≈20 сообщений/с — ниже лимита Telegram на массовую отправку
SCHEMA = """
CREATE TABLE IF NOT EXISTS mint_adjust(id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL,
 delta INTEGER NOT NULL, balance_after INTEGER NOT NULL, reason TEXT NOT NULL, actor INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS lead_note(id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL,
 text TEXT NOT NULL, actor INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS lead_note_tg ON lead_note(tg_id, created_at);
CREATE TABLE IF NOT EXISTS admin_broadcast(id INTEGER PRIMARY KEY AUTOINCREMENT, segment TEXT NOT NULL,
 text TEXT NOT NULL, button_text TEXT, button_url TEXT, status TEXT NOT NULL, total INTEGER NOT NULL DEFAULT 0,
 sent INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0, blocked INTEGER NOT NULL DEFAULT 0,
 actor INTEGER NOT NULL, created_at INTEGER NOT NULL, finished_at INTEGER);
"""
_running: dict[int, asyncio.Task] = {}


async def init() -> None:
    async with connection() as db:
        await db.executescript(SCHEMA)
        # рестарт посреди рассылки: не досылаем вслепую, помечаем прерванной (видно в истории)
        await db.execute("UPDATE admin_broadcast SET status='interrupted', finished_at=? WHERE status='sending'",
                         (int(time.time()),))
        await db.commit()


# ─────────────────────────── Минты ───────────────────────────

async def adjust_mints(tg_id: int, delta: int, reason: str, actor: int) -> dict:
    reason = (reason or "").strip()[:200]
    if not reason:
        return {"error": "Укажи причину"}
    if not isinstance(delta, int) or delta == 0 or abs(delta) > MAX_MINT_ADJUST:
        return {"error": f"Сумма от 1 до {MAX_MINT_ADJUST} (со знаком минус — списание)"}
    now = int(time.time())
    async with connection() as db:
        await db.executescript(SCHEMA)
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute("SELECT tokens FROM leads WHERE tg_id=?", (tg_id,))).fetchone()
        if not row:
            await db.rollback()
            return {"error": "Лид не найден"}
        before = int(row["tokens"])
        after = max(0, before + delta)   # списать больше, чем есть, нельзя — баланс не уходит в минус
        await db.execute("UPDATE leads SET tokens=?, updated_at=? WHERE tg_id=?", (after, now, tg_id))
        await db.execute("INSERT INTO mint_adjust(tg_id,delta,balance_after,reason,actor,created_at) VALUES(?,?,?,?,?,?)",
                         (tg_id, after - before, after, reason, actor, now))
        await db.commit()
    return {"before": before, "after": after, "applied": after - before}


async def mint_history(tg_id: int, limit: int = 20) -> list[dict]:
    async with connection() as db:
        await db.executescript(SCHEMA)
        rows = await (await db.execute("SELECT delta,balance_after,reason,actor,created_at FROM mint_adjust "
                                       "WHERE tg_id=? ORDER BY id DESC LIMIT ?", (tg_id, limit))).fetchall()
    return [dict(r) for r in rows]


# ─────────────────────────── заметки ───────────────────────────

async def add_note(tg_id: int, text: str, actor: int) -> list[dict]:
    text = (text or "").strip()[:1000]
    if text:
        async with connection() as db:
            await db.executescript(SCHEMA)
            await db.execute("INSERT INTO lead_note(tg_id,text,actor,created_at) VALUES(?,?,?,?)",
                             (tg_id, text, actor, int(time.time())))
            await db.commit()
    return await notes(tg_id)


async def notes(tg_id: int) -> list[dict]:
    async with connection() as db:
        await db.executescript(SCHEMA)
        rows = await (await db.execute("SELECT id,text,actor,created_at FROM lead_note WHERE tg_id=? "
                                       "ORDER BY id DESC LIMIT 50", (tg_id,))).fetchall()
    return [dict(r) for r in rows]


# ─────────────────────────── отправка ───────────────────────────

def _bot(parse_html: bool = False):
    """Отдельный Bot на токене MINT. parse_html=True — как у основного бота (bot/main.py):
    HTML по умолчанию, иначе подписи пушей с <b>/<tg-emoji> уходят сырыми тегами."""
    from aiogram import Bot
    if parse_html:
        from aiogram.client.default import DefaultBotProperties
        return Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    return Bot(settings.telegram_bot_token)


def _markup(button_text: str | None, button_url: str | None):
    if not (button_text and button_url):
        return None
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=button_text, url=button_url)]])


def _check_message(text: str, button_text: str, button_url: str) -> str | None:
    if not text or len(text) > MAX_TEXT:
        return f"Текст от 1 до {MAX_TEXT} символов"
    if bool(button_text) != bool(button_url):
        return "Для кнопки нужны и подпись, и ссылка"
    if button_url and not button_url.startswith("https://"):
        return "Ссылка кнопки должна начинаться с https://"
    if button_text and len(button_text) > 64:
        return "Подпись кнопки до 64 символов"
    return None


async def send_one(tg_id: int, text: str, button_text: str = "", button_url: str = "", bot=None) -> str:
    """'sent' | 'blocked' | 'failed'. Текст уходит как есть, без HTML-разметки."""
    from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
    own = bot is None
    bot = bot or _bot()
    try:
        for _ in range(3):
            try:
                await bot.send_message(tg_id, text, reply_markup=_markup(button_text, button_url), parse_mode=None)
                return "sent"
            except TelegramRetryAfter as exc:
                await asyncio.sleep(min(int(exc.retry_after) + 1, 60))
        return "failed"
    except TelegramForbiddenError:
        return "blocked"
    except Exception as exc:  # noqa: BLE001 — один лид не должен ронять рассылку
        logger.warning("admin send to %s failed: %s", tg_id, exc)
        return "failed"
    finally:
        if own:
            await bot.session.close()


async def message_lead(tg_id: int, text: str, button_text: str, button_url: str) -> dict:
    text, button_text, button_url = (text or "").strip(), (button_text or "").strip(), (button_url or "").strip()
    err = _check_message(text, button_text, button_url)
    if err:
        return {"error": err}
    return {"result": await send_one(tg_id, text, button_text, button_url)}


async def audience(segment: str) -> list[int]:
    from bot.services.admin_data import SEGMENTS
    if segment not in SEGMENTS:
        return []
    where = SEGMENTS[segment]
    sql = ("SELECT tg_id FROM leads WHERE " + where +
           " AND COALESCE(status,'')<>'bot' AND tg_id NOT IN (SELECT tg_id FROM banned)")
    async with connection() as db:
        await db.execute("CREATE TABLE IF NOT EXISTS banned (tg_id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, "
                         "reason TEXT, by_id INTEGER, prev_status TEXT, sample TEXT)")
        rows = await (await db.execute(sql, {"hot_since": int(time.time()) - 3600})).fetchall()
    return [int(r[0]) for r in rows]


async def start_broadcast(segment: str, text: str, button_text: str, button_url: str, actor: int,
                          *, sender=None) -> dict:
    from bot.services import runtime_flags
    text, button_text, button_url = (text or "").strip(), (button_text or "").strip(), (button_url or "").strip()
    err = _check_message(text, button_text, button_url)
    if err:
        return {"error": err}
    if runtime_flags.pushes_halted():
        return {"error": "Опущен стоп-кран: сначала возобнови рассылки"}
    if any(not t.done() for t in _running.values()):
        return {"error": "Уже идёт другая рассылка — дождись окончания"}
    ids = await audience(segment)
    if not ids:
        return {"error": "В сегменте никого нет"}
    async with connection() as db:
        await db.executescript(SCHEMA)
        cur = await db.execute("INSERT INTO admin_broadcast(segment,text,button_text,button_url,status,total,actor,created_at) "
                               "VALUES(?,?,?,?,'sending',?,?,?)",
                               (segment, text, button_text or None, button_url or None, len(ids), actor, int(time.time())))
        await db.commit()
        bid = cur.lastrowid
    _running[bid] = asyncio.create_task(_run(bid, ids, text, button_text, button_url, sender))
    return {"id": bid, "total": len(ids)}


async def _run(bid: int, ids: list[int], text: str, button_text: str, button_url: str, sender) -> None:
    from bot.services import runtime_flags
    bot = None if sender else _bot()
    counts = {"sent": 0, "failed": 0, "blocked": 0}
    status = "done"
    try:
        for i, tg_id in enumerate(ids, 1):
            if runtime_flags.pushes_halted():
                status = "stopped"
                break
            async with connection() as db:   # «Отменить» в панели
                row = await (await db.execute("SELECT status FROM admin_broadcast WHERE id=?", (bid,))).fetchone()
            if row and row["status"] == "cancelled":
                status = "cancelled"
                break
            res = await (sender(tg_id) if sender else send_one(tg_id, text, button_text, button_url, bot=bot))
            counts[res] = counts.get(res, 0) + 1
            if i % 20 == 0 or i == len(ids):
                await _progress(bid, counts)
            await asyncio.sleep(0 if sender else SEND_DELAY_S)
    except Exception:  # noqa: BLE001
        logger.exception("broadcast %s crashed", bid)
        status = "failed"
    finally:
        if bot is not None:
            await bot.session.close()
        await _progress(bid, counts, status)


async def _progress(bid: int, counts: dict, status: str | None = None) -> None:
    async with connection() as db:
        await db.execute("UPDATE admin_broadcast SET sent=?,failed=?,blocked=? WHERE id=?",
                         (counts["sent"], counts["failed"], counts["blocked"], bid))
        if status:
            await db.execute("UPDATE admin_broadcast SET status=CASE WHEN status='cancelled' THEN 'cancelled' ELSE ? END,"
                             "finished_at=? WHERE id=?", (status, int(time.time()), bid))
        await db.commit()


async def cancel_broadcast(bid: int) -> None:
    async with connection() as db:
        await db.execute("UPDATE admin_broadcast SET status='cancelled' WHERE id=? AND status='sending'", (bid,))
        await db.commit()


async def broadcasts(limit: int = 20) -> list[dict]:
    async with connection() as db:
        await db.executescript(SCHEMA)
        rows = await (await db.execute("SELECT id,segment,substr(text,1,120) AS preview,button_text,status,total,sent,failed,"
                                       "blocked,actor,created_at,finished_at FROM admin_broadcast ORDER BY id DESC LIMIT ?",
                                       (limit,))).fetchall()
    return [dict(r) for r in rows]


# ─────────────────────────── файлы владельцу ───────────────────────────

CSV_FIELDS = ("tg_id", "first_name", "email", "lang", "country", "src", "status", "funnel_step", "tokens",
              "binodex_user_id", "live_unlocked", "created_at")


async def leads_csv(segment: str = "all") -> bytes:
    from bot.services.admin_data import SEGMENTS
    where = SEGMENTS.get(segment, SEGMENTS["all"])
    async with connection() as db:
        rows = await (await db.execute("SELECT " + ",".join(CSV_FIELDS) + " FROM leads WHERE " + where +
                                       " ORDER BY created_at DESC", {"hot_since": int(time.time()) - 3600})).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_FIELDS)
    for r in rows:
        # защита от CSV-инъекции в Excel: значения, начинающиеся с = + - @, экранируем апострофом
        w.writerow(["'" + str(v) if isinstance(v, str) and v[:1] in "=+-@" else v for v in r])
    return buf.getvalue().encode("utf-8-sig")


async def send_file(uid: int, data: bytes, filename: str, caption: str) -> bool:
    from aiogram.types import BufferedInputFile
    bot = _bot()
    try:
        await bot.send_document(uid, BufferedInputFile(data, filename=filename), caption=caption, parse_mode=None)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("send file to %s failed: %s", uid, exc)
        return False
    finally:
        await bot.session.close()


async def db_backup_bytes() -> bytes:
    """Консистентная копия SQLite через backup API (без блокировки бота на время отправки)."""
    from bot.db.database import _db_file
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "mint-backup.db"
        async with aiosqlite.connect(_db_file()) as src, aiosqlite.connect(target) as dst:
            await src.backup(dst)
        if target.stat().st_size > 45 * 1024 * 1024:
            raise ValueError("База больше 45 МБ — Telegram не примет файл, нужна выгрузка другим способом")
        return target.read_bytes()
