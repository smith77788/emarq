"""Автопосты в НАШ канал (ШЕФ 09.12): как посты «MINT TRADE | COMMUNITY», но автоматически.

Расписание по Киеву, каждый пост — не больше одного раза за свой ключ (``channel_autopost``
занимает слот до отправки, рестарт не дублирует):

* ``morning`` — 10:00: «Good morning, team / автотрейд работает» + кнопки «START COPYTRADING»
  (наш бот) и «JOIN US» (наша реф-ссылка PARTNER_REF_URL). Без цифр и обещаний.
* ``daystats`` — 09:30: карточка «Profit dynamics» за вчера по РЕАЛЬНЫМ сделкам счёта из
  CHANNEL_RESULTS_BUIDS. Нет сделок — поста нет.
* ``daytrades`` — 09:40: таблица всех сделок вчерашнего дня (пара, сторона, цены, результат) с итогом.
* ``series`` — 14:00 и 20:00: последняя реальная серия «Trade History» (минусы видны;
  «первая ❌ → восстановление ✅», если так и было). Одну и ту же серию дважды не постим.
* ``weekstats`` — понедельник 09:50: «Profit dynamics» за прошлую неделю (пн–вс) по тем же сделкам.
* ``promo`` — понедельник и четверг 12:00: промокод из CHANNEL_PROMO_* (код, процент, условия
  владельца, дата окончания). Нет кода/условий или срок вышел — поста нет.

Подписи — ``channel_copy`` (форма референсов: жирная первая строка с итогом, короткие строки,
👇 перед кнопками; без обещаний заработка, выдуманных счётчиков и таймеров).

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

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import settings
from bot.services import channel_results as results

logger = logging.getLogger(__name__)

TICK_S = 60
WINDOW_S = 2 * 3600       # опоздали дольше (бот лежал) → слот пропускаем, днём не догоняем
RETRY_S = 600
# kind → [(час, минута)] по Киеву; у series два слота в день
SCHEDULE: dict[str, tuple[tuple[int, int], ...]] = {
    "daystats": ((9, 30),),
    "daytrades": ((9, 40),),
    "morning": ((10, 0),),
    "series": ((14, 0), (20, 0)),
    "weekstats": ((9, 50),),
    "promo": ((12, 0),),
}
WEEKDAYS: dict[str, frozenset[int]] = {"weekstats": frozenset({0}), "promo": frozenset({0, 3})}   # 0 = пн
PHOTO = ("daystats", "daytrades", "series", "weekstats")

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
router = Router(name="channel_posts_preview")


def enabled() -> bool:
    return bool(settings.channel_posts_enabled)


def lang() -> str:
    return "ru" if (settings.channel_posts_lang or "").lower().startswith("ru") else "en"


def card_lang() -> str:
    return "ru" if (settings.channel_cards_lang or "").lower().startswith("ru") else "en"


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
    if kind in WEEKDAYS and dt.weekday() not in WEEKDAYS[kind]:
        return None
    for i, (h, m) in enumerate(SCHEDULE[kind]):
        at = dt.replace(hour=h, minute=m, second=0, microsecond=0)
        if at <= dt < at + timedelta(seconds=WINDOW_S):
            return f"{at:%Y-%m-%d}#{i}"
    return None


def _bot_url() -> str:
    return (settings.bot_public_url or "").rstrip("/")


def _deposit_url() -> str:
    return settings.platform_deposit_url or settings.partner_ref_url or ""


def _help_url() -> str:
    name = (settings.manager_username or "").lstrip("@").strip()
    return f"https://t.me/{name}" if name else ""


def keyboard(kind: str = "morning") -> InlineKeyboardMarkup:
    """Кнопки под постом, как в референсах: результаты → «Запустить автотрейд демо» + «Внести депозит»;
    статистика → ещё «Написать нам» (менеджер); промо → «Активировать бонус». Нет ссылки — нет кнопки."""
    from bot.services.channel_copy import buttons_for
    lg = lang()
    bot_url = _bot_url()
    if kind == "morning":
        start, join = BTN[lg]
        rows: list[list[InlineKeyboardButton]] = []
        if bot_url:
            rows.append([InlineKeyboardButton(text=start, url=f"{bot_url}?start=channel", style="success")])
        if settings.partner_ref_url:
            rows.append([InlineKeyboardButton(text=join, url=settings.partner_ref_url, style="danger")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    urls = {"demo": f"{bot_url}?start=channel" if bot_url else "", "deposit": _deposit_url(),
            "bonus": _deposit_url(), "help": _help_url()}
    rows = []
    for key, label, style in buttons_for(kind, lg, {k for k, v in urls.items() if v}):
        kw = {"style": style} if style else {}
        rows.append([InlineKeyboardButton(text=label, url=urls[key], **kw)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def promo():
    """CHANNEL_PROMO_* → channel_copy.Promo, or None when it can't be posted honestly."""
    from datetime import date
    from decimal import Decimal, InvalidOperation

    from bot.services.channel_copy import Promo

    def dollars(v: str) -> Decimal | None:
        try:
            return Decimal(v.strip().lstrip("$").replace(" ", "").replace(",", "")) if v and v.strip() else None
        except InvalidOperation:
            return None
    try:
        until = date.fromisoformat(settings.channel_promo_until.strip()) if settings.channel_promo_until.strip() else None
    except ValueError:
        logger.warning("CHANNEL_PROMO_UNTIL is not YYYY-MM-DD: promo posts are off")
        return None
    p = Promo(code=settings.channel_promo_code.strip(), percent=int(settings.channel_promo_percent or 0),
              terms=settings.channel_promo_terms.strip(), until=until,
              min_deposit=dollars(settings.channel_promo_min_deposit),
              max_bonus=dollars(settings.channel_promo_max_bonus))
    return p if p.code and p.percent > 0 and p.terms else None


def links():
    from bot.services.channel_copy import Links
    return Links(website=settings.channel_website_url or settings.partner_ref_url or "",
                 ios=settings.channel_ios_url, android=settings.channel_android_url)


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
        return "text", f"{texts[day % len(texts)]}\n\n{MORNING_RISK[lg]}", keyboard("morning")
    if kind == "promo":
        p = promo()
        today = datetime.fromtimestamp(now, results.KYIV).date()
        if p is None or not p.active(today):
            return None
        from bot.services import channel_copy
        style = "official" if today.weekday() == 3 else "community"
        return "text", channel_copy.promo_caption(p, lg, links(), style), keyboard("promo")
    var = Path(tempfile.gettempdir()) / "mint-channel"
    from bot.services import channel_cards
    help_line = bool(_help_url())
    if kind in ("daystats", "daytrades", "weekstats"):
        s = await (results.week_stats(now) if kind == "weekstats" else results.day_stats(now))
        if s is None:
            return None
        pairs = await results.asset_names(sorted({t.asset_id for t in s.trades if t.asset_id is not None}))
        if kind == "daystats":
            path = await asyncio.to_thread(channel_cards.render_day, s, var / "daystats.png", card_lang(), pairs=pairs)
            return "photo", str(path), results.day_caption(s, lg, help_line), keyboard(kind), s.day
        if kind == "weekstats":
            path = await asyncio.to_thread(channel_cards.render_day, s, var / "weekstats.png", card_lang(), pairs=pairs)
            return "photo", str(path), results.week_caption(s, lg, help_line), keyboard(kind), s.period
        path = await asyncio.to_thread(channel_cards.render_table, s, var / "daytrades.png", card_lang(), pairs=pairs)
        return "photo", str(path), results.table_caption(s, lg), keyboard(kind), s.day
    if kind == "series":
        s = await results.series(now)
        if s is None:
            return None
        ref = f"{s.trades[0].id}-{s.trades[-1].id}"
        if await _series_posted(ref):
            return None
        pairs = await results.asset_names([s.trades[0].asset_id])
        path = await asyncio.to_thread(channel_cards.render_series, s, var / "series.png", card_lang(), pairs=pairs)
        return "photo", str(path), results.series_caption(s, lg), keyboard(kind), ref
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
        if kind == "promo" and promo() is None:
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


# ─────────────────────────── /postpreview: owner checks a post before it goes out ───────────────────────────
PREVIEW_KINDS = ("series", "daystats", "daytrades", "weekstats", "promo", "morning")
NOTHING = {
    "series": "нет реальной серии за последние сутки",
    "daystats": "нет сделок за вчера", "daytrades": "нет сделок за вчера",
    "weekstats": "нет сделок за прошлую неделю",
    "promo": "промокод не задан (нужны CHANNEL_PROMO_CODE, _PERCENT, _TERMS) или срок вышел",
}


@router.message(Command("postpreview"))
async def cmd_postpreview(message: Message, command: CommandObject) -> None:
    """/postpreview [series|daystats|daytrades|weekstats|promo|morning|all] — пост приходит ВАМ в личку,
    в канал ничего не уходит и слот расписания не занимается (только владельцам)."""
    from bot.autopilot import core
    if not await core.is_owner(message.from_user.id):
        return
    arg = (command.args or "").strip().lower()
    kinds = PREVIEW_KINDS if arg in ("", "all") else tuple(k for k in PREVIEW_KINDS if k == arg)
    if not kinds:
        await message.answer("Виды: " + ", ".join(PREVIEW_KINDS) + ", all")
        return
    now = time.time()
    for kind in kinds:
        if kind in PHOTO and not results.source_buids():
            await message.answer(f"{kind}: CHANNEL_RESULTS_BUIDS пуст — реальных сделок для поста нет.")
            continue
        try:
            built = await build(kind, now)
        except Exception as exc:  # noqa: BLE001 — превью не должно ронять бота
            logger.warning("post preview %s failed: %s", kind, exc)
            await message.answer(f"{kind}: не получилось собрать пост ({type(exc).__name__}).")
            continue
        if built is None:
            await message.answer(f"{kind}: поста не будет — {NOTHING.get(kind, 'нечего показать')}.")
            continue
        if built[0] == "photo":
            _, path, caption, kb, _ref = built
            await message.answer_photo(FSInputFile(path), caption=caption, reply_markup=kb, parse_mode="HTML")
        else:
            _, text, kb = built
            await message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    await message.answer("Это превью: в канал ничего не отправлено.")
