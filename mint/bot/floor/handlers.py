"""Live Hall entry points: the inline card, taps inside the living message, /halls."""
from __future__ import annotations

import html
import logging
import secrets
import time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, InlineQueryResultArticle, InputTextMessageContent,
                           LinkPreviewOptions, Message)

from bot.floor import engine, store
from bot.floor.texts import ARROWS, tr
from bot.league.store import week_key
from bot.league.texts import lang_of

logger = logging.getLogger(__name__)
router = Router(name="mint_live_hall")

NAME_MAX = 32


def hall_name(query_rest: str, first_name: str | None, lang: str) -> str:
    """What the hall is called: the words after «зал», or «Chat of <name>»."""
    name = " ".join(query_rest.split())[:NAME_MAX]
    if not name:
        who = (first_name or "").strip()[:20] or "MINT"
        name = f"чат {who}" if lang == "ru" else f"{who}'s chat"
    return html.escape(name)


async def hall_article(tg_id: int, first_name: str | None, rest: str, lang: str) -> InlineQueryResultArticle:
    """A fresh hall offered in the inline list (a draft until its first tap in a chat)."""
    lang = lang_of(lang)
    hid = secrets.token_hex(5)
    name = hall_name(rest, first_name, lang)
    await store.draft(hid, name, tg_id, lang)
    hall = {"id": hid, "name": name, "lang": lang}
    text, kb = engine.draft_view(hall)
    return InlineQueryResultArticle(
        id=f"hall:{hid}", title=tr("inline_title", lang, name=html.unescape(name)), description=tr("inline_desc", lang),
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML",
                                                      link_preview_options=LinkPreviewOptions(is_disabled=True)),
        reply_markup=kb)


async def board_text(lang: str, bot_username: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    week = week_key(now)
    rows = await store.world(week, limit=10)
    lines = [tr("board_title", lang, week=week), ""]
    if not rows:
        lines.append(tr("board_empty", lang, bot=bot_username))
    for i, r in enumerate(rows, 1):
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"{i}.")
        lines.append(tr("board_row", lang, i=medal, name=r["name"], w=r["wins"], l=r["losses"]))
    return "\n".join(lines)


async def board_article(lang: str, bot_username: str) -> InlineQueryResultArticle:
    lang = lang_of(lang)
    return InlineQueryResultArticle(
        id="hall-board", title=tr("board_inline_t", lang), description=tr("board_inline_d", lang),
        input_message_content=InputTextMessageContent(message_text=await board_text(lang, bot_username),
                                                      parse_mode="HTML",
                                                      link_preview_options=LinkPreviewOptions(is_disabled=True)))


async def _edit_now(cb: CallbackQuery, hall: dict) -> None:
    hall = await store.get(hall["id"]) or hall
    await engine.push(cb.bot, hall, time.time())


def _cap() -> int:
    from bot.autopilot import core as autopilot
    return autopilot.live_cap() if autopilot.enabled("hall") else 0


@router.callback_query(F.data.startswith("fl:go:"))
async def cb_start(cb: CallbackQuery) -> None:
    hid = cb.data.split(":", 2)[2]
    hall = await store.get(hid)
    if hall is None or not cb.inline_message_id:
        await cb.answer()
        return
    if hall["team"] and hall["team"] != cb.chat_instance:
        await cb.answer(tr("inline_desc", hall["lang"]), show_alert=True)
        return
    if hall["status"] != "live" and await store.count_live() >= _cap():
        await cb.answer(tr("full", hall["lang"]), show_alert=True)
        return
    hall = await store.bind(hid, cb.chat_instance, cb.inline_message_id)
    await store.set_status(hid, "live", now=time.time())
    await cb.answer()
    await _edit_now(cb, hall)


@router.callback_query(F.data.startswith("fl:rs:"))
async def cb_resume(cb: CallbackQuery) -> None:
    hall = await store.get(cb.data.split(":", 2)[2])
    if hall is None or hall["team"] != cb.chat_instance:
        await cb.answer()
        return
    if hall["status"] != "live" and await store.count_live() >= _cap():
        await cb.answer(tr("full", hall["lang"]), show_alert=True)
        return
    await store.set_status(hall["id"], "live", now=time.time())
    await cb.answer()
    await _edit_now(cb, hall)


@router.callback_query(F.data.startswith("fl:v:"))
async def cb_vote(cb: CallbackQuery) -> None:
    _, _, hid, side = cb.data.split(":", 3)
    hall = await store.get(hid)
    if hall is None or hall["team"] is None or hall["team"] != cb.chat_instance or side not in ("u", "d"):
        await cb.answer()
        return
    now = time.time()
    ph, left = engine.phase(now)
    if ph != "vote":
        await cb.answer(tr("late", hall["lang"], left=left))
        return
    direction = "up" if side == "u" else "down"
    await store.vote(hall["team"], engine.slot_of(now), cb.from_user.id, direction, now=now)
    await cb.answer(tr("voted", hall["lang"], arrow=ARROWS[direction]))
    if hall["status"] == "idle":
        await store.set_status(hid, "live", now=now)
    if not hall.get("last_edit") or now - int(hall["last_edit"]) >= 1:
        await _edit_now(cb, hall)


@router.message(Command("halls"))
async def cmd_halls(message: Message) -> None:
    me = await message.bot.me()
    await message.answer(await board_text(lang_of(message.from_user.language_code), me.username or ""),
                         link_preview_options=LinkPreviewOptions(is_disabled=True))


# ─────────────────────────── the picture inside the hall ───────────────────────────

_img_cache: dict[tuple, bytes] = {}


async def hall_chart(slot: int, lang: str, now: float | None = None) -> bytes | None:
    """The round's live candles with the entry line, shared by every hall (cached per 10 s)."""
    import asyncio
    from bot.inline_menu.chart import render
    now = time.time() if now is None else now
    from bot.autopilot import core as autopilot
    if not autopilot.enabled("charts") or slot not in (engine.slot_of(now), engine.slot_of(now) - 1):
        return None
    key = (slot, lang, int(now // 10))
    if key in _img_cache:
        return _img_cache[key]
    pair, rows = await engine.feed(now)
    if pair is None:
        return None
    s = await store.slot_get(slot)
    ph, left = engine.phase(now)
    ru = lang == "ru"
    # no emoji: the card font has none
    badge = ((f"Голосование {left}с" if ru else f"Voting {left}s") if ph == "vote"
             else (f"Итог через {left}с" if ru else f"Result in {left}s"))
    from bot.league.service import pretty_symbol
    jpeg = await asyncio.to_thread(
        render, pretty_symbol(pair), rows, chip=("Живой зал" if ru else "Live Hall"), badge=badge,
        entry=(s or {}).get("entry") if ph == "run" else None, entry_label=("вход" if ru else "entry"),
        footer=("Реальная котировка Binodex" if ru else "Real Binodex quote"), change_label="5m", now=now)
    if len(_img_cache) >= 8:
        _img_cache.clear()
    _img_cache[key] = jpeg
    return jpeg


async def handle_chart(request):
    from aiohttp import web
    name = request.match_info.get("name", "")
    raw = name[:-4] if name.endswith(".jpg") else name
    if not raw.isdigit() or len(raw) > 12:
        raise web.HTTPNotFound()
    jpeg = await hall_chart(int(raw), "ru" if request.query.get("l") == "ru" else "en")
    if jpeg is None:
        raise web.HTTPNotFound()
    return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=10"})


def register_routes(app) -> None:
    app.router.add_get("/hall-chart/{name}", handle_chart)
