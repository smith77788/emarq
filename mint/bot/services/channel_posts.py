"""Автопосты в НАШ канал (ШЕФ 09.12): как посты «MINT TRADE | COMMUNITY», но автоматически.

Расписание по Киеву, каждый пост — не больше одного раза за свой ключ (``channel_autopost``
занимает слот до отправки, рестарт не дублирует):

* ``morning`` — 09:00: «Good morning, team / автотрейд работает» + кнопки «START COPYTRADING»
  (наш бот) и «JOIN US» (наша реф-ссылка PARTNER_REF_URL). Без цифр и обещаний.
* ``daystats`` — 10:00: карточка «Profit dynamics» за вчера по РЕАЛЬНЫМ сделкам счёта из
  CHANNEL_RESULTS_BUIDS. Нет сделок — поста нет.
* ``weekstats`` — понедельник 11:00: «Profit dynamics» за прошлую неделю (пн–вс) по тем же сделкам.
* ``promo`` — понедельник и четверг 13:00: промокод из CHANNEL_PROMO_* (код, процент, условия
  владельца, дата окончания). Нет кода/условий или срок вышел — поста нет.
* ``series`` — 14:00 и 20:00: последняя реальная серия «Trade History» (минусы видны;
  «первая ❌ → восстановление ✅», если так и было). Одну и ту же серию дважды не постим.
* ``daytrades`` — 17:00: таблица всех сделок вчерашнего дня (пара, сторона, цены, результат) с итогом.

Одно расписание на канал (ШЕФ 17.12): между постами не меньше ``channel_gap.MIN_GAP_S`` (45 мин),
считая и посты автопилота (дайджест, вечер зала, итоги недели). Пост, которому рано, ждёт
следующего тика внутри своего окна, а не пропадает.

Подписи — ``channel_copy`` (форма референсов: жирная первая строка с итогом, короткие строки,
👇 перед кнопками; без обещаний заработка, выдуманных счётчиков и таймеров).

Цифры не генерируются: только таблица ``trades`` (trade_sync из Binodex). Включение —
CHANNEL_POSTS_ENABLED или тумблер «Автопосты в канал» в админке; стоп-кран глушит и их.
Канал — тот же, что у автопилота: /apchannel → CHANNEL_ID → /channel → публичный COMMUNITY_URL.
Несколько чатов — CHANNEL_POSTS_TARGETS («-100…:ru,@name:en»), у каждого свои слоты и язык подписи.
Премиум-эмодзи Binodex (bot/premium_emoji.py) в подписи и на кнопках; Telegram отказал → тот же пост
с обычными эмодзи (``send``).
"""
from __future__ import annotations

import asyncio
import html
import logging
import secrets
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import settings
from bot.services import channel_gap
from bot.services import channel_results as results
from bot.services import post_edit

logger = logging.getLogger(__name__)

TICK_S = 60
WINDOW_S = 2 * 3600       # опоздали дольше (бот лежал) → слот пропускаем, днём не догоняем
RETRY_S = 600
# kind → [(час, минута)] по Киеву; у series два слота в день
SCHEDULE: dict[str, tuple[tuple[int, int], ...]] = {     # in time order: one post at a time
    "morning": ((9, 0),),
    "daystats": ((10, 0),),
    "weekstats": ((11, 0),),
    "promo": ((13, 0),),
    "series": ((14, 0), (20, 0)),
    "daytrades": ((17, 0),),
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

_failed: dict[tuple[str, str], float] = {}   # (kind, target tag) → last failure
router = Router(name="channel_posts_preview")


def enabled() -> bool:
    return bool(settings.channel_posts_enabled)


def _lang(raw: str | None) -> str:
    return "ru" if (raw or "").lower().startswith("ru") else "en"


def lang() -> str:
    return _lang(settings.channel_posts_lang)


def card_lang() -> str:
    return _lang(settings.channel_cards_lang)


def premium_on() -> bool:
    return bool(settings.channel_premium_emoji)


def target():
    from bot.autopilot import channel
    return channel.channel_id()


def _chat(raw: str):
    raw = raw.strip()
    if raw.lstrip("-").isdigit():
        return int(raw)
    if raw.startswith("@") and len(raw) > 4:
        return raw
    return None


def targets() -> list[tuple[object, str, str]]:
    """[(chat, caption lang, slot tag)] — where the autoposts go.

    CHANNEL_POSTS_TARGETS = ``-1001234567890:ru,@our_channel_en:en`` (chat, optional ``:ru``/``:en``;
    no language → CHANNEL_POSTS_LANG). Empty → the one autopilot channel, as before. Each target
    claims its own slots (tag ``@chat``), so one chat failing never blocks or repeats another."""
    raw = (settings.channel_posts_targets or "").strip()
    if not raw:
        chat = target()
        return [] if chat is None else [(chat, lang(), "")]
    out, seen = [], set()
    for item in raw.replace(";", ",").split(","):
        if not item.strip():
            continue
        head, _, lg = item.strip().rpartition(":") if item.strip().endswith((":ru", ":en")) else (item, "", "")
        chat = _chat(head)
        if chat is None:
            logger.warning("CHANNEL_POSTS_TARGETS: skipped %r (need -100… or @name)", item.strip()[:40])
            continue
        if chat in seen:
            continue
        seen.add(chat)
        out.append((chat, _lang(lg) if lg else lang(), f"@{chat}"))
    return out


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
    from bot.services.track_url import with_ref
    return with_ref(settings.platform_deposit_url or settings.partner_ref_url or "")


def _help_url() -> str:
    """«Написать нам»: тот же менеджер, что у бота («Ссылки» в админке → MANAGER_USERNAME → SUPPORT_URL)."""
    from bot.services import bot_links
    return bot_links.manager_url()


def _button(label: str, url: str, style: str | None, premium: bool) -> InlineKeyboardButton:
    kw = {"style": style} if style else {}
    if premium:
        from bot.services.channel_copy import split_icon
        text, icon = split_icon(label)
        if icon:
            return InlineKeyboardButton(text=text, url=url, icon_custom_emoji_id=icon, **kw)
    return InlineKeyboardButton(text=label, url=url, **kw)


def keyboard(kind: str = "morning", lg: str | None = None, premium: bool = False) -> InlineKeyboardMarkup:
    """Кнопки под постом, как в референсах: результаты → «Запустить автотрейд демо» + «Внести депозит»;
    статистика → ещё «Написать нам» (менеджер); промо → «Активировать бонус». Нет ссылки — нет кнопки.
    premium → эмодзи кнопки уходит в ``icon_custom_emoji_id`` (премиум-эмодзи Binodex)."""
    from bot.services.channel_copy import buttons_for
    lg = _lang(lg) if lg else lang()
    bot_url = _bot_url()
    if kind == "morning":
        start, join = BTN[lg]
        rows: list[list[InlineKeyboardButton]] = []
        if bot_url:
            rows.append([_button(start, f"{bot_url}?start=channel", "success", premium)])
        if settings.partner_ref_url:
            from bot.services.track_url import with_ref
            rows.append([_button(join, with_ref(settings.partner_ref_url), "danger", premium)])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    urls = {"demo": f"{bot_url}?start=channel" if bot_url else "", "deposit": _deposit_url(),
            "bonus": _deposit_url(), "help": _help_url()}
    rows = []
    for key, label, style in buttons_for(kind, lg, {k for k, v in urls.items() if v}):
        rows.append([_button(label, urls[key], style, premium)])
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
    from bot.services.track_url import with_ref
    return Links(website=with_ref(settings.channel_website_url or settings.partner_ref_url or ""),
                 ios=settings.channel_ios_url, android=settings.channel_android_url)


async def _taken(kind: str, slot: str) -> bool:
    """The slot was already claimed (posted, skipped or sending): the tick reports it as before."""
    async with _conn() as db:
        row = await (await db.execute("SELECT 1 FROM channel_autopost WHERE kind=? AND key=?", (kind, slot))).fetchone()
    return row is not None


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


@dataclass(frozen=True)
class Post:
    """One built post: plain Telegram HTML (ordinary emoji). ``send`` adds the premium layer."""
    kind: str
    lang: str
    text: str
    photo: str | None = None
    ref: str | None = None
    demo: bool = False          # demo-account trades: an edited text keeps its «демо» mark


def _badge(post: Post) -> bool:
    """The post's card shows the big «Демо-счёт» badge (app style), so its text needs no demo words."""
    return bool(post.photo) and not results.demo_note()


async def build(kind: str, now: float, lg: str | None = None, tag: str = "", demo: bool | None = None) -> Post | None:
    """The post for ``kind`` in caption language ``lg``, or None (честно постить нечего).
    ``tag`` — the target's slot tag: a series already posted to THAT target is not built again.
    ``demo`` — True: the source account's DEMO trades (marked as demo on the card and in the
    caption), False: real, None: CHANNEL_RESULTS_DEMO."""
    lg = _lang(lg) if lg else lang()
    if kind == "morning":
        day = datetime.fromtimestamp(now, results.KYIV).toordinal()
        texts = MORNING[lg]
        return Post(kind, lg, f"{texts[day % len(texts)]}\n\n{MORNING_RISK[lg]}")
    if kind in ("promo", "promo_community", "promo_official"):
        p = promo()
        today = datetime.fromtimestamp(now, results.KYIV).date()
        if p is None or not p.active(today):
            return None
        from bot.services import channel_copy
        if kind == "promo":       # по расписанию: четверг — официальный анонс, понедельник — комьюнити
            style = "official" if today.weekday() == 3 else "community"
        else:
            style = kind.split("_", 1)[1]
        return Post("promo", lg, channel_copy.promo_caption(p, lg, links(), style))
    var = Path(tempfile.gettempdir()) / "mint-channel"
    channel_cards = results.cards()
    help_line = bool(_help_url())
    if kind in ("daystats", "daytrades", "weekstats"):
        s = await (results.week_stats(now, demo=demo) if kind == "weekstats" else results.day_stats(now, demo=demo))
        if s is None:
            return None
        pairs = await results.asset_names(sorted({t.asset_id for t in s.trades if t.asset_id is not None}))
        if kind == "daystats":
            path = await asyncio.to_thread(channel_cards.render_day, s, var / "daystats.png", card_lang(), pairs=pairs)
            return Post(kind, lg, results.day_caption(s, lg, help_line), str(path), s.day, s.demo)
        if kind == "weekstats":
            path = await asyncio.to_thread(channel_cards.render_day, s, var / "weekstats.png", card_lang(), pairs=pairs)
            return Post(kind, lg, results.week_caption(s, lg, help_line), str(path), s.period, s.demo)
        path = await asyncio.to_thread(channel_cards.render_table, s, var / "daytrades.png", card_lang(), pairs=pairs)
        return Post(kind, lg, results.table_caption(s, lg), str(path), s.day, s.demo)
    if kind == "series":
        s = await results.series(now, demo=demo)
        if s is None:
            return None
        ref = f"{s.trades[0].id}-{s.trades[-1].id}"
        if await _series_posted(ref + tag):
            return None
        pairs = await results.asset_names([s.trades[0].asset_id])
        path = await asyncio.to_thread(channel_cards.render_series, s, var / "series.png", card_lang(), pairs=pairs)
        return Post(kind, lg, results.series_caption(s, lg), str(path), ref, s.demo)
    raise KeyError(kind)


async def send(post: Post, send_photo, send_text, premium: bool | None = None):
    """Deliver ``post`` with Binodex premium emoji (caption ``<tg-emoji>`` + button icons).

    If Telegram refuses that version (a bot without the right to custom emoji in this chat gets
    a Bad Request), the same post goes again with ordinary emoji — the post itself is never lost.
    ``send_photo(photo, caption, kb)`` / ``send_text(text, kb)`` do the actual call."""
    from bot.services.channel_copy import premium as with_premium
    premium = premium_on() if premium is None else premium
    variants = [(with_premium(post.text), keyboard(post.kind, post.lang, True))] if premium else []
    variants.append((post.text, keyboard(post.kind, post.lang, False)))
    for i, (text, kb) in enumerate(variants):
        try:
            if post.photo:
                return await send_photo(FSInputFile(post.photo), text, kb)
            return await send_text(text, kb)
        except TelegramBadRequest as exc:
            if i == len(variants) - 1:
                raise
            logger.warning("channel post %s: premium emoji refused (%s) — sending ordinary emoji", post.kind, exc)
    raise RuntimeError("unreachable")


def _to_chat(bot, chat):
    async def photo(file, caption, kb):
        return await bot.send_photo(chat, file, caption=caption, reply_markup=kb, parse_mode="HTML")

    async def text(body, kb):
        return await bot.send_message(chat, body, reply_markup=kb, parse_mode="HTML",
                                      disable_web_page_preview=True)
    return photo, text


async def publish(bot, kind: str, now: float, key: str | None = None,
                  chat=None, lg: str | None = None, tag: str | None = None, post: Post | None = None,
                  sent: dict | None = None) -> str:
    """Опубликовать ``kind`` один раз за ``key`` в одну цель: posted / skipped / duplicate / failed / off.
    Без chat — первая цель из ``targets()`` (старое поведение: один канал). ``post`` — уже собранный
    пост (ручная публикация: уходит ровно то, что владелец видел в превью)."""
    if chat is None:
        found = targets()
        if not found:
            return "off"
        chat, lg, tag = found[0]
    tag = tag or ""
    key = key or due(kind, now) or datetime.fromtimestamp(now, results.KYIV).strftime("%Y-%m-%d") + "#manual"
    slot = key + tag
    if not await _claim(kind, slot, now):
        return "duplicate"
    try:
        post = post or await build(kind, now, lg, tag)
        if post is None:
            await _settle(kind, slot, 0)       # нечего постить честно: помним, не повторяем
            return "skipped"
        msg = await send(post, *_to_chat(bot, chat))
    except Exception as exc:  # noqa: BLE001 — освободить слот, повторить позже
        await _settle(kind, slot, None)
        _failed[(kind, tag)] = now
        logger.warning("channel autopost %s %s → %s failed: %s", kind, key, chat, exc)
        return "failed"
    await _settle(kind, slot, msg.message_id, (post.ref + tag) if post.ref else None)
    if sent is not None:
        sent.update(chat=getattr(getattr(msg, "chat", None), "id", chat), message_id=msg.message_id, post=post)
    logger.info("channel autopost %s %s → %s", kind, key, chat)
    return "posted"


async def tick(bot, now: float | None = None) -> list[tuple[str, str]]:
    now = time.time() if now is None else now
    if not enabled():
        return []
    out = []
    for chat, lg, tag in targets():
        for kind in SCHEDULE:
            if kind in PHOTO and not results.source_buids():
                continue
            if kind == "promo" and promo() is None:
                continue
            key = due(kind, now)
            if key is None or now - _failed.get((kind, tag), 0) < RETRY_S:
                continue
            if await channel_gap.too_soon(now, chat, tag) and not await _taken(kind, key + tag):
                continue            # another post went out less than MIN_GAP_S ago: wait, the window is open
            out.append((kind, await publish(bot, kind, now, key, chat, lg, tag)))
    return out


async def scheduler_loop(bot) -> None:
    from bot.services import runtime_flags
    await init()
    while True:
        try:
            await runtime_flags.guarded(tick, bot)   # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001 — тик не роняет цикл
            logger.error("channel autopost tick failed: %s", exc)
        try:
            from bot.services import channel_alerts
            await channel_alerts.check(bot)          # счёт-источник вышел из бота / сутки без сделок → владельцам
        except Exception as exc:  # noqa: BLE001
            logger.error("channel source check failed: %s", exc)
        await asyncio.sleep(TICK_S)


# ─────────────────────────── /postpreview: owner checks a post before it goes out ───────────────────────────
PREVIEW_KINDS = ("series", "daystats", "daytrades", "weekstats", "promo", "promo_official", "morning")
_NO_PROMO = "промокод не задан (нужны CHANNEL_PROMO_CODE, _PERCENT, _TERMS) или срок вышел"
NOTHING = {
    "series": "нет новой серии за последние сутки (или она уже была в этом чате)",
    "daystats": "нет сделок за вчера", "daytrades": "нет сделок за вчера",
    "weekstats": "нет сделок за прошлую неделю",
    "promo": _NO_PROMO, "promo_official": _NO_PROMO,
}
KIND_RU = {"series": "серия", "daystats": "статистика за вчера", "daytrades": "все сделки за вчера",
           "weekstats": "статистика за неделю", "promo": "промокод (комьюнити)",
           "promo_official": "промокод (официальный анонс)", "morning": "утренний пост"}


ACCOUNTS = {"demo": True, "демо": True, "real": False, "реал": False}


def _account(args: list[str]) -> bool | None:
    """«demo» / «real» in the command → which account's trades; nothing → CHANNEL_RESULTS_DEMO."""
    return next((ACCOUNTS[a.lower()] for a in args if a.lower() in ACCOUNTS), None)


def _manual(kind: str) -> str:
    """Ручной вид → вид сборки: «promo» вручную — всегда формат комьюнити (без привязки к дню недели)."""
    return "promo_community" if kind == "promo" else kind


def _when(ts: int) -> str:
    return datetime.fromtimestamp(ts, results.KYIV).strftime("%d.%m %H:%M")


async def _source_lines(now: float) -> list[str]:
    """Состояние счетов-источников: без живого входа trade_sync не тянет новые сделки."""
    out = []
    for buid, exp, last in await results.source_status():
        if exp is None:
            state = "не вошёл в бота с этого счёта — сделки не подтягиваются"
        elif exp <= now + 120:
            state = f"вход истёк {_when(exp)} — новые сделки не подтягиваются, войди в бота с этого счёта заново"
        elif exp >= results.NO_EXPIRY:
            state = "вход действует"
        else:
            state = f"вход действует до {_when(exp)}"
        tail = f"; последняя сделка в базе {_when(last)}" if last else "; сделок в базе нет"
        out.append(f"Счёт {buid}: {state}{tail}.")
    return out


@router.message(Command("postpreview"))
async def cmd_postpreview(message: Message, command: CommandObject) -> None:
    """/postpreview [вид|all] [ru|en] [@чат|-100…] — пост приходит ВАМ в личку (или в указанный вами
    тестовый чат), слот расписания не занимается (только владельцам). Вид: series, daystats, daytrades,
    weekstats, promo, morning. Язык по умолчанию — первой цели автопостов."""
    from bot.autopilot import core
    if not await core.is_owner(message.from_user.id):
        return
    args = (command.args or "").split()
    kind_arg = next((a.lower() for a in args if a.lower() in PREVIEW_KINDS + ("all",)), "all")
    lg = next((a.lower() for a in args if a.lower() in ("ru", "en")), None)
    dest = next((c for c in (_chat(a) for a in args) if c is not None), None)
    demo = _account(args)
    unknown = [a for a in args if a.lower() not in PREVIEW_KINDS + ("all", "ru", "en") + tuple(ACCOUNTS)
               and _chat(a) is None]
    if unknown:
        await message.answer("Формат: /postpreview [" + "|".join(PREVIEW_KINDS) + "|all] [ru|en] [demo|real] "
                             "[@чат или -100…]")
        return
    kinds = PREVIEW_KINDS if kind_arg == "all" else (kind_arg,)
    if lg is None:
        found = targets()
        lg = found[0][1] if found else lang()
    now = time.time()
    if dest is None:
        async def to_photo(file, caption, kb):
            return await message.answer_photo(file, caption=caption, reply_markup=kb, parse_mode="HTML")

        async def to_text(body, kb):
            return await message.answer(body, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        senders = (to_photo, to_text)
    else:
        senders = _to_chat(message.bot, dest)
    if any(k in PHOTO for k in kinds) and results.source_buids():
        for line in await _source_lines(now):
            await message.answer(line)
    for kind in kinds:
        if kind in PHOTO and not results.source_buids():
            await message.answer(f"{kind}: CHANNEL_RESULTS_BUIDS пуст — сделок для поста нет.")
            continue
        try:
            post = await build(_manual(kind), now, lg, demo=demo)
        except Exception as exc:  # noqa: BLE001 — превью не должно ронять бота
            logger.warning("post preview %s failed: %s", kind, exc)
            await message.answer(f"{kind}: не получилось собрать пост ({type(exc).__name__}).")
            continue
        if post is None:
            await message.answer(f"{kind}: поста не будет — {NOTHING.get(kind, 'нечего показать')}.")
            continue
        try:
            await send(post, *senders)
        except Exception as exc:  # noqa: BLE001 — например, бот не админ тестового чата
            logger.warning("post preview %s → %s failed: %s", kind, dest, exc)
            await message.answer(f"{kind}: Telegram не принял пост ({type(exc).__name__}: "
                                 f"{html.escape(str(exc)[:120])}).")
    where = "тебе в личку" if dest is None else f"в {html.escape(str(dest))}"
    await message.answer(f"Это превью: отправлено {where}, слоты расписания не заняты.")


# ─────────────────────────── /postnow: publish right now, after a preview and a confirm ───────────────────────────
PENDING_TTL_S = 30 * 60
_pending: dict[str, dict] = {}
STATUS_RU = {"posted": "опубликовано", "skipped": "нечего публиковать", "duplicate": "уже опубликовано",
             "failed": "Telegram не принял (бот админ этого чата?)", "off": "чат не задан"}
SELF_WORDS = ("me", "себе", "бот", "bot")
USAGE = ("Опубликовать пост сейчас:\n/postnow вид [ru|en] [demo|real] [@чат, -100… или «себе»]\n"
         "Виды: " + ", ".join(f"{k} — {v}" for k, v in KIND_RU.items()) + ".\n"
         "Без чата — во все чаты автопостов (CHANNEL_POSTS_TARGETS или канал автопилота), "
         "«себе» — в этот чат с ботом. Куда отправить, можно выбрать и кнопками под превью. "
         "Без языка — язык каждого чата. demo — сделки демо-счёта (на карточке плашка «Демо-счёт»), "
         "без него — как в CHANNEL_RESULTS_DEMO. Сначала придёт превью и кнопка подтверждения.")


def _dm(message: Message):
    async def photo(file, caption, kb):
        return await message.answer_photo(file, caption=caption, reply_markup=kb, parse_mode="HTML")

    async def text(body, kb):
        return await message.answer(body, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    return photo, text


def _name(chat, lg: str) -> str:
    return f"{html.escape(str(chat))} ({lg})"


@router.message(Command("postnow"))
async def cmd_postnow(message: Message, command: CommandObject) -> None:
    """/postnow вид [ru|en] [@чат|-100…] — собрать пост, показать превью владельцу и после кнопки
    «Опубликовать» отправить в выбранный чат (или во все чаты автопостов). Не зависит от расписания
    и CHANNEL_POSTS_ENABLED; серия, уже опубликованная в этот чат, второй раз не уходит."""
    from bot.autopilot import core
    if not await core.is_owner(message.from_user.id):
        return
    args = (command.args or "").split()
    kind = next((a.lower() for a in args if a.lower() in PREVIEW_KINDS), None)
    lg = next((a.lower() for a in args if a.lower() in ("ru", "en")), None)
    dest = next((c for c in (_chat(a) for a in args) if c is not None), None)
    to_self = any(a.lower() in SELF_WORDS for a in args)
    demo = _account(args)
    unknown = [a for a in args if a.lower() not in PREVIEW_KINDS + ("ru", "en") + tuple(ACCOUNTS) + SELF_WORDS
               and _chat(a) is None]
    if kind is None or unknown:
        await message.answer(html.escape(USAGE), parse_mode="HTML")
        return
    configured = targets()
    if to_self:                               # «себе»: the owner's own chat with the bot
        chosen = [(message.from_user.id, lg or lang(), "self")]
    elif dest is None:
        chosen = [(c, lg or tl, tag) for c, tl, tag in configured]
    else:
        tag = next((tg for c, _tl, tg in configured if c == dest), f"@{dest}")
        default_lg = next((tl for c, tl, _tg in configured if c == dest), lang())
        chosen = [(dest, lg or default_lg, tag)]
    if not chosen:
        await message.answer("Чат не задан: впиши CHANNEL_POSTS_TARGETS или CHANNEL_ID (или /apchannel), "
                             "либо укажи чат в команде: /postnow series @канал")
        return
    if kind in PHOTO and not results.source_buids():
        await message.answer("CHANNEL_RESULTS_BUIDS пуст — сделок для поста нет.")
        return
    now = time.time()
    if kind in PHOTO:
        for line in await _source_lines(now):
            await message.answer(line)
    ready, skipped = [], []
    for chat, clg, tag in chosen:
        try:
            post = await build(_manual(kind), now, clg, tag, demo=demo)
        except Exception as exc:  # noqa: BLE001
            logger.warning("postnow %s build failed: %s", kind, exc)
            skipped.append(f"{_name(chat, clg)}: не получилось собрать пост ({type(exc).__name__})")
            continue
        if post is None:
            skipped.append(f"{_name(chat, clg)}: {NOTHING.get(kind, 'нечего показать')}")
        else:
            ready.append((chat, tag, post))
    if not ready:
        await message.answer("Публиковать нечего.\n" + "\n".join(skipped), parse_mode="HTML")
        return
    shown: set[str] = set()
    for _chat_, _tag, post in ready:          # превью: по одному на язык, ровно то, что уйдёт
        if post.lang in shown:
            continue
        shown.add(post.lang)
        try:
            await send(post, *_dm(message))
        except Exception as exc:  # noqa: BLE001
            logger.warning("postnow preview %s failed: %s", kind, exc)
    token = secrets.token_hex(4)
    for old in [k for k, v in _pending.items() if now - v["at"] > PENDING_TTL_S]:
        _pending.pop(old, None)
    _pending[token] = {"uid": message.from_user.id, "kind": _manual(kind), "label": kind, "at": now, "items": ready}
    _pending[token]["skipped"] = skipped
    await _confirm(message, token)


def _confirm_kb(token: str, langs: list[str], items: list | None = None,
                owner: int | None = None) -> InlineKeyboardMarkup:
    """Publish everywhere listed / only one of the chats / only to the owner's own chat with the bot."""
    edit = [InlineKeyboardButton(text="✏️ Изменить текст" + (f" ({lg})" if len(langs) > 1 else ""),
                                 callback_data=f"cpe:p:{token}:{lg}") for lg in langs]
    rows = [[InlineKeyboardButton(text="Опубликовать", callback_data=f"cpn:go:{token}", style="success"),
             InlineKeyboardButton(text="Отмена", callback_data=f"cpn:x:{token}")], edit]
    items = items or []
    if len(items) > 1:
        rows += [[InlineKeyboardButton(text=f"Только в {c} ({p.lang})"[:60], callback_data=f"cpn:one:{token}:{i}")]
                 for i, (c, _t, p) in enumerate(items)]
    if items and not (len(items) == 1 and items[0][0] == owner):
        rows.append([InlineKeyboardButton(text="🤖 Только себе в бот", callback_data=f"cpn:me:{token}")])
    from bot.services.caption_variants import RESULT_KINDS
    if items and items[0][2].kind in RESULT_KINDS:
        rows.append([InlineKeyboardButton(text="🔄 Другой вариант текста", callback_data=f"cpn:alt:{token}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _confirm(message: Message, token: str) -> None:
    item = _pending[token]
    ready = item["items"]
    where = ", ".join(_name(c, p.lang) for c, _t, p in ready)
    text = f"Опубликовать «{KIND_RU.get(item['label'], item['label'])}» в: {where}?"
    if item.get("skipped"):
        text += "\nНе уйдёт: " + "; ".join(item["skipped"])
    langs = list(dict.fromkeys(p.lang for _c, _t, p in ready))
    await message.answer(text, reply_markup=_confirm_kb(token, langs, ready, item["uid"]), parse_mode="HTML")


async def _reword(cq: CallbackQuery, token: str, item: dict) -> None:
    """«Другой вариант текста» under a /postnow preview: each post gets a new hook and call to try
    the bot around its own unchanged figures; the new preview and the same choice of chats follow."""
    from bot.services import caption_variants
    base = item.setdefault("base", [p.text for _c, _t, p in item["items"]])
    seen = item.setdefault("seen", [p.text for _c, _t, p in item["items"]])
    fresh = []
    for (chat, tag, post), first in zip(item["items"], base):
        got = await caption_variants.variants(first, post.kind, post.lang, 2, keep_base=False, avoid=tuple(seen))
        text = got[0] if got and got[0] != first else post.text
        seen.append(text)
        fresh.append((chat, tag, replace(post, text=text)))
    item["items"] = fresh
    _pending[token] = item
    shown: set[str] = set()
    for _chat_, _tag, post in fresh:
        if post.lang in shown:
            continue
        shown.add(post.lang)
        try:
            await send(post, *_dm(cq.message))
        except Exception as exc:  # noqa: BLE001
            logger.warning("postnow reword preview failed: %s", exc)
    await _confirm(cq.message, token)


@router.callback_query(F.data.startswith("cpn:"))
async def cb_postnow(cq: CallbackQuery) -> None:
    from bot.autopilot import core
    if not await core.is_owner(cq.from_user.id):
        await cq.answer()
        return
    parts = (cq.data or "").split(":")
    action, token = (parts[1], parts[2]) if len(parts) in (3, 4) else ("", "")
    item = _pending.pop(token, None)
    if item is None or item["uid"] != cq.from_user.id or time.time() - item["at"] > PENDING_TTL_S:
        await cq.answer("Превью устарело — набери /postnow ещё раз", show_alert=True)
        return
    if action == "alt":                                          # new hook + call to try, same figures
        await cq.answer("Подбираю другой текст…")
        await _reword(cq, token, item)
        return
    if action == "one" and len(parts) == 4 and parts[3].isdigit() and int(parts[3]) < len(item["items"]):
        item["items"] = [item["items"][int(parts[3])]]          # only the chat the owner tapped
    elif action == "me" and item["items"]:
        _c, _t, post = item["items"][0]                          # the same post, to the owner's own chat
        item["items"] = [(cq.from_user.id, "self", post)]
    elif action != "go":
        await cq.message.edit_text("Отменено, ничего не отправлено.")
        await cq.answer()
        return
    await cq.answer("Публикую…")
    now = time.time()
    key = datetime.fromtimestamp(now, results.KYIV).strftime("%Y-%m-%d") + f"#manual-{token}"
    lines, edit = [], []
    for chat, tag, post in item["items"]:
        sent: dict = {}
        status = await publish(cq.bot, item["kind"], now, key, chat, post.lang, tag, post, sent)
        lines.append(f"{_name(chat, post.lang)}: {STATUS_RU.get(status, status)}")
        if status == "posted" and sent:
            ptok = secrets.token_hex(4)
            _published[ptok] = {"uid": cq.from_user.id, "at": now, **sent}
            edit.append([InlineKeyboardButton(text=f"✏️ Изменить в {chat}"[:60], callback_data=f"cpe:c:{ptok}")])
    for old in [k for k, v in _published.items() if now - v["at"] > PUBLISHED_TTL_S]:
        _published.pop(old, None)
    await cq.message.edit_text("Готово.\n" + "\n".join(lines), parse_mode="HTML",
                               reply_markup=InlineKeyboardMarkup(inline_keyboard=edit) if edit else None)


# ─────────────────────────── editing a post's text: before publishing and after ───────────────────────────
PUBLISHED_TTL_S = 7 * 86400
EDIT_WAIT_S = 15 * 60
_published: dict[str, dict] = {}      # token → chat, message_id, post (posts sent by /postnow)
_editing: dict[int, dict] = {}        # owner uid → what their next message replaces
EDIT_HELP = ("Пришли новый текст поста одним сообщением. Можно с жирным, курсивом, ссылками и премиум-эмодзи — "
             "уйдёт ровно так, как ты его оформишь. Подпись к картинке — до 1024 символов. "
             "Передумал — /cancel.")


@router.callback_query(F.data.startswith("cpe:"))
async def cb_edit(cq: CallbackQuery) -> None:
    """«✏️ Изменить текст»: the owner's next message becomes the post's text (preview or published post)."""
    from bot.autopilot import core
    if not await core.is_owner(cq.from_user.id):
        await cq.answer()
        return
    parts = (cq.data or "").split(":")
    now = time.time()
    if len(parts) == 4 and parts[1] == "p":
        item = _pending.get(parts[2])
        if item is None or item["uid"] != cq.from_user.id or now - item["at"] > PENDING_TTL_S:
            await cq.answer("Превью устарело — набери /postnow ещё раз", show_alert=True)
            return
        _editing[cq.from_user.id] = {"where": "pending", "token": parts[2], "lang": parts[3], "at": now}
    elif len(parts) == 3 and parts[1] == "c":
        pub = _published.get(parts[2])
        if pub is None or pub["uid"] != cq.from_user.id:
            await cq.answer("Этот пост уже нельзя править отсюда — бот перезапускался или прошла неделя.",
                            show_alert=True)
            return
        _editing[cq.from_user.id] = {"where": "channel", "token": parts[2], "at": now}
    else:
        await cq.answer()
        return
    await cq.answer()
    await cq.message.answer(EDIT_HELP)


def _awaiting_edit(message: Message) -> bool:
    if message.from_user is None or message.chat.type != "private":
        return False
    ed = _editing.get(message.from_user.id)
    if ed is None:
        return False
    if time.time() - ed["at"] > EDIT_WAIT_S:
        _editing.pop(message.from_user.id, None)
        return False
    text = (message.text or "").strip().lower()
    if text.startswith("/") and text.split("@")[0] not in ("/cancel", "/отмена"):
        return False                       # other commands still work while a text is awaited
    return bool(message.text)


@router.message(_awaiting_edit)
async def on_edit_text(message: Message) -> None:
    ed = _editing.pop(message.from_user.id)
    if message.text.strip().lower() in ("/cancel", "/отмена", "отмена"):
        await message.answer("Текст не меняю.")
        return
    new = message.html_text.strip()
    if ed["where"] == "pending":
        item = _pending.get(ed["token"])
        if item is None or time.time() - item["at"] > PENDING_TTL_S:
            await message.answer("Превью устарело — набери /postnow ещё раз.")
            return
        items, preview = [], None
        for chat, tag, post in item["items"]:
            if post.lang == ed["lang"]:
                post = replace(post, text=post_edit.ensure_marks(new, post.lang, demo=post.demo, badge=_badge(post)))
                err = post_edit.check(post.text, photo=bool(post.photo))
                if err:
                    _editing[message.from_user.id] = {**ed, "at": time.time()}
                    await message.answer(err + " Пришли текст ещё раз или /cancel.")
                    return
                preview = preview or post
            items.append((chat, tag, post))
        item["items"] = items
        item["at"] = time.time()
        if preview is not None:
            await message.answer("Новый текст — так пост уйдёт:")
            try:
                await send(preview, *_dm(message))
            except TelegramBadRequest as exc:
                await message.answer(f"Telegram не принял текст: {html.escape(str(exc))}", parse_mode="HTML")
                return
        await _confirm(message, ed["token"])
        return
    pub = _published.get(ed["token"])
    if pub is None:
        await message.answer("Этот пост уже нельзя править отсюда.")
        return
    post = replace(pub["post"], text=post_edit.ensure_marks(new, pub["post"].lang, demo=pub["post"].demo,
                                                             badge=_badge(pub["post"])))
    err = post_edit.check(post.text, photo=bool(post.photo))
    if err:
        _editing[message.from_user.id] = {**ed, "at": time.time()}
        await message.answer(err + " Пришли текст ещё раз или /cancel.")
        return
    ok = await edit_published(message.bot, pub["chat"], pub["message_id"], post)
    if ok:
        pub["post"] = post
        await message.answer("Готово: текст поста в канале обновлён.")
    else:
        await message.answer("Telegram не дал изменить пост (удалён или у бота нет прав на редактирование).")


async def edit_published(bot, chat, message_id: int, post: Post, premium: bool | None = None) -> bool:
    """Replace the text of a published post, keeping its buttons; premium emoji first, plain on refusal."""
    from bot.services.channel_copy import premium as with_premium
    premium = premium_on() if premium is None else premium
    variants = [(with_premium(post.text), keyboard(post.kind, post.lang, True))] if premium else []
    variants.append((post.text, keyboard(post.kind, post.lang, False)))
    for text, kb in variants:
        try:
            if post.photo:
                await bot.edit_message_caption(chat_id=chat, message_id=message_id, caption=text,
                                               parse_mode="HTML", reply_markup=kb)
            else:
                await bot.edit_message_text(text, chat_id=chat, message_id=message_id, parse_mode="HTML",
                                            reply_markup=kb, disable_web_page_preview=True)
            return True
        except TelegramBadRequest as exc:
            if "not modified" in str(exc).lower():
                return True
            logger.warning("edit channel post %s/%s refused: %s", chat, message_id, exc)
    return False
