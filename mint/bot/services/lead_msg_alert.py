"""Живой алерт ШЕФУ: что лид написал/прислал боту (ШЕФ 23.11: «пишут в бота о помощи, а мы молчим»).

Каждое входящее личное сообщение лида (текст, фото, голос, стикер, документ…) уходит ШЕФУ сразу:
шапка (кто, страна, язык, шаг воронки, зарегистрирован ли) + сам текст, а медиа — копией сообщения.
Не алертим: нажатия reply-кнопок меню, e-mail и OTP-коды (чувствительное, и так обрабатываются
регой), команды (они в трекере). Фоновая задача — сбой алерта никогда не ломает хендлер."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from pathlib import Path

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import (CallbackQuery, ForceReply, InlineKeyboardButton, InlineKeyboardMarkup, Message,
                           ReactionTypeEmoji)

from bot.config import settings
from bot.db.database import get_lead
from bot.i18n import all_variants

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^\s*\d{4,8}\s*$")
_EMAIL_RE = re.compile(r"^\s*[^\s@]{1,64}@[^\s@.]{1,63}(?:\.[^\s@.]{1,63})+\s*$")
_MENU_KEYS = ("rbtn_launch_demo", "rbtn_launch_real", "rbtn_home", "rbtn_topup", "rbtn_account", "rbtn_faq")
_KIND = {"photo": "📷 фото", "voice": "🎤 голосовое", "video": "🎬 видео", "video_note": "⭕ кружок",
         "sticker": "🙂 стикер", "document": "📎 файл", "audio": "🎵 аудио", "animation": "🎞 гифка",
         "contact": "👤 контакт", "location": "📍 локация"}
_tasks: set[asyncio.Task] = set()
_alert_uid: dict[tuple[int, int], int] = {}   # (chat_id получателя, message_id алерта) → tg_id лида
_SUPPORT_FILE = Path(__file__).resolve().parents[2] / "var" / "support_ids.json"


def _load_support() -> dict[int, str]:
    try:
        raw = json.loads(_SUPPORT_FILE.read_text())
        return {int(k): str(v).lower() for k, v in raw.items()} if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


_support: dict[int, str] = _load_support()   # tg_id → username, ТОЛЬКО одобренные ШЕФОМ
_pending: set[int] = set()


def _support_ids_live() -> list[int]:
    """Одобренные И ещё числящиеся в SUPPORT_USERNAMES: убрал ник из .env → доступ отозван."""
    names = settings.support_names
    return sorted(uid for uid, name in _support.items() if name in names)


def learn_support(message: Message) -> None:
    """Юзер с ником из SUPPORT_USERNAMES написал боту → ШЕФУ кнопка «Одобрить». Ник можно
    перехватить (сменил/освободил), поэтому доступ даётся только по явному ОК ШЕФА на числовой id."""
    user = message.from_user
    if not user or user.id in _support or user.id in _pending or user.id in settings.admin_ids:
        return
    if (user.username or "").lower() not in settings.support_names:
        return
    _pending.add(user.id)

    async def _ask() -> None:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        try:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Одобрить", callback_data=f"sup:ok:{user.id}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"sup:no:{user.id}")]])
            await message.bot.send_message(
                settings.admin_ids[0],
                f"Саппорт @{html.escape(user.username or '')} (id <code>{user.id}</code>) написал боту. "
                f"Дать доступ к переписке с лидами?", parse_mode="HTML", reply_markup=kb)
        except Exception as exc:  # noqa: BLE001
            _pending.discard(user.id)
            logger.warning("support approval ask failed: %s", exc)

    t = asyncio.create_task(_ask())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def is_staff(uid: int) -> bool:
    return uid in settings.admin_ids or uid in _support_ids_live()


def alert_targets() -> list[int]:
    """Кому в личку алерт «Лид пишет боту»: ВСЕ владельцы (ADMIN_TG_IDS + встроенный владелец) и
    одобренные саппорты. Раньше — только admin_ids[0]: остальные админы не видели лидов вовсе."""
    out: list[int] = []
    for uid in (*settings.admin_ids, *_support_ids_live()):
        if uid not in out:
            out.append(uid)
    return out


def reply_kb(uid: int, username: str | None) -> InlineKeyboardMarkup:
    """Под алертом: «Ответить» (бот шлёт текст админа лиду от своего имени) и, если у лида есть
    @ник, «Открыть чат» — личка с лидом. tg://user?id= в кнопке не ставим: при закрытом профиле
    Telegram отклоняет ВСЁ сообщение (BUTTON_USER_PRIVACY_RESTRICTED) и алерт бы не дошёл."""
    row = [InlineKeyboardButton(text="✍️ Ответить", callback_data=f"lmr:reply:{uid}")]
    if username and re.fullmatch(r"[A-Za-z0-9_]{4,32}", username):
        row.append(InlineKeyboardButton(text="💬 Открыть чат", url=f"https://t.me/{username}"))
    from bot.services.quick_replies import entry_button
    return InlineKeyboardMarkup(inline_keyboard=[row, [entry_button(uid)]])
_UID_URL_RE = re.compile(r"tg://user\?id=(\d+)")
reply_router = Router()


def _is_menu_tap(text: str) -> bool:
    t = text.strip()
    return any(t in all_variants(k) for k in _MENU_KEYS)


async def _recent_context(uid: int) -> str:
    """Что лид делал до этого сообщения (ШЕФ 23.11: отличать демо/реал/оплату). Последние 3 действия,
    без самого сообщения (оно пишется в журнал раньше алерта), от старых к новым."""
    import aiosqlite
    import time
    from bot.db.database import _db_file
    from bot.services.lead_tracker import human
    try:
        async with aiosqlite.connect(_db_file()) as db:
            async with db.execute("SELECT kind, action, ts FROM lead_actions WHERE tg_id = ? "
                                  "ORDER BY id DESC LIMIT 4", (uid,)) as cur:
                rows = list(await cur.fetchall())
    except aiosqlite.Error as exc:
        logger.warning("alert context failed tg=%s: %s", uid, exc)
        return ""
    rows = rows[1:][::-1]   # без текущего сообщения, старые → новые
    now = time.time()
    parts = [f"  ▫️ {html.escape(human(k, a))} · <i>{_ago(now - ts)}</i>" for k, a, ts in rows]
    return ("🕓 <b>До этого:</b>\n" + "\n".join(parts)) if parts else ""


def _ago(sec: float) -> str:
    s = int(sec)
    if s < 60:
        return f"{s}с назад"
    if s < 3600:
        return f"{s // 60}м назад"
    if s < 86400:
        return f"{s // 3600}ч назад"
    return f"{s // 86400}д назад"


def _flag(cc: str) -> str:
    cc = (cc or "").upper()
    if len(cc) == 2 and cc.isalpha():
        return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc)
    return "🌍"


async def _send(message: Message) -> None:
    uid = message.from_user.id
    if is_staff(uid):
        return
    text = message.text or ""
    if text:
        if text.startswith("/") or _is_menu_tap(text) or _CODE_RE.match(text) or _EMAIL_RE.match(text):
            return
    if not text and not any(getattr(message, a, None) for a in _KIND):
        return   # служебные (pinned, web_app_data и т.п.) — не сообщение лида
    lead = await get_lead(uid) or {}
    u = message.from_user
    name = html.escape(" ".join(x for x in (u.first_name, u.last_name) if x) or str(uid))
    uname = f" @{html.escape(u.username)}" if u.username else ""
    reg = "✅ зарегистрирован" if lead.get("access_token_enc") else "❌ не зарегистрирован"
    country = str(lead.get("country") or "")
    step = str(lead.get("funnel_step") or "—")
    from bot.services.lead_tracker import _STEP_NAME
    step_name = _STEP_NAME.get(step, "")
    # строка «Имя @ник · <uid>\n» нужна _target_uid как фолбэк — формат не ломать
    head = (f"💬 <b>Лид пишет боту</b>\n\n"
            f"👤 <a href=\"tg://user?id={uid}\">{name}</a>{uname} · <code>{uid}</code>\n"
            f"{_flag(country)} {html.escape(country or '—')} · язык {html.escape(str(lead.get('lang') or '—'))}\n"
            f"📍 Шаг <b>{html.escape(step)}</b>"
            f"{' — ' + html.escape(step_name) if step_name and step_name != step else ''}\n"
            f"{reg}")
    ctx = await _recent_context(uid)
    if ctx:
        head += f"\n\n{ctx}"
    bot = message.bot
    kind = next((label for attr, label in _KIND.items() if getattr(message, attr, None)), "неизвестный тип")
    cap = f"\n\n{html.escape(message.caption[:1500])}" if message.caption else ""
    if text:
        quote = "blockquote expandable" if len(text) > 400 or text.count("\n") > 8 else "blockquote"
        msg_html = f"<{quote}>{html.escape(text[:3500])}</blockquote>"
        body = f"{head}\n\n━━━━━━━━━━━━━━\n✉️ <b>СООБЩЕНИЕ ЛИДА:</b>\n{msg_html}"
        short = f"✉️ <b>{name}</b> · <i>шаг {html.escape(step)}</i>\n{msg_html}"
    else:
        body = f"{head}\n\n━━━━━━━━━━━━━━\n📎 <b>ЛИД ПРИСЛАЛ:</b> {kind}{cap}"
        short = f"📎 <b>{name}</b> прислал {kind} · <i>шаг {html.escape(step)}</i>"
    # инбокс-группа привязана → лид в своей теме, в личку не дублируем (ШЕФ 24.11: «каша в боте»).
    # Но если тема не доставилась (новый бот не в старой группе, группу удалили) — в личку, иначе
    # сообщение лида теряется молча (ШЕФ 09.12: «пишут в бота — я не вижу уведомления»).
    from bot.services import inbox
    if inbox.is_bound():
        try:
            ok = await inbox.deliver(message, name=" ".join(x for x in (u.first_name, u.last_name) if x) or str(uid),
                                     country=country, full_card=body, short_line=short, is_text=bool(text))
        except Exception:  # noqa: BLE001 — сбой инбокса не должен терять сообщение лида: ниже фолбэк в личку
            ok = False
        if ok:
            return
        logger.warning("inbox delivery failed lead=%s — falling back to admin DMs", uid)
    markup = reply_kb(uid, u.username)
    for chat in alert_targets():
        try:
            sent = await bot.send_message(chat, body, parse_mode="HTML", disable_web_page_preview=True,
                                          reply_markup=markup)
            _alert_uid[(chat, sent.message_id)] = uid
            if not text:
                cp = await bot.copy_message(chat, message.chat.id, message.message_id)
                _alert_uid[(chat, cp.message_id)] = uid
        except Exception as exc:  # noqa: BLE001 — один недоступный получатель не рвёт остальных
            logger.warning("lead alert to %s failed: %s", chat, exc)


def notify(message: Message) -> None:
    """Fire-and-forget: ничего не ждём и не пробрасываем."""
    async def _run() -> None:
        try:
            await _send(message)
        except Exception as exc:  # noqa: BLE001 — алерт не должен влиять на бота
            logger.warning("lead msg alert failed tg=%s: %s", message.from_user.id, exc)
    t = asyncio.create_task(_run())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def _target_uid(reply: Message) -> int | None:
    """Кому отвечать: из памяти алертов, иначе из ссылки tg://user?id= в шапке (переживает рестарт)."""
    uid = _alert_uid.get((reply.chat.id, reply.message_id))
    if uid:
        return uid
    for ent in reply.entities or []:
        if ent.user:   # tg://user?id= приходит как text_mention
            return ent.user.id
        m = _UID_URL_RE.search(ent.url or "")
        if m:
            return int(m.group(1))
    m = re.search(r"·\s*(\d{5,12})\s*\n", reply.text or "")   # «Имя @ник · 123456789» в шапке
    return int(m.group(1)) if m else None


@reply_router.callback_query(F.data.startswith("sup:"))
async def support_decision(cb: CallbackQuery) -> None:
    """ШЕФ одобряет/отклоняет саппорта по числовому id. Только админы."""
    if cb.from_user.id not in settings.admin_ids:
        await cb.answer()
        return
    _, verdict, raw = (cb.data or "").split(":", 2)
    uid = int(raw)
    _pending.discard(uid)
    if verdict == "ok":
        name = ""
        m = re.search(r"@(\w+)", cb.message.text or "")
        if m:
            name = m.group(1).lower()
        if name in settings.support_names:
            _support[uid] = name
            try:
                _SUPPORT_FILE.write_text(json.dumps({str(k): v for k, v in _support.items()}))
            except OSError as exc:
                logger.warning("support save failed: %s", exc)
            logger.info("support approved tg=%s @%s", uid, name)
            note = "✅ Одобрен"
        else:
            note = "Ник уже не в списке саппорта"
    else:
        note = "❌ Отклонён"
    await cb.answer(note)
    try:
        await cb.message.edit_text(f"{cb.message.text}\n\n{note}")
    except Exception:  # noqa: BLE001
        pass


@reply_router.callback_query(F.data.startswith("lmr:reply:"))
async def ask_reply(cb: CallbackQuery) -> None:
    """Кнопка «✍️ Ответить» под алертом → поле ввода сразу в режиме ответа (ForceReply).
    Что админ напишет — уходит лиду от имени бота через admin_reply_to_lead."""
    # только в личке получателя алерта и только тем, кому алерты положены
    if (not cb.message or cb.message.chat.type != "private" or cb.message.chat.id != cb.from_user.id
            or cb.from_user.id not in alert_targets()):
        await cb.answer()
        return
    raw = (cb.data or "").rsplit(":", 1)[-1]
    if not raw.isdigit():
        await cb.answer()
        return
    uid = int(raw)
    if _alert_uid.get((cb.message.chat.id, cb.message.message_id)) != uid:  # кнопка привязана к своему лиду
        await cb.answer("Откройте свежий алерт.")
        return
    lead = await get_lead(uid) or {}
    name = html.escape(str(lead.get("first_name") or "") or str(uid))
    await cb.answer()
    # tg://user?id= в тексте — _target_uid найдёт лида и после рестарта бота
    prompt = await cb.bot.send_message(
        cb.message.chat.id,
        f"✍️ Ответ лиду <a href=\"tg://user?id={uid}\">{name}</a> · <code>{uid}</code>\n"
        f"Напишите сообщение (текст, фото, голос) — бот отправит его лиду от своего имени.",
        parse_mode="HTML",
        reply_markup=ForceReply(input_field_placeholder="Сообщение лиду…"))
    _alert_uid[(prompt.chat.id, prompt.message_id)] = uid


@reply_router.message(F.chat.type == "private", F.reply_to_message)
async def admin_reply_to_lead(message: Message) -> None:
    """ШЕФ отвечает РЕПЛАЕМ на алерт «Лид пишет боту» → бот шлёт этот ответ лиду от своего имени
    (текст/фото/голос/что угодно). Не алерт и не от админа — пропускаем дальше по роутерам."""
    if not is_staff(message.from_user.id):
        raise SkipHandler
    uid = _target_uid(message.reply_to_message)
    if not uid:
        rp = message.reply_to_message
        logger.info("admin reply ignored: replied msg %s from_bot=%s text=%r caption=%r ents=%s",
                    rp.message_id, bool(rp.from_user and rp.from_user.is_bot), (rp.text or "")[:120],
                    (rp.caption or "")[:60], [e.type for e in (rp.entities or [])])
        raise SkipHandler
    try:
        await message.bot.copy_message(uid, message.chat.id, message.message_id)
        logger.info("admin reply delivered to lead tg=%s", uid)
        await message.react([ReactionTypeEmoji(emoji="👍")])
    except Exception as exc:  # noqa: BLE001
        logger.warning("admin reply to lead failed uid=%s: %s", uid, exc)
        await message.reply(f"Не доставилось лиду {uid}: {html.escape(str(exc))[:200]}")
