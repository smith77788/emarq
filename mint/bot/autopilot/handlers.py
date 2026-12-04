"""/autopilot: the owner's control panel (admins only)."""
from __future__ import annotations

import html
import time
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.autopilot import core

router = Router(name="mint_autopilot")

LABELS = {"hall": "🏟 Живой зал", "ai_cards": "🤖 Прогнозы ИИ", "round": "🌍 Мировой раунд", "charts": "📈 Графики",
          "retention": "🔔 Удержание игроков", "channel": "📣 Канал на автопилоте",
          "challenge": "🎯 Цели недели", "chats": "💬 Итоги в чатах",
          "welcome": "👋 Приветствие в группах", "comments": "💭 Ответы в комментариях",
          "results": "📊 Реальные результаты в канале"}
CAP_STEP = 50


async def _is_admin(uid: int) -> bool:
    return await core.is_owner(uid)


def _ago(ts: float, now: float) -> str:
    if not ts:
        return "—"
    s = int(now - ts)
    return f"{s} с назад" if s < 120 else f"{s // 60} мин назад"


async def panel(now: float | None = None) -> tuple[str, InlineKeyboardMarkup]:
    from bot.floor import store as hall_store
    now = time.time() if now is None else now
    lines = ["🛰 <b>Автопилот MINT</b>", ""]
    for name, svc in core.S.services.items():
        alive = svc.task is not None and not svc.task.done()
        silent = now - svc.last_beat > svc.hang_after if svc.last_beat else False
        icon = "🟢" if alive and not silent else "🟠" if alive else "🔴"
        recent = sum(1 for t in svc.restarts if now - t < core.RESTART_WINDOW_S)
        lines.append(f"{icon} {name}: пульс {_ago(svc.last_beat, now)}" + (f" · перезапусков {recent}" if recent else ""))
    if not core.S.services:
        lines.append("Сервисы ещё не зарегистрированы")
    try:
        live = await hall_store.count_live()
    except Exception:  # noqa: BLE001 — the table may not exist yet
        live = 0
    quotes = ("🟢 идут" if core.S.quote_ok and not core.S.fail_since
              else f"🔴 нет {int((now - core.S.fail_since) // 60)} мин" if core.S.fail_since else "—")
    lines += ["", f"🏟 Живых залов: {live} · лимит {core.live_cap()} из {core.configured_cap()} · правки ×{core.pace()}",
              f"📡 Котировки: {quotes}",
              f"📣 Канал: <code>{html.escape(core.S.settings.get('channel_id') or '—')}</code> · /apchannel ID — сменить",
              "", "<b>Последние события</b>"]
    for ev in await core.events(6):
        t = datetime.fromtimestamp(ev["at"], core.KYIV).strftime("%d.%m %H:%M")
        lines.append(f"{t} · {ev['service']}: {html.escape(ev['text'])}")
    rows = [[InlineKeyboardButton(text=("✅ " if core.enabled(f) else "⛔ ") + LABELS[f], callback_data=f"ap:t:{f}")]
            for f in core.FEATURES]
    rows.append([InlineKeyboardButton(text=f"➖ лимит {CAP_STEP}", callback_data="ap:cap:-"),
                 InlineKeyboardButton(text=f"➕ лимит {CAP_STEP}", callback_data="ap:cap:+")])
    rows.append([InlineKeyboardButton(text="🧹 Уборка сейчас", callback_data="ap:clean"),
                 InlineKeyboardButton(text="📊 Отчёт", callback_data="ap:report")])
    rows.append([InlineKeyboardButton(text="📣 Проверить канал (дайджест)", callback_data="ap:ch")])
    rows.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="ap:r")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("autopilot"))
async def cmd_autopilot(message: Message) -> None:
    if not await _is_admin(message.from_user.id):
        return
    text, kb = await panel()
    await message.answer(text, reply_markup=kb)


@router.message(Command("apchannel"))
async def cmd_channel(message: Message) -> None:
    """/apchannel -100123… — the channel the autopilot posts to (the bot must be its admin)."""
    if not await _is_admin(message.from_user.id):
        return
    arg = (message.text or "").split(maxsplit=1)[1:]
    raw = arg[0].strip() if arg else ""
    if not raw.lstrip("-").isdigit():
        await message.answer(f"Сейчас: <code>{html.escape(core.S.settings.get('channel_id') or '—')}</code>\n"
                             "Сменить: /apchannel -1001234567890 (бот должен быть админом канала)")
        return
    await core.set_setting("channel_id", raw, message.from_user.id)
    await message.answer(f"Канал автопилота: <code>{raw}</code>")


@router.message(Command("apresults"))
async def cmd_results(message: Message) -> None:
    """/apresults 127696[,…] [demo] — whose real Binodex trades the channel shows; /apresults off — stop."""
    if not await _is_admin(message.from_user.id):
        return
    from bot.autopilot import results
    args = (message.text or "").split()[1:]
    if not args:
        ids = ",".join(map(str, results.source_buids())) or "—"
        kind = "демо" if results.source_demo() else "реальный"
        await message.answer(
            f"Счёт(а) Binodex для постов с результатами: <code>{html.escape(ids)}</code> ({kind})\n"
            "Задать: /apresults 127696 (реальный счёт) или /apresults 127696 demo\n"
            "Выключить: /apresults off\n"
            "Публикуются только реальные сделки из синхронизации, включая минусы.")
        return
    if args[0].lower() == "off":
        await core.set_setting("results_buids", "", message.from_user.id)
        await message.answer("Посты с результатами выключены.")
        return
    ids = [x for x in args[0].replace(" ", "").split(",") if x]
    if not ids or not all(x.isdigit() for x in ids):
        await message.answer("Нужны числовые id Binodex через запятую, например: /apresults 127696")
        return
    demo = len(args) > 1 and args[1].lower() == "demo"
    await core.set_setting("results_buids", ",".join(ids), message.from_user.id)
    await core.set_setting("results_demo", "1" if demo else "0", message.from_user.id)
    await message.answer(f"Посты с результатами: счёт(а) <code>{','.join(ids)}</code>, "
                         f"{'демо' if demo else 'реальный'}. Серия — в 20:00, итог дня — в 09:30 по Киеву.")


@router.callback_query(F.data.startswith("ap:"))
async def cb_autopilot(cb: CallbackQuery) -> None:
    if not await _is_admin(cb.from_user.id):
        await cb.answer()
        return
    parts = cb.data.split(":")
    note = ""
    if parts[1] == "t" and len(parts) == 3 and parts[2] in core.FEATURES:
        on = await core.toggle(parts[2], cb.from_user.id)
        note = f"{LABELS[parts[2]]}: {'включено' if on else 'выключено'}"
    elif parts[1] == "cap" and len(parts) == 3:
        cap = core.configured_cap() + (CAP_STEP if parts[2] == "+" else -CAP_STEP)
        cap = max(core.CAP_MIN, min(core.CAP_MAX, cap))
        await core.set_setting("hall_cap", str(cap), cb.from_user.id)
        note = f"Лимит залов: {cap}"
    elif parts[1] == "clean":
        removed = await core.housekeeping()
        note = f"Удалено строк: {sum(removed.values())}"
    elif parts[1] == "ch":
        from bot.autopilot import channel
        res = await channel.publish("digest", cb.bot, time.time(), key=f"test-{int(time.time())}")
        note = {"posted": "Дайджест опубликован в канале", "skipped": "Нет котировок, пост пропущен",
                "off": "Канал выключен или ID не задан"}.get(res, "Не вышло: смотри «Последние события»")
    elif parts[1] == "report":
        await cb.answer()
        await cb.message.answer(await core.report())
        return
    await cb.answer(note)
    text, kb = await panel()
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:  # noqa: BLE001 — "not modified"
        pass
