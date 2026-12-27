"""Durable editorial queue. Uncertain deliveries require review, never blind retry."""
import time
import json
import re
from sqlite3 import OperationalError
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
CREATE TABLE IF NOT EXISTS editor_funnel_policy (
 chat_id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0, language TEXT NOT NULL DEFAULT 'ru', program TEXT
);
CREATE TABLE IF NOT EXISTS editor_quick_draft (
 chat_id INTEGER NOT NULL, request_id TEXT NOT NULL, post_id INTEGER NOT NULL,
 PRIMARY KEY(chat_id, request_id)
);
CREATE TABLE IF NOT EXISTS editor_funnel_retry (
 post_id INTEGER PRIMARY KEY, retry_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS editor_funnel_offer (
 chat_id INTEGER NOT NULL, offer_key TEXT NOT NULL, post_id INTEGER NOT NULL,
 PRIMARY KEY(chat_id,offer_key)
);
CREATE TABLE IF NOT EXISTS editor_bot_delivery (
 post_id INTEGER PRIMARY KEY, last_user INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0,
 finished INTEGER NOT NULL DEFAULT 0, delivered INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS editor_bot_mute (tg_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS editor_visit (
 post_id INTEGER NOT NULL, tg_id INTEGER NOT NULL, first_at INTEGER NOT NULL,
 mode TEXT,
 PRIMARY KEY(post_id,tg_id)
);
CREATE INDEX IF NOT EXISTS editor_visit_lead ON editor_visit(tg_id,first_at);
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
        await db.execute("CREATE INDEX IF NOT EXISTS editor_bot_sent ON editor_post(chat_id,status,media_type,sent_at)")
        policy_columns = {r[1] for r in await (await db.execute("PRAGMA table_info(editor_funnel_policy)")).fetchall()}
        if "program" not in policy_columns:
            await db.execute("ALTER TABLE editor_funnel_policy ADD COLUMN program TEXT")
        visit_columns = {r[1] for r in await (await db.execute("PRAGMA table_info(editor_visit)")).fetchall()}
        if "mode" not in visit_columns:
            await db.execute("ALTER TABLE editor_visit ADD COLUMN mode TEXT")
        await db.execute("UPDATE editor_post SET status='uncertain',error='restart during delivery' WHERE status='sending'")
        await db.execute("UPDATE editor_channel SET enabled=0 WHERE EXISTS(SELECT 1 FROM editor_post WHERE status='uncertain')")
        await db.commit()


async def upgrade_autopilot_schedule():
    """Bring persisted older automatic setups up to the current daily minimum."""
    from bot.editor import channel_funnel, service

    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        active = await (await db.execute(
            "SELECT c.chat_id,c.hours,f.program FROM editor_channel c "
            "JOIN editor_funnel_policy f USING(chat_id,owner_id) WHERE c.id=1 AND f.enabled=1",
        )).fetchone()
        if not active:
            return
        program = json.loads(active["program"]) if active["program"] else None
        if program and program.get("review"):
            return
        if not program:
            program = {"topics": list(channel_funnel.DEFAULT_TOPICS), "review": False,
                       "offers": True, "feed": True, "feed_since": int(time.time()), "slots": {}}
            await db.execute("UPDATE editor_funnel_policy SET program=? WHERE chat_id=?",
                             (json.dumps(program), active["chat_id"]))
        elif len(active["hours"].split(",")) < service.MIN_DAILY_EDITIONS and not program.get("feed_since"):
            program = {**program, "feed": True, "feed_since": int(time.time())}
            await db.execute("UPDATE editor_funnel_policy SET program=? WHERE chat_id=?",
                             (json.dumps(program), active["chat_id"]))
        hours = service.fill_daily_slots(active["hours"], program)
        await db.execute("UPDATE editor_channel SET hours=? WHERE id=1 AND hours<>?", (hours, hours))
        await db.commit()
        return service.daily_destination_counts(hours, program)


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


async def configure_funnel(chat_id, owner, enabled, language, program=None):
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        if program is not None and enabled and not program["review"]:
            current = await (await db.execute(
                "SELECT hours FROM editor_channel WHERE id=1 AND chat_id=? AND owner_id=?", (chat_id, owner),
            )).fetchone()
            if not current:
                return False
            from bot.editor.service import fill_daily_slots

            hours = fill_daily_slots(current["hours"], program)
            await db.execute("UPDATE editor_channel SET hours=? WHERE id=1", (hours,))
        cur = await db.execute(
            "INSERT INTO editor_funnel_policy(chat_id,owner_id,enabled,language,program) "
            "SELECT chat_id,owner_id,?,?,? FROM editor_channel WHERE id=1 AND chat_id=? AND owner_id=? "
            "ON CONFLICT(chat_id) DO UPDATE SET owner_id=excluded.owner_id,enabled=excluded.enabled,"
            "language=excluded.language,program=COALESCE(excluded.program,editor_funnel_policy.program)",
            (int(enabled), language, json.dumps(program) if program is not None else None, chat_id, owner),
        )
        await db.commit()
        return bool(cur.rowcount)


async def funnel_policy(cfg):
    async with connection() as db:
        row = await (await db.execute(
            "SELECT * FROM editor_funnel_policy WHERE chat_id=? AND owner_id=?",
            (cfg["chat_id"], cfg["owner_id"]),
        )).fetchone()
        if not row:
            return None
        policy = dict(row)
        policy["program"] = json.loads(policy["program"]) if policy["program"] else None
        return policy


def funnel_revision(chat_id, due_at, body, media):
    content = json.dumps([chat_id, due_at, body, media], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()


def _funnel_category(media, *, bonus=False):
    audience = json.loads(media).get("audience")
    if audience == "bot":
        return "funnel_bot"
    if audience == "both":
        return "funnel_both"
    return "funnel_bonus" if bonus else "funnel"


async def launch_bot_only(post_id, *, owner=None, revision=None):
    """Accept a bot-only draft once; None tells the caller to use the channel path."""
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute(
            "SELECT p.*,c.owner_id FROM editor_post p JOIN editor_channel c ON c.chat_id=p.chat_id "
            "WHERE p.id=? AND p.category='funnel_bot'", (post_id,),
        )).fetchone()
        if not row:
            return None
        if owner is not None and row["owner_id"] != owner:
            return False
        if revision is not None and revision != funnel_revision(row["chat_id"], row["due_at"], row["body"], row["media_id"]):
            return False
        if row["status"] == "sent":
            return True
        if row["status"] not in {"draft", "queued", "failed"}:
            return False
        now = int(time.time())
        expires = json.loads(row["media_id"]).get("expires")
        if expires and expires <= now:
            return False
        await db.execute("UPDATE editor_post SET status='sent',sent_at=?,error=NULL WHERE id=?", (now, post_id))
        await db.commit()
        return True


async def quick_draft(cfg, request_id, body, media):
    """Persist one manual draft per preview, without occupying an auto slot."""
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        current = await (await db.execute(
            "SELECT 1 FROM editor_channel WHERE id=1 AND chat_id=? AND owner_id=?",
            (cfg["chat_id"], cfg["owner_id"]),
        )).fetchone()
        if not current:
            return None
        existing = await (await db.execute(
            "SELECT p.* FROM editor_quick_draft q JOIN editor_post p ON p.id=q.post_id "
            "WHERE q.chat_id=? AND q.request_id=?", (cfg["chat_id"], request_id),
        )).fetchone()
        if existing:
            return dict(existing) if (existing["body"], existing["media_id"]) == (body, media) else None
        now = int(time.time())
        due_at = now
        while due_at % 60 == 0 or await (await db.execute(
            "SELECT 1 FROM editor_post WHERE chat_id=? AND due_at=?", (cfg["chat_id"], due_at),
        )).fetchone():
            due_at += 1
        cursor = await db.execute(
            "INSERT INTO editor_post(chat_id,body,category,due_at,created_at,status,media_type,media_id) "
            "VALUES(?,?,?,?,?,'draft','funnel',?)", (cfg["chat_id"], body, _funnel_category(media), due_at, now, media),
        )
        row = await (await db.execute("SELECT * FROM editor_post WHERE id=?", (cursor.lastrowid,))).fetchone()
        await db.execute("INSERT INTO editor_quick_draft VALUES(?,?,?)", (cfg["chat_id"], request_id, row["id"]))
        await db.commit()
        return dict(row)


async def slot_needs_generation(chat_id, due_at):
    async with connection() as db:
        row = await (await db.execute(
            "SELECT status,template_id FROM editor_post WHERE chat_id=? AND due_at=?", (chat_id, due_at),
        )).fetchone()
    return row is None or (row["status"] == "queued" and row["template_id"] is not None)


async def enqueue_funnel(cfg, due_at, body, media, *, offer=None, manual=False, expected_revision=None):
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        active = await (await db.execute(
            "SELECT f.enabled AS policy_enabled,f.language,f.program FROM editor_channel c "
            "LEFT JOIN editor_funnel_policy f USING(chat_id,owner_id) "
            "WHERE c.id=1 AND c.enabled=1 AND (? OR f.enabled=1) AND c.chat_id=? AND c.owner_id=? "
            "AND c.timezone=? AND c.hours=?",
            (manual, cfg["chat_id"], cfg["owner_id"], cfg["timezone"], cfg["hours"]),
        )).fetchone()
        if not active:
            return None
        program = json.loads(active["program"]) if active["program"] else None
        if "policy" in cfg:
            expected = cfg["policy"]
            if (active["policy_enabled"], active["language"], program) != (
                (expected or {}).get("enabled"), (expected or {}).get("language"), (expected or {}).get("program"),
            ):
                return None
        status = "draft" if not manual and (program or {}).get("review") else "queued"
        used = None
        if offer:
            used = await (await db.execute(
                "SELECT 1 FROM editor_funnel_offer WHERE chat_id=? AND offer_key=?",
                (cfg["chat_id"], offer[0]),
            )).fetchone()
        selected = offer if offer and not used else None
        if selected:
            _, body, media = selected
        if expected_revision is not None:
            queued = await (await db.execute(
                "SELECT id,body,media_id FROM editor_post WHERE chat_id=? AND due_at=? "
                "AND status='queued' AND media_type='funnel'", (cfg["chat_id"], due_at),
            )).fetchone()
            if queued:
                revision = funnel_revision(cfg["chat_id"], due_at, queued["body"], queued["media_id"])
                return queued["id"] if revision == expected_revision else None
            if funnel_revision(cfg["chat_id"], due_at, body, media) != expected_revision:
                return None
        category = _funnel_category(media, bonus=bool(selected))
        cur = await db.execute(
            "INSERT INTO editor_post(chat_id,body,category,due_at,status,created_at,media_type,media_id)"
            " VALUES(?,?,?,?,?,?,'funnel',?) ON CONFLICT(chat_id,due_at) DO UPDATE SET "
            "body=excluded.body,category=excluded.category,media_type='funnel',media_id=excluded.media_id,status=excluded.status,"
            "template_id=NULL WHERE editor_post.status='queued' AND editor_post.template_id IS NOT NULL",
            (cfg["chat_id"], body, category, due_at, status, int(time.time()), media),
        )
        if not cur.rowcount:
            if not manual:
                return None
            queued = await (await db.execute(
                "SELECT id FROM editor_post WHERE chat_id=? AND due_at=? AND status='queued' AND media_type='funnel'",
                (cfg["chat_id"], due_at),
            )).fetchone()
            return queued["id"] if queued else None
        row = await (await db.execute("SELECT id FROM editor_post WHERE chat_id=? AND due_at=?",
                                      (cfg["chat_id"], due_at))).fetchone()
        if selected:
            await db.execute("INSERT INTO editor_funnel_offer VALUES(?,?,?)", (cfg["chat_id"], selected[0], row["id"]))
        await db.commit()
        return row["id"]


async def funnel_slot_statuses(chat_id, since):
    """Slots already used, with only replaceable template rows and queued funnel posts eligible."""
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT due_at,status,template_id,media_type FROM editor_post WHERE chat_id=? AND due_at>=?",
            (chat_id, since),
        )).fetchall()
    return {row["due_at"]: row["status"] == "queued" and
            (row["media_type"] == "funnel" or row["template_id"] is not None) for row in rows}


async def funnel_queue_times(chat_id, since):
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT due_at FROM editor_post WHERE chat_id=? AND due_at>=? AND media_type='funnel' AND status='queued'",
            (chat_id, since),
        )).fetchall()
    return {row["due_at"] for row in rows}


async def posts(chat_id, limit=12):
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM editor_post WHERE chat_id=? AND status IN ('queued','draft','uncertain','failed') "
                                      "ORDER BY due_at,id LIMIT ?", (chat_id, limit))).fetchall()
        return [dict(r) for r in rows]


async def claim(post_id=None, now=None, *, profit_revision=None, profit_owner=None,
                allow_legacy=True, allow_funnel=False, manual_binding_owner=None, manual_revision=None, allow_queued_funnel=False):
    now = int(time.time()) if now is None else now
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        cfg = await (await db.execute("SELECT * FROM editor_channel WHERE id=1 AND enabled=1")).fetchone()
        if not cfg:
            return None
        unresolved = await (await db.execute("SELECT 1 FROM editor_post WHERE chat_id=? AND status IN ('sending','uncertain') LIMIT 1", (cfg['chat_id'],))).fetchone()
        if unresolved:
            return None
        if allow_funnel:
            policy = await (await db.execute(
                "SELECT enabled FROM editor_funnel_policy WHERE chat_id=? AND owner_id=?",
                (cfg["chat_id"], cfg["owner_id"]),
            )).fetchone()
            allow_funnel = bool(policy and policy["enabled"])
        if post_id is None:
            # Do not dump missed posts after downtime.
            await db.execute(
                "UPDATE editor_post SET status='missed' WHERE status='queued' AND category<>'funnel_bot' AND "
                "((media_type='funnel' AND due_at<?) OR due_at<?)", (now - 600, now - 7200),
            )
            row = await (await db.execute(
                "SELECT * FROM editor_post WHERE chat_id=? AND status='queued' AND category NOT IN ('profit','funnel_bot') "
                "AND due_at<=? AND ((media_type='funnel' AND ? AND due_at>=? AND "
                "COALESCE((SELECT retry_at FROM editor_funnel_retry WHERE post_id=editor_post.id),0)<=?) OR "
                "(COALESCE(media_type,'')<>'funnel' AND ? AND (template_id IS NULL OR NOT ?))) "
                "ORDER BY due_at LIMIT 1", (cfg['chat_id'], now, allow_funnel, now-600, now, allow_legacy, allow_funnel)
            )).fetchone()
        else:
            row = await (await db.execute("SELECT * FROM editor_post WHERE id=? AND chat_id=? AND status IN ('queued','draft','failed')", (post_id, cfg['chat_id']))).fetchone()
        if allow_queued_funnel and post_id is not None:
            allow_funnel = True
        if manual_binding_owner is not None:
            if (post_id is None or cfg["owner_id"] != manual_binding_owner or not row
                    or row["media_type"] != "funnel" or row["status"] not in {"queued", "draft"}):
                return None
            if manual_revision is not None:
                revision = funnel_revision(row["chat_id"], row["due_at"], row["body"], row["media_id"])
                if revision != manual_revision:
                    return None
            allow_funnel = True
        if post_id is not None and row and row["media_type"] == "funnel" and allow_funnel:
            retry = await (await db.execute(
                "SELECT retry_at FROM editor_funnel_retry WHERE post_id=?", (post_id,),
            )).fetchone()
            if retry and retry["retry_at"] > now:
                return None
        if row and ((row["media_type"] == "funnel" and not allow_funnel)
                    or (row["media_type"] != "funnel" and not allow_legacy)):
            return None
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


async def retry_funnel(post_id, retry_at, *, status="queued"):
    """An explicit rate limit permits retrying the same slot without a new post."""
    async with connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "INSERT INTO editor_funnel_retry VALUES(?,?) ON CONFLICT(post_id) "
            "DO UPDATE SET retry_at=excluded.retry_at", (post_id, retry_at),
        )
        await db.execute("UPDATE editor_post SET status=? WHERE id=? AND status='sending'", (status, post_id))
        await db.commit()


async def finish(post_id, status, message_id=None, error=None, *, pause_reason=None):
    async with connection() as db:
        updated = await db.execute(
            "UPDATE editor_post SET status=?,message_id=?,error=?,sent_at=? WHERE id=? AND status='sending'",
            (status, message_id, error, int(time.time()) if status == 'sent' else None, post_id),
        )
        if updated.rowcount and pause_reason:
            await db.execute(
                "UPDATE editor_channel SET enabled=0,last_error=? WHERE id=1 "
                "AND chat_id=(SELECT chat_id FROM editor_post WHERE id=?)", (pause_reason, post_id),
            )
        await db.commit()


def _entry_action(row, now, mode=None):
    if row["category"] not in {"funnel_bonus", "funnel", "funnel_bot", "funnel_both"}:
        return None
    spec = json.loads(row["media_id"])
    if mode:
        from bot.editor.product_story import allowed_destinations

        if mode in allowed_destinations(spec["kind"]):
            return mode
    if spec["kind"] in {"promo_bonus", "promo_reminder"} and (spec["expires"] or 0) > now:
        return "deposit"
    if spec["kind"] in {"deposit", "referral", "withdraw", "autotrade"}:
        return spec["kind"]
    return None


def campaign_payload(payload):
    match = re.fullmatch(r"bbch_([0-9]{1,19})(?:_([a-z]+))?", payload)
    if not match:
        return None
    post_id = int(match[1])
    return (post_id, match[2]) if 0 < post_id <= 2**63 - 1 else None


async def visit(payload, tg_id):
    parsed = campaign_payload(payload)
    if not parsed:
        return None
    post_id, mode = parsed
    async with connection() as db:
        row = await (await db.execute(
            "SELECT category,media_id FROM editor_post WHERE id=? AND status='sent'", (post_id,)
        )).fetchone()
        if not row:
            return None
        now = int(time.time())
        action = _entry_action(row, now, mode)
        if mode and mode != action:
            return None
        await db.execute(
            "INSERT INTO editor_visit(post_id,tg_id,first_at,mode) VALUES(?,?,?,?) "
            "ON CONFLICT(post_id,tg_id) DO UPDATE SET mode=excluded.mode "
            "WHERE excluded.mode IS NOT NULL", (post_id, tg_id, now, mode),
        )
        await db.commit()
        return action


async def followup(tg_id):
    """Resume a recently opened campaign after successful email verification."""
    now = int(time.time())
    async with connection() as db:
        try:
            row = await (await db.execute(
                "SELECT p.category,p.media_id,v.mode FROM editor_visit v JOIN editor_post p ON p.id=v.post_id "
                "WHERE v.tg_id=? AND v.first_at>=? AND p.status='sent' AND p.media_type='funnel' "
                "ORDER BY v.first_at DESC,p.id DESC LIMIT 1", (tg_id, now-3*86400),
            )).fetchone()
        except OperationalError as exc:
            if "no such table" not in str(exc) and "no such column" not in str(exc):
                raise
            return None
    return _entry_action(row, now, row["mode"]) if row else None


async def metrics(chat_id, *, include_conversions=False):
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT p.id,p.status,p.category,p.message_id,COUNT(v.tg_id) AS visitors FROM editor_post p "
            "LEFT JOIN editor_visit v ON v.post_id=p.id WHERE p.chat_id=? "
            "GROUP BY p.id ORDER BY p.id DESC LIMIT 50", (chat_id,),
        )).fetchall()
        stats = [dict(row) for row in rows]
        if not stats or not include_conversions:
            return stats
        ids = [row["id"] for row in stats]
        marks = ",".join("?" for _ in ids)
        conversions = await (await db.execute(
            "SELECT v.post_id,"
            "SUM(CASE WHEN EXISTS(SELECT 1 FROM postbacks r WHERE r.tg_id=l.tg_id "
            "AND r.event='register' AND r.created_at>=v.first_at) THEN 1 ELSE 0 END) AS registrations,"
            "SUM(CASE WHEN EXISTS(SELECT 1 FROM postbacks b WHERE b.tg_id=l.tg_id "
            "AND b.event IN ('ftd','first_deposit','first-deposit') AND b.created_at>=v.first_at) "
            "THEN 1 ELSE 0 END) AS first_deposits FROM editor_visit v "
            "JOIN leads l ON l.tg_id=v.tg_id AND l.src=('bbch_'||v.post_id) "
            f"WHERE v.post_id IN ({marks}) GROUP BY v.post_id", ids,
        )).fetchall()
        by_id = {row["post_id"]: row for row in conversions}
        for row in stats:
            counted = by_id.get(row["id"])
            row.update(registrations=counted["registrations"] if counted else 0,
                       first_deposits=counted["first_deposits"] if counted else 0)
        return stats


async def resolve(post_id, chat_id):
    async with connection() as db:
        result = await db.execute("UPDATE editor_post SET status='reviewed',error='operator reviewed; no resend' WHERE id=? AND chat_id=? AND status='uncertain'", (post_id, chat_id))
        await db.commit()
        return bool(result.rowcount)
