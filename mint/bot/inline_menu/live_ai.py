"""Live MINT AI cards (upgrades 6–9).

``@bot ии eur`` sends MINT AI's 60-second call on the pair, made with the same
indicator read as the trading engine on closed 5 s candles. One call per pair per
minute is shared by everyone. The chat can agree or disagree; a minute later the
card edits itself with the real result, and every card shows MINT AI's honest
accuracy for the day, misses included.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any

from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           InlineQueryResultArticle, InputTextMessageContent, LinkPreviewOptions)

from bot.config import settings
from bot.inline_menu import store
from bot.inline_menu.texts import tr
from bot.league import service as league
from bot.league.store import TZ, day_key

logger = logging.getLogger(__name__)
CANDLE_S = 5


def _arrow(direction: str, lang: str) -> str:
    return tr(f"arrow_{direction}", lang)


def _ref(sender: int, bot_username: str) -> str:
    base = (settings.bot_public_url or "").rstrip("/") or f"https://t.me/{bot_username}"
    return f"{base}?start=ref_{sender}" if sender else base


def _frag(symbol: str) -> str:
    return "".join(ch for ch in symbol.lower() if ch.isalnum())[:12]


async def ensure_call(pair: dict[str, Any], now: float | None = None) -> dict | None:
    """MINT AI's call on this pair for the current minute (made once, then shared)."""
    from bot.services import indicators
    from bot.services.broker_api import BrokerError
    now = time.time() if now is None else now
    cid = store.ai_id(str(pair["id"]), now)
    existing = await store.ai_get(cid)
    if existing:
        return existing
    try:
        async with await league._api() as api:
            rows = league._candles(await api.chart(pair["id"], interval="5s", limit=60))
    except (BrokerError, OSError, ValueError, KeyError) as exc:
        logger.warning("inline ai quote failed pair=%s: %s", pair.get("id"), exc)
        return None
    closed = [c for c in rows if int(c[0]) + CANDLE_S * 1000 <= now * 1000]
    if len(closed) < 35:
        return None
    sig = indicators.analyse([float(c[4]) for c in closed])
    if sig is None:
        return None
    entry_ts = int(closed[-1][0]) // 1000 + CANDLE_S          # the moment the entry candle closed
    return await store.ai_place(cid, str(pair["id"]), league.pretty_symbol(pair), sig.direction,
                                str(closed[-1][4]), int(round(sig.rsi)), now=entry_ts)


async def render(call: dict, lang: str, sender: int, bot_username: str) -> tuple[str, InlineKeyboardMarkup]:
    a, b = await store.votes(call["id"])
    w, n = await store.ai_accuracy(call["day"])
    rsi = tr("ai_rsi", lang, rsi=call["rsi"]) if call.get("rsi") is not None else ""
    lines = [tr("ai_head", lang, symbol=call["symbol"], arrow=_arrow(call["direction"], lang),
                entry=call["entry"], rsi=rsi), ""]
    st = call["status"]
    if st == "open":
        at = datetime.fromtimestamp(call["resolve_at"], TZ).strftime("%H:%M:%S")
        lines.append(tr("ai_wait", lang, at=at))
    else:
        lines.append(tr(f"ai_{st}", lang, entry=call["entry"], exit=call.get("exit") or "—"))
    lines.append(tr("ai_votes", lang, a=a, b=b))
    if st == "loss" and b:
        lines.append(tr("ai_against_right", lang, b=b))
    lines += ["", tr("ai_acc", lang, w=w, n=n) if n else tr("ai_acc_none", lang), tr("risk_line", lang)]
    ref = InlineKeyboardButton(text=tr("btn_open", lang), url=_ref(sender, bot_username))
    if st == "open":
        kb = [[InlineKeyboardButton(text=tr("btn_agree", lang, n=a), callback_data=f"ia:v:{call['id']}:a:{sender}"),
               InlineKeyboardButton(text=tr("btn_against", lang, n=b), callback_data=f"ia:v:{call['id']}:x:{sender}")],
              [InlineKeyboardButton(text=tr("btn_refresh", lang), callback_data=f"ia:r:{call['id']}:{sender}"), ref]]
    else:
        kb = [[InlineKeyboardButton(text=tr("btn_new_ai", lang),
                                    switch_inline_query_current_chat=f"{'ии' if lang == 'ru' else 'ai'} {_frag(call['symbol'])}"),
               ref]]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb)


async def article(pair: dict[str, Any], tg_id: int, lang: str, bot_username: str,
                  now: float | None = None) -> InlineQueryResultArticle:
    call = await ensure_call(pair, now)
    if call is None:
        return InlineQueryResultArticle(
            id=f"ainone:{pair['id']}", title=tr("ai_none_t", lang), description=tr("ai_none_d", lang),
            input_message_content=InputTextMessageContent(message_text=tr("ai_none_t", lang)))
    text, kb = await render(call, lang, tg_id, bot_username)
    return InlineQueryResultArticle(
        id=f"ai:{call['id']}"[:64],
        title=tr("ai_t", lang, symbol=call["symbol"], arrow=_arrow(call["direction"], lang)),
        description=tr("ai_d", lang),
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML",
                                                      link_preview_options=LinkPreviewOptions(is_disabled=True)),
        reply_markup=kb)


async def _edit(bot, inline_message_id: str, call: dict, lang: str, sender: int) -> str:
    me = await bot.me()
    text, kb = await render(call, lang, sender, me.username or "")
    try:
        await bot.edit_message_text(text=text, inline_message_id=inline_message_id, reply_markup=kb, parse_mode="HTML",
                                    link_preview_options=LinkPreviewOptions(is_disabled=True))
    except TelegramRetryAfter as exc:
        from bot.autopilot import core as autopilot
        autopilot.note_flood(exc.retry_after)
        return f"retry:{exc.retry_after}"
    except TelegramAPIError as exc:
        if "not modified" not in str(exc).lower():
            logger.info("inline ai edit failed: %s", exc)
        return "error"
    return "ok"


async def on_callback(cb: CallbackQuery) -> None:
    """ia:v:<id>:<a|x>:<sender> — a vote; ia:r:<id>:<sender> — refresh."""
    from bot.league.texts import lang_of
    parts = cb.data.split(":")
    lang = lang_of(cb.from_user.language_code)
    call = await store.ai_get(parts[2]) if len(parts) >= 4 else None
    if call is None:
        await cb.answer()
        return
    sender = int(parts[-1]) if parts[-1].isdigit() else 0
    if cb.inline_message_id:
        await store.remember_msg(call["id"], cb.inline_message_id, sender, lang)
    if parts[1] == "v":
        if call["status"] != "open":
            await cb.answer(tr("ai_closed", lang))
        else:
            await store.vote(call["id"], cb.from_user.id, "agree" if parts[3] == "a" else "against")
            await cb.answer(tr("ai_voted", lang))
    else:
        await cb.answer()
    if cb.inline_message_id:
        await _edit(cb.bot, cb.inline_message_id, call, lang, sender)


async def resolve_due(bot, now: float | None = None) -> int:
    """Settle expired calls on the real quote and edit every chat card that carries them."""
    from bot.services.broker_api import BrokerError
    now = time.time() if now is None else now
    done = 0
    for call in await store.ai_due(now - CANDLE_S):
        exit_price = None
        try:
            async with await league._api() as api:
                data = await api.chart(call["pair_id"], interval="5s", limit=6,
                                       start_time=(call["resolve_at"] - CANDLE_S) * 1000)
            exit_price = league.price_at(data, call["resolve_at"] - 1)
        except (BrokerError, OSError, ValueError, KeyError) as exc:
            logger.warning("inline ai resolve failed id=%s: %s", call["id"], exc)
        if exit_price is None:
            if now < call["resolve_at"] + store.AI_VOID_AFTER_S:
                continue
            status = "void"
        else:
            status = league.outcome(call["direction"], call["entry"], exit_price)
        if not await store.ai_settle(call["id"], status, exit_price):
            continue
        done += 1
        call = await store.ai_get(call["id"])
        for mid, sender, lang in await store.msgs(call["id"]):
            res = await _edit(bot, mid, call, lang, sender)
            if res.startswith("retry:"):
                await asyncio.sleep(float(res.split(":", 1)[1]))
            await asyncio.sleep(0.05)
    return done


async def loop(bot) -> None:
    from bot.autopilot import core as autopilot
    while True:
        autopilot.beat("ai_cards")
        try:
            await resolve_due(bot)
        except Exception:  # noqa: BLE001 — the loop must survive any single failure
            logger.exception("inline ai tick failed")
        await asyncio.sleep(CANDLE_S)


def today() -> str:
    return day_key()
