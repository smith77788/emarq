"""Данные и действия визуальной админки (мини-апп /admin-app). Только чтение БД + безопасные
переключатели; без правок балансов и реальных денег. Права проверяет web/admin_app.py."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bot.config import settings
from bot.db.database import funnel_counts, funnel_macro, get_lead, lead_journey
from bot.editor.store import connection

KYIV = ZoneInfo("Europe/Kyiv")
STARTED_AT = int(time.time())
DEPOSIT_EVENTS = ("deposit", "dep", "ftd", "redeposit", "rd")
SEGMENTS = {
    "all": "1=1",
    "unreg": "binodex_user_id IS NULL",
    "reg": "binodex_user_id IS NOT NULL AND COALESCE(live_unlocked,0)=0",
    "dep": "COALESCE(live_unlocked,0)=1",
    "hot": "funnel_step='C2' AND COALESCE(live_unlocked,0)=0 AND step_since>=:hot_since",
}
PAGE = 30
# Поля лида, которые видит панель (без токенов и служебного).
LEAD_FIELDS = ("tg_id", "first_name", "email", "lang", "country", "src", "status", "mode", "tokens",
               "binodex_user_id", "live_unlocked", "funnel_step", "step_since", "demo_sessions",
               "ref_by", "created_at", "updated_at")
_DEP_IN = ",".join("?" for _ in DEPOSIT_EVENTS)  # плейсхолдеры; значения идут параметрами


def _cents(value) -> int:
    """SUM(usd) из SQLite → целые центы (без float в расчётах панели)."""
    return int(value or 0)


async def _scalar(db, sql: str, args=()) -> int:
    row = await (await db.execute(sql, args)).fetchone()
    return int(row[0] or 0) if row else 0


def _day_start(days_ago: int) -> int:
    now = datetime.now(KYIV)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return int(start.timestamp())


async def overview() -> dict:
    from bot.services import bot_links, runtime_flags
    now = int(time.time())
    macro = await funnel_macro()
    async with connection() as db:
        new_24h = await _scalar(db, "SELECT COUNT(*) FROM leads WHERE created_at>=?", (now - 86400,))
        new_7d = await _scalar(db, "SELECT COUNT(*) FROM leads WHERE created_at>=?", (now - 7 * 86400,))
        dep = {}
        for label, since in (("24h", now - 86400), ("7d", now - 7 * 86400), ("30d", now - 30 * 86400)):
            row = await (await db.execute(
                f"SELECT COUNT(*), COUNT(DISTINCT tg_id), CAST(ROUND(COALESCE(SUM(usd),0)*100) AS INTEGER) "
                f"FROM postbacks WHERE event IN ({_DEP_IN}) AND created_at>=?", (*DEPOSIT_EVENTS, since))).fetchone()
            dep[label] = {"count": int(row[0]), "leads": int(row[1]), "cents": _cents(row[2])}
        hot = await _scalar(db, "SELECT COUNT(*) FROM leads WHERE funnel_step='C2' AND COALESCE(live_unlocked,0)=0 "
                                "AND step_since>=?", (now - 3600,))
        series = []
        for d in range(13, -1, -1):
            a, b = _day_start(d), _day_start(d - 1)
            leads_n = await _scalar(db, "SELECT COUNT(*) FROM leads WHERE created_at>=? AND created_at<?", (a, b))
            dep_n = await _scalar(db, f"SELECT COUNT(DISTINCT tg_id) FROM postbacks WHERE event IN ({_DEP_IN}) "
                                      "AND created_at>=? AND created_at<?", (*DEPOSIT_EVENTS, a, b))
            series.append({"day": datetime.fromtimestamp(a, KYIV).strftime("%d.%m"), "leads": leads_n, "deposits": dep_n})
    return {"macro": macro, "new_24h": new_24h, "new_7d": new_7d, "deposits": dep, "hot": hot,
            "series": series, "funnel": await funnel(),
            "manager_ok": bool(bot_links.manager_url()), "halted": runtime_flags.pushes_halted()}


async def funnel() -> list[dict]:
    from bot.services.funnel_labels import _FUNNEL_STEPS, _STEP_LABEL
    counts = await funnel_counts()
    return [{"step": s, "label": _STEP_LABEL.get(s, s), "count": counts.get(s, 0)} for s in _FUNNEL_STEPS]


async def leads(q: str = "", segment: str = "all", page: int = 0) -> dict:
    segment = segment if segment in SEGMENTS else "all"
    page = max(0, min(int(page or 0), 10000))
    where = [SEGMENTS[segment]]
    args: dict = {"hot_since": int(time.time()) - 3600, "lim": PAGE, "off": page * PAGE}
    q = (q or "").strip()[:64]
    if q:
        if q.lstrip("@").isdigit():
            where.append("(tg_id=:qn OR binodex_user_id=:qn)")
            args["qn"] = int(q.lstrip("@"))
        else:
            where.append("(LOWER(COALESCE(email,'')) LIKE :ql OR LOWER(COALESCE(first_name,'')) LIKE :ql)")
            args["ql"] = "%" + q.lower().lstrip("@").replace("%", "").replace("_", "") + "%"
    sql_where = " AND ".join(where)
    async with connection() as db:
        total = await _scalar(db, f"SELECT COUNT(*) FROM leads WHERE {sql_where}", args)
        rows = await (await db.execute(
            f"SELECT tg_id,first_name,email,lang,country,funnel_step,tokens,COALESCE(live_unlocked,0) AS dep,"
            f"binodex_user_id,created_at FROM leads WHERE {sql_where} ORDER BY created_at DESC LIMIT :lim OFFSET :off",
            args)).fetchall()
    return {"total": total, "page": page, "pages": (total + PAGE - 1) // PAGE,
            "items": [dict(r) | {"reg": r["binodex_user_id"] is not None} for r in rows]}


async def lead(tg_id: int) -> dict | None:
    row = await get_lead(tg_id)
    if not row:
        return None
    data = {k: row.get(k) for k in LEAD_FIELDS}
    data["oauth"] = bool(row.get("access_token_enc"))
    async with connection() as db:
        pbs = await (await db.execute(
            "SELECT event, CAST(ROUND(COALESCE(usd,0)*100) AS INTEGER) AS cents, created_at FROM postbacks "
            "WHERE tg_id=? ORDER BY created_at DESC LIMIT 30", (tg_id,))).fetchall()
        refs = await _scalar(db, "SELECT COUNT(*) FROM leads WHERE ref_by=?", (tg_id,))
    data["postbacks"] = [dict(p) for p in pbs]
    data["referrals"] = refs
    data["journey"] = [{"ts": ts, "kind": kind, "action": action, "detail": detail}
                       for ts, kind, action, detail in await lead_journey(tg_id, limit=120)]
    return data


async def partner_stats() -> dict:
    from bot.services.partner_api import PartnerApi, PartnerApiError
    if not settings.partner_api_key:
        return {"ok": False, "error": "Partner API не настроен"}
    try:
        async with PartnerApi(settings.partner_api_url, settings.partner_api_key) as api:
            o = await api.stats_overall()
            t = await api.stats_today()
    except PartnerApiError as exc:
        return {"ok": False, "error": str(exc)[:200]}
    return {"ok": True, "overall": {"clicks": o.clicks, "registrations": o.registrations, "ftd": o.ftd,
                                    "deposits": o.deposits_count},
            "today": {"clicks": t.get("clicks", 0), "registrations": t.get("registrations", 0),
                      "deposits": t.get("depositsCount", 0), "traders": t.get("traders", 0)}}


async def system() -> dict:
    from bot.services import bot_links, runtime_flags
    async with connection() as db:
        check = (await (await db.execute("PRAGMA quick_check")).fetchone())[0]
    try:
        size = os.path.getsize(settings.db_path)
    except OSError:
        size = 0
    sha = os.environ.get("RAILWAY_GIT_COMMIT_SHA", "")
    return {"db": check, "db_mb": round(size / 1_048_576, 1),
            "version": sha[:7] or "локально", "branch": os.environ.get("RAILWAY_GIT_BRANCH", ""),
            "deploy": os.environ.get("RAILWAY_DEPLOYMENT_ID", "")[:8],
            "uptime_s": int(time.time()) - STARTED_AT,
            "broker": settings.broker_ready, "partner": bool(settings.partner_api_key),
            "live_trading": settings.live_trading_enabled,
            "manager_ok": bool(bot_links.manager_url()), "halted": runtime_flags.pushes_halted()}


async def audit(limit: int = 60) -> list[dict]:
    async with connection() as db:
        rows = await (await db.execute(
            "SELECT actor,action,target,created_at FROM admin_audit ORDER BY id DESC LIMIT ?", (limit,))).fetchall()
    return [dict(r) for r in rows]


async def roles() -> dict:
    async with connection() as db:
        rows = await (await db.execute("SELECT tg_id,role,created_at FROM admin_role ORDER BY created_at DESC")).fetchall()
    return {"owners": settings.admin_ids, "items": [dict(r) for r in rows]}


async def channel(page=0, history=False) -> dict:
    from bot.editor import channel_funnel, service, store
    from bot.services import runtime_flags

    cfg = await store.channel()
    if not cfg:
        return {"connected": False}
    from bot.services.post_edit import plain

    policy = await store.funnel_policy(cfg)
    funnel_enabled = bool(policy and policy["enabled"])
    program = (policy or {}).get("program")
    cfg = {**cfg, "policy": policy}
    zone = ZoneInfo(cfg["timezone"])
    now = datetime.now(timezone.utc)
    today = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    async with connection() as db:
        delivered = await (await db.execute(
            "SELECT COALESCE(SUM(p.category<>'funnel_bot'),0), COALESCE(SUM(d.delivered),0), "
            "COALESCE(SUM(d.failed),0), COALESCE(SUM(d.delivered>0),0) "
            "FROM editor_post p LEFT JOIN editor_bot_delivery d ON d.post_id=p.id "
            "WHERE p.chat_id=? AND p.status='sent' AND p.media_type='funnel' AND p.sent_at>=?",
            (cfg["chat_id"], int(today.timestamp())),
        )).fetchone()
        pending = await (await db.execute(
            "SELECT status FROM editor_post WHERE chat_id=? AND status IN ('sending','uncertain') "
            "ORDER BY status DESC,id LIMIT 1", (cfg["chat_id"],),
        )).fetchone()
        last = await (await db.execute(
            "SELECT sent_at FROM editor_post WHERE chat_id=? AND status='sent' AND sent_at IS NOT NULL "
            "ORDER BY sent_at DESC LIMIT 1", (cfg["chat_id"],),
        )).fetchone()
        where = (" FROM editor_post WHERE chat_id=? AND category<>'profit' AND "
                 "((? AND status NOT IN ('queued','draft','failed','uncertain','sending')) OR "
                 "(NOT ? AND status IN ('queued','draft','failed','uncertain','sending') "
                 "AND NOT (? AND status='queued' AND template_id IS NOT NULL)))")
        params = (cfg["chat_id"], history, history, funnel_enabled)
        total = (await (await db.execute("SELECT COUNT(*)" + where, params)).fetchone())[0]
        size = 20
        page = min(max(0, page), max(0, (total - 1) // size))
        rows = await (await db.execute(
            "SELECT id,status,due_at,body,media_type,media_id" + where +
            " ORDER BY CASE WHEN ? THEN -due_at END, CASE WHEN NOT ? THEN status NOT IN ('uncertain','sending') END,"
            " due_at,id LIMIT ? OFFSET ?",
            (*params, history, history, size, page * size),
        )).fetchall()
    posts = []
    for r in rows:
        campaign = channel_funnel.unpack(r)[0] if r["media_type"] == "funnel" else None
        posts.append({"id": r["id"], "status": r["status"], "due_at": r["due_at"], "media_type": r["media_type"],
                      "local": datetime.fromtimestamp(r["due_at"], zone).strftime("%Y-%m-%dT%H:%M"),
                      "format": campaign.kind if campaign else r["media_type"],
                      "audience": campaign.audience if campaign else None,
                      "preview": campaign.caption if campaign else plain(r["body"])})
    slots = await channel_funnel.scheduled_slots(cfg, now)
    slot = next((slot for slot, eligible in slots if eligible is not False), None)
    upcoming = []
    language = policy["language"] if policy else "ru"
    if funnel_enabled and not history and page == 0:
        # An eligible legacy template can still be replaced by the autopilot.
        saved = await store.funnel_queue_times(cfg["chat_id"], int(now.timestamp()) - 599)
        for (at, index), eligible in slots:
            stamp = int(at.timestamp())
            if eligible is not False and stamp not in saved:
                post, _ = channel_funnel.plan_slot(cfg, language, now, (at, index))
                campaign, _ = channel_funnel.unpack(post)
                topic = channel_funnel.slot_topic(cfg, (at, index))
                upcoming.append({"slot": stamp, "when": at.strftime("%d.%m.%Y %H:%M"),
                                 "topic": channel_funnel.TOPICS.get(topic), "day": at.date().isoformat(),
                                 "channel_only": campaign.channel_only, "audience": campaign.audience,
                                 "title": campaign.caption.splitlines()[0]})
    if runtime_flags.pushes_halted():
        mode = "halted"
    elif pending:
        mode = pending["status"]
    elif not cfg["enabled"]:
        mode = "rejected" if cfg["last_error"] == "telegram_rejected" else "paused"
    else:
        mode = ("review" if (program or {}).get("review") else "auto") if funnel_enabled else "manual"
    delivery = {
        "mode": mode,
        "next": slot[0].strftime("%d.%m.%Y %H:%M") if slot else None,
        "last": datetime.fromtimestamp(last["sent_at"], zone).strftime("%d.%m.%Y %H:%M") if last else None,
    }
    planned_channel, planned_bot = service.daily_destination_counts(cfg["hours"], program or {})
    return {"connected": True, "title": cfg["title"], "enabled": bool(cfg["enabled"]), "delivery": delivery,
            "today": {"channel": delivered[0], "dm": delivered[1], "dm_failed": delivered[2],
                      "scheduled": planned_channel, "scheduled_bot": planned_bot, "bot_editions": delivered[3]},
            "funnel": {"enabled": funnel_enabled, "language": language, "program": program,
                       "topics": channel_funnel.TOPICS, "defaults": channel_funnel.DEFAULT_TOPICS,
                       "offers": {
                           "bonus": channel_funnel.live_offer(now, language) is not None,
                           "reminder": channel_funnel.live_offer(now, language, reminder=True) is not None,
                           "contest": channel_funnel.live_contest(program, language, now) is not None,
                       }},
            "timezone": cfg["timezone"], "hours": cfg["hours"], "posts": posts, "upcoming": upcoming,
            "pagination": {"page": page, "total": total, "size": size, "history": history}}
