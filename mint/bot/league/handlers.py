"""Telegram entry points of the MINT World Round (private play, chat leagues)."""
from __future__ import annotations

import html
import logging
import time
from urllib.parse import quote

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           InlineQueryResultArticle, InputTextMessageContent, Message)

from bot.config import settings
from bot.league import service, store
from bot.league.texts import lang_of, tr

logger = logging.getLogger(__name__)
router = Router(name="mint_world_round")

_ARROW = {"up": "⬆️", "down": "⬇️"}
_PRIVATE = F.chat.type == "private"
_GROUP = F.chat.type.in_({"group", "supergroup"})


def _bot_url() -> str:
    return (settings.bot_public_url or "").rstrip("/")


def _invite_url(tg_id: int, text: str) -> str:
    link = f"{_bot_url()}?start=ref_{tg_id}"   # existing MINT referral attribution
    return f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(text, safe='')}"


def _left(now: float) -> str:
    rest = service.ROUND_S - int(now) % service.ROUND_S
    return f"{rest // 60}:{rest % 60:02d}"


async def _touch(user) -> None:
    from bot.db.database import ensure_lead
    await ensure_lead(user.id, user.language_code)
    await store.remember_player(user.id, html.escape(user.first_name or user.username or "Trader"))


async def home_view(tg_id: int, lang: str | None = None, now: float | None = None):
    now = time.time() if now is None else now
    week = store.week_key(now)
    rnd = await service.current_round()
    today = await store.calls_today(tg_id, now)
    rank, row = await store.standing(week, tg_id)
    lines = [tr("title", lang), "", tr("rules", lang), ""]
    kb: list[list[InlineKeyboardButton]] = []
    if rnd is None:
        lines.append(tr("no_quotes", lang))
    else:
        pair, price = rnd
        slot = int(now // service.ROUND_S)
        since = slot * service.ROUND_S
        up, down = await store.crowd(str(pair["id"]), since, since + service.ROUND_S)
        lines += [tr("pair", lang, symbol=service.pretty_symbol(pair), price=price),
                  tr("players", lang, n=up + down, left=_left(now))]
        kb.append([InlineKeyboardButton(text=tr("btn_up", lang), callback_data=f"lg:up:{pair['id']}:{slot}"),
                   InlineKeyboardButton(text=tr("btn_down", lang), callback_data=f"lg:down:{pair['id']}:{slot}")])
    lines.append("")
    if row:
        lines.append(tr("week", lang, week=week, points=row["points"], rank=rank, today=today, limit=store.DAILY_LIMIT))
    else:
        lines.append(tr("week_new", lang, week=week, today=today, limit=store.DAILY_LIMIT))
    vs = await store.humans_vs_ai(store.day_key(now))
    if vs["human_pct"] is not None and vs["ai_pct"] is not None:
        lines.append(tr("vs_ai", lang, h=f"{vs['human_pct']}%", a=f"{vs['ai_pct']}%"))
    else:
        lines.append(tr("vs_ai_none", lang))
    p1, p2, p3 = store.PRIZES
    lines.append(tr("prizes", lang, p1=p1, p2=p2, p3=p3, min=store.MIN_CALLS_FOR_PRIZE))
    kb += [
        [InlineKeyboardButton(text=tr("btn_board", lang), callback_data="lg:board"),
         InlineKeyboardButton(text=tr("btn_groups", lang), callback_data="lg:groups")],
        [InlineKeyboardButton(text=tr("btn_invite", lang), url=_invite_url(tg_id, tr("share_text", lang)))],
        [InlineKeyboardButton(text=tr("btn_refresh", lang), callback_data="lg:home")],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb)


def _board_text(rows: list[dict], week: str, lang: str | None) -> str:
    out = [tr("board_title", lang, week=week)]
    if not rows:
        out.append(tr("board_empty", lang))
    for i, r in enumerate(rows, 1):
        acc = round(100 * int(r["points"]) / max(1, int(r["resolved"])))
        out.append(tr("board_row", lang, place=i, name=html.escape(str(r["name"])), points=r["points"], acc=acc))
    return "\n".join(out)


def _back(lang: str | None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=tr("btn_again", lang), callback_data="lg:home")]])


async def groups_text(week: str, lang: str | None) -> str:
    rows = await store.group_board(week)
    out = [tr("groups_title", lang, week=week, n=store.GROUP_TOP_N)]
    if not rows:
        out.append(tr("groups_empty", lang))
    for i, r in enumerate(rows, 1):
        out.append(tr("group_row", lang, place=i, title=html.escape(str(r["title"])), points=r["points"], members=r["members"]))
    return "\n".join(out)


# ─────────────────────────── private play ───────────────────────────

@router.message(Command("league", "round"), _PRIVATE)
async def cmd_league(message: Message) -> None:
    await _touch(message.from_user)
    text, kb = await home_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "lg:home")
async def cb_home(cb: CallbackQuery) -> None:
    await cb.answer()
    await _touch(cb.from_user)
    text, kb = await home_view(cb.from_user.id)
    await cb.bot.send_message(cb.from_user.id, text, reply_markup=kb)


@router.callback_query(F.data.regexp(r"^lg:(up|down):[^:]+:\d+$"))
async def cb_call(cb: CallbackQuery) -> None:
    _, direction, pair_id, slot = cb.data.split(":")
    await _touch(cb.from_user)
    now = time.time()
    if int(slot) != int(now // service.ROUND_S):
        await cb.answer(tr("round_changed"), show_alert=True)
        if cb.inline_message_id:
            await _refresh_card(cb.bot, cb.inline_message_id, now)
        return
    rnd = await service.current_round()
    if rnd is None or str(rnd[0]["id"]) != pair_id:
        await cb.answer(tr("no_quotes") if rnd is None else tr("round_changed"), show_alert=True)
        return
    pair, price = rnd
    symbol = service.pretty_symbol(pair)
    try:
        await store.place(cb.from_user.id, pair_id, symbol, direction, price, now=now)
    except store.AlreadyOpen:
        await cb.answer(tr("open"), show_alert=True)
        return
    except store.LimitReached:
        await cb.answer(tr("limit", limit=store.DAILY_LIMIT), show_alert=True)
        return
    since = int(now // service.ROUND_S) * service.ROUND_S
    up, down = await store.crowd(pair_id, since, since + service.ROUND_S)
    n = max(1, up + down)
    pu = round(100 * up / n)
    try:
        await cb.bot.send_message(
            cb.from_user.id,
            tr("accepted", symbol=symbol, arrow=_ARROW[direction], price=price) + "\n"
            + tr("crowd", up=pu, down=100 - pu, n=up + down))
        await cb.answer()
    except TelegramAPIError:
        await cb.answer(tr("start_bot"), show_alert=True)   # never started the bot: result needs /start
    if cb.inline_message_id:
        await _refresh_card(cb.bot, cb.inline_message_id, now)


@router.callback_query(F.data == "lg:board")
async def cb_board(cb: CallbackQuery) -> None:
    await cb.answer()
    week = store.week_key()
    await cb.bot.send_message(cb.from_user.id, _board_text(await store.board(week), week, None), reply_markup=_back(None))


@router.callback_query(F.data == "lg:groups")
async def cb_groups(cb: CallbackQuery) -> None:
    await cb.answer()
    await cb.bot.send_message(cb.from_user.id, await groups_text(store.week_key(), None), reply_markup=_back(None))


# ─────────────────────────── chat leagues ───────────────────────────

@router.message(Command("league", "round"), _GROUP)
async def cmd_group_league(message: Message) -> None:
    chat = message.chat
    await store.remember_group(chat.id, html.escape(chat.title or "Chat"))
    week = store.week_key()
    rows = await store.board(week, chat_id=chat.id)
    text = "\n".join([tr("group_title", title=html.escape(chat.title or "Chat"), week=week),
                      _board_text(rows, week, None).split("\n", 1)[-1] if rows else tr("board_empty"),
                      "", tr("group_hint")])
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=tr("btn_join"), callback_data="lg:join")],
        [InlineKeyboardButton(text=tr("btn_play"), url=_bot_url() or "https://t.me")],
    ])
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "lg:join", F.message.chat.type.in_({"group", "supergroup"}))
async def cb_join(cb: CallbackQuery) -> None:
    chat = cb.message.chat
    await _touch(cb.from_user)
    await store.remember_group(chat.id, html.escape(chat.title or "Chat"))
    fresh = await store.join_group(chat.id, cb.from_user.id)
    await cb.answer(tr("joined", title=chat.title or "Chat") if fresh else tr("already"), show_alert=True)


# ─────────────────────────── a round in any chat (inline mode) ───────────────────────────

async def _card(now: float, lang: str | None = None):
    rnd = await service.current_round(now)
    if rnd is None:
        return None
    pair, price = rnd
    symbol, slot = service.pretty_symbol(pair), int(now // service.ROUND_S)
    since = slot * service.ROUND_S
    up, down = await store.crowd(str(pair["id"]), since, since + service.ROUND_S)
    n = up + down
    pu = round(100 * up / n) if n else 50
    text = tr("inline_card", lang, symbol=symbol, price=price) + "\n" + tr("inline_crowd", lang, up=pu, down=100 - pu, n=n)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=tr("btn_up", lang), callback_data=f"lg:up:{pair['id']}:{slot}"),
         InlineKeyboardButton(text=tr("btn_down", lang), callback_data=f"lg:down:{pair['id']}:{slot}")],
        [InlineKeyboardButton(text=tr("btn_new_round", lang), callback_data="lg:card"),
         InlineKeyboardButton(text=tr("btn_play", lang), url=_bot_url() or "https://t.me")],
    ])
    _crowd[slot] = (pu, n)
    return symbol, text, kb


_crowd: dict[int, tuple[int, int]] = {}   # slot → (up %, calls), for the inline list title


async def _refresh_card(bot, inline_message_id: str, now: float) -> None:
    card = await _card(now)
    if card is None:
        return
    _, text, kb = card
    try:
        await bot.edit_message_text(text=text, inline_message_id=inline_message_id, reply_markup=kb)
    except TelegramAPIError:
        pass   # "message is not modified" or the card was deleted


async def round_article(lang: str | None = None) -> InlineQueryResultArticle | None:
    """The World Round card for the inline menu (bot.inline_menu owns inline queries)."""
    now = time.time()
    card = await _card(now, lang)
    if card is None:
        return None
    symbol, text, kb = card
    return InlineQueryResultArticle(
        id=f"round-{int(now // service.ROUND_S)}",
        title=tr("inline_title", lang, symbol=symbol) + _timer(now), description=tr("inline_desc", lang),
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML"),
        reply_markup=kb)


def _timer(now: float) -> str:
    """15. Countdown and crowd in the list title: «· ⏱ 3:12 · ⬆️ 62% (8)»."""
    pu, n = _crowd.get(int(now // service.ROUND_S), (50, 0))
    return f" · ⏱ {_left(now)}" + (f" · ⬆️ {pu}% ({n})" if n else "")


@router.callback_query(F.data == "lg:card")
async def cb_card(cb: CallbackQuery) -> None:
    await cb.answer()
    if cb.inline_message_id:
        await _refresh_card(cb.bot, cb.inline_message_id, time.time())


# ─────────────────────────── notifications ───────────────────────────

async def notify_result(bot, call: dict) -> None:
    from bot.db.database import get_lead
    lead = await get_lead(call["tg_id"]) or {}
    lang = lang_of(lead.get("lang"))
    status = call["status"]
    text = tr(status, lang, symbol=call["symbol"], entry=call["entry"], exit=call.get("exit") or "")
    rows = [[InlineKeyboardButton(text=tr("btn_again", lang), callback_data="lg:home")]]
    beat_ai = False
    ai = await store.ai_call(int(call["created_at"] // service.ROUND_S))
    if ai and ai["pair_id"] == str(call["pair_id"]) and status in ("win", "loss"):
        text += "\n" + tr("ai_said", lang, arrow=_ARROW[ai["direction"]])
        beat_ai = status == "win" and ai["direction"] != call["direction"]
        if beat_ai:
            text += "\n" + tr("beat_ai", lang)
    if status == "win":
        rank, row = await store.standing(call["week"], call["tg_id"])
        if row:
            text += "\n" + tr("after", lang, points=row["points"], rank=rank)
        rows.append([InlineKeyboardButton(text=tr("btn_share", lang),
                                          url=_invite_url(call["tg_id"], tr("share_ai" if beat_ai else "share_win", lang,
                                                                             symbol=call["symbol"])))])
    await bot.send_message(call["tg_id"], text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def notify_prize(bot, prize: dict) -> None:
    from bot.db.database import get_lead
    lead = await get_lead(prize["tg_id"]) or {}
    lang = lang_of(lead.get("lang"))
    await bot.send_message(prize["tg_id"], tr("prize", lang, week=prize["week"], place=prize["place"], mints=prize["mints"]),
                           reply_markup=_back(lang))
