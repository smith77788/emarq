"""Ручная проверка уведомлений из админки (раздел «Тумблеры»).

Владелец выбирает ОДИН свой тестовый Telegram ID, сохраняет его и жмёт кнопку типа уведомления:
ровно одно сообщение этого типа уходит только на этот ID — мимо тумблеров, стоп-крана и правил
планировщиков (это проверка доставки, а не рассылка). Никаких отметок «отправлено» у лидов,
слоты расписания и очереди не занимаются. Каждая попытка пишется в журнал (admin_audit).

Что есть (KINDS): колесо «снова открыто», разовый анонс колеса, фидбек Лео после тишины,
перезапуск на новую версию, пуш «подпишись на канал» из диспетчера основы, автопост канала и
репост из канала-источника (оба — превью в личку тестового ID, в канал ничего не уходит).

Чего нет и не будет: «итоги дня» (result_push / result_shot* — картинки со сгенерированными
сделками), прогрев по воронке (warm_push_texts: обещания профита и выдуманный винрейт) и промо
диспетчера (base_push_texts: непроверяемые обещания). Эти тексты не проходят проверку.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError

logger = logging.getLogger(__name__)

SCHEMA = """CREATE TABLE IF NOT EXISTS notify_test_target(
 owner_id INTEGER PRIMARY KEY, tg_id INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""

_LANG = re.compile(r"[a-z]{2}(-[A-Z]{2})?")
CHANNEL_KINDS = ("morning", "series", "daystats", "daytrades", "weekstats", "promo")

# key → (подпись кнопки, пояснение под ней)
KINDS: dict[str, tuple[str, str]] = {
    "wheel": ("Колесо: «снова открыто»", "Анимация колеса и текст заряда. Вариант 1–3."),
    "wheel_announce": ("Колесо: разовый анонс", "Видео анонса колеса и текст."),
    "silent": ("Фидбек после 24ч тишины", "Три сообщения Лео подряд, без кнопок."),
    "relaunch": ("Перезапуск на новую версию", "Приветствие разминки, как новому лиду. "
                 "У тестового аккаунта шаг воронки станет W0."),
    "channel_invite": ("Подписка на канал (диспетчер)", "Пуш «подпишись на канал», вариант 1 или 2."),
    "channel_post": ("Автопост канала — превью", "Пост выбранного вида придёт тестовому ID, не в канал."),
    "channel_repost": ("Репост источника — превью", "Последний пост канала-источника с нашими ссылками, "
                       "тестовому ID, не в канал."),
}


# ─────────────────────────── тестовый аккаунт ───────────────────────────

async def get_target(owner_id: int) -> int | None:
    from bot.editor.store import connection
    async with connection() as db:
        await db.execute(SCHEMA)
        row = await (await db.execute("SELECT tg_id FROM notify_test_target WHERE owner_id=?",
                                      (owner_id,))).fetchone()
    return int(row["tg_id"]) if row else None


async def set_target(owner_id: int, raw) -> int:
    """Сохранить тестовый ID владельца. ValueError — не похоже на Telegram ID пользователя."""
    try:
        tg_id = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("Нужен числовой Telegram ID") from None
    if tg_id <= 0:
        raise ValueError("Нужен ID пользователя (положительное число), не чата или канала")
    from bot.editor.store import connection
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.execute("INSERT INTO notify_test_target(owner_id,tg_id,updated_at) VALUES(?,?,?) "
                         "ON CONFLICT(owner_id) DO UPDATE SET tg_id=excluded.tg_id,updated_at=excluded.updated_at",
                         (owner_id, tg_id, int(time.time())))
        await db.commit()
    return tg_id


async def target_lang(tg_id: int) -> str:
    """Язык тестового аккаунта из лидов; нет лида — ru (язык владельца)."""
    from bot.db import database as db
    try:
        lead = await db.get_lead(tg_id)
    except Exception:  # noqa: BLE001 — язык не повод ронять проверку
        lead = None
    return str((lead or {}).get("lang") or "ru")


# ─────────────────────────── отправка ───────────────────────────

def _no_media(path, what: str) -> str:
    """Пометка в результат: файла нет в сборке → ушёл только текст (лидам сейчас тоже так)."""
    if path is None or Path(path).is_file():
        return ""
    return f", без {what}: файла {Path(path).name} нет на сервере"


def _int(opts: dict, key: str, lo: int, hi: int, default: int) -> int:
    try:
        v = int(opts.get(key, default))
    except (TypeError, ValueError):
        return default
    return v if lo <= v <= hi else default


async def _wheel(bot, tg_id, lang, opts) -> str:
    from bot.services import wheel_push
    variant = _int(opts, "variant", 1, 3, 1)
    await wheel_push.send(bot, tg_id, lang, variant - 1)
    return f"вариант {variant}" + _no_media(wheel_push.VIDEO, "анимации")


async def _wheel_announce(bot, tg_id, lang, opts) -> str:
    from bot.services import wheel_announce
    await wheel_announce.send(bot, tg_id, lang)
    return _no_media(wheel_announce.VIDEO, "видео").lstrip(" ,")


async def _silent(bot, tg_id, lang, opts) -> str:
    from bot.services import silent_push
    await silent_push.send_to(bot, tg_id, lang)   # только отправка, без отметок silent_push_at
    return "3 сообщения"


async def _relaunch(bot, tg_id, lang, opts) -> str:
    from bot.services import relaunch
    await relaunch.send_one(bot, tg_id, lang, foreign=False)
    return ""


async def _channel_invite(bot, tg_id, lang, opts) -> str:
    from bot.services import channel_push_texts as ch
    from bot.services import push_dispatch
    idx = _int(opts, "variant", 1, 2, 1)
    if not await push_dispatch._send_channel(bot, {"tg_id": tg_id, "lang": lang}, idx):
        raise LookupError("для этого варианта нет текста")
    photo = ch.PHOTOS.get(idx)
    return f"вариант {idx}" + (_no_media(photo, "картинки") if idx not in push_dispatch._channel_fid else "")


async def _channel_post(bot, tg_id, lang, opts) -> str:
    from bot.services import channel_posts as cp
    from bot.services import channel_results as results
    kind = str(opts.get("post_kind") or "morning")
    if kind not in CHANNEL_KINDS:
        raise LookupError("неизвестный вид поста")
    if kind in cp.PHOTO and not results.source_buids():
        raise LookupError("CHANNEL_RESULTS_BUIDS пуст — сделок для поста нет")
    lg = lang if lang in ("ru", "en") else None
    post = await cp.build(cp._manual(kind), time.time(), lg)
    if post is None:
        raise LookupError("поста не будет — " + cp.NOTHING.get(kind, "нечего показать"))
    await cp.send(post, *cp._to_chat(bot, tg_id))   # тестовому ID; слот расписания не занят
    return cp.KIND_RU.get(kind, kind)


async def _channel_repost(bot, tg_id, lang, opts) -> str:
    import aiohttp
    from bot.services import channel_watch as cw
    name = cw.source_name()
    if not name:
        raise LookupError("источник не задан (CHANNEL_REPOST_SOURCE = @ник публичного канала)")
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": cw._UA}) as session:
        async with session.get(cw.FEED.format(name=name)) as resp:
            resp.raise_for_status()
            page = await resp.text()
        posts = cw.parse_feed(page, name)
        if not posts:
            raise LookupError(f"в ленте t.me/s/{name} нет постов")
        post = posts[-1]
        if not await cw.publish(bot, tg_id, post, session):   # mark_seen не зовём: автозабор не сдвигается
            raise LookupError("последний пост источника нечего переносить (стикер, опрос…)")
    return f"@{name}/{post.id}"


SENDERS = {"wheel": _wheel, "wheel_announce": _wheel_announce, "silent": _silent, "relaunch": _relaunch,
           "channel_invite": _channel_invite, "channel_post": _channel_post, "channel_repost": _channel_repost}


async def send(kind: str, tg_id: int, opts: dict | None = None, *, bot=None) -> dict:
    """Одно уведомление ``kind`` на ``tg_id``. Ответ: {status: delivered|error, detail}."""
    if kind not in SENDERS:
        return {"status": "error", "detail": "Неизвестный тип уведомления"}
    opts = opts or {}
    own = bot is None
    if own:
        from bot.services.admin_ops import _bot
        bot = _bot(parse_html=True)   # как основной бот: подписи с HTML-разметкой
    lang = str(opts.get("lang") or "")
    if not _LANG.fullmatch(lang):
        lang = await target_lang(tg_id)
    try:
        detail = await SENDERS[kind](bot, tg_id, lang, opts)
        return {"status": "delivered", "detail": detail, "lang": lang}
    except TelegramForbiddenError as exc:
        return {"status": "error", "detail": "Telegram не доставил: аккаунт не запускал бота или "
                                             f"заблокировал его ({exc.message})", "lang": lang}
    except TelegramAPIError as exc:
        return {"status": "error", "detail": f"Telegram: {exc.message}", "lang": lang}
    except LookupError as exc:
        return {"status": "error", "detail": str(exc).strip("'\""), "lang": lang}
    except Exception as exc:  # noqa: BLE001 — проверка не роняет панель
        logger.warning("notify test %s → %s failed: %s", kind, tg_id, exc)
        return {"status": "error", "detail": f"{type(exc).__name__}: {str(exc)[:160]}", "lang": lang}
    finally:
        if own:
            await bot.session.close()
