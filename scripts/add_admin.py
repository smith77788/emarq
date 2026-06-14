"""
Add an admin user.

Usage:
    python -m scripts.add_admin --telegram-id 123456789 --username myusername
"""
import asyncio
import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def run(telegram_id: int, username: str, is_super: bool = False):
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.db.repositories.users import UserRepository

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        repo = UserRepository(session)
        admin = await repo.add_admin(telegram_id, username, is_super)
        logger.info(f"Admin added: {admin.telegram_id} (@{admin.username})")

    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--telegram-id", type=int, required=True)
    parser.add_argument("--username", default="")
    parser.add_argument("--super", action="store_true", dest="is_super")
    args = parser.parse_args()
    asyncio.run(run(args.telegram_id, args.username, args.is_super))
