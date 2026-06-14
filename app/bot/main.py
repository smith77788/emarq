import asyncio
import logging
import structlog
from aiogram import Bot, Dispatcher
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
        result = await session.execute(select(SubscriptionPlan))
        if result.scalar_one_or_none():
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
    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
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
