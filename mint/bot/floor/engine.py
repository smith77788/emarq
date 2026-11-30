"""Live Hall engine: one global clock, one quote feed, every hall message kept alive.

Every ROUND_S seconds all halls in the world play the same round on the same pair:
VOTE_S seconds of voting, then the hall's majority call runs until the round ends
and is settled on the real 5 s quote. One loop ticks every TICK_S seconds: it fixes
entries and MINT AI's call, settles rounds and re-renders the live messages within
Telegram's edit limits.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

from bot.autopilot import core as autopilot
from bot.config import settings
from bot.floor import store
from bot.floor.texts import ARROWS, arrow_word, tr
from bot.league import service as league
from bot.league.store import week_key

logger = logging.getLogger(__name__)

ROUND_S = 90
VOTE_S = 30
TICK_S = 5
MAX_LIVE = 1000               # hard ceiling; the autopilot sets the cap in force (autopilot.live_cap)
IDLE_ROUNDS = 3
VOID_AFTER_S = 600
_PAIRS_TTL = 60.0


# ─────────────────────────── clock ───────────────────────────

def slot_of(now: float) -> int:
    return int(now // ROUND_S)


def phase(now: float) -> tuple[str, int]:
    """('vote'|'run', seconds left in that phase)."""
    t = int(now) % ROUND_S
    return ("vote", VOTE_S - t) if t < VOTE_S else ("run", ROUND_S - t)


def lock_ts(slot: int) -> int:
    return slot * ROUND_S + VOTE_S


def resolve_ts(slot: int) -> int:
    return slot * ROUND_S + ROUND_S


def edit_every(n_live: int) -> int:
    """Seconds between edits of one hall, so the bot stays under ~20 edits/s."""
    return TICK_S if n_live <= 60 else 10 if n_live <= 150 else 15


# ─────────────────────────── quotes ───────────────────────────

_pairs: tuple[float, list] = (0.0, [])
_feed: dict[int, tuple[dict, list]] = {}     # 5 s bucket → (pair, candles)


async def pairs() -> list[dict[str, Any]]:
    global _pairs
    stamp, cached = _pairs
    if cached and time.monotonic() - stamp < _PAIRS_TTL:
        return cached
    from bot.services.broker_api import BrokerError
    try:
        async with await league._api() as api:
            fresh = await api.pairs_binary()
    except (BrokerError, OSError, ValueError, KeyError) as exc:
        logger.warning("hall pairs failed: %s", exc)
        return cached
    _pairs = (time.monotonic(), fresh)
    return fresh


async def pair_for(slot: int) -> dict | None:
    """The round's pair: the World Round's deterministic FX pair at the round's start."""
    return league.featured(await pairs(), slot * ROUND_S)


async def feed(now: float) -> tuple[dict | None, list]:
    """(pair, last 5 s candles) of the current round, fetched once per 5 s for every hall."""
    bucket = int(now // TICK_S)
    if bucket in _feed:
        return _feed[bucket]
    pair = await pair_for(slot_of(now))
    rows: list = []
    if pair is not None:
        from bot.services.broker_api import BrokerError
        try:
            async with await league._api() as api:
                rows = league._candles(await api.chart(pair["id"], interval="5s", limit=60))
        except (BrokerError, OSError, ValueError, KeyError) as exc:
            logger.warning("hall feed failed: %s", exc)
    autopilot.note_quote(bool(rows), now)
    _feed.clear()
    _feed[bucket] = (pair, rows)
    return pair, rows


# ─────────────────────────── round lifecycle ───────────────────────────

async def lock_due(now: float) -> None:
    """Fix the entry, MINT AI's call and every team's majority once voting closes."""
    slot = slot_of(now)
    if now < lock_ts(slot) or await store.slot_get(slot) is not None:
        return
    pair, rows = await feed(now)
    if pair is None:
        return
    entry = league.price_at(rows, lock_ts(slot) - 1)     # close of the candle that ends at the lock
    if entry is None and now - lock_ts(slot) <= 20:
        return                             # wait for a quote a little longer
    closed = [c for c in rows if int(c[0]) < lock_ts(slot) * 1000]
    ai = league.ai_direction(closed + [closed[-1]]) if closed else None
    await store.lock(slot, str(pair["id"]), league.pretty_symbol(pair), entry, ai, now=now)


async def settle_due(now: float) -> int:
    from bot.services.broker_api import BrokerError
    done = 0
    for s in await store.open_slots(slot_of(now)):
        end = resolve_ts(s["slot"])
        if now < end + TICK_S:
            continue
        exit_price = None
        try:
            async with await league._api() as api:
                data = await api.chart(s["pair_id"], interval="5s", limit=6, start_time=(end - TICK_S) * 1000)
            exit_price = league.price_at(data, end - 1)   # close at the round's end
        except (BrokerError, OSError, ValueError, KeyError) as exc:
            logger.warning("hall settle quote failed slot=%s: %s", s["slot"], exc)
        if exit_price is None and now < end + VOID_AFTER_S:
            continue
        done += await store.settle(s["slot"], exit_price, league.outcome)
    return done


# ─────────────────────────── the living message ───────────────────────────

def _bot_url(bot_username: str) -> str:
    return (settings.bot_public_url or "").rstrip("/") or f"https://t.me/{bot_username}"


def _chart_url(slot: int, lang: str, now: float) -> str:
    base = (settings.webapp_base or "").rstrip("/")
    if not base.startswith("https://"):
        return ""
    return f"{base}/hall-chart/{slot}.jpg?l={lang}&v={int(now // 10)}"


async def view(hall: dict, now: float, bot_username: str) -> tuple[str, InlineKeyboardMarkup, LinkPreviewOptions]:
    lang, team, hid = hall["lang"], hall["team"], hall["id"]
    slot = slot_of(now)
    ph, left = phase(now)
    pair, rows = await feed(now)
    symbol = league.pretty_symbol(pair) if pair else "—"
    lines = [tr("head", lang, name=hall["name"]),
             tr("pair", lang, symbol=symbol, price=rows[-1][4]) if rows else tr("pair_noprice", lang, symbol=symbol), ""]
    up, down = await store.tally(team, slot)
    if ph == "vote":
        prev = await store.team_round(team, slot - 1)
        prev_slot = await store.slot_get(slot - 1)
        if prev and prev_slot:
            key = {"win": "res_win", "loss": "res_loss", "draw": "res_draw", "void": "res_void",
                   "tie": "res_tie"}.get(prev["status"])
            if key:
                line = tr(key, lang, entry=prev_slot["entry"] or "—", exit=prev_slot["exit"] or "—")
                if prev_slot["ai"] and prev_slot["exit"] and prev_slot["entry"] and prev["status"] in ("win", "loss"):
                    ai_res = league.outcome(prev_slot["ai"], prev_slot["entry"], prev_slot["exit"])
                    line += " · " + tr("ai_right" if ai_res == "win" else "ai_wrong", lang)
                lines += [line, ""]
        verdict = ("verdict_up" if up > down else "verdict_down" if down > up
                   else "verdict_tie" if up else "verdict_none")
        lines += [tr("vote", lang, left=left, up=up, down=down, verdict=tr(verdict, lang)), tr("ai_hidden", lang)]
    else:
        s = await store.slot_get(slot)
        r = await store.team_round(team, slot)
        ai = arrow_word(s["ai"], lang) if s and s["ai"] else "—"
        if r and r["direction"] and s and s["entry"]:
            lines.append(tr("run", lang, arrow=arrow_word(r["direction"], lang), entry=s["entry"], left=left, ai=ai))
        else:
            lines.append(tr("run_skip", lang, left=left, ai=ai))
    week = week_key(now)
    sc = await store.score(team, week)
    streak = tr("streak", lang, n=sc["streak"]) if sc["streak"] >= 2 else ""
    lines += ["", tr("score", lang, w=sc["wins"], l=sc["losses"], streak=streak, beat=sc["beat_ai"])]
    rank, total = await store.world_rank(week, team)
    lines.append(tr("world", lang, rank=rank, total=total) if rank else tr("world_none", lang))

    rows_kb: list[list[InlineKeyboardButton]] = []
    if ph == "vote":
        rows_kb.append([InlineKeyboardButton(text=tr("btn_up", lang, n=up), callback_data=f"fl:v:{hid}:u"),
                        InlineKeyboardButton(text=tr("btn_down", lang, n=down), callback_data=f"fl:v:{hid}:d")])
    rows_kb.append([InlineKeyboardButton(text=tr("btn_challenge", lang), switch_inline_query="зал" if lang == "ru" else "hall"),
                    InlineKeyboardButton(text=tr("btn_open", lang),
                                         url=f"{_bot_url(bot_username)}?start=ref_{hall['creator']}")])
    url = _chart_url(slot, lang, now)
    preview = (LinkPreviewOptions(url=url, prefer_large_media=True, show_above_text=True)
               if url else LinkPreviewOptions(is_disabled=True))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows_kb), preview


def draft_view(hall: dict) -> tuple[str, InlineKeyboardMarkup]:
    lang = hall["lang"]
    return tr("draft", lang, name=hall["name"]), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=tr("btn_start", lang), callback_data=f"fl:go:{hall['id']}")]])


def idle_view(hall: dict, text_before: str) -> tuple[str, InlineKeyboardMarkup]:
    lang = hall["lang"]
    head = (text_before or tr("head", lang, name=hall["name"])).split("\n━━")[0]
    return head + "\n\n" + tr("idle", lang), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=tr("btn_resume", lang), callback_data=f"fl:rs:{hall['id']}")]])


async def push(bot, hall: dict, now: float) -> str:
    """Re-render one hall into its message. Returns 'ok', 'same', 'gone' or 'retry:<s>'."""
    me = await bot.me()
    text, kb, preview = await view(hall, now, me.username or "")
    if text == hall.get("last_text"):
        return "same"
    try:
        await bot.edit_message_text(text=text, inline_message_id=hall["inline_message_id"], reply_markup=kb,
                                    parse_mode="HTML", link_preview_options=preview)
    except TelegramRetryAfter as exc:
        autopilot.note_flood(exc.retry_after)
        return f"retry:{exc.retry_after}"
    except TelegramBadRequest as exc:
        msg = str(exc).lower()
        if "not modified" in msg:
            pass
        elif "not found" in msg or "invalid" in msg:
            await store.set_status(hall["id"], "gone")
            return "gone"
        else:
            logger.warning("hall edit failed id=%s: %s", hall["id"], exc)
            return "error"
    except TelegramAPIError as exc:
        logger.warning("hall edit failed id=%s: %s", hall["id"], exc)
        return "error"
    await store.mark_edit(hall["id"], text, now)
    return "ok"


async def pause_if_idle(bot, hall: dict, now: float, force: bool = False) -> bool:
    """Pause a hall nobody plays (or, with ``force``, one the autopilot has to shed)."""
    slot = slot_of(now)
    started = int(hall.get("started_at") or now)
    if not force and (slot - slot_of(started) < IDLE_ROUNDS
                      or await store.active_recently(hall["team"], slot - IDLE_ROUNDS + 1)):
        return False
    await store.set_status(hall["id"], "idle")
    text, kb = idle_view(hall, hall.get("last_text") or "")
    try:
        await bot.edit_message_text(text=text, inline_message_id=hall["inline_message_id"], reply_markup=kb,
                                    parse_mode="HTML", link_preview_options=LinkPreviewOptions(is_disabled=True))
    except TelegramAPIError as exc:
        logger.info("hall pause edit failed id=%s: %s", hall["id"], exc)
    return True


async def tick(bot, now: float | None = None) -> int:
    """One engine step. Returns how many messages were edited."""
    now = time.time() if now is None else now
    await lock_due(now)
    await settle_due(now)
    halls = await store.live(MAX_LIVE)
    cap = autopilot.live_cap() if autopilot.enabled("hall") else 0
    for extra in halls[cap:]:                      # the newest halls over the cap go on pause (Resume button)
        await pause_if_idle(bot, extra, now, force=True)
    halls = halls[:cap]
    every = edit_every(len(halls)) * autopilot.pace()
    edited = 0
    for hall in halls:
        if await pause_if_idle(bot, hall, now):
            continue
        if hall.get("last_edit") and now - int(hall["last_edit"]) < every - 0.5:
            continue
        res = await push(bot, hall, now)
        if res.startswith("retry:"):
            await asyncio.sleep(float(res.split(":", 1)[1]))
            break
        edited += res == "ok"
        await asyncio.sleep(0.05)
    return edited


async def loop(bot) -> None:
    while True:
        autopilot.beat("hall")
        try:
            await tick(bot)
        except Exception:  # noqa: BLE001 — the halls must survive any single failure
            logger.exception("hall tick failed")
        await asyncio.sleep(TICK_S)


def arrow(direction: str) -> str:
    return ARROWS[direction]
