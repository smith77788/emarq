"""Инбокс саппорта (ШЕФ 24.11): приватная группа-форум, у каждого лида своя тема.

- Лид пишет боту → сообщение падает в ЕГО тему (первое — с полной шапкой-карточкой).
- Кто-то из группы пишет в теме лида → бот шлёт это лиду от своего имени (copy_message),
  точечно, как ответ реплаем на алерт. Доступ = членство в группе.
- Привязка: ШЕФ (admin_ids[0]) пишет любое сообщение в группе-форуме, где бот админ.
  Хранится в var/inbox.json: {"chat_id": ..., "topics": {"<lead_id>": <thread_id>}}.
Пока инбокс не привязан — работают старые алерты в личку (lead_msg_alert)."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
                           ReactionTypeEmoji)

from bot.config import settings
from bot.services import translate

logger = logging.getLogger(__name__)

_FILE = Path(__file__).resolve().parents[2] / "var" / "inbox.json"
_locks: dict[int, asyncio.Lock] = {}
router = Router()


def _load() -> dict:
    try:
        raw = json.loads(_FILE.read_text())
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


_state: dict = _load()
_topics: dict[int, int] = {int(k): int(v) for k, v in (_state.get("topics") or {}).items()}
_by_thread: dict[int, int] = {v: k for k, v in _topics.items()}


def chat_id() -> int:
    return int(_state.get("chat_id") or 0)


def is_bound() -> bool:
    return bool(chat_id())


def _save() -> None:
    _state["topics"] = {str(k): v for k, v in _topics.items()}
    _state["closed"] = sorted(_closed)
    _state["lang"] = {str(k): v for k, v in _lang.items()}
    _state["recent"] = {str(k): v for k, v in _recent.items()}
    tmp = _FILE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(_state, ensure_ascii=False))
        tmp.replace(_FILE)
    except OSError as exc:
        logger.warning("inbox save failed: %s", exc)


def _topic_name(uid: int, name: str, country: str) -> str:
    return f"{name or 'Лид'} · {country or '—'} · {uid}"[:128]


async def _ensure_topic(bot: Bot, uid: int, name: str, country: str) -> tuple[int, bool]:
    """(thread_id, создана_сейчас)."""
    tid = _topics.get(uid)
    if tid:
        return tid, False
    topic = await bot.create_forum_topic(chat_id(), _topic_name(uid, name, country))
    tid = topic.message_thread_id
    _topics[uid] = tid
    _by_thread[tid] = uid
    _save()
    logger.info("inbox topic created lead=%s thread=%s", uid, tid)
    return tid, True


def _drop_topic(uid: int) -> None:
    tid = _topics.pop(uid, None)
    _closed.discard(uid)
    (_state.get("ctl") or {}).pop(str(uid), None)
    if tid:
        _by_thread.pop(tid, None)
    _save()


# ── язык лида (по его последнему сообщению; иначе язык интерфейса бота) ──
_lang: dict[int, str] = {int(k): str(v) for k, v in (_state.get("lang") or {}).items()
                         if v not in ("und", "zxx", "mul")}
# последние сообщения лида — переводчик подстраивается под его вариант языка/тон
_recent: dict[int, list[str]] = {int(k): list(v) for k, v in (_state.get("recent") or {}).items()}


async def _lead_lang(uid: int) -> str:
    if uid in _lang:
        return _lang[uid]
    from bot.db.database import get_lead
    lead = await get_lead(uid) or {}
    return str(lead.get("lang") or "").split("-")[0].lower()


# ── закрытие/удаление тем (ШЕФ 24.11: «зачем нам миллион незакрытых пустых тем») ──
_closed: set[int] = {int(x) for x in (_state.get("closed") or [])}


def kb(uid: int) -> InlineKeyboardMarkup:
    """Одна закреплённая кнопка в теме (ШЕФ 24.11: «просто закреплённая кнопка Закрыть тему»)."""
    from bot.services.quick_replies import entry_button
    return InlineKeyboardMarkup(inline_keyboard=[
        [entry_button(uid)],
        [InlineKeyboardButton(text="📊 Торговля сейчас", callback_data=f"ibx:trade:{uid}")],
        [InlineKeyboardButton(text="✅ Закрыть тему", callback_data=f"ibx:close:{uid}")],
        [InlineKeyboardButton(text="🚫 Спам — забанить", callback_data=f"ibx:ban:{uid}")]])


async def post_trade_now(bot: Bot, uid: int, tid: int) -> None:
    """Кнопка/команда «Торговля сейчас» (ШЕФ 26.11: тема с FB открылась на старте — статус
    торговли нужен по запросу): свежий добор сделок → карточка в тему + обновить закреп."""
    _trade_synced.pop(uid, None)          # без троттлинга — нужен статус на этот момент
    tcard, _ = await trade_info(uid)
    if not tcard:
        tcard = "📊 Не удалось получить торговлю — попробуйте через минуту"
    await _send_retry(bot, tid, tcard)
    await refresh_control(bot, uid, tcard)


async def upgrade_control_kb(bot: Bot) -> None:
    """На старте: старым закрепам — новая клавиатура (кнопка «Торговля сейчас»)."""
    from aiogram.exceptions import TelegramRetryAfter
    await asyncio.sleep(20)
    if not is_bound():
        return
    done_key = "kb_v3"   # v3: кнопка «⚡ Быстрый ответ» (09.12)
    done = set((_state.get(done_key) or []))
    for uid_s, mid in list((_state.get("ctl") or {}).items()):
        if uid_s in done:
            continue
        for _ in range(3):
            try:
                await bot.edit_message_reply_markup(chat_id=chat_id(), message_id=int(mid), reply_markup=kb(int(uid_s)))
                break
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
            except Exception as exc:  # noqa: BLE001 — удалённое/не изменилось
                logger.info("inbox kb upgrade lead=%s: %s", uid_s, exc)
                break
        done.add(uid_s)
        await asyncio.sleep(1.5)
    _state[done_key] = sorted(done)
    _save()
    logger.info("inbox control kb upgraded: %s", len(done))


async def ensure_control(bot: Bot, uid: int, tid: int) -> None:
    """В каждой теме один раз — закреплённое сообщение с кнопкой «Закрыть тему»."""
    ctl = _state.setdefault("ctl", {})
    if str(uid) in ctl:
        return
    m = await bot.send_message(chat_id(), _CTL_TAIL,
                               message_thread_id=tid, reply_markup=kb(uid),
                               disable_notification=True)
    ctl[str(uid)] = m.message_id
    _save()
    try:
        await bot.pin_chat_message(chat_id(), m.message_id, disable_notification=True)
    except Exception as exc:  # noqa: BLE001 — без пина кнопка всё равно работает
        logger.warning("inbox pin lead=%s failed: %s", uid, exc)


# ── торговля лида в теме (ШЕФ 26.11: «в теме указывать торговлю демо/реал, вин рейт») ──
_trade_synced: dict[int, float] = {}
_ctl_text: dict[int, str] = {}
_CTL_TAIL = "📌 Разобрались с лидом — закройте тему"


async def trade_info(uid: int) -> tuple[str, str]:
    """(блок для карточки, короткая строка) — со свежим добором сделок лида (не чаще раза в 3 мин)."""
    import time
    from bot.services import trade_sync
    try:
        if time.time() - _trade_synced.get(uid, 0) > 180:
            _trade_synced[uid] = time.time()
            await trade_sync.sync_lead(uid)
        st = await trade_sync.lead_stats(uid)
        return trade_sync.card_lines(st), trade_sync.short_tag(st)
    except Exception as exc:  # noqa: BLE001 — статистика не ломает доставку
        logger.info("inbox trade_info lead=%s: %s", uid, exc)
        return "", ""


async def refresh_control(bot: Bot, uid: int, card: str) -> None:
    """Закреп темы = живая карточка торговли + кнопка «Закрыть тему». Правим только если изменилась."""
    mid = (_state.get("ctl") or {}).get(str(uid))
    if not mid or not card:
        return
    text = f"{card}\n\n{_CTL_TAIL}"
    if _ctl_text.get(uid) == text:
        return
    try:
        await bot.edit_message_text(text, chat_id=chat_id(), message_id=int(mid), parse_mode="HTML",
                                    reply_markup=kb(uid), disable_web_page_preview=True)
        _ctl_text[uid] = text
    except TelegramBadRequest as exc:
        if "not modified" in str(exc).lower():
            _ctl_text[uid] = text
        else:
            logger.info("inbox ctl edit lead=%s: %s", uid, exc)
    except Exception as exc:  # noqa: BLE001
        logger.info("inbox ctl edit lead=%s: %s", uid, exc)


async def _lead_title(uid: int) -> str:
    from bot.db.database import get_lead
    lead = await get_lead(uid) or {}
    return _topic_name(uid, str(lead.get("first_name") or ""), str(lead.get("country") or ""))


async def _reopen_if_closed(bot: Bot, uid: int, tid: int) -> None:
    """Лид написал в закрытую тему → открываем и снимаем ✅ с названия."""
    if uid not in _closed:
        return
    _closed.discard(uid)
    _save()
    try:
        await bot.reopen_forum_topic(chat_id(), tid)
    except Exception as exc:  # noqa: BLE001 — уже открыта и т.п.
        logger.info("inbox reopen lead=%s: %s", uid, exc)
    try:
        await bot.edit_forum_topic(chat_id(), tid, name=await _lead_title(uid))
    except Exception as exc:  # noqa: BLE001
        logger.info("inbox rename lead=%s: %s", uid, exc)


async def backfill_controls(bot: Bot) -> None:
    """На старте: темам без закреплённой кнопки — поставить (старые темы до этой фичи)."""
    from aiogram.exceptions import TelegramRetryAfter
    await asyncio.sleep(5)
    if not is_bound():
        return
    for uid, tid in list(_topics.items()):
        if str(uid) in (_state.get("ctl") or {}):
            continue
        async with _locks.setdefault(uid, asyncio.Lock()):
            for _ in range(3):
                try:
                    await ensure_control(bot, uid, tid)
                    break
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 1)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("inbox backfill control lead=%s: %s", uid, exc)
                    break
        await asyncio.sleep(1.5)
    logger.info("inbox controls backfilled: %s topics", len(_state.get("ctl") or {}))


@router.callback_query(F.data.startswith("ibx:"))
async def on_topic_button(cb: CallbackQuery) -> None:
    if not cb.message or cb.message.chat.id != chat_id():
        await cb.answer()
        return
    _, action, raw = (cb.data or "").split(":", 2)
    uid = int(raw)
    if action in ("ban", "unban"):   # антиспам (ШЕФ 27.11)
        from bot.services import antispam
        if action == "unban":
            ok = await antispam.unban(uid)
            await cb.answer("Разбанен" if ok else "Уже не в бане")
            try:
                await cb.message.edit_reply_markup(reply_markup=None)
                await cb.message.reply(f"↩️ <code>{uid}</code> разбанен ({html.escape(cb.from_user.full_name)})")
            except Exception:  # noqa: BLE001
                pass
            return
        ok = await antispam.ban(uid, "manual", cb.from_user.id)
        await cb.answer("Забанен: бот его игнорит, пуши не шлёт" if ok else "Уже в бане", show_alert=True)
        if ok:
            await antispam.notify(cb.bot, f"🚫 <b>Бан вручную</b> ({html.escape(cb.from_user.full_name)})\n"
                                          f"{await antispam._lead_line(uid)}", uid)
            tid = _topics.get(uid)
            if tid:
                try:
                    await cb.bot.delete_forum_topic(chat_id(), tid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("inbox ban: delete topic lead=%s failed: %s", uid, exc)
                _drop_topic(uid)
        return
    tid = _topics.get(uid)
    if not tid:
        await cb.answer("Тема уже удалена")
        return
    bot = cb.bot
    if action == "trade":
        await cb.answer("Обновляю торговлю…")
        try:
            await post_trade_now(bot, uid, tid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("inbox trade-now lead=%s failed: %s", uid, exc)
        return
    if action == "close":   # ШЕФ 24.11: «закрыл — и ничего не удалилось» → закрыть = удалить тему
        action = "del"
    if action == "close_keep":
        try:
            await bot.edit_forum_topic(chat_id(), tid, name=f"✅ {await _lead_title(uid)}"[:128])
        except Exception as exc:  # noqa: BLE001 — название не поменялось — не критично
            logger.info("inbox close rename lead=%s: %s", uid, exc)
        try:
            await bot.close_forum_topic(chat_id(), tid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("inbox close lead=%s failed: %s", uid, exc)
            await cb.answer("Не вышло закрыть", show_alert=True)
            return
        _closed.add(uid)
        _save()
        logger.info("inbox topic closed lead=%s by %s", uid, cb.from_user.id)
        await cb.answer("Тема закрыта. Напишет лид — откроется сама")
    elif action == "del":
        try:
            await bot.delete_forum_topic(chat_id(), tid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("inbox delete lead=%s failed: %s", uid, exc)
            await cb.answer("Не вышло удалить", show_alert=True)
            return
        _drop_topic(uid)
        logger.info("inbox topic deleted lead=%s by %s", uid, cb.from_user.id)
        await cb.answer("Тема удалена. Напишет лид — создастся новая")
    else:
        await cb.answer()


_STT = Path(__file__).resolve().parents[2] / "scripts" / "transcribe_voice.py"
_stt_sem = asyncio.Semaphore(1)   # whisper на CPU ~1.5 ГБ RAM — по одному


async def _transcribe(bot: Bot, file_id: str, lang_hint: str) -> str:
    """Голос лида → текст локальным Whisper (без API). Пусто при любом сбое — алерт уйдёт без расшифровки."""
    import tempfile
    try:
        async with _stt_sem:
            with tempfile.TemporaryDirectory(prefix="mint_voice_") as d:
                path = Path(d) / "voice.ogg"
                await bot.download(file_id, destination=path)
                proc = await asyncio.create_subprocess_exec(
                    "/usr/bin/python3", "-P", str(_STT), str(path), "--lang", lang_hint or "",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                try:
                    out, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
                except asyncio.TimeoutError:
                    proc.kill()
                    logger.warning("voice stt timeout")
                    return ""
        line = out.decode().strip().splitlines()[-1] if out else ""
        text = str(json.loads(line).get("text") or "").strip() if line else ""
        logger.info("voice stt ok hint=%s chars=%s", lang_hint, len(text))
        return text
    except Exception as exc:  # noqa: BLE001 — расшифровка не должна ломать инбокс
        logger.warning("voice stt failed: %s", exc)
        return ""


async def deliver(message: Message, *, name: str, country: str, full_card: str, short_line: str,
                  is_text: bool) -> bool:
    """Положить сообщение лида в его тему. full_card — шапка+сообщение (для новой темы),
    short_line — компактная строка для следующих сообщений. False → не вышло (пусть шлёт в личку)."""
    if not is_bound():
        return False
    uid = message.from_user.id
    bot = message.bot
    lock = _locks.setdefault(uid, asyncio.Lock())
    from aiogram.exceptions import TelegramRetryAfter
    async with lock:   # под локом: перевод ~8с, порядок сообщений лида сохраняется
        src = message.text or message.caption or ""
        voice = message.voice or message.audio or message.video_note
        if voice and not src.strip():   # ШЕФ 26.11: голосовые лидов расшифровываем, язык — по лиду
            heard = await _transcribe(bot, voice.file_id, await _lead_lang(uid))
            if heard:
                src = heard
                add = f"\n🎤 <b>Расшифровка:</b>\n<blockquote>{html.escape(heard[:3000])}</blockquote>"
                full_card += add
                short_line += add
        if src.strip():
            tr = await translate.to_russian(src)
            _recent.setdefault(uid, []).append(src[:300])
            del _recent[uid][:-4]
            if tr and tr["lang"] not in ("und", "zxx", "mul"):   # «ок»/эмодзи — язык не меняем
                _lang[uid] = tr["lang"]
            _save()
            if tr:
                if not translate.is_native(tr["lang"]) and tr.get("ru"):
                    add = (f"\n🌐 <b>{html.escape(str(tr.get('lang_ru') or tr['lang']).lower())}</b> → перевод:\n"
                           f"<blockquote>{html.escape(str(tr['ru'])[:3000])}</blockquote>")
                    full_card += add
                    short_line += add
        tcard, ttag = await trade_info(uid)
        # ШЕФ 26.11: «хрен пойми где смс» → сообщение лида всегда В КОНЦЕ; торговля — одной строкой
        # над ним, полная карточка торговли живёт в закрепе темы.
        if ttag:
            for mark in ("\n\n━━━━", "\n\n✉️ <b>Сообщение", "\n\n📎 <b>Прислал"):
                if mark in full_card:
                    i = full_card.index(mark)
                    full_card = f"{full_card[:i]}\n\n{ttag}{full_card[i:]}"
                    break
            else:
                full_card = f"{ttag}\n\n{full_card}"
            # ШЕФ 26.11: торговля ОДИН раз — в новой теме (full_card) или когда закрытая тема
            # снова открылась; в обычных следующих сообщениях её нет (живёт в закрепе).
            if uid in _closed:
                head, sep, rest = short_line.partition("\n")
                short_line = f"{head}\n{ttag}{sep}{rest}"
        for attempt in (1, 2, 3, 4):
            try:
                tid, fresh = await _ensure_topic(bot, uid, name, country)
                await _reopen_if_closed(bot, uid, tid)
                await ensure_control(bot, uid, tid)
                await refresh_control(bot, uid, tcard)
                await bot.send_message(chat_id(), full_card if fresh else short_line,
                                       message_thread_id=tid, parse_mode="HTML",
                                       disable_web_page_preview=True)
                if not is_text:
                    await bot.copy_message(chat_id(), message.chat.id, message.message_id,
                                           message_thread_id=tid)
                return True
            except TelegramRetryAfter as exc:   # флуд-контроль Telegram — ждём, а не теряем сообщение
                logger.info("inbox flood wait %ss lead=%s", exc.retry_after, uid)
                await asyncio.sleep(exc.retry_after + 1)
                continue
            except TelegramBadRequest as exc:
                # тему удалили/закрыли руками → заводим новую и повторяем один раз
                if attempt == 1 and "thread" in str(exc).lower():
                    logger.info("inbox topic lost lead=%s: %s — recreating", uid, exc)
                    _drop_topic(uid)
                    continue
                logger.warning("inbox deliver failed lead=%s: %s", uid, exc)
                return False
            except Exception as exc:  # noqa: BLE001 — инбокс не ломает бота
                logger.warning("inbox deliver failed lead=%s: %s", uid, exc)
                return False
    return False


# ── привязка группы ──────────────────────────────────────────────────────────
def _is_owner(message: Message) -> bool:
    return bool(message.from_user and settings.admin_ids and message.from_user.id == settings.admin_ids[0])


@router.message(F.chat.type == "supergroup", F.chat.is_forum)
async def on_group_message(message: Message) -> None:
    cid = message.chat.id
    if not is_bound() or cid != chat_id():
        if (not is_bound() and message.from_user and settings.admin_ids
                and message.from_user.id == settings.admin_ids[0]):
            _state["chat_id"] = cid
            _save()
            logger.info("inbox bound to chat %s (%s)", cid, message.chat.title)
            await message.reply("✅ Инбокс подключён. Каждый лид, который напишет боту, получит здесь "
                                "свою тему. Пишите в теме лида — бот отправит это лиду.")
            return
        raise SkipHandler   # чужие группы — не наше
    if (message.text or "").strip().lower().startswith("/import") and not message.is_topic_message \
            and message.from_user and message.from_user.id in settings.admin_ids:
        await _import_history(message)
        return
    if message.is_topic_message and re.match(r"^/(trade|торговля)(@\w+)?\s*$", (message.text or "").strip(), re.I):
        uid = _by_thread.get(message.message_thread_id or 0)
        if uid:
            await post_trade_now(message.bot, uid, message.message_thread_id)
            return
    if re.match(r"^/lead(@\w+)?(\s|$)", (message.text or "").strip(), re.I):
        await _open_lead(message)
        return
    if _is_del_cmd(message):
        await _delete_for_lead(message)
        return
    await _staff_reply(message)


# ── написать лиду первым (ШЕФ 26.11) ──
# /lead <tg_id> в любом месте группы → у лида появляется тема с карточкой; пишешь в тему → уходит лиду.
async def _open_lead(message: Message) -> None:
    from bot.db.database import get_lead

    u = message.from_user
    if not u or u.is_bot:
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.reply("Формат: /lead 123456789 (tg id лида)")
        return
    uid = int(parts[1])
    if not await get_lead(uid):
        await message.reply(f"Лида {uid} нет в базе MINT.")
        return
    try:
        tid, fresh = await open_topic(message.bot, uid, "✍️ <b>Тема открыта вручную</b> — пишите сюда, бот отправит лиду")
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbox /lead %s failed: %s", uid, exc)
        await message.reply(f"Не вышло открыть тему: {html.escape(str(exc))[:200]}")
        return
    logger.info("inbox /lead opened lead=%s thread=%s fresh=%s by %s", uid, tid, fresh, u.id)
    link = f"https://t.me/c/{str(chat_id())[4:]}/{tid}"
    await message.reply(f"{'Тема создана' if fresh else 'Тема уже была'}: {link}")


def open_topic_bg(bot: Bot, uid: int, title: str) -> None:
    """Fire-and-forget: открыть лиду тему с карточкой (сбой не трогает вызывающий хендлер)."""
    async def _run() -> None:
        try:
            tid, fresh = await open_topic(bot, uid, title)
            logger.info("inbox auto-topic lead=%s thread=%s fresh=%s", uid, tid, fresh)
        except Exception as exc:  # noqa: BLE001
            logger.warning("inbox auto-topic lead=%s failed: %s", uid, exc)
    t = asyncio.create_task(_run())
    _bg.add(t)
    t.add_done_callback(_bg.discard)


_bg: set[asyncio.Task] = set()


async def open_topic(bot: Bot, uid: int, title: str) -> tuple[int, bool]:
    """Тема лида + карточка (страна, язык, режим, шаг, рега, депы, последнее действие).
    Если тема уже есть — переоткрыть при необходимости и положить карточку туда же."""
    import time

    import aiosqlite

    from bot.db.database import _db_file, get_lead
    from bot.services.lead_msg_alert import _flag
    from bot.services.lead_tracker import _STEP_NAME

    if not is_bound():
        raise RuntimeError("инбокс не привязан")
    lead = await get_lead(uid) or {}
    name = str(lead.get("first_name") or "")
    country = str(lead.get("country") or "")
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT event, COUNT(*), COALESCE(SUM(usd),0) FROM postbacks "
                              "WHERE tg_id=? AND event IN ('ftd','redeposit') GROUP BY event", (uid,)) as cur:
            deps = {e: (n, s) for e, n, s in await cur.fetchall()}
        async with db.execute("SELECT kind, action, ts FROM lead_actions WHERE tg_id=? "
                              "ORDER BY id DESC LIMIT 1", (uid,)) as cur:
            last = await cur.fetchone()
    n_dep = sum(n for n, _ in deps.values())
    usd = sum(s for _, s in deps.values())
    dep_line = f"💰 Депозитов {n_dep} на ${usd:,.2f}" if n_dep else "💰 Депозитов нет"
    if last:
        from bot.services.lead_tracker import human
        ago = int((time.time() - last[2]) // 3600)
        last_line = f"🕓 Последнее действие: {html.escape(human(last[0], last[1]))} · {ago}ч назад"
    else:
        last_line = "🕓 Действий в журнале нет (журнал с 22.11)"
    step = str(lead.get("funnel_step") or "—")
    sn = _STEP_NAME.get(step, "")
    reg = "✅ зарегистрирован" if lead.get("access_token_enc") else "❌ не зарегистрирован"
    card = (f"{title}\n\n"
            f"👤 <a href=\"tg://user?id={uid}\">{html.escape(name or 'Лид')}</a> · <code>{uid}</code>\n"
            f"{_flag(country)} {html.escape(country or '—')} · язык {html.escape(str(lead.get('lang') or '—'))}"
            f" · режим {html.escape(str(lead.get('mode') or '—'))}\n"
            f"📍 Шаг <b>{html.escape(step)}</b>{' — ' + html.escape(sn) if sn and sn != step else ''}\n"
            f"{reg}\n{dep_line}\n{last_line}")
    tcard, _ = await trade_info(uid)
    if tcard:
        card += f"\n\n{tcard}"
    async with _locks.setdefault(uid, asyncio.Lock()):
        tid, fresh = await _ensure_topic(bot, uid, name, country)
        await _reopen_if_closed(bot, uid, tid)
        await ensure_control(bot, uid, tid)
        await refresh_control(bot, uid, tcard)
        await _send_retry(bot, tid, card)
    return tid, fresh


# ── удаление у лида (ШЕФ 25.11) ──
# Telegram НЕ сообщает ботам об удалении сообщений в группе — поэтому «удалить в теме» само по себе
# до лида не доходит. Механика: ответить реплаем /del (или «-») на своё сообщение в теме → бот удаляет
# его у лида и подчищает тему. Связка «сообщение в теме → сообщение у лида» — var/inbox_sent.json.
# Лимит Telegram: бот может удалить своё сообщение в личке только в течение 48 ч.
_SENT_FILE = _FILE.with_name("inbox_sent.json")
_SENT_TTL = 48 * 3600


def _load_sent() -> dict[str, list]:
    try:
        raw = json.loads(_SENT_FILE.read_text())
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


_sent: dict[str, list] = _load_sent()   # "<group_msg_id>" → [lead_uid, lead_msg_id, echo_id|0, ts, group_msg_id]


def _remember_sent(group_mid: int, uid: int, lead_mid: int, echo_mid: int = 0) -> None:
    import time
    now = int(time.time())
    for k in [k for k, v in _sent.items() if now - int(v[3]) > _SENT_TTL]:
        _sent.pop(k, None)
    rec = [uid, lead_mid, echo_mid, now, group_mid]
    _sent[str(group_mid)] = rec
    if echo_mid:
        _sent[str(echo_mid)] = rec   # реплай /del на «🌐 Ушло лиду» тоже работает
    _save_sent()


def _back(tr: dict) -> str:
    """Обратный перевод того, что реально ушло лиду — команда видит смысл по-русски."""
    rb = str(tr.get("ru_back") or "").strip()
    return f"\n↩️ <b>по-русски:</b>\n<blockquote>{html.escape(rb[:1500])}</blockquote>" if rb else ""


def _is_del_cmd(message: Message) -> bool:
    t = (message.text or "").strip().lower()
    return bool(message.reply_to_message and (t == "-" or t == "/del" or t.startswith("/del@")))


async def _delete_for_lead(message: Message) -> None:
    import time
    bot = message.bot
    src = message.reply_to_message
    key = str(src.message_id)
    rec = _sent.get(key)
    if not rec:
        await message.reply("⚠️ Это сообщение не уходило лиду через бота (или ему больше 48 ч) — "
                            "удалять у лида нечего. Делай /del реплаем на сообщение, которое ушло лиду.")
        return
    uid, lead_mid, echo_mid, ts = int(rec[0]), int(rec[1]), int(rec[2]), int(rec[3])
    if time.time() - ts > _SENT_TTL:
        await message.reply("⚠️ Прошло больше 48 ч — Telegram не даёт боту удалить это у лида.")
        return
    try:
        await bot.delete_message(uid, lead_mid)
    except TelegramBadRequest as exc:
        err = str(exc).lower()
        if "not found" not in err:   # «not found» = у лида уже нет → считаем удалённым
            await message.reply(f"❌ У лида не удалилось: {html.escape(str(exc))[:200]}")
            return
    except Exception as exc:  # noqa: BLE001
        await message.reply(f"❌ У лида не удалилось: {html.escape(str(exc))[:200]}")
        return
    for k in [k for k, v in _sent.items() if v is rec or (int(v[0]) == uid and int(v[1]) == lead_mid)]:
        _sent.pop(k, None)
    _save_sent()
    logger.info("inbox msg deleted at lead=%s mid=%s by %s", uid, lead_mid,
                message.from_user.id if message.from_user else "?")
    # подчистить тему: исходник, эхо перевода, саму команду
    orig_mid = int(rec[4]) if len(rec) > 4 else int(key)
    left = []
    for mid in {m for m in (orig_mid, echo_mid, message.message_id) if m}:
        try:
            await bot.delete_message(chat_id(), mid)
        except Exception:  # noqa: BLE001 — у бота нет права удалять чужие сообщения
            left.append(mid)
    if left:
        await message.reply("🗑 У лида удалено. В теме сообщение осталось — дай боту право "
                            "«Удаление сообщений» в админке группы, тогда будет чистить и тут.")


def _save_sent() -> None:
    tmp = _SENT_FILE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(_sent))
        tmp.replace(_SENT_FILE)
    except OSError as exc:
        logger.warning("inbox sent-map save failed: %s", exc)


_MEDIA_RU = {"PHOTO": "📷 фото", "VOICE": "🎤 голосовое", "VIDEO": "🎬 видео", "VIDEO_NOTE": "⭕ кружок",
             "STICKER": "🙂 стикер", "DOCUMENT": "📎 файл", "AUDIO": "🎵 аудио", "ANIMATION": "🎞 гифка"}


async def _import_history(message: Message) -> None:
    """/import в General: всё, что лиды писали боту (из журнала lead_actions), раскладывается по
    темам — чтобы закрыть хвосты до подключения инбокса. Журнал хранит текст обезличенным
    (цифры ≥4 → [digits], e-mail → [email], до 200 символов), медиа — только тип, без файла."""
    import re
    import time
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import aiosqlite

    from bot.db.database import _db_file, get_lead
    from bot.services.lead_msg_alert import _flag, _is_menu_tap, _support_ids_live
    from bot.services.lead_tracker import _STEP_NAME

    staff = set(settings.admin_ids) | set(_support_ids_live())
    async with aiosqlite.connect(_db_file()) as db:
        async with db.execute("SELECT tg_id, action, ts, detail FROM lead_actions WHERE kind = 'msg' "
                              "AND action NOT IN ('code', 'email') AND action NOT LIKE '%PINNED%' "
                              "ORDER BY ts") as cur:
            rows = list(await cur.fetchall())
    per: dict[int, list[tuple[float, str]]] = {}
    for uid, action, ts, detail in rows:
        if uid in staff:
            continue
        if action == "text":
            t = (detail or "").strip()
            # пусто (до логирования текста), нижнее меню, ответы-суммы на вопрос бота
            if (not t or _is_menu_tap(t) or t.startswith("/")
                    or re.fullmatch(r"[\d\s.,$]*", t.replace("[digits]", ""))):
                continue
            line = f"<blockquote>{html.escape(t)}</blockquote>"
        else:
            kind = _MEDIA_RU.get(action.split(".")[-1], action)
            line = f"<i>прислал {kind} (файл не сохранился)</i>"
        per.setdefault(uid, []).append((ts, line))
    order = sorted(per, key=lambda u: per[u][-1][0])   # свежие — последними → окажутся сверху
    await message.reply(f"⏳ Импортирую переписку {len(order)} лидов…")
    done = 0
    for uid in order:
        lead = await get_lead(uid) or {}
        name = str(lead.get("first_name") or "")
        country = str(lead.get("country") or "")
        step = str(lead.get("funnel_step") or "—")
        sn = _STEP_NAME.get(step, "")
        reg = "✅ зарегистрирован" if lead.get("access_token_enc") else "❌ не зарегистрирован"
        head = (f"📜 <b>Переписка до подключения инбокса</b>\n\n"
                f"👤 <a href=\"tg://user?id={uid}\">{html.escape(name or 'Лид')}</a> · <code>{uid}</code>\n"
                f"{_flag(country)} {html.escape(country or '—')} · язык {html.escape(str(lead.get('lang') or '—'))}\n"
                f"📍 Шаг <b>{html.escape(step)}</b>{' — ' + html.escape(sn) if sn and sn != step else ''}\n"
                f"{reg}")
        chunks, cur_txt = [], head + "\n"
        for ts, line in per[uid]:
            stamp = datetime.fromtimestamp(ts, ZoneInfo("Europe/Kyiv")).strftime("%d.%m %H:%M")
            piece = f"\n🕓 <i>{stamp}</i>\n{line}"
            if len(cur_txt) + len(piece) > 3800:
                chunks.append(cur_txt)
                cur_txt = ""
            cur_txt += piece
        chunks.append(cur_txt)
        from aiogram.exceptions import TelegramRetryAfter
        async with _locks.setdefault(uid, asyncio.Lock()):
            for _ in range(3):
                try:
                    tid, _fresh = await _ensure_topic(message.bot, uid, name, country)
                    await ensure_control(message.bot, uid, tid)
                    for ch in chunks:
                        await _send_retry(message.bot, tid, ch)
                    done += 1
                    break
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 1)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("inbox import lead=%s failed: %s", uid, exc)
                    break
        await asyncio.sleep(1.0)   # лимиты Telegram на создание тем/сообщения в группе
    await message.reply(f"✅ Импорт готов: {done} из {len(order)} лидов разложены по темам.")
    logger.info("inbox import done %s/%s at %s", done, len(order), int(time.time()))


async def _send_retry(bot: Bot, tid: int, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    from aiogram.exceptions import TelegramRetryAfter
    for _ in range(3):
        try:
            await bot.send_message(chat_id(), text, message_thread_id=tid, parse_mode="HTML",
                                   disable_web_page_preview=True, reply_markup=markup)
            return
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 1)
    raise RuntimeError("send failed after retries")


async def _staff_reply(message: Message) -> None:
    """Сообщение участника группы в теме лида → лиду."""
    u = message.from_user
    # админ с «анонимностью» пишет от имени группы: from_user = GroupAnonymousBot, sender_chat = группа
    anon_admin = bool(message.sender_chat and message.sender_chat.id == message.chat.id)
    if not u or (u.is_bot and not anon_admin) or message.forum_topic_created or message.forum_topic_edited \
            or message.forum_topic_closed or message.forum_topic_reopened or message.new_chat_members \
            or message.left_chat_member or message.pinned_message:
        return
    tid = message.message_thread_id if message.is_topic_message else None
    uid = _by_thread.get(tid) if tid else None
    if not uid:
        return   # General / не тема лида — просто чат команды
    try:
        text = message.text or ""
        caption = message.caption or ""
        lang = await _lead_lang(uid)
        foreign = bool(lang and not translate.is_native(lang))
        echo = None
        if not text and caption.startswith("!"):
            # медиа с подписью «!…» — как есть, без перевода
            sent = await message.bot.copy_message(uid, message.chat.id, message.message_id,
                                                  caption=caption[1:].lstrip(), caption_entities=None)
        elif not text and caption and foreign:
            # медиа с подписью → подпись переводим на язык лида
            tr = await translate.to_lead(caption, lang, _recent.get(uid))
            if not tr:
                await message.reply("⚠️ Перевод подписи не удался — лиду НЕ отправлено. Повтори, или начни "
                                    "подпись с ! чтобы отправить как есть.")
                return
            sent = await message.bot.copy_message(uid, message.chat.id, message.message_id,
                                                  caption=tr["text"][:1024], caption_entities=None)
            if str(tr.get("src", "")).lower() in ("ru", "uk"):
                echo = await message.reply(f"🌐 Подпись ушла лиду ({html.escape(lang)}):\n"
                                    f"<blockquote>{html.escape(tr['text'][:1000])}</blockquote>"
                                    f"{_back(tr)}",
                                    parse_mode="HTML")
        elif text.startswith("!"):
            # «!» в начале — отправить как есть, без перевода
            sent = await message.bot.send_message(uid, text[1:].lstrip(), entities=None)
        elif text and lang and not translate.is_native(lang):
            tr = await translate.to_lead(text, lang, _recent.get(uid))
            if not tr:
                await message.reply("⚠️ Перевод не удался — лиду НЕ отправлено. Повтори, или начни "
                                    "сообщение с ! чтобы отправить как есть.")
                return
            sent = await message.bot.send_message(uid, tr["text"])
            if str(tr.get("src", "")).lower() in ("ru", "uk"):   # показать команде, что реально ушло
                echo = await message.reply(f"🌐 Ушло лиду ({html.escape(lang)}):\n"
                                    f"<blockquote>{html.escape(tr['text'][:3500])}</blockquote>"
                                    f"{_back(tr)}",
                                    parse_mode="HTML")
        else:
            sent = await message.bot.copy_message(uid, message.chat.id, message.message_id)
        _remember_sent(message.message_id, uid, sent.message_id, echo.message_id if echo else 0)
        logger.info("inbox reply by %s delivered to lead tg=%s lang=%s", u.id, uid, lang)
        await message.react([ReactionTypeEmoji(emoji="👍")])
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbox reply to lead %s failed: %s", uid, exc)
        err = str(exc).lower()
        if "blocked by the user" in err:
            await message.reply("🚫 Лид заблокировал бота — сообщения ему не доходят. "
                                "Если разблокирует и напишет — его сообщение придёт сюда же.")
            try:   # пометка в названии темы, чтобы не писать впустую
                await message.bot.edit_forum_topic(chat_id(), tid, name=f"🚫 {await _lead_title(uid)}"[:128])
            except Exception:  # noqa: BLE001
                pass
        elif "deactivated" in err:
            await message.reply("🚫 Аккаунт лида удалён — доставить нельзя.")
        else:
            await message.reply(f"❌ Не доставилось лиду: {html.escape(str(exc))[:200]}")


