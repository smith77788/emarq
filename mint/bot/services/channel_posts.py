"""Автопосты в НАШ канал (ШЕФ 09.12): как посты «MINT TRADE | COMMUNITY», но автоматически.

Расписание по Киеву, каждый пост — не больше одного раза за свой ключ (``channel_autopost``
занимает слот до отправки, рестарт не дублирует):

* ``morning`` — 10:00: «Good morning, team / автотрейд работает» + кнопки «START COPYTRADING»
  (наш бот) и «JOIN US» (наша реф-ссылка PARTNER_REF_URL). Без цифр и обещаний.
* ``daystats`` — 09:30: карточка «Profit dynamics» за вчера по РЕАЛЬНЫМ сделкам счёта из
  CHANNEL_RESULTS_BUIDS. Нет сделок — поста нет.
* ``series`` — 14:00 и 20:00: последняя реальная серия «Trade History» (минусы видны;
  «первая ❌ → восстановление ✅», если так и было). Одну и ту же серию дважды не постим.

Цифры не генерируются: только таблица ``trades`` (trade_sync из Binodex). Включение —
CHANNEL_POSTS_ENABLED или тумблер «Автопосты в канал» в админке; стоп-кран глушит и их.
Канал — тот же, что у автопилота: /apchannel → CHANNEL_ID → /channel → публичный COMMUNITY_URL.
"""
from __future__ import annotations

import asyncio
import logging
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import settings
from bot.services import channel_results as results

logger = logging.getLogger(__name__)

TICK_S = 60
WINDOW_S = 2 * 3600       # опоздали дольше (бот лежал) → слот пропускаем, днём не догоняем
RETRY_S = 600
# kind → [(час, минута)] по Киеву; у series два слота в день
SCHEDULE: dict[str, tuple[tuple[int, int], ...]] = {
    "daystats": ((9, 30),),
    "morning": ((10, 0),),
    "series": ((14, 0), (20, 0)),
}
PHOTO = ("daystats", "series")

SCHEMA = """CREATE TABLE IF NOT EXISTS channel_autopost (
 kind TEXT NOT NULL, key TEXT NOT NULL, at INTEGER NOT NULL, message_id INTEGER, ref TEXT,
 PRIMARY KEY(kind, key))"""

MORNING = {
    "en": (
        "Good morning, team ☀️\nMINT autotrading is live ⚡\n\n"
        "The bot scans the pairs and opens trades for you. Start on demo — no deposit needed.",
        "Good morning ☕\nNew trading day — MINT is already scanning the market 📊\n\n"
        "Connect in one tap and follow every trade right in the bot.",
        "Morning, traders 👋\nCopy trading with MINT is on ⚡\n\n"
        "Try it on demo first, go real when you are ready.",
    ),
    "ru": (
        "Доброе утро, команда ☀️\nАвтотрейд MINT работает ⚡\n\n"
        "Бот сканирует пары и открывает сделки за тебя. Начни с демо — без депозита.",
        "Доброе утро ☕\nНовый торговый день — MINT уже сканирует рынок 📊\n\n"
        "Подключайся в один тап и следи за каждой сделкой прямо в боте.",
        "Утро, трейдеры 👋\nКопитрейдинг с MINT включён ⚡\n\n"
        "Сначала попробуй на демо, на реал — когда будешь готов.",
    ),
}
MORNING_RISK = {"en": "<i>Trading involves risk.</i>", "ru": "<i>Торговля связана с риском.</i>"}
BTN = {"en": ("🚀 START COPYTRADING", "💎 JOIN US"), "ru": ("🚀 ЗАПУСТИТЬ КОПИТРЕЙДИНГ", "💎 РЕГИСТРАЦИЯ")}

_failed: dict[str, float] = {}


def enabled() -> bool:
    return bool(settings.channel_posts_enabled)


def lang() -> str:
    return "ru" if (settings.channel_posts_lang or "").lower().startswith("ru") else "en"


def target():
    from bot.autopilot import channel
    return channel.channel_id()


def _conn():
    from bot.editor.store import connection
    return connection()


async def init() -> None:
    async with _conn() as db:
        await db.execute(SCHEMA)
        await db.commit()


def due(kind: str, now: float) -> str | None:
    """Ключ слота ``kind``, если его окно открыто сейчас, иначе None."""
    dt = datetime.fromtimestamp(now, results.KYIV)
    for i, (h, m) in enumerate(SCHEDULE[kind]):
        at = dt.replace(hour=h, minute=m, second=0, microsecond=0)
        if at <= dt < at + timedelta(seconds=WINDOW_S):
            return f"{at:%Y-%m-%d}#{i}"
    return None


def keyboard() -> InlineKeyboardMarkup:
    start, join = BTN[lang()]
    bot_url = (settings.bot_public_url or "").rstrip("/")
    rows = []
    if bot_url:
        rows.append([InlineKeyboardButton(text=start, url=f"{bot_url}?start=channel", style="success")])
    if settings.partner_ref_url:
        rows.append([InlineKeyboardButton(text=join, url=settings.partner_ref_url, style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _claim(kind: str, key: str, now: float) -> bool:
    async with _conn() as db:
        cur = await db.execute("INSERT OR IGNORE INTO channel_autopost(kind,key,at) VALUES(?,?,?)",
                               (kind, key, int(now)))
        await db.commit()
        return cur.rowcount == 1


async def _settle(kind: str, key: str, message_id: int | None, ref: str | None = None) -> None:
    async with _conn() as db:
        if message_id is None:   # сбой отправки: освобождаем слот для повтора
            await db.execute("DELETE FROM channel_autopost WHERE kind=? AND key=?", (kind, key))
        else:
            await db.execute("UPDATE channel_autopost SET message_id=?, ref=? WHERE kind=? AND key=?",
                             (message_id, ref, kind, key))
        await db.commit()


async def _series_posted(ref: str) -> bool:
    async with _conn() as db:
        row = await (await db.execute("SELECT 1 FROM channel_autopost WHERE kind='series' AND ref=? "
                                      "AND message_id>0", (ref,))).fetchone()
    return row is not None


async def build(kind: str, now: float):
    """('text', text, kb) | ('photo', path, caption, kb, ref) | None (честно постить нечего)."""
    lg = lang()
    if kind == "morning":
        day = datetime.fromtimestamp(now, results.KYIV).toordinal()
        texts = MORNING[lg]
        return "text", f"{texts[day % len(texts)]}\n\n{MORNING_RISK[lg]}", keyboard()
    var = Path(tempfile.gettempdir()) / "mint-channel"
    from bot.services import channel_cards
    if kind == "daystats":
        s = await results.day_stats(now)
        if s is None:
            return None
        path = await asyncio.to_thread(channel_cards.render_day, s, var / "daystats.png", lg)
        return "photo", str(path), results.day_caption(s, lg), keyboard(), s.day
    if kind == "series":
        s = await results.series(now)
        if s is None:
            return None
        ref = f"{s.trades[0].id}-{s.trades[-1].id}"
        if await _series_posted(ref):
            return None
        path = await asyncio.to_thread(channel_cards.render_series, s, var / "series.png", lg)
        return "photo", str(path), results.series_caption(s, lg), keyboard(), ref
    raise KeyError(kind)


async def publish(bot, kind: str, now: float, key: str | None = None) -> str:
    """Опубликовать ``kind`` один раз за ``key``: posted / skipped / duplicate / failed / off."""
    chat = target()
    if chat is None:
        return "off"
    key = key or due(kind, now) or datetime.fromtimestamp(now, results.KYIV).strftime("%Y-%m-%d") + "#manual"
    if not await _claim(kind, key, now):
        return "duplicate"
    try:
        built = await build(kind, now)
        if built is None:
            await _settle(kind, key, 0)       # нечего постить честно: помним, не повторяем
            return "skipped"
        if built[0] == "photo":
            _, path, caption, kb, ref = built
            msg = await bot.send_photo(chat, FSInputFile(path), caption=caption, reply_markup=kb, parse_mode="HTML")
        else:
            _, text, kb = built
            ref = None
            msg = await bot.send_message(chat, text, reply_markup=kb, parse_mode="HTML",
                                         disable_web_page_preview=True)
    except Exception as exc:  # noqa: BLE001 — освободить слот, повторить позже
        await _settle(kind, key, None)
        _failed[kind] = now
        logger.warning("channel autopost %s %s failed: %s", kind, key, exc)
        return "failed"
    await _settle(kind, key, msg.message_id, ref)
    logger.info("channel autopost %s %s → %s", kind, key, chat)
    return "posted"


async def tick(bot, now: float | None = None) -> list[tuple[str, str]]:
    now = time.time() if now is None else now
    if not enabled():
        return []
    out = []
    for kind in SCHEDULE:
        if kind in PHOTO and not results.source_buids():
            continue
        key = due(kind, now)
        if key is None or now - _failed.get(kind, 0) < RETRY_S:
            continue
        out.append((kind, await publish(bot, kind, now, key)))
    return out


async def scheduler_loop(bot) -> None:
    from bot.services import runtime_flags
    await init()
    while True:
        try:
            await runtime_flags.guarded(tick, bot)   # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001 — тик не роняет цикл
            logger.error("channel autopost tick failed: %s", exc)
        await asyncio.sleep(TICK_S)
