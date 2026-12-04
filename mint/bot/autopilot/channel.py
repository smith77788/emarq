"""Autopilot stage 3: the MINT channel runs itself.

Three posts on a fixed Kyiv schedule, each at most once (``channel_post`` claims it
before sending, so a restart never posts twice):

* ``digest``  — 12:00 daily: best payouts, the market's movers, MINT AI's honest
  accuracy for the day (the same text as the inline digest card);
* ``evening`` — 19:00 daily: the Live Hall invite with the week's world table and a
  button that puts the hall into any chat;
* ``daystats`` — 09:30 daily: yesterday's real trades of the owner-named account
  (``/apresults``): profit-dynamics card, losses included; skipped with no trades;
* ``series``  — 20:00 daily: that account's latest real series as a trade-history card;
* ``weekly``  — Monday 10:30: last week's World Round top 3 with prizes and the
  Live Hall world top 3. Skipped (not faked) when nobody played.

A post is only sent inside its window (WINDOW_S after the scheduled time), so a
restart late in the evening does not publish the midday digest. A failed send
releases the claim, retries after RETRY_S and raises an owner alert.
Engagement only: no deposit pressure, every post carries the risk line.
"""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime, timedelta
import tempfile
from pathlib import Path

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

from bot.autopilot import core

logger = logging.getLogger(__name__)

WINDOW_S = 3 * 3600
RETRY_S = 600
SCHEDULE = {"digest": (None, 12, 0), "evening": (None, 19, 0), "weekly": (0, 10, 30),  # (weekday|None, h, m)
            "daystats": (None, 9, 30), "series": (None, 20, 0)}
# Photo posts from real trades (results.py); only scheduled once the owner names the account.
PHOTO_KINDS = ("daystats", "series")
RISK = "<i>Торговля связана с риском.</i>"

SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_post (
 kind TEXT NOT NULL, key TEXT NOT NULL, at INTEGER NOT NULL, message_id INTEGER,
 PRIMARY KEY(kind, key)
);
"""

_failed: dict[str, float] = {}


async def init() -> None:
    async with core.connection() as db:
        await db.executescript(SCHEMA)
        await db.commit()


def channel_id() -> int | None:
    raw = (core.S.settings.get("channel_id") or "").strip()
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


def due(kind: str, now: float) -> str | None:
    """The key of the ``kind`` post that should be out now (its window is open), else None."""
    weekday, hour, minute = SCHEDULE[kind]
    dt = datetime.fromtimestamp(now, core.KYIV)
    at = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if weekday is not None:
        at -= timedelta(days=(dt.weekday() - weekday) % 7)
    if not (at <= dt < at + timedelta(seconds=WINDOW_S)):
        return None
    return at.strftime("%Y-%m-%d")


async def _claim(kind: str, key: str, now: float) -> bool:
    async with core.connection() as db:
        cur = await db.execute("INSERT OR IGNORE INTO channel_post(kind,key,at) VALUES(?,?,?)", (kind, key, int(now)))
        await db.commit()
        return cur.rowcount == 1


async def _settle(kind: str, key: str, message_id: int | None) -> None:
    async with core.connection() as db:
        if message_id is None:
            await db.execute("DELETE FROM channel_post WHERE kind=? AND key=?", (kind, key))
        else:
            await db.execute("UPDATE channel_post SET message_id=? WHERE kind=? AND key=?", (message_id, kind, key))
        await db.commit()


async def posted(limit: int = 10) -> list[dict]:
    async with core.connection() as db:
        rows = await (await db.execute("SELECT * FROM channel_post ORDER BY at DESC LIMIT ?", (limit,))).fetchall()
    return [dict(r) for r in rows]


# ─────────────────────────── what goes out ───────────────────────────

async def _bot_url(bot) -> str:
    from bot.config import settings
    base = (settings.bot_public_url or "").rstrip("/")
    if not base:
        me = await bot.me()
        base = f"https://t.me/{me.username}"
    return base


def _medal(i: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"{i}.")


async def build(kind: str, bot, now: float) -> tuple[str, InlineKeyboardMarkup, LinkPreviewOptions] | None:
    """(text, keyboard, preview) of a post, or None when there is honestly nothing to say."""
    from bot.config import settings
    from bot.floor import store as hall
    from bot.league import store as lg
    url = await _bot_url(bot)
    # Channel posts may carry only url buttons: Telegram rejects switch_inline_query there.
    open_btn = InlineKeyboardButton(text="🚀 Открыть MINT", url=f"{url}?start=channel")
    cats_btn = InlineKeyboardButton(text="🤖 Прогноз MINT AI и пары", url=f"{url}?start=cats")
    hall_btn = InlineKeyboardButton(text="🏟 Запустить зал в своём чате", url=f"{url}?startgroup=league")
    no_preview = LinkPreviewOptions(is_disabled=True)

    if kind == "digest":
        from bot.inline_menu import extras, menu
        pairs = await menu.load_pairs()
        if not pairs:
            return None                                     # no quotes: no digest rather than an empty one
        me = await bot.me()
        x = menu.Ctx(tg_id=0, lang="ru", bot=me.username or "", img_base=(settings.webapp_base or "").rstrip("/"))
        card = await extras.digest_card(x, pairs, now)
        msg = card.input_message_content
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [cats_btn], [open_btn]])
        return msg.message_text, kb, msg.link_preview_options or no_preview

    if kind == "evening":
        if not core.enabled("hall"):
            return None                                     # the hall is switched off: don't invite into it
        top = await hall.world(lg.week_key(now), limit=3)
        lines = ["🏟 <b>Вечер Живого зала</b>", "",
                 "Весь чат играет одной командой: каждые 90 секунд голосуете вверх или вниз, "
                 "через минуту реальная котировка решает раунд. Против вас играет MINT AI.", ""]
        if top:
            lines.append("<b>Мировая таблица залов этой недели</b>")
            lines += [f"{_medal(i)} {html.escape(r['name'] or 'MINT')} · {r['wins']}–{r['losses']}"
                      for i, r in enumerate(top, 1)]
        else:
            lines.append("На этой неделе таблица ещё пустая: первый зал сразу попадает в топ.")
        lines += ["", "Как начать: в любом чате напиши <code>@" + html.escape((await bot.me()).username or "") +
                  " зал</code> и отправь карточку.", "", RISK]
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [hall_btn], [open_btn]])
        return "\n".join(lines), kb, no_preview

    if kind == "weekly":
        week = lg.week_key(now - 3 * 86400)                 # Monday → the week that just closed
        league = await lg.board(week, limit=3)
        halls = await hall.world(week, limit=3)
        if not league and not halls:
            return None
        lines = [f"🏁 <b>Итоги недели {week}</b>", ""]
        if league:
            lines.append("<b>🌍 Мировой раунд</b>")
            for i, r in enumerate(league, 1):
                prize = f" · приз {lg.PRIZES[i - 1]} Минтов" if i <= len(lg.PRIZES) else ""
                lines.append(f"{_medal(i)} {html.escape(r['name'])} · {r['points']} из {r['resolved']}{prize}")
            lines.append("")
        if halls:
            lines.append("<b>🏟 Живые залы</b>")
            lines += [f"{_medal(i)} {html.escape(r['name'] or 'MINT')} · {r['wins']}–{r['losses']}"
                      for i, r in enumerate(halls, 1)]
            lines.append("")
        lines += ["Новая неделя уже идёт, таблицы с нуля.", "", RISK]
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🌍 Сыграть раунд", url=f"{url}?start=channel")], [hall_btn]])
        return "\n".join(lines), kb, no_preview
    raise KeyError(kind)


async def build_photo(kind: str, bot, now: float) -> tuple[str, str, InlineKeyboardMarkup] | None:
    """(png path, caption, keyboard) of a real-results post, or None when there are no real trades."""
    from bot.autopilot import results, results_card
    url = await _bot_url(bot)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚀 Открыть бота", url=f"{url}?start=channel")]])
    var = Path(tempfile.gettempdir()) / "mint-results"   # rendered cards are disposable
    if kind == "daystats":
        s = await results.day_stats(now)
        if s is None:
            return None
        path = await asyncio.to_thread(results_card.render_day, s, var / "channel_daystats.png")
        return str(path), results.day_caption(s), kb
    if kind == "series":
        s = await results.series(now)
        if s is None:
            return None
        path = await asyncio.to_thread(results_card.render_series, s, var / "channel_series.png")
        return str(path), results.series_caption(s), kb
    raise KeyError(kind)


async def publish(kind: str, bot, now: float, key: str | None = None) -> str:
    """Post ``kind`` once for ``key``. Returns posted / skipped / duplicate / failed / off."""
    chat = channel_id()
    if chat is None or not core.enabled("channel"):
        return "off"
    key = key or datetime.fromtimestamp(now, core.KYIV).strftime("%Y-%m-%d")
    if not await _claim(kind, key, now):
        return "duplicate"
    try:
        built = await (build_photo if kind in PHOTO_KINDS else build)(kind, bot, now)
        if built is None:
            await _settle(kind, key, 0)                     # nothing honest to post: remember, don't retry
            await core.event("info", "channel", f"{kind} {key}: пропущен, нет данных", now)
            return "skipped"
        if kind in PHOTO_KINDS:
            from aiogram.types import FSInputFile
            path, caption, kb = built
            msg = await bot.send_photo(chat, FSInputFile(path), caption=caption, reply_markup=kb, parse_mode="HTML")
        else:
            text, kb, preview = built
            msg = await bot.send_message(chat, text, reply_markup=kb, parse_mode="HTML",
                                         link_preview_options=preview)
    except Exception as exc:  # noqa: BLE001 — any failure: release, retry later, tell the owner
        await _settle(kind, key, None)
        _failed[kind] = now
        logger.warning("channel post %s failed: %s", kind, exc)
        await core.event("error", "channel", f"{kind}: {type(exc).__name__}: {exc}"[:300], now)
        await core.alert("channel", f"Канал {chat}: пост «{kind}» не ушёл ({type(exc).__name__}: {exc}). "
                         + _hint(exc) + " Повторю через 10 минут.", now)
        return "failed"
    await _settle(kind, key, int(getattr(msg, "message_id", 0) or 0))
    await core.event("info", "channel", f"{kind} {key}: опубликован", now)
    return "posted"


def _hint(exc: Exception) -> str:
    """What the owner can do about it: only access errors are about the bot's rights."""
    from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
    text = str(exc).lower()
    if isinstance(exc, TelegramForbiddenError) or "not enough rights" in text or "chat not found" in text \
            or "need administrator" in text:
        return "Проверь, что бот — админ канала с правом публикации."
    if isinstance(exc, TelegramBadRequest):
        return "Это ошибка в самом посте (кнопки или текст), а не в правах бота: её нужно исправить в коде."
    return "Похоже на временный сбой связи с Telegram."


async def tick(bot, now: float | None = None) -> list[tuple[str, str]]:
    now = time.time() if now is None else now
    out = []
    from bot.autopilot import results
    for kind in SCHEDULE:
        if kind in PHOTO_KINDS and not results.configured():
            continue
        key = due(kind, now)
        if key is None or now - _failed.get(kind, 0) < RETRY_S:
            continue
        out.append((kind, await publish(kind, bot, now, key)))
    return out


async def loop(bot) -> None:
    while True:
        core.beat("channel")
        try:
            await tick(bot)
        except Exception:  # noqa: BLE001 — the loop must survive any single failure
            logger.exception("channel tick failed")
        await asyncio.sleep(60)
