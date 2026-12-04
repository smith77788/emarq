"""Autopilot: runs the viral layer (Live Hall, MINT AI cards, World Round, inline menu) by itself.

• Supervisor: every background service runs under a watchdog. A crashed or silent
  service (no heartbeat for HANG_PERIODS × its period) is restarted with backoff;
  repeated restarts alert the admins.
• Load control: Telegram flood answers (429) shrink the live-hall cap and slow the
  edit pace; a quiet spell restores them step by step.
• Quote health: no successful broker quote for QUOTE_ALERT_S → one alert, and one
  "recovered" message when quotes return.
• Housekeeping once a day; a morning report to the admins.
• Switches (features on/off, the hall cap) live in the database and apply at once;
  admins change them with /autopilot.
Every decision is written to the event journal shown in /autopilot.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

import aiosqlite

from bot.db.database import _db_file

logger = logging.getLogger(__name__)
KYIV = ZoneInfo("Europe/Kyiv")

WATCH_S = 15                 # watchdog period
HANG_PERIODS = 12            # no heartbeat for this many periods → hung
MIN_HANG_S = 90
BACKOFF = (5, 15, 60, 300)   # restart delays
RESTART_ALERT = 3            # restarts within RESTART_WINDOW_S → alert
RESTART_WINDOW_S = 1800
FLOOD_WINDOW_S = 300
FLOOD_SHED = 3               # flood answers in the window → shed load
CALM_S = 900                 # no floods this long → recover one step
QUOTE_ALERT_S = 300
ALERT_COOLDOWN_S = 1800      # the same alert at most once per this
REPORT_HOUR = 10             # morning report, Kyiv (minute 5, after the daily stats)
CLEAN_HOUR = 4
EVENTS_KEEP = 500

FEATURES = ("hall", "ai_cards", "round", "charts", "retention", "channel", "challenge", "chats", "welcome",
            "comments", "results")
DEFAULTS: dict[str, str] = {"hall": "1", "ai_cards": "1", "round": "1", "charts": "1", "retention": "1",
                             "channel": "1", "challenge": "1", "chats": "1",
                             "welcome": "1", "comments": "1", "hall_cap": "200", "channel_id": "-1002543037021",
                             # real-results posts (results.py): off until the owner names the account(s)
                             "results": "1", "results_buids": "", "results_demo": "0"}
CAP_MIN, CAP_MAX = 20, 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS autopilot_setting (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS autopilot_event (
 id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, level TEXT NOT NULL, service TEXT NOT NULL, text TEXT NOT NULL
);
"""


@asynccontextmanager
async def connection():
    async with aiosqlite.connect(_db_file(), timeout=10) as db:
        db.row_factory = aiosqlite.Row
        yield db


# ─────────────────────────── state ───────────────────────────

@dataclass
class Service:
    name: str
    period: float
    factory: Callable[[], Awaitable[None]] | None = None
    task: asyncio.Task | None = None
    last_beat: float = 0.0
    started_at: float = 0.0
    restarts: deque = field(default_factory=lambda: deque(maxlen=20))
    last_error: str = ""

    @property
    def hang_after(self) -> float:
        return max(MIN_HANG_S, HANG_PERIODS * self.period)


@dataclass
class State:
    settings: dict[str, str] = field(default_factory=lambda: dict(DEFAULTS))
    services: dict[str, Service] = field(default_factory=dict)
    floods: deque = field(default_factory=lambda: deque(maxlen=200))
    shed: float = 1.0                 # share of the configured cap allowed now (0.1 … 1)
    pace: float = 1.0                 # multiplier of the hall edit interval (1 … 3)
    last_flood: float = 0.0
    last_shift: float = 0.0
    quote_ok: float = 0.0
    fail_since: float = 0.0           # first failed quote since the last good one
    quote_alerted: bool = False
    alerts: dict[str, float] = field(default_factory=dict)
    bot: object | None = None


S = State()


def reset() -> None:
    """Fresh state (tests)."""
    global S
    S = State()


# ─────────────────────────── settings ───────────────────────────

async def init() -> None:
    async with connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()
        rows = await (await db.execute("SELECT key, value FROM autopilot_setting")).fetchall()
    S.settings = {**DEFAULTS, **{r["key"]: r["value"] for r in rows}}


def enabled(feature: str) -> bool:
    return S.settings.get(feature, DEFAULTS.get(feature, "1")) == "1"


def configured_cap() -> int:
    try:
        return max(CAP_MIN, min(CAP_MAX, int(S.settings.get("hall_cap", DEFAULTS["hall_cap"]))))
    except ValueError:
        return int(DEFAULTS["hall_cap"])


def live_cap() -> int:
    """The hall cap in force now: the configured cap scaled down while Telegram pushes back."""
    return max(1, int(configured_cap() * S.shed))


def pace() -> float:
    return S.pace


async def set_setting(key: str, value: str, who: int | None = None) -> None:
    if key not in DEFAULTS:
        raise KeyError(key)
    async with connection() as db:
        await db.execute("INSERT INTO autopilot_setting(key,value,updated_at) VALUES(?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                         (key, value, int(time.time())))
        await db.commit()
    S.settings[key] = value
    await event("info", "control", f"{key} → {value}" + (f" (admin {who})" if who else ""))


async def toggle(feature: str, who: int | None = None) -> bool:
    on = not enabled(feature)
    await set_setting(feature, "1" if on else "0", who)
    return on


# ─────────────────────────── journal & alerts ───────────────────────────

async def event(level: str, service: str, text: str, now: float | None = None) -> None:
    logger.log(logging.WARNING if level != "info" else logging.INFO, "autopilot %s: %s", service, text)
    try:
        async with connection() as db:
            await db.execute("INSERT INTO autopilot_event(at,level,service,text) VALUES(?,?,?,?)",
                             (int(time.time() if now is None else now), level, service, text[:500]))
            await db.execute("DELETE FROM autopilot_event WHERE id <= (SELECT MAX(id) FROM autopilot_event) - ?",
                             (EVENTS_KEEP,))
            await db.commit()
    except aiosqlite.Error as exc:
        logger.warning("autopilot journal failed: %s", exc)


async def events(limit: int = 10) -> list[dict]:
    async with connection() as db:
        rows = await (await db.execute("SELECT * FROM autopilot_event ORDER BY id DESC LIMIT ?", (limit,))).fetchall()
        return [dict(r) for r in rows]


async def owners() -> list[int]:
    """Who runs the bot: ADMIN_TG_IDS plus owners enrolled with the setup code (admin_role)."""
    from bot.config import settings
    ids = list(settings.admin_ids)
    try:
        async with connection() as db:
            rows = await (await db.execute("SELECT tg_id FROM admin_role WHERE role='owner'")).fetchall()
        ids += [int(r[0]) for r in rows if int(r[0]) not in ids]
    except aiosqlite.OperationalError:
        pass                                   # admin_role not created yet
    return ids


async def is_owner(uid: int) -> bool:
    return uid in await owners()


async def alert(key: str, text: str, now: float | None = None) -> bool:
    """Tell the admins, at most once per ALERT_COOLDOWN_S for the same key."""
    from bot.config import settings
    now = time.time() if now is None else now
    if key in S.alerts and now - S.alerts[key] < ALERT_COOLDOWN_S:
        return False
    S.alerts[key] = now
    if S.bot is None:
        return False
    for admin in await owners():
        try:
            await S.bot.send_message(admin, "🛰 <b>Автопилот MINT</b>\n" + text)
        except Exception as exc:  # noqa: BLE001 — one admin must not stop the others
            logger.warning("autopilot alert to %s failed: %s", admin, exc)
    return True


# ─────────────────────────── signals from the services ───────────────────────────

def beat(name: str, now: float | None = None) -> None:
    svc = S.services.get(name)
    if svc is not None:
        svc.last_beat = time.time() if now is None else now


def note_flood(retry_after: float, now: float | None = None) -> None:
    now = time.time() if now is None else now
    S.floods.append(now)
    S.last_flood = now


def note_quote(ok: bool, now: float | None = None) -> None:
    now = time.time() if now is None else now
    if ok:
        S.quote_ok, S.fail_since = now, 0.0
    elif not S.fail_since:
        S.fail_since = now


# ─────────────────────────── supervisor ───────────────────────────

def register(name: str, factory: Callable[[], Awaitable[None]], period: float) -> Service:
    svc = S.services.get(name) or Service(name=name, period=period)
    svc.factory, svc.period = factory, period
    S.services[name] = svc
    return svc


def _start(svc: Service, now: float) -> None:
    svc.task = asyncio.create_task(svc.factory(), name=f"autopilot:{svc.name}")
    svc.started_at = svc.last_beat = now


def _backoff(svc: Service, now: float) -> float:
    recent = [t for t in svc.restarts if now - t < RESTART_WINDOW_S]
    return BACKOFF[min(len(recent), len(BACKOFF)) - 1] if recent else 0   # immediate, then 5, 15, 60, 300 s


async def _restart(svc: Service, reason: str, now: float) -> None:
    if svc.task is not None and not svc.task.done():
        svc.task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(svc.task), timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):  # noqa: BLE001 — it is being replaced
            pass
    svc.last_error = reason
    svc.restarts.append(now)
    _start(svc, now)
    await event("warn", svc.name, f"перезапуск: {reason}", now)
    recent = sum(1 for t in svc.restarts if now - t < RESTART_WINDOW_S)
    if recent >= RESTART_ALERT:
        await alert(f"restarts:{svc.name}",
                    f"Сервис <b>{svc.name}</b> перезапущен {recent} раз за 30 минут. Последняя причина: {reason}", now)


async def watch(now: float | None = None) -> None:
    """One watchdog pass over every service."""
    now = time.time() if now is None else now
    for svc in S.services.values():
        if svc.factory is None:
            continue
        if svc.task is None:
            _start(svc, now)
            continue
        if svc.task.done():
            if svc.task.cancelled():
                continue                    # cancelled from outside: the process is shutting down
            exc = svc.task.exception()
            reason = f"упал: {type(exc).__name__}: {exc}" if exc else "остановился"
            if now - (svc.restarts[-1] if svc.restarts else 0) >= _backoff(svc, now):
                await _restart(svc, reason, now)
        elif now - svc.last_beat > svc.hang_after:
            await _restart(svc, f"завис: нет пульса {int(now - svc.last_beat)} с", now)


# ─────────────────────────── load and quote control ───────────────────────────

async def regulate(now: float | None = None) -> None:
    now = time.time() if now is None else now
    floods = sum(1 for t in S.floods if now - t < FLOOD_WINDOW_S)
    if floods >= FLOOD_SHED and now - S.last_shift >= 60:
        old = live_cap()
        S.shed = max(0.1, round(S.shed * 0.75, 3))
        S.pace = min(3.0, S.pace + 0.5)
        S.last_shift = now
        await event("warn", "load", f"Telegram ограничивает ({floods} за 5 мин): лимит залов {old}→{live_cap()}, "
                                    f"правки ×{S.pace}", now)
        await alert("flood", f"Telegram просит снизить частоту. Лимит живых залов {old}→{live_cap()}, "
                             f"обновления реже ×{S.pace}. Верну, когда станет тихо.", now)
    elif (S.shed < 1 or S.pace > 1) and now - max(S.last_flood, S.last_shift) >= CALM_S:
        S.shed = min(1.0, round(S.shed + 0.1, 3))
        S.pace = max(1.0, S.pace - 0.5)
        S.last_shift = now
        await event("info", "load", f"тихо {CALM_S // 60} мин: лимит залов {live_cap()}, правки ×{S.pace}", now)

    down = now - S.fail_since if S.fail_since else 0
    if down >= QUOTE_ALERT_S and not S.quote_alerted:
        S.quote_alerted = True
        await event("error", "quotes", f"нет котировок Binodex {int(down // 60)} мин", now)
        await alert("quotes", f"Котировки Binodex недоступны уже {int(down // 60)} мин. Залы и прогнозы ИИ ждут, "
                              "раунды без котировки не засчитываются.", now)
    elif S.quote_alerted and not S.fail_since:
        S.quote_alerted = False
        S.alerts.pop("quotes", None)
        await event("info", "quotes", "котировки вернулись", now)
        await alert("quotes-ok", "Котировки Binodex снова идут, всё работает.", now)


# ─────────────────────────── housekeeping & report ───────────────────────────

CLEANUP = (
    ("hall_vote", "DELETE FROM hall_vote WHERE slot < ?", lambda now: int((now - 14 * 86400) // 90)),
    ("hall", "DELETE FROM hall WHERE status IN ('gone','draft') AND created_at < ?", lambda now: int(now - 7 * 86400)),
    ("inline_ai_vote", "DELETE FROM inline_ai_vote WHERE call_id IN (SELECT id FROM inline_ai WHERE created_at < ?)",
     lambda now: int(now - 30 * 86400)),
    ("inline_ai_msg", "DELETE FROM inline_ai_msg WHERE call_id IN (SELECT id FROM inline_ai WHERE created_at < ?)",
     lambda now: int(now - 30 * 86400)),
    ("inline_ai", "DELETE FROM inline_ai WHERE created_at < ?", lambda now: int(now - 30 * 86400)),
    ("retention_sent", "DELETE FROM retention_sent WHERE at < ?", lambda now: int(now - 30 * 86400)),
    ("channel_post", "DELETE FROM channel_post WHERE at < ?", lambda now: int(now - 90 * 86400)),
    ("challenge", "DELETE FROM challenge WHERE created_at < ?", lambda now: int(now - 180 * 86400)),
    ("inline_share", "DELETE FROM inline_share WHERE day < ?",
     lambda now: datetime.fromtimestamp(now - 90 * 86400, KYIV).strftime("%Y-%m-%d")),
)


async def housekeeping(now: float | None = None) -> dict[str, int]:
    """Drop data nobody reads any more. Scores (hall_round, league) are kept."""
    now = time.time() if now is None else now
    removed: dict[str, int] = {}
    async with connection() as db:
        for name, sql, arg in CLEANUP:
            try:
                cur = await db.execute(sql, (arg(now),))
                removed[name] = max(cur.rowcount, 0)
            except aiosqlite.OperationalError:
                removed[name] = 0          # the table is not created yet
        await db.commit()
    total = sum(removed.values())
    await event("info", "housekeeping", f"удалено строк: {total} " +
                ", ".join(f"{k}={v}" for k, v in removed.items() if v), now)
    return removed


async def report(now: float | None = None) -> str:
    """The morning report: yesterday's numbers and how the autopilot behaved."""
    from bot.floor import store as hall_store
    from bot.inline_menu import store as istore
    now = time.time() if now is None else now
    day = datetime.fromtimestamp(now - 86400, KYIV)
    start = day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    end = start + 86400
    dkey = day.strftime("%Y-%m-%d")
    async with connection() as db:
        async def one(sql: str, *args) -> int:
            try:
                row = await (await db.execute(sql, args)).fetchone()
                return int(row[0] or 0)
            except aiosqlite.OperationalError:
                return 0
        rounds = await one("SELECT COUNT(*) FROM hall_round WHERE slot>=? AND slot<? AND status IN ('win','loss')",
                           int(start // 90), int(end // 90))
        teams = await one("SELECT COUNT(DISTINCT team) FROM hall_round WHERE slot>=? AND slot<?",
                          int(start // 90), int(end // 90))
        voters = await one("SELECT COUNT(DISTINCT tg_id) FROM hall_vote WHERE slot>=? AND slot<?",
                           int(start // 90), int(end // 90))
        shares = await one("SELECT SUM(n) FROM inline_share WHERE day=?", dkey)
        restarts = await one("SELECT COUNT(*) FROM autopilot_event WHERE at>=? AND at<? AND text LIKE 'перезапуск%'",
                             int(start), int(end))
        alerts = await one("SELECT COUNT(*) FROM autopilot_event WHERE at>=? AND at<? AND level='error'",
                           int(start), int(end))
    try:
        ai_w, ai_n = await istore.ai_accuracy(dkey)
    except aiosqlite.OperationalError:
        ai_w, ai_n = 0, 0
    try:
        top = await hall_store.world(_week(now - 86400), limit=1)
    except aiosqlite.OperationalError:
        top = []
    lines = [f"🛰 <b>Автопилот MINT · отчёт за {day.strftime('%d.%m')}</b>", "",
             f"🏟 Живые залы: чатов {teams}, игроков {voters}, раундов с решением {rounds}",
             f"🌍 Лидер недели: {top[0]['name']} ({top[0]['wins']}–{top[0]['losses']})" if top else "🌍 Лидера недели пока нет",
             f"🤖 Прогнозы MINT AI в чатах: верно {ai_w} из {ai_n}" if ai_n else "🤖 Прогнозов MINT AI с итогом не было",
             f"📤 Отправлено inline-карточек: {shares}",
             f"🛠 Перезапусков сервисов: {restarts} · тревог: {alerts}",
             f"⚙️ Лимит залов сейчас: {live_cap()} из {configured_cap()}"]
    from bot.autopilot import sources
    lines += ["", await sources.section(start, end, f"за {day.strftime('%d.%m')}")]
    return "\n".join(lines)


def _week(ts: float) -> str:
    from bot.league.store import week_key
    return week_key(ts)


def _next_at(hour: int, minute: int, now: float) -> float:
    dt = datetime.fromtimestamp(now, KYIV)
    nxt = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if nxt <= dt:
        nxt += timedelta(days=1)
    return nxt.timestamp()


# ─────────────────────────── the main loop ───────────────────────────

async def run(bot) -> None:
    """The autopilot itself: watchdog, regulation, housekeeping and the morning report."""
    from bot.config import settings
    S.bot = bot
    now = time.time()
    next_clean, next_report = _next_at(CLEAN_HOUR, 0, now), _next_at(REPORT_HOUR, 5, now)
    await event("info", "autopilot", "запущен: " + (", ".join(S.services) or "—"))
    while True:
        now = time.time()
        try:
            await watch(now)
            await regulate(now)
            if now >= next_clean:
                next_clean = _next_at(CLEAN_HOUR, 0, now + 60)
                await housekeeping(now)
            if now >= next_report:
                next_report = _next_at(REPORT_HOUR, 5, now + 60)
                text = await report(now)
                for admin in await owners():
                    try:
                        await bot.send_message(admin, text)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("autopilot report to %s failed: %s", admin, exc)
        except Exception:  # noqa: BLE001 — the autopilot must never stop
            logger.exception("autopilot pass failed")
        await asyncio.sleep(WATCH_S)
