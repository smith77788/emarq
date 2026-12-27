"""/pushdiag — владельцу в личку: что с каждой рассылкой лидам и автопостами.

Только читает: тумблеры, состояние планировщиков (push_health), журнал push_log за сутки
и наличие того, без чего пуш не уходит (картинка «итоги дня» через Chromium, медиа, ссылки).
Никому, кроме спросившего владельца, ничего не отправляет и в базу не пишет."""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import aiosqlite
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from bot.config import settings

logger = logging.getLogger(__name__)
router = Router(name="push_diag")
_KYIV = ZoneInfo("Europe/Kyiv")

# движок (модуль планировщика) → (название, ключ тумблера или None, кем глушится при диспетчере)
ENGINES: tuple[tuple[str, str, str | None, bool], ...] = (
    ("push_dispatch", "Диспетчер основы (резы, промо, канал, колесо, Лео)", "dispatch", False),
    ("warm_push", "Прогрев по воронке", "warm", False),
    ("stuck_push", "Зависание (сумма / мало / демо пустое)", None, False),
    ("calibration_push", "Калибровка после демо", None, False),
    ("dep_push", "Задепавшим", None, False),
    ("result_push", "Итоги дня (старый планировщик)", "result", True),
    ("wheel_push", "Колесо: «снова открыто» (старый)", "wheel", True),
    ("wheel_announce", "Колесо: разовый анонс", "wheel_announce", True),
    ("silent_push", "Фидбек после 24 ч тишины (старый)", "silent", True),
    ("relaunch", "Перезапуск на новую версию", "relaunch", False),
    ("channel_posts", "Автопосты в канал", "channel_posts", False),
    ("channel_watch", "Репост из канала-источника", "channel_repost", False),
)


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts, _KYIV).strftime("%d.%m %H:%M")


def _ago(ts: float, now: float) -> str:
    s = int(now - ts)
    if s < 120:
        return f"{s} с назад"
    if s < 7200:
        return f"{s // 60} мин назад"
    if s < 172800:
        return f"{s // 3600} ч назад"
    return f"{s // 86400} дн назад"


def chromium_check() -> str:
    """Пробный запуск Chromium (им рисуется картинка «итоги дня»). '' — работает."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = p.chromium.launch(args=["--no-sandbox"])
            br.close()
    except Exception as exc:  # noqa: BLE001
        first = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
        return f"{type(exc).__name__}: {first}"[:200]
    return ""


def media_lines() -> list[str]:
    from bot.services import base_push_texts as bp
    from bot.services import channel_push_texts as ch
    from bot.services import wheel_announce, wheel_push
    fids = bp._load(bp._FID_FILE)
    out = []
    for pid, src in bp.PROMOS:
        if src.is_file():
            out.append(f"✅ Кружок промо {pid}: файл есть")
        elif fids.get(pid):
            out.append(f"✅ Кружок промо {pid}: файла нет, но он уже загружен в Telegram")
        else:
            out.append(f"⚠️ Кружок промо {pid}: файла {src.name} нет — промо уходит только текстом")
    for name, path in (("Видео колеса «снова открыто»", wheel_push.VIDEO),
                       ("Видео анонса колеса", wheel_announce.VIDEO)):
        out.append(f"{'✅' if path.is_file() else '❌'} {name}" + ("" if path.is_file() else f": нет {path.name}"))
    missing = [p.name for p in ch.PHOTOS.values() if not p.is_file()]
    out.append("✅ Картинки «подпишись на канал»" if not missing
               else f"⚠️ Картинки «подпишись на канал»: нет {', '.join(missing)} — уходит текстом")
    out.append("✅ Ссылка на канал задана" if ch.channel_url()
               else "⚠️ Ссылка на канал не задана — пуш «подпишись» без рабочей кнопки")
    return out


async def push_log_lines(now: float) -> list[str]:
    from bot.db import database as db
    since = int(now) - 86400
    try:
        async with aiosqlite.connect(db._db_file(), timeout=5) as conn:
            rows = await (await conn.execute(
                "SELECT kind, COUNT(*) FROM push_log WHERE ts >= ? GROUP BY kind ORDER BY 2 DESC",
                (since,))).fetchall()
            last = await (await conn.execute(
                "SELECT kind, ts FROM push_log ORDER BY ts DESC LIMIT 1")).fetchone()
    except Exception as exc:  # noqa: BLE001
        return [f"Журнал пушей не прочитан: {type(exc).__name__}"]
    total = sum(int(r[1]) for r in rows)
    out = [f"Пушей лидам за 24 ч: <b>{total}</b>"]
    if rows:
        out.append(", ".join(f"{html.escape(str(k))} {n}" for k, n in rows[:12]))
    out.append(f"Последний пуш: {_when(last[1])} ({html.escape(str(last[0]))})" if last
               else "Последний пуш: ни одного в журнале")
    return out


def engine_lines(now: float) -> list[str]:
    from bot.services import push_dispatch, push_health, runtime_flags
    snap = push_health.snapshot()
    dispatcher = push_dispatch.enabled()
    out = []
    for mod, title, flag, yields in ENGINES:
        on = runtime_flags.is_on(flag) if flag else True
        st = snap.get(mod)
        if not on:
            head = f"⚪️ {title}: выключен"
        elif yields and dispatcher:
            head = f"⚪️ {title}: молчит, его работу делает диспетчер"
        else:
            head = f"🟢 {title}"
        parts = [head]
        if not on or (yields and dispatcher):
            pass                                      # круги у выключенного движка пустые
        elif st is None or not st.last_tick_at:
            parts.append("круга ещё не было")
        else:
            parts.append(f"круг {_ago(st.last_tick_at, now)}, ушло {st.last_sent}, всего {st.sent_total}")
        if st and st.last_error:
            parts.append(f"ошибка {_ago(st.last_error_at, now)}: {html.escape(st.last_error)}")
        if st:
            parts += [html.escape(v) for v in st.notes.values()]
        out.append(" · ".join(p for p in parts if p))
    if dispatcher and push_dispatch.paused_until() > now:
        out.append(f"⏸ Диспетчер на паузе до {_when(push_dispatch.paused_until())} (сбои связи с Telegram)")
    if dispatcher and push_dispatch.render_paused_until() > now:
        out.append(f"⏸ Резы на паузе до {_when(push_dispatch.render_paused_until())}: картинка не собирается")
    return out


async def report(now: float | None = None, check_browser: bool = True) -> str:
    from bot.services import push_health, runtime_flags
    now = time.time() if now is None else now
    lines = [f"<b>Диагностика рассылок</b> · {_when(now)} (Киев)",
             f"Бот запущен {_ago(push_health.STARTED_AT, now)}",
             "🛑 СТОП-КРАН: все рассылки на паузе" if runtime_flags.pushes_halted() else "Стоп-кран: не активен",
             ""]
    lines += await push_log_lines(now)
    lines += ["", "<b>Планировщики</b>"] + engine_lines(now)
    lines += ["", "<b>Без чего пуш не уходит</b>"]
    if check_browser:
        err = await asyncio.wait_for(asyncio.to_thread(chromium_check), timeout=60)
        lines.append("✅ Картинка «итоги дня» (Chromium) собирается" if not err
                     else f"❌ Картинка «итоги дня» не собирается — резы не уходят: {html.escape(err)}")
    lines += media_lines()
    return "\n".join(lines)


@router.message(Command("pushdiag"))
async def cmd_pushdiag(message: Message) -> None:
    from bot.autopilot import core
    if not message.from_user:
        return
    uid = message.from_user.id

    async def current_owner() -> bool:
        if message.chat.type != "private" or message.chat.id != uid:
            return False
        try:
            return await core.is_owner(uid)
        except Exception:  # noqa: BLE001 — no authorization on an unavailable role check
            logger.warning("pushdiag owner check unavailable")
            return False

    if not await current_owner():
        return
    await message.answer("Собираю диагностику рассылок, до минуты…")
    # Acknowledgement awaits transport; ownership may have changed before the read.
    if not await current_owner():
        return
    try:
        text = await report()
    except Exception:  # noqa: BLE001 — do not export the exception or its arguments
        logger.warning("pushdiag report unavailable")
        text = "Диагностика не собралась. Попробуйте позже."
    chunk = ""
    for line in text.split("\n"):  # по строкам, чтобы не резать HTML-теги
        if chunk and len(chunk) + len(line) > 3900:
            # The report can take a minute, and a prior send can await network I/O.
            # Recheck the existing owner authority before releasing each chunk.
            if not await current_owner():
                return
            await message.answer(chunk, parse_mode="HTML", disable_web_page_preview=True)
            chunk = ""
        chunk += line[:3900] + "\n"
    if chunk.strip() and await current_owner():
        await message.answer(chunk, parse_mode="HTML", disable_web_page_preview=True)
