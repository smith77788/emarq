"""Single entry point: FastAPI (Mini App + REST API) on PORT and the aiogram bot (long polling)."""
from __future__ import annotations

import asyncio
import logging
import os
import signal

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

import config
from database import db
from features import integration
from services import autotrader
from services.market_data import market
from webapp.api import app

class _JsonFormatter(logging.Formatter):
    """One JSON object per line (LOG_FORMAT=json) so Railway log search can filter by field."""

    def format(self, record: logging.LogRecord) -> str:
        import json

        out = {"ts": round(record.created, 3), "level": record.levelname, "logger": record.name,
               "msg": record.getMessage()}
        for key in ("user_id", "trade_id", "order_link_id", "mode", "pair"):
            if hasattr(record, key):
                out[key] = getattr(record, key)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def _setup_logging() -> None:
    handler = logging.StreamHandler()
    if config.LOG_FORMAT == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.basicConfig(level=config.LOG_LEVEL, handlers=[handler], force=True)
    # ccxt/aiohttp debug output can include signed request URLs and headers: never below WARNING
    for noisy in ("ccxt", "aiohttp", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


_setup_logging()
log = logging.getLogger("binodex")


async def _digest_scheduler(bot: Bot) -> None:
    """Раз в минуту шлёт дневной дайджест тем, кто выбрал режим «дайджест» (#11).

    Дайджест спокойный и честный: баланс, изменение за день и ориентир p95, без
    эмоций и обещаний. Исход строится из данных базы; история для «обычных колебаний»
    появится, когда база начнёт писать дневные срезы — пока дайджест сообщает об этом прямо.
    """
    from datetime import date, datetime, timezone

    from features.quiet_mode.digest import DigestInput

    from bot.handlers import make_notification_sender

    send = make_notification_sender(bot)

    async def build_input(user_id: int) -> DigestInput | None:
        user = await db.get_user(user_id)
        if not user:
            return None
        mode = user["mode"]
        balance_end = await autotrader.get_balance(user, mode)
        balance_start = balance_end - await db.daily_pnl(user_id, mode)
        if balance_start <= 0:
            return None
        return DigestInput(
            day=datetime.now(timezone.utc).date(),
            balance_start=balance_start, balance_end=balance_end,
            currency="USDT",
        )

    while True:
        try:
            await integration.tick_digests(build_input, send)
        except Exception:  # noqa: BLE001 — планировщик не должен падать
            log.exception("digest scheduler tick failed")
        await asyncio.sleep(60)


async def _shadow_scanner() -> None:
    """Фоновая демо-тень (#9): ловит реальные сигналы сканера и доигрывает их по свечам.

    Лёгкий no-op, пока никто не записан на «Обучение». Интервал — 5 минут (сканер базы
    работает на 1h, чаще нет смысла). Market-данные только читаются, автотрейд не трогается.
    """
    while True:
        try:
            await integration.tick_shadow_scanner(market.analyze, market.frame)
        except Exception:  # noqa: BLE001 — сканер не должен падать
            log.exception("shadow scanner tick failed")
        await asyncio.sleep(300)


async def _league_scheduler() -> None:
    """Пересчёт лиг (#4) из трек-рекорда #8 по расписанию. Только чтение цепочек.

    Интервал — LEAGUE_RECOMPUTE_INTERVAL (по умолчанию 15 минут). Сделки и их
    закрытие не трогаются: берутся уже записанные реальные результаты.
    """
    interval = getattr(config, "LEAGUE_RECOMPUTE_INTERVAL", 900)
    if interval <= 0:
        return

    def _recompute() -> None:
        integration.recompute_leagues()   # #4 лиги
        integration.recompute_trust()     # #10 рейтинг доверия (из того же трек-рекорда #8)

    while True:
        try:
            await asyncio.to_thread(_recompute)
        except Exception:  # noqa: BLE001 — планировщик не должен падать
            log.exception("standings recompute tick failed")
        await asyncio.sleep(interval)


async def _halt_guard(_state: dict, _order: dict) -> dict | None:
    """Global emergency stop (/halt or TRADING_HALTED=1): refuse every new position."""
    reason = await db.trading_halted()
    if reason:
        return {"action": "halt", "reason": f"Торговля временно остановлена: {reason}. Открытые позиции "
                                             "защищены биржевыми стопами."}
    return None


async def _backup_scheduler() -> None:
    """Hourly consistent copy of the SQLite file, verified with integrity_check."""
    if config.BACKUP_INTERVAL <= 0:
        return
    while True:
        await asyncio.sleep(config.BACKUP_INTERVAL)
        try:
            path = await db.backup()
            if not await db.verify_backup(path):
                log.error("backup %s failed integrity_check", path)
        except Exception:  # noqa: BLE001 - keep trying next hour
            log.exception("database backup failed")


async def main() -> int:
    await db.init_db()
    await db.mark_stale_sessions()
    # must run before any feature hook, so a halt is never "reduced" into a smaller order
    autotrader.pre_order_hooks.insert(0, _halt_guard)

    # features/ package: additive schemas + platform hooks (guard, notify, signal card, brand).
    try:
        integration.init_feature_schemas()
        integration.register_all()
    except Exception:  # noqa: BLE001 — features must never block platform startup
        log.exception("features integration failed to initialise (continuing without it)")

    server = uvicorn.Server(uvicorn.Config(app, host=config.HOST, port=config.PORT, log_level="warning",
                                           proxy_headers=True, forwarded_allow_ips="*"))
    server.install_signal_handlers = lambda: None  # signals are handled below

    bot: Bot | None = None
    dp: Dispatcher | None = None
    if config.BOT_TOKEN:
        from bot import funnel
        from bot.handlers import on_error, router, setup

        bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        dp = Dispatcher()
        dp.include_router(funnel.router)
        dp.include_router(router)
        dp.errors.register(on_error)
        autotrader.on_first_deposit = funnel.make_first_deposit_hook(bot)
        await setup(bot)
        app.state.bot = bot
    else:
        log.warning("BOT_TOKEN is empty: starting the web API only (DEV_MODE=%s).", config.DEV_MODE)

    # operator alerts for execution anomalies (orphan positions, unreconciled orders)
    if bot and config.ADMIN_IDS:
        async def _admin_alert(msg: str) -> None:
            for admin_id in config.ADMIN_IDS:
                try:
                    await bot.send_message(admin_id, f"⚠️ {msg}")
                except Exception:  # noqa: BLE001 - never let alerting break the caller
                    log.exception("admin alert to %s failed", admin_id)
        autotrader.on_alert = _admin_alert

        async def _feed_alert(up: bool, detail: str) -> None:
            if up:
                await _admin_alert("Фид Bybit восстановлен: реальные сделки и сопровождение позиций снова работают.")
            else:
                await _admin_alert(f"Фид Bybit недоступен ({detail}). Новые реальные сделки отклоняются, "
                                   "стопы и экспирации реальных позиций не двигаются до восстановления. "
                                   "Позиции защищены биржевыми TP/SL. Проверьте /api/health и регион Railway.")
        from services import market_data as _md
        _md.on_feed_change = _feed_alert
        _md.on_market_alert = _admin_alert

    # Check config.PAIRS against Bybit once at startup and name any unknown symbol in the log
    # (and to admins): one bad symbol must be visible, not silently degrade the feed.
    _validate_pairs = asyncio.create_task(market.validate_pairs())  # noqa: F841 — keep ref

    autotrader.monitor.start()
    from services import sample_traders
    _demo_traders = asyncio.create_task(sample_traders.ensure())  # noqa: F841 — keep ref
    autotrader.copy_worker.start()
    # P0-3: reconcile pending orders and orphan exchange positions once at startup
    # (a deploy/crash between order ack and DB write would otherwise leave an untracked position)
    _startup_reconcile = asyncio.create_task(autotrader.reconcile_positions())  # noqa: F841 — keep ref

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass

    tasks = [asyncio.create_task(server.serve(), name="web")]
    if bot and dp:
        tasks.append(asyncio.create_task(
            dp.start_polling(bot, handle_signals=False, allowed_updates=dp.resolve_used_update_types()),
            name="bot"))
        tasks.append(asyncio.create_task(_digest_scheduler(bot), name="digest"))
        tasks.append(asyncio.create_task(funnel.run_forever(bot), name="funnel"))
    tasks.append(asyncio.create_task(_shadow_scanner(), name="shadow"))
    tasks.append(asyncio.create_task(_league_scheduler(), name="leagues"))
    tasks.append(asyncio.create_task(_backup_scheduler(), name="backup"))
    log.info("BinoDex App started: http://%s:%s  (Mini App URL: %s)", config.HOST, config.PORT, config.WEBAPP_URL)

    waiter = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait([waiter, *tasks], return_when=asyncio.FIRST_COMPLETED)
    # A core task (web or bot) ending on its own is a crash, not a clean stop: report a
    # non-zero exit so Railway's restartPolicy=ON_FAILURE actually restarts the service.
    crashed = False
    for t in done:
        if t is not waiter and t.exception():
            crashed = True
            log.error("task %s crashed: %r", t.get_name(), t.exception())

    log.info("Shutting down…")
    server.should_exit = True
    if dp:
        await dp.stop_polling()
    await autotrader.monitor.stop()
    await autotrader.copy_worker.stop()
    for t in tasks:  # background loops (digest, shadow) don't self-terminate
        if t.get_name() in ("digest", "shadow", "leagues", "backup", "funnel"):
            t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    if bot:
        await bot.session.close()
    await market.close()
    await db.close_db()
    return 1 if crashed else 0


if __name__ == "__main__":
    exit_code = 0
    try:
        exit_code = asyncio.run(main()) or 0
    except KeyboardInterrupt:
        pass
    except BaseException:  # noqa: BLE001 — a crash on startup must exit non-zero, never hang
        log.exception("fatal error during startup/runtime")
        exit_code = 1
    # Force process exit: a lingering ccxt/aiohttp session or background thread can otherwise
    # keep the interpreter alive after a fatal error, so Railway never sees the service die and
    # never restarts it. os._exit guarantees the container stops and the restart policy fires.
    os._exit(exit_code)
