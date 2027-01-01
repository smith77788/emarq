"""Binodex Auto Trader — Telegram bot entrypoint (aiogram 3.x).

Phase 1: lead funnel welcome + live partner stats for admins.
Trading (Broker API / OAuth) is wired separately once creds land.
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.methods import GetUpdates
from aiogram.types import MenuButtonDefault, MenuButtonWebApp, Message, WebAppInfo

from bot import channel_join, registration, warmup
from bot.config import settings
from bot.db.database import init_db
from bot.middleware.action_log import ActionLog
from bot.middleware.i18n import I18nMiddleware
from bot.middleware.reg_gate import RegGate
from bot.middleware.stale_buttons import CustomEmojiSniffer, DoubleTapGate
from bot.services.partner_api import PartnerApi, PartnerApiError
from bot.services import (calibration_push, dep_push, relaunch, result_push, stuck_push, warm_push, wheel_announce,
                          wheel_push, silent_push)
from bot.db.database import funnel_counts, funnel_macro
from bot.services.lead_tracker import drops_card, journey_card
from bot.services.background import spawn

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("binodex.bot")

router = Router()


async def _respect_polling_retry_after(make_request, bot, method):
    """Wait out Telegram's polling limit before aiogram applies its general backoff."""
    try:
        return await make_request(bot, method)
    except TelegramRetryAfter as exc:
        if isinstance(method, GetUpdates):
            await asyncio.sleep(exc.retry_after)
        raise


def _is_admin(tg_id: int) -> bool:
    return tg_id in settings.admin_ids


_ADMIN_INBOX = Path(__file__).resolve().parent.parent / "var" / "admin_inbox"


@router.message(F.photo | F.document, F.from_user.id.in_(settings.admin_ids))
async def admin_inbox(message: Message) -> None:
    """Скрины/фото от ШЕФа в бота → var/admin_inbox/ (чтобы разработка могла их открыть)."""
    _ADMIN_INBOX.mkdir(parents=True, exist_ok=True)
    if message.photo:
        file_id, name = message.photo[-1].file_id, f"{message.message_id}.jpg"
    else:
        doc = message.document
        file_id, name = doc.file_id, f"{message.message_id}_{Path(doc.file_name or 'file').name}"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dst = _ADMIN_INBOX / f"{stamp}_{name}"
    try:
        f = await message.bot.get_file(file_id)
        await message.bot.download_file(f.file_path, dst)
    except Exception as exc:  # noqa: BLE001 — не уронить бота из-за файла
        logger.warning("admin inbox save failed: %s", exc)
        await message.answer("⚠️ Не смог сохранить файл")
        return
    if message.caption:
        dst.with_suffix(dst.suffix + ".txt").write_text(message.caption, encoding="utf-8")
    await message.answer("✅ Сохранил для разработки", disable_notification=True)


async def _render_stats() -> str:
    async with PartnerApi(settings.partner_api_url, settings.partner_api_key) as api:
        o = await api.stats_overall()
        t = await api.stats_today()
    return (
        "📊 <b>Статистика Binodex</b>\n\n"
        "<b>Всего:</b>\n"
        f"• Клики: {o.clicks}\n"
        f"• Регистрации: {o.registrations}\n"
        f"• FTD: {o.ftd}\n"
        f"• Депозиты: {o.deposits_count} (crypto {o.deposits_crypto} / card {o.deposits_card}"
        + (f" / card RU {o.deposits_card_ru}" if o.deposits_card_ru else "") + ")\n\n"
        "<b>Сегодня:</b>\n"
        f"• Клики: {t.get('clicks', 0)}\n"
        f"• Регистрации: {t.get('registrations', 0)}\n"
        f"• Депозиты: {t.get('depositsCount', 0)}\n"
        f"• Трейдеры: {t.get('traders', 0)}"
    )


from bot.services.funnel_labels import _FUNNEL_STEPS, _STEP_LABEL  # noqa: E402 — общие с мини-апп админкой


async def _render_funnel() -> str:
    macro = await funnel_macro()
    counts = await funnel_counts()
    total = macro["total"] or 1
    reg_rate = macro["registered"] / total * 100
    dep_rate = macro["deposited"] / macro["registered"] * 100 if macro["registered"] else 0.0
    L = ["📊 <b>ВОРОНКА MINT</b>\n",
         f"Всего лидов: <b>{macro['total']}</b>",
         f"Зарегалось: <b>{macro['registered']}</b> ({reg_rate:.1f}%)",
         f"Задепало: <b>{macro['deposited']}</b> ({dep_rate:.1f}% от реги)",
         f"Под трекингом подшагов: <b>{macro['tracked']}</b>\n",
         "<b>Где сейчас стоят (подшаги):</b>"]
    tracked_steps = [(s, counts[s]) for s in _FUNNEL_STEPS if counts.get(s)]
    if tracked_steps:
        peak = max(tracked_steps, key=lambda x: x[1])[0]
        for s, n in tracked_steps:
            mark = " 🔴" if s == peak else ""
            L.append(f"  {_STEP_LABEL.get(s, s)}: <b>{n}</b>{mark}")
        L.append(f"\n🔴 Главный затык: <b>{_STEP_LABEL.get(peak, peak)}</b>")
    else:
        L.append("  (подшаги накопятся по мере действий лидов после включения трекинга)")
    return "\n".join(L)


@router.message(Command("funnel"))
async def cmd_funnel(message: Message) -> None:
    if not _is_admin(message.from_user.id):
        return
    await message.answer(await _render_funnel())


@router.message(Command("journey"))
async def cmd_journey(message: Message, command: CommandObject) -> None:
    """/journey <tg_id> — хронология лида: каждый клик + входы в подшаги (Kyiv)."""
    if not _is_admin(message.from_user.id):
        return
    arg = (command.args or "").strip()
    if not arg.isdigit():
        await message.answer("Формат: <code>/journey 123456789</code>")
        return
    card = await journey_card(int(arg))
    await message.answer(card or f"По лиду <code>{arg}</code> действий нет.")


@router.message(Command("drops"))
async def cmd_drops(message: Message, command: CommandObject) -> None:
    """/drops [часы_тишины=1] [дней=7] — после какой кнопки лиды пропадают."""
    if not _is_admin(message.from_user.id):
        return
    parts = (command.args or "").split()
    idle_h = int(parts[0]) if parts and parts[0].isdigit() else 1
    days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 7
    await message.answer(await drops_card(idle_h, days))


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    if not _is_admin(message.from_user.id):
        return
    try:
        await message.answer(await _render_stats())
    except PartnerApiError as exc:
        logger.error("stats failed: %s", exc)
        await message.answer(f"⚠️ Не удалось получить статистику: {html.escape(str(exc))}")


KYIV = ZoneInfo("Europe/Kyiv")
DAILY_STATS_HOUR = 10  # 10:00 Kyiv — утренняя сводка админам


async def _daily_stats_loop(bot: Bot) -> None:
    """Раз в сутки (10:00 Kyiv) слать админам сводку — без спама на рестарте."""
    while True:
        now = datetime.now(KYIV)
        nxt = now.replace(hour=DAILY_STATS_HOUR, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        try:
            text = "☀️ <b>MINT — сводка за сутки</b>\n\n" + await _render_stats()
        except PartnerApiError as exc:
            text = f"☀️ MINT daily (стата недоступна: {exc})"
        for admin_id in settings.admin_ids:
            try:
                await bot.send_message(admin_id, text)
            except Exception as exc:  # noqa: BLE001 — one admin must not kill the loop
                logger.warning("daily ping to %s failed: %s", admin_id, exc)


_BG: list[asyncio.Task] = []


async def main(*, ready: asyncio.Event | None = None) -> None:
    if not settings.telegram_bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN missing in .env")
    bot = Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode="HTML"),
    )
    try:
        identity = await bot.get_me()
        settings.bot_public_url = f"https://t.me/{identity.username}"
        from bot.premium_emoji import refresh_brand_pack
        await refresh_brand_pack(bot)
        await bot.delete_webhook(drop_pending_updates=False)
    except BaseException:
        await bot.session.close()
        raise
    # FSM в SQLite: рестарт не сбрасывает «жду сумму» / выбранную пару (23.11.2026)
    from bot.db.database import _db_file
    from bot.db.fsm_storage import SQLiteStorage
    dp = Dispatcher(storage=SQLiteStorage(_db_file()))
    # Антиспам ПЕРВЫМ (ШЕФ 27.11): бан/автобан ссылок/антифлуд — до логов, инбокса и хендлеров.
    from bot.services import antispam
    dp.message.outer_middleware(antispam.SpamGate())
    dp.callback_query.outer_middleware(antispam.SpamGate())
    bot.session.middleware(antispam.BannedSendGuard())  # исходящее забаненным не уходит
    from bot.middleware.brand_emoji import BrandEmojiMiddleware
    bot.session.middleware(BrandEmojiMiddleware())
    bot.session.middleware(_respect_polling_retry_after)
    # i18n OUTER: ставит язык лида в ContextVar до фильтрации — чтобы t() по всему
    # коду (включая reply-кнопки и FSM-шаги) уже знал локаль.
    dp.message.outer_middleware(I18nMiddleware())
    dp.callback_query.outer_middleware(I18nMiddleware())
    # Лог каждого клика/команды/сообщения лида (OUTER — ловит и клики без хендлера).
    dp.message.outer_middleware(ActionLog())
    dp.callback_query.outer_middleware(ActionLog())
    dp.callback_query.middleware(DoubleTapGate())  # drop double-taps / in-flight re-taps
    # единый путь: не регавшийся лид без 1-го уровня разминки — только в разминку (ШЕФ 23.11)
    dp.callback_query.middleware(RegGate())
    # OUTER: fires on every message before filtering, so stickers/emoji with no
    # handler are still captured.
    dp.message.outer_middleware(CustomEmojiSniffer())
    from bot.services.inbox import router as inbox_router
    from bot.services.lead_msg_alert import reply_router as lead_reply_router
    dp.include_router(inbox_router)  # ПЕРВЫМ: группа-инбокс (тема на лида) — её сообщения никуда дальше
    dp.include_router(lead_reply_router)  # ответ ШЕФА реплаем на алерт → лиду
    from bot.services.quick_replies import router as quick_replies_router
    dp.include_router(quick_replies_router)  # «⚡ Быстрый ответ»: шаблоны саппорта по категориям
    from bot.admin_console import router as admin_router
    dp.include_router(admin_router)
    from bot.editor import bot_feed
    dp.include_router(bot_feed.router)
    from bot.editor.profit_handlers import router as profit_router
    dp.include_router(profit_router)
    extras = settings.mint_extras_enabled  # ШЕФ 09.12: по умолчанию — ровно загруженный MINT, без надстроек
    from bot.services.channel_repost import router as channel_repost_router
    dp.include_router(channel_repost_router)  # посты канала-источника → наш канал (тумблер, выкл. по умолчанию)
    from bot.autopilot.sources import router as sources_router
    dp.include_router(sources_router)  # /sources — откуда пришли игроки (только владельцам, не рассылка)
    from bot.services.channel_posts import router as channel_posts_router
    dp.include_router(channel_posts_router)  # /postpreview — пост канала владельцу в личку (в канал не идёт)
    from bot.services.push_diag import router as push_diag_router
    dp.include_router(push_diag_router)  # /pushdiag — владельцу: что с каждой рассылкой (только чтение)
    # ШЕФ 09.12: inline-меню остаётся всегда — в формате MINT (пары, выплаты, посты), без раундов/зала.
    from bot.inline_menu.menu import router as inline_menu_router
    dp.include_router(inline_menu_router)  # inline-меню (@бот в любом чате) + ?start=cats — ДО registration
    if extras:
        from bot.editor.handlers import router as editor_router
        dp.include_router(editor_router)
        from bot.autopilot.handlers import router as autopilot_router
        dp.include_router(autopilot_router)  # /autopilot — пульт владельца (только админы)
        from bot.autopilot.retention import router as retention_router
        dp.include_router(retention_router)  # 🔕 rt:off и /notify — отписка/возврат личных поводов
        from bot.autopilot.challenge import router as challenge_router
        dp.include_router(challenge_router)  # /challenge — личная цель недели
        from bot.autopilot.chats import router as chats_router
        dp.include_router(chats_router)  # /mint_quiet, /mint_loud — админ чата про итоги недели
        from bot.floor.handlers import router as hall_router
        dp.include_router(hall_router)  # Живой зал: живое inline-сообщение, чат торгует командой
        from bot.league.handlers import router as league_router
        dp.include_router(league_router)  # Мировой раунд: /league, inline-карточки, лиги чатов
    dp.include_router(warmup.router)  # разминка до регистрации (wu:*) — ДО registration
    dp.include_router(registration.router)
    dp.include_router(channel_join.router)  # канал: автоприём заявок + привет лиду
    if extras:
        from bot.autopilot.community import router as community_router
        dp.include_router(community_router)  # привет в новых группах + ответы в комментариях канала
    dp.include_router(router)
    dp.include_router(warmup.fallback_router)  # ПОСЛЕДНИМ: свободный текст лида в разминке
    await init_db()
    await antispam.load()
    from bot.editor import store as editor_store
    await editor_store.init()
    daily_plan = await editor_store.upgrade_autopilot_schedule()
    if daily_plan:
        logger.info("Editorial schedule ready: %d channel editions/day, %d bot editions/day", *daily_plan)
    from bot.editor.profit_web import recover as recover_profit_web
    await recover_profit_web()
    from bot.editor.content_automation import scheduler as content_scheduler
    spawn(content_scheduler(), name='content_studio')
    from bot.league import store as league_store
    await league_store.init()
    from bot.floor import store as hall_store
    await hall_store.init()
    from bot.inline_menu import store as inline_store
    await inline_store.init()
    from bot.autopilot import core as autopilot
    await autopilot.init()
    from bot.autopilot import channel as autopilot_channel, retention as autopilot_retention
    await autopilot_retention.init()
    await autopilot_channel.init()
    from bot.autopilot import challenge as autopilot_challenge, chats as autopilot_chats
    await autopilot_challenge.init()
    await autopilot_chats.init()
    from bot.autopilot import community as autopilot_community
    await autopilot_community.init()
    from bot import admin_access
    await admin_access.init()
    from bot.services import bot_links
    await bot_links.init()  # ссылки из «Администрирование → Ссылки» перекрывают .env
    from bot.services import runtime_flags
    await runtime_flags.init()  # тумблеры рассылок и стоп-кран из админки
    logger.info("Editorial custom emoji enabled: %s", settings.channel_premium_emoji)
    from bot.services import admin_ops
    await admin_ops.init()  # журнал Минтов, заметки, история рассылок из панели
    from bot.admin_console import commands as admin_commands
    for admin_uid in settings.admin_ids:
        try:
            await admin_commands(bot, admin_uid)
        except Exception:
            logger.warning("Could not update scoped admin commands")
    # Глобальная кнопка меню — «Войти в приложение» = наша мини-апп регистрации/входа, а не список
    # команд. «Платформа» в обход нашей реги по-прежнему не светится (ШЕФ 22.11): её ставит
    # registration.set_platform_menu только зарегистрированным. На /start кнопка входа
    # переставляется на языке лида (registration.set_login_menu).
    from bot.i18n import t
    from bot.registration import login_app_url
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
            text=t("menu_login", lang="ru"), web_app=WebAppInfo(url=login_app_url("ru")))
            if settings.webapp_base else MenuButtonDefault())
    except Exception as exc:  # noqa: BLE001
        logger.warning("default menu button set failed: %s", exc)
    background_before = set(asyncio.all_tasks())
    from bot.command_menu import ensure_public_commands
    spawn(ensure_public_commands(bot), name="public-slash-commands")
    from bot.editor.service import scheduler as editor_scheduler
    spawn(editor_scheduler(bot, legacy_enabled=extras), name="channel_editor")
    spawn(bot_feed.scheduler(bot), name="editorial_bot_feed")
    if extras:
        # Автопилот держит вирусный слой сам: сторожевой таймер перезапускает упавшие/зависшие сервисы.
        from bot.league.service import scheduler as league_scheduler
        from bot.floor.engine import loop as hall_loop
        from bot.inline_menu.live_ai import loop as inline_ai_loop
        autopilot.register("hall", lambda: hall_loop(bot), period=5)          # Живой зал: общий раунд, живые правки
        autopilot.register("ai_cards", lambda: inline_ai_loop(bot), period=5)  # прогнозы MINT AI в чатах
        autopilot.register("round", lambda: league_scheduler(bot), period=5)  # итоги прогнозов + недельные призы
        autopilot.register("retention", lambda: autopilot_retention.loop(bot), period=600)  # личные поводы вернуться
        autopilot.register("channel", lambda: autopilot_channel.loop(bot), period=60)       # канал: дайджест/вечер/итоги
        autopilot.register("challenge", lambda: autopilot_challenge.loop(bot), period=300)  # личные цели недели + награды
        autopilot.register("chats", lambda: autopilot_chats.loop(bot), period=120)          # итоги недели в чат-лигах
        spawn(autopilot.run(bot), name="autopilot")
    from bot.services import channel_posts
    spawn(channel_posts.scheduler_loop(bot))  # автопосты в наш канал (тумблер, выкл. по умолчанию)
    from bot.services import channel_watch
    spawn(channel_watch.scheduler_loop(bot))  # посты публичного канала-референса (t.me/s) → наш канал
    spawn(_daily_stats_loop(bot))  # daily summary, no startup spam
    spawn(result_push.scheduler_loop(bot))  # сквозной result-пуш 2×/день
    spawn(warm_push.scheduler_loop(bot))    # прогрев по подучасткам воронки
    spawn(calibration_push.scheduler_loop(bot))  # калибровка: 7 мин тишины после демо
    spawn(stuck_push.scheduler_loop(bot))  # зависание (сумма/мало/голый): 10 мин тишины
    spawn(dep_push.scheduler_loop(bot))    # задепавшие: 3 дня тишины → 1 пуш/день ×3
    spawn(wheel_push.scheduler_loop(bot))   # «Фортуна снова открыта» на каждый заряд
    spawn(wheel_announce.scheduler_loop(bot))  # разовый анонс колеса всем (флаг)
    spawn(relaunch.scheduler_loop(bot))  # перезапуск на новую версию (флаг var/relaunch.on)
    spawn(silent_push.scheduler_loop(bot))  # «Лео-фидбек»: 24ч тишины + не писал (флаг var/silent_push.on)
    from bot.services import push_dispatch
    spawn(push_dispatch.scheduler_loop(bot))  # ДИСПЕТЧЕР основы (флаг var/push_dispatch.on, ШЕФ 26.11)
    from bot.services.inbox import backfill_controls
    from bot.services import trade_sync
    await trade_sync.ensure_table()  # фиксирует mark_from (с этого момента: бот / руками)
    spawn(trade_sync.scheduler_loop(bot))  # сделки лидов демо/реал → trades (dash + инбокс)
    spawn(backfill_controls(bot))
    from bot.services.inbox import upgrade_control_kb
    spawn(upgrade_control_kb(bot))  # старым закрепам — кнопка «Торговля сейчас»  # инбокс: закреплённая «Закрыть тему» в старых темах
    logger.info("starting polling as admin_ids=%s", settings.admin_ids)
    async def mark_ready(**_kwargs) -> None:
        if ready is not None:
            ready.set()

    dp.startup.register(mark_ready)
    before = background_before
    try:
        await dp.start_polling(bot, handle_signals=False)
    finally:
        if ready is not None:
            ready.clear()
        # Stop scheduler/session tasks before the shared web/SQLite process exits.
        pending = set(asyncio.all_tasks()) - before
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        from bot.services import rich
        if rich._client is not None:
            await rich._client.aclose()
        await dp.storage.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
