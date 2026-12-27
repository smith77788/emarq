"""Mirror published editorial posts into reachable clients' bot chats."""
import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from bot.editor import channel_funnel, product_story, service, store
from bot.services import runtime_flags

router = Router(name="editorial_bot_feed")
log = logging.getLogger(__name__)
BATCH = 180
MAX_AGE = 24 * 3600


async def _mute(tg_id, muted):
    async with store.connection() as db:
        if muted:
            await db.execute("INSERT OR IGNORE INTO editor_bot_mute(tg_id) VALUES(?)", (tg_id,))
        else:
            await db.execute("DELETE FROM editor_bot_mute WHERE tg_id=?", (tg_id,))
        await db.commit()


@router.callback_query(F.data == "editor_feed:mute", F.message.chat.type == "private")
async def opt_out(event: CallbackQuery):
    await _mute(event.from_user.id, True)
    await event.answer("Ежедневные публикации отключены. Вернуть их можно командой /mint_news.", show_alert=True)


@router.message(F.chat.type == "private", Command("mint_news"))
async def opt_in(message: Message):
    await _mute(message.from_user.id, False)
    await message.answer("Ежедневные публикации BinoDex App включены.")


@router.message(F.chat.type == "private", Command("mute_mint_news"))
async def mute_news(message: Message):
    await _mute(message.from_user.id, True)
    await message.answer("Ежедневные публикации отключены. Вернуть их можно командой /mint_news.")


def _private_buttons(post_id, campaign):
    if campaign.kind == "market_grid" and product_story.sections(campaign):
        from bot.config import settings
        from bot.registration import cabinet_url

        if settings.webapp_base:
            label = "Открыть торговлю" if campaign.language == "ru" else "Open trading"
            return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text=label, style="success", web_app=WebAppInfo(url=f"{cabinet_url(campaign.language)}&tab=trade"),
            )]])
    return service.campaign_buttons(post_id, campaign)


async def _edition(chat_id, now, started):
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "UPDATE editor_post SET status='missed' WHERE chat_id=? AND category='funnel_bot' "
            "AND status='queued' AND due_at<?", (chat_id, now - MAX_AGE),
        )
        post = await (await db.execute(
            "SELECT p.*,COALESCE(f.last_user,0) AS last_user FROM editor_post p "
            "LEFT JOIN editor_bot_delivery f ON f.post_id=p.id "
            "WHERE p.chat_id=? AND p.media_type='funnel' AND COALESCE(f.finished,0)=0 "
            "AND COALESCE(f.retry_at,0)<=? AND ((p.status='queued' AND p.category='funnel_bot' AND p.due_at<=?) OR "
            "(p.status='sent' AND p.sent_at>=? AND (p.category='funnel_bot' OR "
            "(p.message_id IS NOT NULL AND (p.category='funnel_both' OR (? > 0 AND p.sent_at>=?)))))) "
            "ORDER BY COALESCE(p.sent_at,p.due_at),p.id LIMIT 1",
            (chat_id, now, now, now - MAX_AGE, started, started),
        )).fetchone()
        if post and post["status"] == "queued":
            await db.execute("UPDATE editor_post SET status='sent',sent_at=? WHERE id=?", (now, post["id"]))
            post = {**dict(post), "status": "sent", "sent_at": now}
        await db.commit()
        return post


async def _recipients(post, limit):
    async with store.connection() as db:
        rows = await (await db.execute(
            "SELECT l.tg_id FROM leads l WHERE l.tg_id>? AND l.created_at<=? AND l.relaunch_at>=0 "
            "AND NOT EXISTS(SELECT 1 FROM editor_bot_mute m WHERE m.tg_id=l.tg_id) "
            "AND NOT EXISTS(SELECT 1 FROM retention_optout r WHERE r.tg_id=l.tg_id) ORDER BY l.tg_id LIMIT ?",
            (post["last_user"], post["sent_at"], limit),
        )).fetchall()
    return [row["tg_id"] for row in rows]


async def _reserve(post_id, previous, user):
    async with store.connection() as db:
        await db.execute("INSERT OR IGNORE INTO editor_bot_delivery(post_id) VALUES(?)", (post_id,))
        result = await db.execute(
            "UPDATE editor_bot_delivery SET last_user=? WHERE post_id=? AND last_user=? AND finished=0",
            (user, post_id, previous),
        )
        await db.commit()
    return bool(result.rowcount)


async def _complete(post_id, user, *, sent=False, retry=None):
    async with store.connection() as db:
        if retry:
            previous, after = retry
            await db.execute("UPDATE editor_bot_delivery SET last_user=?,retry_at=? WHERE post_id=? AND last_user=?",
                             (previous, after, post_id, user))
        else:
            await db.execute("UPDATE editor_bot_delivery SET delivered=delivered+?,failed=failed+? WHERE post_id=?",
                             (int(sent), int(not sent), post_id))
        await db.commit()


async def _finished(post_id, last_user):
    async with store.connection() as db:
        await db.execute("INSERT OR IGNORE INTO editor_bot_delivery(post_id) VALUES(?)", (post_id,))
        await db.execute("UPDATE editor_bot_delivery SET finished=1 WHERE post_id=? AND last_user=?",
                         (post_id, last_user))
        await db.commit()


async def tick(bot):
    from bot import admin_access
    from bot.db.database import mark_blocked

    if runtime_flags.pushes_halted():
        return
    cfg = await store.channel()
    if not cfg:
        return
    policy = await store.funnel_policy(cfg)
    now = int(time.time())
    program = (policy or {}).get("program") or {}
    started = (program.get("feed_since") or 0) if cfg["enabled"] else 0
    if not await admin_access.allowed(cfg["owner_id"], "owner"):
        return
    post = await _edition(cfg["chat_id"], now, started)
    if post is None:
        return
    campaign, rotation = channel_funnel.unpack(post)
    if campaign.channel_only or (campaign.expires and campaign.expires <= now):
        await _finished(post["id"], post["last_user"])
        return
    recipients = await _recipients(post, BATCH)
    previous = post["last_user"]
    is_story = bool(product_story.sections(campaign))
    keyboard = _private_buttons(post["id"], campaign)
    pictures = None

    async def send_direct(user):
        nonlocal pictures
        if pictures is None:
            pictures = await asyncio.to_thread(service.campaign_images, campaign, rotation)
        sent = await service.send_campaign(bot, user, post["id"], campaign, pictures, reply_markup=keyboard)
        if not is_story and getattr(sent, "photo", None):
            pictures = [sent.photo[-1].file_id]

    for user in recipients:
        if runtime_flags.pushes_halted() or (campaign.expires and campaign.expires <= time.time()):
            return
        if not await _reserve(post["id"], previous, user):
            return
        try:
            if post["message_id"] is None:
                await send_direct(user)
            else:
                try:
                    await bot.copy_message(chat_id=user, from_chat_id=post["chat_id"], message_id=post["message_id"],
                                           reply_markup=keyboard)
                except TelegramBadRequest:
                    await send_direct(user)
        except TelegramRetryAfter as exc:
            await _complete(post["id"], user, retry=(previous, int(time.time()) + exc.retry_after + 2))
            return
        except TelegramForbiddenError:
            await mark_blocked(user)
            await _complete(post["id"], user)
        except Exception:
            # Telegram may already have accepted the delivery. Keep the durable claim.
            await _complete(post["id"], user)
            log.warning("Editorial DM delivery not confirmed for post %s", post["id"])
        else:
            await _complete(post["id"], user, sent=True)
        previous = user
        await asyncio.sleep(0.08)
    if len(recipients) < BATCH:
        await _finished(post["id"], previous)


async def scheduler(bot):
    while True:
        try:
            await tick(bot)
        except Exception:
            log.exception("Editorial bot feed tick failed")
        await asyncio.sleep(20)
