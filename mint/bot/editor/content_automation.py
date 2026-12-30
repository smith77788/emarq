"""Persistent, opt-in editorial automation; automated drafts, explicitly approved deliveries."""
import asyncio
from datetime import datetime, timezone
import json
import logging
import secrets
import time
from zoneinfo import ZoneInfo

from bot import admin_access
from bot.editor import campaign_posts, store
from bot.editor.content_formats import AUTO_TOPICS, TOPICS, artwork, promo_topic, topic_for, variants
from bot.editor.profit_design import THEMES
from bot.services import runtime_flags

log = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS content_policy (
 owner INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, hours TEXT NOT NULL DEFAULT '10:00,18:00',
 theme TEXT NOT NULL DEFAULT 'premium', results_mode TEXT NOT NULL DEFAULT 'off', language TEXT NOT NULL DEFAULT 'ru',
 button_text TEXT NOT NULL DEFAULT '', button_url TEXT NOT NULL DEFAULT '',
 last_error TEXT
);
CREATE TABLE IF NOT EXISTS content_job (
 owner INTEGER NOT NULL, slot TEXT NOT NULL, draft_id TEXT NOT NULL,
 PRIMARY KEY(owner,slot)
);
CREATE TABLE IF NOT EXISTS content_offer (
 draft_id TEXT PRIMARY KEY, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS content_delivery (
 draft_id TEXT PRIMARY KEY, owner INTEGER NOT NULL, revision TEXT NOT NULL,
 due_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', error TEXT
);
"""
_lock = asyncio.Lock()


async def init(db):
    from bot.editor.profit_web import init as init_drafts
    await init_drafts(db)
    await db.executescript(SCHEMA)


async def recover():
    async with store.connection() as db:
        await init(db)
        await db.execute("UPDATE content_delivery SET status='uncertain',error='restart during delivery' WHERE status='running'")
        await db.commit()


async def offer_expired(did, now=None):
    async with store.connection() as db:
        await db.executescript(SCHEMA)
        row=await (await db.execute("SELECT expires FROM content_offer WHERE draft_id=?",(did,))).fetchone()
    return bool(row and row["expires"] <= (int(time.time()) if now is None else now))


def parse_hours(value):
    from bot.editor.service import validate_schedule
    return validate_schedule("Europe/Kyiv",str(value))


async def save_draft(uid, mode, png, captions, *, slot=None, expires=None, button_text="", button_url=""):
    did=secrets.token_hex(16)
    async with store.connection() as db:
        await init(db)
        await db.execute("BEGIN IMMEDIATE")
        if slot:
            cur=await db.execute("INSERT OR IGNORE INTO content_job(owner,slot,draft_id) VALUES(?,?,?)",(uid,slot,did))
            if not cur.rowcount:
                await db.rollback()
                return None
            count=await (await db.execute("SELECT COUNT(*) FROM profit_web_draft WHERE owner=? AND status='draft'",(uid,))).fetchone()
            if count[0]>=12:
                await db.rollback()
                return None
        await db.execute("INSERT INTO profit_web_draft(id,owner,mode,image,captions,created,text,button_text,button_url) VALUES(?,?,?,?,?,?,?,?,?)",
                         (did,uid,mode,png,json.dumps(captions,ensure_ascii=False),int(time.time()),captions[0],button_text,button_url))
        if expires:
            await db.execute("INSERT INTO content_offer VALUES(?,?)",(did,expires))
        await db.commit()
    return did


async def reminder_too_early(did, mode, when):
    if mode != campaign_posts.REMINDER_MODE:
        return False
    async with store.connection() as db:
        await init(db)
        row = await (await db.execute("SELECT expires FROM content_offer WHERE draft_id=?", (did,))).fetchone()
    return row is None or when < row["expires"] - campaign_posts.REMINDER_SECONDS


async def handle(action,uid,body):
    from bot.editor.profit_web import valid_button
    if not await admin_access.allowed(uid,"owner"):
        return {"error":"Только владелец."}
    try:
        if action=="content_config":
            from bot.config import settings
            from bot.services.track_url import with_ref

            links = {"deposit": settings.platform_deposit_url,
                     "promo_bonus": settings.platform_deposit_url,
                     "promo_reminder": settings.platform_deposit_url,
                     "mini_app": settings.bot_public_url,
                     "feature": settings.broker_platform_url}
            defaults = {}
            for key, url in links.items():
                try:
                    if url:
                        valid_button("Open", url)
                        defaults[key] = with_ref(url)
                except ValueError:
                    continue
            page = body.get("page", 0)
            page = max(0, page) if type(page) is int else 0
            history = body.get("history") is True
            size = 20
            async with store.connection() as db:
                await init(db)
                p=await (await db.execute("SELECT * FROM content_policy WHERE owner=?",(uid,))).fetchone()
                where = (" WHERE d.owner=? AND ((? AND d.status NOT IN ('pending','running','uncertain')) "
                         "OR (NOT ? AND d.status IN ('pending','running','uncertain')))")
                params = (uid, history, history)
                total = (await (await db.execute("SELECT COUNT(*) FROM content_delivery d" + where, params)).fetchone())[0]
                page = min(page, max(0, (total - 1) // size))
                jobs=await (await db.execute(
                    "SELECT d.draft_id,d.due_at,d.status,d.error,p.text,p.target_name FROM content_delivery d "
                    "LEFT JOIN profit_web_draft p ON p.id=d.draft_id" + where +
                    " ORDER BY CASE WHEN ? THEN -d.due_at ELSE d.due_at END,d.draft_id LIMIT ? OFFSET ?",
                    (*params, history, size, page * size),
                )).fetchall()
            return {"campaigns":[{"id":k,"title":v,"offer":k in campaign_posts.OFFERS,"url":defaults.get(k,"")}
                                 for k,v in campaign_posts.FORMATS.items()],
                    "topics":[{"id":k,"title":v.title} for k,v in TOPICS.items()],
                    "themes":[{"id":k,"title":v[0]} for k,v in THEMES.items()],
                    "policy":dict(p) if p else {"enabled":0,"hours":"10:00,18:00","theme":"premium","results_mode":"off","language":"ru","button_text":"","button_url":"","last_error":None},
                    "deliveries":[dict(j) for j in jobs],
                    "pagination":{"page":page,"total":total,"size":size,"history":history}}
        if action=="content_policy":
            enabled=body.get("enabled")
            theme,mode=body.get("theme"),body.get("results_mode")
            language=body.get("language","ru")
            if type(enabled) is not bool or theme not in THEMES or mode not in {"off","real","demo"} or language not in {"ru","en"}:
                raise ValueError("Некорректные настройки.")
            hours=parse_hours(body.get("hours",""))
            bt,bu=(str(body.get(k,"")).strip() for k in ("button_text","button_url"))
            valid_button(bt,bu)
            async with store.connection() as db:
                await init(db)
                await db.execute("INSERT INTO content_policy(owner,enabled,hours,theme,results_mode,language,button_text,button_url) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(owner) DO UPDATE SET enabled=excluded.enabled,hours=excluded.hours,theme=excluded.theme,results_mode=excluded.results_mode,language=excluded.language,button_text=excluded.button_text,button_url=excluded.button_url,last_error=NULL",(uid,int(enabled),hours,theme,mode,language,bt,bu))
                await db.commit()
            await admin_access.audit(uid,"content_policy_saved")
            return {"ok":True}
        if action=="content_create":
            kind,theme=body.get("kind"),body.get("theme")
            language=body.get("language","ru")
            if language not in {"ru","en"}:
                raise ValueError("Выбери язык.")
            if theme not in THEMES:
                raise ValueError("Выбери оформление.")
            if kind in campaign_posts.FORMATS:
                from bot.services.track_url import with_ref

                campaign = campaign_posts.build(kind, language, body)
                button_url = with_ref(campaign_posts.field(body, "button_url", 2048))
                valid_button(campaign.button, button_url)
                mode = campaign_posts.REMINDER_MODE if kind == "promo_reminder" else campaign_posts.MODE
                async with _lock:
                    png = await asyncio.to_thread(campaign_posts.artwork, campaign, theme)
                    did = await save_draft(uid, mode, png, [campaign.caption], expires=campaign.expires,
                                           button_text=campaign.button, button_url=button_url)
                return {"id":did}
            expires=None
            if kind=="promo":
                topic=promo_topic(body.get("code",""),body.get("terms",""),body.get("expires",""),body.get("source",""),language=language)
                expires=int(datetime.fromisoformat(str(body["expires"]).replace("Z","+00:00")).timestamp())
            elif kind in TOPICS:
                topic=topic_for(kind,language)
            else:
                raise ValueError("Выбери формат.")
            async with _lock:
                png=await asyncio.to_thread(artwork,topic,theme)
                did=await save_draft(uid,"editorial",png,variants(topic),expires=expires)
            return {"id":did}
        if action=="content_schedule":
            did=str(body.get("id",""))
            revision=str(body.get("revision",""))
            when=datetime.fromisoformat(str(body.get("when","")).replace("Z","+00:00"))
            if when.tzinfo is None:
                raise ValueError("Нужен часовой пояс.")
            stamp=int(when.timestamp())
            now=int(time.time())
            if not now+60<=stamp<=now+30*86400:
                raise ValueError("Выбери время от минуты до 30 дней вперёд.")
            if await offer_expired(did,stamp):
                raise ValueError("Срок предложения истечёт до публикации.")
            async with store.connection() as db:
                await init(db)
                await db.execute("BEGIN IMMEDIATE")
                row=await (await db.execute("SELECT status,revision,mode FROM profit_web_draft WHERE id=? AND owner=?",(did,uid))).fetchone()
                if not row or row["status"]!="draft" or not revision or row["revision"]!=revision:
                    raise ValueError("Подготовь актуальный предпросмотр.")
                if row["mode"] == campaign_posts.REMINDER_MODE:
                    offer = await (await db.execute("SELECT expires FROM content_offer WHERE draft_id=?", (did,))).fetchone()
                    if not offer or stamp < offer["expires"] - campaign_posts.REMINDER_SECONDS:
                        raise ValueError("Запланируй напоминание на последние 3 часа акции.")
                if row["mode"] in {"example","capture"}:
                    raise ValueError("Условный пример нельзя планировать.")
                if str(row["mode"]).startswith("binodex"):
                    raise ValueError("Карточку Binodex отправь сразу: запланированные посты уходят без форматирования.")
                existing=await (await db.execute("SELECT status FROM content_delivery WHERE draft_id=?",(did,))).fetchone()
                if existing and existing["status"] not in {"pending","cancelled","failed"}:
                    raise ValueError("Доставка уже обрабатывается.")
                await db.execute("INSERT INTO content_delivery(draft_id,owner,revision,due_at,status) VALUES(?,?,?,?,'pending') ON CONFLICT(draft_id) DO UPDATE SET revision=excluded.revision,due_at=excluded.due_at,status='pending',error=NULL",(did,uid,revision,stamp))
                await db.commit()
            await admin_access.audit(uid,"content_scheduled")
            return {"ok":True}
        if action=="content_unschedule":
            async with store.connection() as db:
                await init(db)
                status = "uncertain" if body.get("reviewed") is True else "pending"
                target = "reviewed" if status == "uncertain" else "cancelled"
                cur=await db.execute("UPDATE content_delivery SET status=? WHERE draft_id=? AND owner=? AND status=?",
                                     (target, str(body.get("id","")), uid, status))
                await db.commit()
            return {"ok":bool(cur.rowcount)}
    except (ValueError,TypeError,OverflowError) as exc:
        return {"error":str(exc)}
    return {"error":"Неизвестная операция."}


async def generate_due(policy,now):
    """Use only the current slot (no catch-up bursts). Each slot has a durable key."""
    uid=policy["owner"]
    local=now.astimezone(ZoneInfo("Europe/Kyiv"))
    slots=policy["hours"].split(",")
    clock=local.strftime("%H:%M")
    if clock not in slots or not await admin_access.allowed(uid,"owner"):
        return None
    slot=f"{local.date().isoformat()}:{clock}"
    async with store.connection() as db:
        if await (await db.execute("SELECT 1 FROM content_job WHERE owner=? AND slot=?",(uid,slot))).fetchone():
            return None
    mode=policy["results_mode"]
    index=slots.index(clock)
    theme=policy["theme"]
    bt,bu=policy["button_text"],policy["button_url"]
    if mode!="off" and index==0:
        # Keep gains and losses together; describe the selection, not an account-wide total.
        from bot.editor.profit_handlers import fetch_results
        try:
            rows=await fetch_results(uid,mode,limit=100)
        except Exception as exc:
            rows=[]
            log.warning("Content results unavailable: %s",type(exc).__name__)
            async with store.connection() as db:
                await db.execute("UPDATE content_policy SET last_error=? WHERE owner=?",("Broker data unavailable; editorial fallback",uid))
                await db.commit()
        recent=[r for r in rows if 0<=(now-r.closed).total_seconds()<86400]
        if recent:
            from bot.editor.terminal_reports import render_report, report_captions
            ordered=sorted(recent,key=lambda r:(r.closed,r.trade_id),reverse=True)
            selected=list({r.trade_id:r for r in ordered}.values())[:8]
            png=await asyncio.to_thread(render_report,selected,mode,"history")
            captions=report_captions(selected,mode,policy["language"])
            return await save_draft(uid,mode,png,captions,slot=slot,button_text=bt,button_url=bu)
    topic=topic_for(AUTO_TOPICS[(local.date().toordinal()*3+index)%len(AUTO_TOPICS)],policy["language"])
    png=await asyncio.to_thread(artwork,topic,theme)
    return await save_draft(uid,"editorial",png,variants(topic),slot=slot,button_text=bt,button_url=bu)


async def deliver_due(now):
    from bot.editor.profit_web import handle as composer
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute("UPDATE content_delivery SET status='missed',error='slot expired' WHERE status='pending' AND due_at<?",(now-3600,))
        row=await (await db.execute("SELECT * FROM content_delivery WHERE status='pending' AND due_at<=? ORDER BY due_at LIMIT 1",(now,))).fetchone()
        if row:
            await db.execute("UPDATE content_delivery SET status='running' WHERE draft_id=?",(row["draft_id"],))
        await db.commit()
    if not row:
        return
    status,error="uncertain",None
    try:
        result=await composer("profit_send",row["owner"],{"id":row["draft_id"],"revision":row["revision"]})
        status=result.get("status","failed")
        error=result.get("error")
    except Exception as exc:
        error=type(exc).__name__
    finally:
        async with store.connection() as db:
            await db.execute("UPDATE content_delivery SET status=?,error=? WHERE draft_id=? AND status='running'",(status,error,row["draft_id"]))
            await db.commit()


async def tick():
    if runtime_flags.pushes_halted():
        return
    now=datetime.now(timezone.utc)
    async with store.connection() as db:
        await init(db)
        policies=await (await db.execute("SELECT * FROM content_policy WHERE enabled=1")).fetchall()
    for policy in policies:
        try:
            async with _lock:
                await generate_due(policy,now)
        except Exception as exc:
            log.warning("Content draft generation failed: %s",type(exc).__name__)
            async with store.connection() as db:
                await db.execute("UPDATE content_policy SET last_error=? WHERE owner=?",(type(exc).__name__,policy["owner"]))
                await db.commit()
    await deliver_due(int(time.time()))


SCHEDULER_TICK_S = 20


async def scheduler():
    # recover() must succeed before the first tick (it marks interrupted deliveries 'uncertain', so they are
    # not sent twice). A failure at startup, such as a locked SQLite file, used to end the scheduler for good.
    recovered = False
    while True:
        if not recovered:
            try:
                await recover()
                recovered = True
            except Exception:
                log.exception("Content Studio recovery failed, retry in %ss", SCHEDULER_TICK_S)
        if recovered:
            try:
                await tick()
            except Exception:
                log.exception("Content Studio scheduler tick failed")
        await asyncio.sleep(SCHEDULER_TICK_S)
