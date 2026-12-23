"""Scheduled publishing and local campaign attribution for the BinoDex App community."""
import asyncio
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, FSInputFile

from bot.config import settings
from bot.editor import store
from bot.editor.content import ARTICLES, render
from bot.premium_emoji import ROCKET

log = logging.getLogger(__name__)
_publish_lock = asyncio.Lock()


def slots(zone, hours, now=None, days=14):
    tz = ZoneInfo(zone)
    now = datetime.now(tz) if now is None else now.astimezone(tz)
    for offset in range(days):
        day = now.date() + timedelta(days=offset)
        for i, clock in enumerate(hours.split(',')):
            h, m = map(int, clock.split(':'))
            dt = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
            if dt > now:
                yield int(dt.timestamp()), 1 + (day.toordinal() * len(hours.split(',')) + i) % (len(ARTICLES) - 1)


def validate_schedule(zone, clocks):
    ZoneInfo(zone)
    parts = sorted(set(clocks.split(',')))
    if not 1 <= len(parts) <= 3:
        raise ValueError('Укажи от одного до трёх времён через запятую')
    for clock in parts:
        if len(clock) != 5 or clock[2] != ':' or not (clock[:2]+clock[3:]).isdigit():
            raise ValueError('Формат времени: 10:00,18:00')
        h, m = map(int, clock.split(':'))
        if h > 23 or m > 59:
            raise ValueError('Неверное время')
    return ','.join(parts)


async def seed():
    cfg = await store.channel()
    if not cfg:
        return
    for stamp, index in slots(cfg['timezone'], cfg['hours']):
        article = ARTICLES[index]
        await store.enqueue(cfg['chat_id'], render(article), article.category, stamp, index)


def keyboard(post_id):
    base = settings.bot_public_url.rstrip('/')
    if not base.startswith('https://t.me/'):
        raise ValueError('Actual Telegram bot identity is not initialized')
    url = f'{base}?start=bbch_{post_id}'
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='Открыть учебный режим', url=url, icon_custom_emoji_id=ROCKET)],
        [InlineKeyboardButton(text='Поделиться BinoDex App', url='https://t.me/share/url?url='+quote(url, safe='')+'&text='+quote('Знакомство с BinoDex App: учебная разминка и разбор шагов.', safe=''))],
    ])


async def notify_owner(bot, text):
    cfg = await store.channel()
    if cfg:
        try:
            await bot.send_message(cfg['owner_id'], text + '\nПанель: /channel')
        except Exception:
            log.warning('Could not notify channel owner')


async def deliver(bot, post_id=None, *, profit_revision=None, profit_owner=None):
    if not settings.editor_posts_enabled:     # в канал идут только посты MINT
        return False
    async with _publish_lock:
        post = await store.claim(post_id, profit_revision=profit_revision, profit_owner=profit_owner)
        if post is None:
            return False
        try:
            kb = None if post['category'] == 'profit' else keyboard(post['id'])
            image = Path(__file__).resolve().parents[3] / 'assets/cards/in-market.jpg'
            if post.get('media_type') == 'photo':
                sent = await bot.send_photo(post['chat_id'], post['media_id'], caption=post['body'], parse_mode='HTML', reply_markup=kb)
            elif post.get('media_type') == 'video':
                sent = await bot.send_video(post['chat_id'], post['media_id'], caption=post['body'], parse_mode='HTML', reply_markup=kb)
            elif image.exists() and len(post['body']) < 900:
                sent = await bot.send_photo(post['chat_id'], FSInputFile(image), caption=post['body'], parse_mode='HTML', reply_markup=kb)
            else:
                sent = await bot.send_message(post['chat_id'], post['body'], parse_mode='HTML', reply_markup=kb)
        except TelegramRetryAfter as exc:
            # Telegram explicitly rejected this request; no message was accepted.
            async with store.connection() as db:
                if post['category'] == 'profit':
                    await db.execute("UPDATE editor_post SET status='draft',error='rate_limited' WHERE id=? AND status='sending'", (post['id'],))
                else:
                    await db.execute("UPDATE editor_post SET status='queued',due_at=? WHERE id=? AND status='sending'", (int(time.time()) + exc.retry_after + 2, post['id']))
                await db.commit()
            return False
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            await store.finish(post['id'], 'failed', error=type(exc).__name__)
            await store.enable(False)
            log.warning('Channel editor paused after explicit Telegram rejection: %s', type(exc).__name__)
            await notify_owner(bot, 'Редактор канала на паузе: Telegram отклонил публикацию. Проверь права бота и очередь.')
            return False
        except asyncio.CancelledError:
            await store.finish(post['id'], 'uncertain', error='cancelled during send; review channel')
            raise
        except Exception as exc:
            await store.finish(post['id'], 'uncertain', error=type(exc).__name__)
            await store.enable(False)
            log.warning('Channel delivery uncertain; automatic retry disabled: %s', type(exc).__name__)
            await notify_owner(bot, 'Редактор канала на паузе: доставка поста не подтверждена. Проверь сам канал и отметь проверку в очереди. Автоматического повтора нет.')
            return False
        await store.finish(post['id'], 'sent', message_id=sent.message_id)
        if post['category'] == 'welcome':
            try:
                await bot.pin_chat_message(post['chat_id'], sent.message_id, disable_notification=True)
            except Exception as exc:
                log.warning('Welcome sent but could not pin it: %s', type(exc).__name__)
        return True


async def scheduler(bot):
    last_seed = 0
    log.info("BinoDex App channel editor scheduler started")
    while True:
        try:
            if not settings.editor_posts_enabled:
                await asyncio.sleep(30)
                continue
            if time.time() - last_seed >= 3600:
                await seed()
                last_seed = time.time()
            await deliver(bot)
        except Exception:
            log.exception('Channel editor tick failed')
        await asyncio.sleep(30)
