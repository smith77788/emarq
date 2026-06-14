import asyncio
import logging
import ssl
import certifi
import aiohttp
import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from app.config import settings
from app.db.database import engine
from app.db.models import Base
from app.bot.middlewares.db import DatabaseMiddleware
from app.bot.middlewares.auth import UserMiddleware, RateLimitMiddleware
from app.bot.handlers import start, catalog, search, favorites, subscribe, admin

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def on_startup(bot: Bot):
    logger.info("Bot starting...")
    # Ensure tables exist (Alembic handles migrations in prod)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await _seed_plans()
    logger.info("Bot started successfully")


async def _seed_plans():
    from app.db.database import AsyncSessionLocal
    from app.db.models import SubscriptionPlan
    from sqlalchemy import select
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(SubscriptionPlan).limit(1))
        if result.first():
            return
        plans = [
            SubscriptionPlan(
                name="1 месяц",
                duration_days=30,
                price=settings.PRICE_1_MONTH,
                currency=settings.CURRENCY,
                description="Полный доступ к библиотеке аудиокниг на 1 месяц",
            ),
            SubscriptionPlan(
                name="3 месяца",
                duration_days=90,
                price=settings.PRICE_3_MONTHS,
                currency=settings.CURRENCY,
                description="Полный доступ к библиотеке аудиокниг на 3 месяца",
            ),
            SubscriptionPlan(
                name="12 месяцев",
                duration_days=365,
                price=settings.PRICE_12_MONTHS,
                currency=settings.CURRENCY,
                description="Полный доступ к библиотеке аудиокниг на год",
            ),
        ]
        session.add_all(plans)
        await session.commit()
        logger.info("Subscription plans seeded")


async def on_shutdown(bot: Bot):
    logger.info("Bot shutting down...")
    from app.services.redis import close_redis
    await close_redis()
    await engine.dispose()


async def main():
    storage = RedisStorage.from_url(settings.REDIS_URL)
    # Create bot — try with certifi CA bundle first, fall back to ssl=False for proxy envs
    def _make_bot(ssl_ctx):
        session = AiohttpSession()
        session._connector_type = aiohttp.TCPConnector
        session._connector_init = {"ssl": ssl_ctx}
        return Bot(
            token=settings.BOT_TOKEN,
            session=session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )

    ssl_context = ssl.create_default_context(cafile=certifi.where())
    bot = _make_bot(ssl_context)
    try:
        await bot.get_me()
    except Exception:
        await bot.session.close()
        bot = _make_bot(False)  # disable SSL verification for self-signed proxy
    dp = Dispatcher(storage=storage)

    # Register middlewares
    dp.message.middleware(DatabaseMiddleware())
    dp.callback_query.middleware(DatabaseMiddleware())
    dp.message.middleware(UserMiddleware())
    dp.callback_query.middleware(UserMiddleware())
    dp.message.middleware(RateLimitMiddleware())
    dp.callback_query.middleware(RateLimitMiddleware())

    # Register routers
    dp.include_router(start.router)
    dp.include_router(subscribe.router)
    dp.include_router(catalog.router)
    dp.include_router(search.router)
    dp.include_router(favorites.router)
    dp.include_router(admin.router)

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    logger.info("Starting polling...")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
