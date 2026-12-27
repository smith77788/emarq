"""Visible BinoDex App operations console. No balance edits or real-money actions."""
import html
import json
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, CallbackQuery, InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup,
                           KeyboardButton, ReplyKeyboardMarkup, WebAppInfo)

from bot.config import settings
from bot import admin_access as access
from bot.editor import store, service
from bot.editor.content import ARTICLES, render
from bot.services import bot_links as links

router = Router(name='binodex_administration')
router.message.filter(F.chat.type == 'private')
router.callback_query.filter(F.message.chat.type == 'private')
TITLE = 'Администрирование'


class Input(StatesGroup):
    draft = State()
    search = State()
    link = State()


def keyboard():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=TITLE)], [KeyboardButton(text='Открыть обучение')]], resize_keyboard=True, is_persistent=True)


def kb(rows, back=True):
    buttons = [[Button(text=t, callback_data=d) for t, d in row] for row in rows]
    if back:
        buttons.append([Button(text='← Администрирование', callback_data='ad:home')])
    return Markup(inline_keyboard=buttons)


async def commands(bot, uid, language_code=None):
    from bot.command_menu import ensure_admin_commands

    await ensure_admin_commands(bot, uid, extras=settings.mint_extras_enabled, language_code=language_code)


async def home(message, uid):
    cfg = await store.channel()
    async with store.connection() as db:
        count = (await (await db.execute('SELECT COUNT(*) FROM leads')).fetchone())[0]
        queued = (await (await db.execute("SELECT COUNT(*) FROM editor_post WHERE status='queued'")).fetchone())[0]
        review = (await (await db.execute("SELECT COUNT(*) FROM editor_post WHERE status IN ('failed','uncertain')")).fetchone())[0]
    role = await access.role(uid)
    channel = html.escape(cfg['title']) if cfg else 'не подключён'
    from bot.services.bot_links import manager_url
    warn = '' if manager_url() else '\n⚠️ Менеджер не задан: «Помощь с оплатой» скрыта. Задай в «Ссылки и менеджер».'
    await message.answer(f'<b>BinoDex App · Администрирование</b>\nРоль: {role}\n'
                         f'Канал: {channel}\nПубликации: {"работают" if cfg and cfg["enabled"] else "пауза"}\n'
                         f'В очереди: {queued} · требуют внимания: {review}\nПользователей: {count}{warn}', reply_markup=keyboard())
    rows = [[('Канал', 'ad:channel'), ('Публикации', 'ad:queue:0')],
            [('Написать пост', 'ad:write'), ('База материалов', 'ad:templates:0')],
            [('Расписание', 'ad:schedule'), ('Аналитика', 'ad:analytics')],
            [('Настройки редактора', 'ad:editor'), ('Отменённые посты','ad:archive')]]
    if role == 'owner':
        rows += [[('AI Profit Studio', 'ad:profit')]]
        rows += [[('Пользователи', 'ad:users:0'), ('Найти пользователя', 'ad:search')],
                 [('Доступы', 'ad:roles'), ('Состояние системы', 'ad:system')],
                 [('Ссылки и менеджер', 'ad:links'), ('Журнал действий', 'ad:audit:0')]]
    markup = kb(rows, False)
    if settings.webapp_base:
        # Визуальная админка (мини-апп) — основной интерфейс; кнопки ниже остаются как запасной вариант.
        markup.inline_keyboard.insert(0, [Button(text='📊 Открыть панель управления',
                                                 web_app=WebAppInfo(url=settings.webapp_base.rstrip('/') + '/admin-app'))])
    await message.answer('Выбери раздел:', reply_markup=markup)


@router.message(Command('admin_setup'))
async def setup(message: Message, command: CommandObject, state: FSMContext):
    ok = await access.enroll(message.from_user.id, (command.args or '').strip())
    if not ok:
        await message.answer('Код неверный или уже использован. Доступ не изменён.')
        return
    await state.clear()
    try:
        await commands(message.bot, message.from_user.id)
    except Exception:
        pass
    await message.answer('Владелец подключён. Код больше не действует.', reply_markup=keyboard())
    await home(message, message.from_user.id)


@router.message(Command('admin', 'myid'))
@router.message(F.text == TITLE)
async def entry(message: Message, state: FSMContext):
    await state.clear()
    if not await access.allowed(message.from_user.id):
        await message.answer(f'<b>Доступ к управлению закрыт</b>\nТвой Telegram ID: <code>{message.from_user.id}</code>\n'
                             'Для первого подключения владельца: /admin_setup одноразовый_код. '
                             'Код выдаётся через управление проектом, не в публичном канале.')
        return
    await home(message, message.from_user.id)
    # Optional network I/O must not create a new gap between the access check
    # and rendering internal data. The command refresh checks the current role.
    if message.chat.type == "private" and message.chat.id == message.from_user.id:
        await commands(message.bot, message.from_user.id, message.from_user.language_code)


@router.message(F.text == 'Открыть обучение', access.Staff())
async def training(message: Message, state: FSMContext):
    await state.clear()
    from bot import warmup
    await warmup.entry(message.bot, message.chat.id, message.from_user.id)


async def queue(message, page):
    cfg = await store.channel()
    if not cfg:
        await message.answer('Сначала подключи канал.', reply_markup=kb([[('Подключить канал', 'ad:channel')]]))
        return
    async with store.connection() as db:
        posts = await (await db.execute("SELECT * FROM editor_post WHERE chat_id=? AND status IN ('queued','draft','failed','uncertain') ORDER BY due_at,id LIMIT 6 OFFSET ?", (cfg['chat_id'], page*6))).fetchall()
    rows = []
    for post in posts:
        clock = datetime.fromtimestamp(post['due_at'], ZoneInfo(cfg['timezone'])).strftime('%d.%m %H:%M')
        rows.append([(f'#{post["id"]} · {clock} · {post["status"]}', f'ad:post:{post["id"]}')])
    rows.append([('←', f'ad:queue:{max(0,page-1)}'), ('→', f'ad:queue:{page+1}')])
    await message.answer('<b>Очередь публикаций</b>\nВыбери пост для предпросмотра и действий.', reply_markup=kb(rows))


async def get_post(pid):
    cfg = await store.channel()
    if not cfg:
        return None
    async with store.connection() as db:
        return await (await db.execute('SELECT * FROM editor_post WHERE id=? AND chat_id=?', (pid,cfg['chat_id']))).fetchone()


@router.callback_query(F.data.startswith('ad:'))
async def action(cb: CallbackQuery, state: FSMContext):
    uid = cb.from_user.id
    if not await access.allowed(uid):
        await cb.answer('Нет доступа', show_alert=True)
        return
    await cb.answer()
    await state.clear()
    parts = cb.data.split(':')
    name = parts[1]
    arg = parts[2] if len(parts)>2 else ''
    if name in {'users','user','search','roles','grant','revoke','roleok','system','audit','links','link','linkreset'} and not await access.allowed(uid,'owner'):
        await cb.message.answer('Этот раздел доступен владельцу.')
        return
    if name == 'home':
        await home(cb.message, uid)
    elif name == 'profit':
        if await access.allowed(uid, 'owner'):
            from bot.editor.profit_handlers import home as profit_home
            await profit_home(cb.message)
    elif name == 'channel':
        from bot.editor.handlers import dashboard
        await dashboard(cb.message)
    elif name == 'queue':
        await queue(cb.message, min(int(arg),100000) if arg.isdigit() else 0)
    elif name == 'post' and arg.isdigit():
        post = await get_post(int(arg))
        if not post:
            return
        rows = []
        if post['status'] in {'queued','draft','failed'}:
            rows = [[('Опубликовать', f'ad:send:{arg}'),('Отменить пост', f'ad:cancel:{arg}')], [('Запланировать на завтра',f'ad:tomorrow:{arg}')]]
        elif post['status'] == 'uncertain':
            rows = [[('Проверил канал — не повторять', f'ad:resolve:{arg}')]]
        await cb.message.answer(f'<b>#{arg} · {post["status"]}</b>\n\n{post["body"]}', reply_markup=kb(rows))
        if post['media_id']:
            if post['media_type']=='video':
                await cb.message.answer_video(post['media_id'])
            else:
                await cb.message.answer_photo(post['media_id'])
    elif name in {'send','cancel','resolve'} and arg.isdigit():
        post = await get_post(int(arg))
        if not post:
            return
        if name == 'send':
            await cb.message.answer('Опубликовать этот пост в подключённом канале?', reply_markup=kb([[('Опубликовать',f'ed:send:{arg}')]]))
            return
        if name == 'resolve':
            await store.resolve(int(arg), post['chat_id'])
        else:
            async with store.connection() as db:
                await db.execute("UPDATE editor_post SET status='cancelled',error='operator_cancelled' WHERE id=? AND chat_id=? AND status IN ('queued','draft','failed')", (post['id'],post['chat_id']))
                await db.commit()
        await access.audit(uid,'post_'+name,int(arg))
        await queue(cb.message,0)
    elif name == 'archive':
        cfg = await store.channel()
        if cfg:
            async with store.connection() as db:
                rows = await (await db.execute("SELECT id,body FROM editor_post WHERE chat_id=? AND status='cancelled' AND error='operator_cancelled' ORDER BY id DESC LIMIT 8",(cfg['chat_id'],))).fetchall()
            await cb.message.answer('<b>Отменённые посты</b>\nВосстановление вернёт пост в черновики.',reply_markup=kb([
                [(f'Восстановить #{r["id"]}',f'ad:restore:{r["id"]}')] for r in rows]))
    elif name == 'restore' and arg.isdigit():
        post = await get_post(int(arg))
        if post:
            async with store.connection() as db:
                await db.execute("UPDATE editor_post SET status='draft',error=NULL WHERE id=? AND status='cancelled' AND error='operator_cancelled'",(post['id'],))
                await db.commit()
            await access.audit(uid,'post_restored',post['id'])
            await queue(cb.message,0)
    elif name == 'tomorrow' and arg.isdigit():
        post = await get_post(int(arg))
        cfg = await store.channel()
        if post and cfg and post['status'] in {'queued','draft','failed'}:
            local = datetime.fromtimestamp(max(post['due_at'],int(time.time())),ZoneInfo(cfg['timezone'])) + timedelta(days=1)
            stamp = int(local.timestamp())
            async with store.connection() as db:
                await db.execute('BEGIN IMMEDIATE')
                for _ in range(60):
                    occupied = await (await db.execute('SELECT 1 FROM editor_post WHERE chat_id=? AND due_at=?',(post['chat_id'],stamp))).fetchone()
                    if not occupied:
                        break
                    stamp += 60
                else:
                    await cb.message.answer('Не найден свободный слот. Измени расписание.')
                    return
                await db.execute("UPDATE editor_post SET due_at=?,status='queued' WHERE id=? AND status IN ('queued','draft','failed')",(stamp,post['id']))
                if post['template_id'] is not None:
                    await db.execute("INSERT OR IGNORE INTO editor_post(chat_id,body,category,due_at,template_id,status,error,created_at) VALUES(?,?,?,?,?,'cancelled','operator_moved',?)", (post['chat_id'],post['body'],post['category'],post['due_at'],post['template_id'],int(time.time())))
                await db.commit()
            await access.audit(uid,'post_rescheduled',post['id'])
            await cb.message.answer('Запланировано: '+datetime.fromtimestamp(stamp,ZoneInfo(cfg['timezone'])).strftime('%d.%m %H:%M'))
    elif name == 'write':
        await state.set_state(Input.draft)
        await cb.message.answer('Отправь текст поста (10–3000 символов) или фото/видео с подписью (10–800). Сначала появится черновик; публикация — отдельно.')
    elif name == 'templates':
        i = int(arg) % len(ARTICLES) if arg.isdigit() else 0
        await cb.message.answer(f'<b>Материал {i+1}/{len(ARTICLES)}</b>\n\n'+render(ARTICLES[i]), reply_markup=kb([
            [('←',f'ad:templates:{(i-1)%len(ARTICLES)}'),('→',f'ad:templates:{(i+1)%len(ARTICLES)}')],
            [('В черновики',f'ad:templateadd:{i}')]]))
    elif name == 'templateadd' and arg.isdigit() and int(arg)<len(ARTICLES):
        cfg = await store.channel()
        if not cfg:
            await cb.message.answer('Сначала подключи канал: /channel')
            return
        article = ARTICLES[int(arg)]
        pid = await store.enqueue(cfg['chat_id'],render(article),article.category,int(time.time()), status='draft')
        await access.audit(uid,'template_draft',pid)
        await queue(cb.message,0)
    elif name == 'schedule':
        cfg = await store.channel()
        await cb.message.answer('<b>Расписание</b>\n'+(f'{cfg["hours"]} · {cfg["timezone"]}' if cfg else 'Канал не подключён')+
                                '\nПроизвольное: /channel_schedule Europe/Kyiv 10:00,18:00', reply_markup=kb([
            [('1 пост · 12:00','ad:clock:12:00')],[('2 поста · 10:00,18:00','ad:clock:10:00,18:00')],
            [('3 поста · 10:00,15:00,20:00','ad:clock:10:00,15:00,20:00')],
            [('Киев','ad:zone:Europe/Kyiv'),('UTC','ad:zone:UTC')]]))
    elif name in {'clock','zone'}:
        cfg = await store.channel()
        if cfg:
            # Clock values contain ':'; preserve the complete callback tail.
            value = cb.data.split(':',2)[2]
            zone = value if name=='zone' else cfg['timezone']
            clocks = cfg['hours'] if name=='zone' else value
            clocks = service.validate_schedule(zone,clocks,max_slots=service.MAX_DAILY_TIMES)  # the autopilot posts 5+ a day
            await store.schedule(zone,clocks)
            await service.seed()
            await access.audit(uid,'schedule_changed')
            await cb.message.answer(f'Сохранено: {clocks} · {zone}')
    elif name == 'editor':
        cfg = await store.channel()
        await cb.message.answer('<b>Редактор</b>\nСтартовая база: 23 сценария. Очередь: 14 дней. Неопределённые доставки не повторяются автоматически.\n'
                                + ('Статус: работает' if cfg and cfg['enabled'] else 'Статус: пауза'), reply_markup=kb([
                                    [('Запустить','ed:on'),('Пауза','ed:off')],[('Очередь ошибок','ad:queue:0')]]))
    elif name == 'analytics':
        cfg = await store.channel()
        if not cfg:
            await cb.message.answer('Сначала подключи канал.')
            return
        async with store.connection() as db:
            row = await (await db.execute("SELECT COUNT(DISTINCT v.tg_id) AS people,COUNT(*) AS visits FROM editor_visit v JOIN editor_post p ON p.id=v.post_id WHERE p.chat_id=?", (cfg['chat_id'],))).fetchone()
            counts = await (await db.execute('SELECT status,COUNT(*) AS n FROM editor_post WHERE chat_id=? GROUP BY status',(cfg['chat_id'],))).fetchall()
        await cb.message.answer(f'<b>Аналитика канала</b>\nЛюдей, запустивших бота: {row["people"]}\n'
                                f'Переходов пользователей по разным постам: {row["visits"]}\n'+
                                '\n'.join(f'{r["status"]}: {r["n"]}' for r in counts)+'\n\nЭто запуски бота, не просмотры, депозиты или прибыль.', reply_markup=kb([]))
    elif name in {'users','search','user'}:
        if name=='search':
            await state.set_state(Input.search)
            await cb.message.answer('Отправь числовой Telegram ID пользователя.')
            return
        if name=='user' and arg.isdigit():
            await user_card(cb.message,int(arg))
            return
        page = int(arg) if arg.isdigit() else 0
        async with store.connection() as db:
            rows = await (await db.execute('SELECT tg_id,status,lang FROM leads ORDER BY created_at DESC LIMIT 8 OFFSET ?', (min(page,100000)*8,))).fetchall()
        await cb.message.answer('<b>Пользователи</b>\nПоследние регистрации:', reply_markup=kb([
            [(f'{r["tg_id"]} · {r["lang"]} · {r["status"]}',f'ad:user:{r["tg_id"]}')] for r in rows]+[
            [('←',f'ad:users:{max(0,page-1)}'),('→',f'ad:users:{page+1}')]]))
    elif name in {'roles','grant','revoke','roleok'}:
        if name=='roles':
            async with store.connection() as db:
                rows = await (await db.execute('SELECT tg_id,role FROM admin_role ORDER BY created_at DESC LIMIT 30')).fetchall()
            text = '<b>Доступы</b>\nВладельцы из настроек: '+', '.join(str(x) for x in settings.admin_ids)
            text += '\n'+'\n'.join(f'{r["tg_id"]}: {r["role"]}' for r in rows)
            await cb.message.answer(text+'\n\nНазначить редактора: открой карточку пользователя. Редактор не управляет доступами и пользователями.',reply_markup=kb([]))
        elif arg.isdigit() and name in {'grant','revoke'}:
            op = 'editor' if name=='grant' else 'revoke'
            await cb.message.answer(f'{"Выдать права редактора" if op=="editor" else "Отозвать права"} для ID {arg}?', reply_markup=kb([[( 'Подтвердить',f'ad:roleok:{arg}:{op}')]]))
        elif name=='roleok' and arg.isdigit() and len(parts)==4:
            ok = await access.change_role(uid,int(arg),parts[3])
            await cb.message.answer('Права обновлены.' if ok else 'Изменение запрещено: владельцы и текущий пользователь защищены.')
    elif name == 'system':
        status = 'недоступно'
        try:
            async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
                r = await client.get('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/health')
                info = r.json()
                status = f'{r.status_code}; bot={info.get("bot_ready")}; legacy={info.get("legacy_monitor")}'
        except Exception:
            pass
        async with store.connection() as db:
            check = (await (await db.execute('PRAGMA quick_check')).fetchone())[0]
        await cb.message.answer(f'<b>Состояние системы</b>\nСервис: {html.escape(status)}\nSQLite: {html.escape(check)}\n'
                                f'Broker OAuth: {"настроен" if settings.broker_ready else "не настроен"}\n'
                                f'Partner API: {"настроен" if settings.partner_api_key else "не настроен"}\n'
                                f'Реальная торговля: {"включена" if settings.live_trading_enabled else "выключена"}\n'
                                'Секреты и ключи в панели не отображаются.', reply_markup=kb([]))
    elif name == 'links':
        await links_screen(cb.message)
    elif name == 'link' and arg in links.BY_KEY:
        item = links.BY_KEY[arg]
        await state.set_state(Input.link)
        await state.update_data(link=arg)
        await cb.message.answer(f'<b>{item.title}</b>\nСейчас: {html.escape(links.current(arg) or "не задана")}\n'
                                f'Где используется: {html.escape(item.hint)}.\n\n'
                                'Отправь новую ссылку одним сообщением. Выход без изменений: /admin')
    elif name == 'linkreset' and arg in links.BY_KEY:
        await links.reset_link(arg)
        await access.audit(uid, 'link_reset:' + arg)
        await cb.message.answer(f'{links.BY_KEY[arg].title}: вернул значение из переменных сервера.')
        await links_screen(cb.message)
    elif name == 'audit':
        async with store.connection() as db:
            rows = await (await db.execute('SELECT actor,action,target,created_at FROM admin_audit ORDER BY id DESC LIMIT 15')).fetchall()
        await cb.message.answer('<b>Журнал управления</b>\n'+('\n'.join(html.escape(f'{r["actor"]}: {r["action"]} → {r["target"] or "—"}') for r in rows) or 'Действий пока нет.'), reply_markup=kb([]))


async def links_screen(message):
    lines, rows = [], []
    for item in links.LINKS:
        value = links.current(item.key)
        lines.append(f'<b>{item.title}</b> ({links.source(item.key)})\n{html.escape(value) if value else "— не задана"}')
        row = [(f'Изменить: {item.title}', f'ad:link:{item.key}')]
        if links.source(item.key) == 'админка':
            row.append(('Сбросить', f'ad:linkreset:{item.key}'))
        rows.append(row)
    await message.answer('<b>Ссылки и менеджер</b>\nМеняются сразу, без деплоя. '
                         '«Сбросить» возвращает значение из переменных Railway.\n\n' + '\n\n'.join(lines),
                         reply_markup=kb(rows), disable_web_page_preview=True)


@router.message(Input.link, access.Staff('owner'))
async def link_input(message: Message, state: FSMContext):
    key = (await state.get_data()).get('link')
    if key not in links.BY_KEY:
        await state.clear()
        return
    try:
        value = links.normalize(key, message.text or '')
    except ValueError as exc:
        await message.answer(f'{html.escape(str(exc))}. Попробуй ещё раз или /admin для выхода.')
        return
    if key == 'manager':
        me = await message.bot.me()
        if me.username and links.tg_nick(value) == me.username.lower():
            await message.answer('Это ссылка на самого бота, а нужна ссылка на менеджера. Попробуй ещё раз или /admin.')
            return
    await state.clear()
    await links.set_link(key, value, message.from_user.id)
    await access.audit(message.from_user.id, 'link_changed:' + key)
    await message.answer(f'Сохранено. {links.BY_KEY[key].title}: {html.escape(value)}', disable_web_page_preview=True)
    await links_screen(message)


async def user_card(message, uid):
    async with store.connection() as db:
        row = await (await db.execute('SELECT tg_id,status,lang,tokens,mode,binodex_user_id FROM leads WHERE tg_id=?',(uid,))).fetchone()
    if not row:
        await message.answer('Пользователь не найден.')
        return
    await message.answer(f'<b>Пользователь {uid}</b>\nСтатус: {html.escape(str(row["status"] or "new"))}\n'
                         f'Язык: {html.escape(str(row["lang"] or "en"))} · режим: {html.escape(str(row["mode"] or "demo"))}\n'
                         f'Минты: {row["tokens"]}\nБрокер подключён: {bool(row["binodex_user_id"])}\n'
                         f'Роль: {await access.role(uid) or "пользователь"}', reply_markup=kb([
                             [('Назначить редактором',f'ad:grant:{uid}'),('Отозвать доступ',f'ad:revoke:{uid}')]]))


@router.message(Input.search, access.Staff('owner'))
async def search(message: Message, state: FSMContext):
    if not message.text or not message.text.strip().isdigit():
        await message.answer('Нужен числовой Telegram ID. Выход: /admin')
        return
    await state.clear()
    await user_card(message,int(message.text.strip()))


@router.message(Input.draft, access.Staff())
async def draft(message: Message, state: FSMContext):
    cfg = await store.channel()
    text = message.caption or message.text or ''
    media_type = 'photo' if message.photo else 'video' if message.video else None
    if not cfg or not 10<=len(text)<= (800 if media_type else 3000):
        await message.answer('Нужен подключённый канал и текст: 10–3000 символов, с фото/видео — до 800. Выход: /admin')
        return
    fid = message.photo[-1].file_id if message.photo else message.video.file_id if message.video else None
    pid = await store.enqueue(cfg['chat_id'],html.escape(text),'custom',int(time.time()),status='draft',media_type=media_type,media_id=fid)
    await state.clear()
    await access.audit(message.from_user.id,'draft_created',pid)
    await message.answer('Черновик сохранён.' if pid else 'Не удалось добавить: время занято другим постом.',reply_markup=kb([[('Открыть очередь','ad:queue:0')]]))
