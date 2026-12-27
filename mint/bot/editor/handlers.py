"""Owner-only editorial controls inside the existing BinoDex App bot."""
import html
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (Message, CallbackQuery, KeyboardButton, KeyboardButtonRequestChat,
                           ReplyKeyboardMarkup, ReplyKeyboardRemove, ChatAdministratorRights,
                           InlineKeyboardButton, InlineKeyboardMarkup)
from bot.config import settings
from bot.editor import store, service
from bot.editor.content import ARTICLES, render

router = Router(name='binodex_channel_editor')
from bot.admin_access import Staff, audit
router.message.filter(F.chat.type == 'private', Staff())
router.callback_query.filter(F.message.chat.type == 'private', Staff())
REQUEST_ID = 74021


def panel():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='Очередь и предпросмотр', callback_data='ed:queue')],
        [InlineKeyboardButton(text='Запустить публикации', callback_data='ed:on'),
         InlineKeyboardButton(text='Пауза', callback_data='ed:off')],
        [InlineKeyboardButton(text='Статистика переходов', callback_data='ed:stats')],
    ])


async def dashboard(message):
    cfg = await store.channel()
    if cfg is None:
        rights = ChatAdministratorRights(is_anonymous=False, can_manage_chat=True, can_delete_messages=False,
            can_manage_video_chats=False, can_restrict_members=False, can_promote_members=False,
            can_change_info=False, can_invite_users=False, can_post_stories=False, can_edit_stories=False,
            can_delete_stories=False, can_send_welcome_messages=False, can_post_messages=True, can_edit_messages=True)
        await message.answer(
            '<b>BinoDex App | Trading Lab</b>\n\nСоздай канал в Telegram и выбери его кнопкой ниже. '
            'Бот запросит права публикации и закрепления. Выбор подключает этот канал к автоматическому редактору.\n\n'
            'По умолчанию: два поста в день, 10:00 и 18:00, Europe/Kyiv. '
            'Первым выйдет приветственный пост.\n\n'
            'Описание канала: «BinoDex App: учебные разборы, механика торговли и проверенные обновления приложения. '
            'Начать: @BLACK_ORBIS_BOT».\n\n'
            'Если кнопка недоступна: добавь бота администратором и отправь /channel_connect @имя_канала.',
            reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text='Подключить мой канал', request_chat=KeyboardButtonRequestChat(
                request_id=REQUEST_ID, chat_is_channel=True, chat_is_created=True,
                user_administrator_rights=rights, bot_administrator_rights=rights,
                request_title=True, request_username=True))]], resize_keyboard=True, one_time_keyboard=True))
        return
    status = ('выключен: в канал идут только посты MINT (EDITOR_POSTS_ENABLED)' if not settings.editor_posts_enabled
              else 'работает' if cfg['enabled'] else 'пауза')
    await message.answer(f'<b>Редактор BinoDex App: {status}</b>\nКанал: {html.escape(cfg["title"])}\n'
                         f'Расписание: {cfg["hours"]} · {html.escape(cfg["timezone"])}\n\n'
                         '/channel_schedule Europe/Kyiv 10:00,18:00\n'
                         '/channel_post текст — добавить свой черновик\n'
                         'Фото/видео с подписью /channel_media текст — медиа-черновик\n'
                         'Статистика считает запуски бота по ссылкам постов, а не просмотры Telegram.', reply_markup=panel())


@router.message(Command('channel'))
async def command_panel(message: Message):
    await dashboard(message)


async def connect(message, target):
    try:
        chat = await message.bot.get_chat(target)
        member = await message.bot.get_chat_member(chat.id, message.from_user.id)
        own = await message.bot.get_chat_member(chat.id, message.bot.id)
        if chat.type != 'channel' or member.status != 'creator' or own.status != 'administrator' or not own.can_post_messages:
            raise ValueError('Нужен твой канал и право бота публиковать сообщения')
    except Exception:
        await message.answer('Не удалось подтвердить права. Выбери собственный канал и добавь этого бота администратором с правом публикации.')
        return
    old = await store.channel()
    if old and old['chat_id'] != chat.id:
        await message.answer('Уже подключён другой канал. Смена канала требует отдельной настройки, чтобы не перенести чужую очередь.')
        return
    await store.attach(chat.id, message.from_user.id, chat.title or 'BinoDex App')
    if not old:
        await store.enqueue(chat.id, render(ARTICLES[0]), 'welcome', int(time.time()), 0)
    await service.seed()
    await store.enable(True)
    await message.answer('Канал подключён. Редактор активен; приветствие и дальнейшие публикации появятся автоматически.', reply_markup=ReplyKeyboardRemove())
    await dashboard(message)


@router.message(F.chat_shared.request_id == REQUEST_ID)
async def shared(message: Message):
    await connect(message, message.chat_shared.chat_id)


@router.message(Command('channel_connect'))
async def manual_connect(message: Message, command: CommandObject):
    target = (command.args or '').strip()
    if not target.startswith('@') or ' ' in target:
        await message.answer('Формат: /channel_connect @имя_канала')
        return
    await connect(message, target)


@router.message(Command('channel_schedule'))
async def schedule(message: Message, command: CommandObject):
    try:
        zone, clocks = (command.args or '').split()
        clocks = service.validate_schedule(zone, clocks, max_slots=service.MAX_DAILY_TIMES)  # the autopilot posts 5+ a day
        if not await store.channel():
            raise ValueError('Сначала подключи канал: /channel')
        await store.schedule(zone, clocks)
        await service.seed()
    except Exception:
        await message.answer('Формат: /channel_schedule Europe/Kyiv 10:00,18:00 (до трёх публикаций в сутки)')
        return
    await dashboard(message)


@router.message(Command('channel_post'))
async def custom_post(message: Message, command: CommandObject):
    cfg = await store.channel()
    text = (command.args or '').strip()
    if not cfg or not 10 <= len(text) <= 3000:
        await message.answer('Сначала /channel, затем /channel_post текст (10–3000 символов). Пост станет черновиком.')
        return
    stamp = int(time.time())
    post_id = await store.enqueue(cfg['chat_id'], html.escape(text), 'custom', stamp, status='draft')
    if not post_id:
        await message.answer('Повтори через секунду: в очереди уже есть пост с таким временем.')
        return
    await message.answer(html.escape(text), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text='Опубликовать этот черновик', callback_data=f'ed:send:{post_id}')]]))


@router.message((F.photo | F.video) & F.caption.startswith('/channel_media '))
async def custom_media(message: Message):
    cfg = await store.channel()
    text = (message.caption or '').split(' ', 1)[1].strip()
    if not cfg or not 10 <= len(text) <= 800:
        await message.answer('Сначала /channel, затем фото/видео с подписью /channel_media текст (10–800 символов).')
        return
    media_type = 'photo' if message.photo else 'video'
    media_id = message.photo[-1].file_id if message.photo else message.video.file_id
    post_id = await store.enqueue(cfg['chat_id'], html.escape(text), 'custom', int(time.time()), status='draft', media_type=media_type, media_id=media_id)
    if post_id:
        await message.answer('Медиа сохранено в черновик: ' + html.escape(text), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text='Опубликовать медиа', callback_data=f'ed:send:{post_id}')]]))
    else:
        await message.answer('Повтори через секунду: время занято другим черновиком.')


@router.callback_query(F.data.startswith('ed:'))
async def actions(cb: CallbackQuery):
    cfg = await store.channel()
    if not cfg:
        await cb.answer('Сначала подключи канал', show_alert=True)
        return
    action = cb.data.split(':')[1]
    await cb.answer()
    if action in {'on', 'off'}:
        await store.enable(action == 'on')
        await audit(cb.from_user.id,'editor_'+action)
        await dashboard(cb.message)
    elif action == 'queue':
        posts = await store.posts(cfg['chat_id'])
        if not posts:
            await cb.message.answer('Очередь пуста')
        for post in posts[:5]:
            when = datetime.fromtimestamp(post['due_at'], ZoneInfo(cfg['timezone'])).strftime('%d.%m %H:%M')
            kb = None
            if post['status'] == 'uncertain':
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Проверил канал: убрать из проверки (без повтора)', callback_data=f'ed:resolve:{post["id"]}')]])
            if post['status'] in {'queued','draft','failed'}:
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Опубликовать сейчас', callback_data=f'ed:send:{post["id"]}')]])
            await cb.message.answer(f'<b>#{post["id"]} · {when} · {post["status"]}</b>\n\n{post["body"]}', reply_markup=kb)
    elif action == 'send':
        if not settings.editor_posts_enabled:
            await cb.message.answer('Посты редакции выключены: в канал идут только посты MINT. Включить: EDITOR_POSTS_ENABLED=true.')
            return
        if not cfg['enabled']:
            await cb.message.answer('Редактор на паузе. Нажми «Запустить публикации».')
            return
        post_id = cb.data.split(':')[-1]
        await audit(cb.from_user.id,'publish_requested',int(post_id) if post_id.isdigit() else None)
        sent = await service.deliver(cb.bot, int(post_id)) if post_id.isdigit() else False
        await cb.message.answer('Опубликовано' if sent else 'Публикация не выполнена. Проверь очередь; повторная отправка автоматически не выполняется.')
    elif action == 'resolve':
        value = cb.data.split(':')[-1]
        if value.isdigit():
            await store.resolve(int(value), cfg['chat_id'])
            await cb.message.answer('Проверка отмечена. Повторной отправки не будет. Редактор остаётся на паузе до твоего запуска.')
    elif action == 'stats':
        rows = await store.metrics(cfg['chat_id'])
        sent = [p for p in rows if p['status'] == 'sent']
        await cb.message.answer(f'<b>Последние 50 записей очереди</b>\nОтправлено: {len(sent)}\n'
                                f'Уникальных пользователей по каждому посту суммарно: {sum(p["visitors"] for p in sent)}\n'
                                f'Требуют проверки доставки: {sum(p["status"] == "uncertain" for p in rows)}\n\n'
                                'Просмотры, размер прибыли и отзывы здесь не выдумываются.\n' +
                                '\n'.join(f'#{p["id"]}: {p["visitors"]} запусков' for p in sent[:10]))
