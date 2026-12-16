"""Durable editorial queue. Uncertain deliveries require review, never blind retry."""
import time
import hashlib
import hmac
from contextlib import asynccontextmanager

import aiosqlite
from bot.db.database import _db_file

SCHEMA = """
CREATE TABLE IF NOT EXISTS editor_channel (
 id INTEGER PRIMARY KEY CHECK(id=1), chat_id INTEGER NOT NULL, owner_id INTEGER NOT NULL,
 title TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, timezone TEXT NOT NULL DEFAULT 'Europe/Kyiv',
 hours TEXT NOT NULL DEFAULT '10:00,18:00', last_error TEXT
);
CREATE TABLE IF NOT EXISTS editor_post (
 id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, template_id INTEGER,
 body TEXT NOT NULL, category TEXT NOT NULL, due_at INTEGER NOT NULL,
 media_type TEXT, media_id TEXT,
 status TEXT NOT NULL DEFAULT 'queued', message_id INTEGER, error TEXT,
 created_at INTEGER NOT NULL, sent_at INTEGER, UNIQUE(chat_id,due_at)
);
CREATE INDEX IF NOT EXISTS editor_post_due ON editor_post(status,due_at);
CREATE TABLE IF NOT EXISTS editor_visit (
 post_id INTEGER NOT NULL, tg_id INTEGER NOT NULL, first_at INTEGER NOT NULL,
 PRIMARY KEY(post_id,tg_id)
);
"""


@asynccontextmanager
async def connection():
    async with aiosqlite.connect(_db_file(), timeout=10) as db:
        db.row_factory = aiosqlite.Row
        yield db


async def init():
    async with connection() as db:
        await db.executescript(SCHEMA)
        columns = {r[1] for r in await (await db.execute("PRAGMA table_info(editor_post)")).fetchall()}
        if 'media_type' not in columns:
            await db.execute("ALTER TABLE editor_post ADD COLUMN media_type TEXT")
        if 'media_id' not in columns:
            await db.execute("ALTER TABLE editor_post ADD COLUMN media_id TEXT")
        await db.execute("UPDATE editor_post SET status='uncertain',error='restart during delivery' WHERE status='sending'")
        await db.execute("UPDATE editor_channel SET enabled=0 WHERE EXISTS(SELECT 1 FROM editor_post WHERE status='uncertain')")
        await db.commit()


async def channel():
    async with connection() as db:
        row = await (await db.execute("SELECT * FROM editor_channel WHERE id=1")).fetchone()
        return dict(row) if row else None


async def attach(chat_id, owner_id, title):
    async with connection() as db:
        await db.execute("INSERT INTO editor_channel(id,chat_id,owner_id,title) VALUES(1,?,?,?) "
                         "ON CONFLICT(id) DO UPDATE SET chat_id=excluded.chat_id,owner_id=excluded.owner_id,"
                         "title=excluded.title,enabled=0,last_error=NULL", (chat_id, owner_id, title))
        await db.commit()


async def enable(value):
    async with connection() as db:
        await db.execute("UPDATE editor_channel SET enabled=?,last_error=NULL WHERE id=1", (int(value),))
        await db.commit()


async def schedule(zone, hours):
    async with connection() as db:
        await db.execute("UPDATE editor_channel SET timezone=?,hours=? WHERE id=1", (zone, hours))
        # Preserve custom drafts and evidence; rebuild only future templated queue.
        await db.execute("UPDATE editor_post SET status='cancelled',error='schedule_changed' WHERE status='queued' AND template_id IS NOT NULL AND due_at>?", (int(time.time()),))
        await db.commit()


async def enqueue(chat_id, body, category, due_at, template_id=None, status='queued', media_type=None, media_id=None):
    async with connection() as db:
        cur = await db.execute("INSERT INTO editor_post(chat_id,body,category,due_at,template_id,status,created_at,media_type,media_id) "
                               "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(chat_id,due_at) DO UPDATE SET body=excluded.body,"
                               "category=excluded.category,template_id=excluded.template_id,status=excluded.status,error=NULL "
                               "WHERE editor_post.status='cancelled' AND editor_post.error='schedule_changed' AND excluded.template_id IS NOT NULL",
                               (chat_id, body, category, due_at, template_id, status, int(time.time()), media_type, media_id))
        await db.commit()
        return cur.lastrowid if cur.rowcount else None


async def posts(chat_id, limit=12):
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM editor_post WHERE chat_id=? AND status IN ('queued','draft','uncertain','failed') "
                                      "ORDER BY due_at,id LIMIT ?", (chat_id, limit))).fetchall()
        return [dict(r) for r in rows]


async def claim(post_id=None, now=None, *, profit_revision=None, profit_owner=None):
    now = int(time.time()) if now is None else now
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        cfg = await (await db.execute("SELECT * FROM editor_channel WHERE id=1 AND enabled=1")).fetchone()
        if not cfg:
            return None
        unresolved = await (await db.execute("SELECT 1 FROM editor_post WHERE chat_id=? AND status IN ('sending','uncertain') LIMIT 1", (cfg['chat_id'],))).fetchone()
        if unresolved:
            return None
        if post_id is None:
            # Do not dump missed posts after downtime.
            await db.execute("UPDATE editor_post SET status='missed' WHERE status='queued' AND due_at<?", (now - 7200,))
            row = await (await db.execute("SELECT * FROM editor_post WHERE chat_id=? AND status='queued' AND category<>'profit' AND due_at<=? ORDER BY due_at LIMIT 1", (cfg['chat_id'], now))).fetchone()
        else:
            row = await (await db.execute("SELECT * FROM editor_post WHERE id=? AND chat_id=? AND status IN ('queued','draft','failed')", (post_id, cfg['chat_id']))).fetchone()
        if row and row["category"] == "profit":
            # Generic editor routes must not bypass the studio's exact-preview approval.
            expected = hashlib.sha256((row["body"] + (row["media_id"] or "")).encode()).hexdigest()[:16]
            if (post_id is None or row["status"] != "draft" or cfg["owner_id"] != profit_owner
                    or not profit_revision or not hmac.compare_digest(expected, profit_revision)):
                return None
        if row:
            await db.execute("UPDATE editor_post SET status='sending' WHERE id=?", (row['id'],))
        await db.commit()
        return dict(row) if row else None


async def finish(post_id, status, message_id=None, error=None):
    async with connection() as db:
        await db.execute("UPDATE editor_post SET status=?,message_id=?,error=?,sent_at=? WHERE id=? AND status='sending'",
                         (status, message_id, error, int(time.time()) if status == 'sent' else None, post_id))
        await db.commit()


async def visit(payload, tg_id):
    if not payload.startswith('bbch_') or not payload[5:].isdigit():
        return
    async with connection() as db:
        await db.execute("INSERT OR IGNORE INTO editor_visit(post_id,tg_id,first_at) SELECT id,?,? FROM editor_post WHERE id=? AND status='sent'", (tg_id, int(time.time()), int(payload[5:])))
        await db.commit()


async def metrics(chat_id):
    async with connection() as db:
        rows = await (await db.execute("SELECT p.id,p.status,p.category,p.message_id,COUNT(v.tg_id) AS visitors FROM editor_post p "
                                      "LEFT JOIN editor_visit v ON v.post_id=p.id WHERE p.chat_id=? GROUP BY p.id ORDER BY p.id DESC LIMIT 50", (chat_id,))).fetchall()
        return [dict(r) for r in rows]


async def resolve(post_id, chat_id):
    async with connection() as db:
        await db.execute("UPDATE editor_post SET status='reviewed',error='operator reviewed; no resend' WHERE id=? AND chat_id=? AND status='uncertain'", (post_id, chat_id))
        await db.commit()
