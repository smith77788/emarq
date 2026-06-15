"""
Import world bestseller audiobooks with Russian narration from Archive.org.

Usage:
    python -m scripts.import_ru_bestsellers
"""
import asyncio
import logging
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def run():
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.ru_bestsellers_archive import RuBestsellerImporter, BESTSELLER_QUERIES

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = RuBestsellerImporter(session, BESTSELLER_QUERIES[0])
        await importer.run_all_queries()
        logger.info(
            f"Done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped, "
            f"{importer.errors} errors"
        )

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
