"""
Import Russian audiobooks by searching Archive.org for items with
Cyrillic 'аудиокнига' in the title. Finds modern Russian audiobooks
that have wrong language metadata on Archive.org.

Usage:
    python -m scripts.import_ru_title
    python -m scripts.import_ru_title --reset
"""
import asyncio
import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def run(query_key: str = "ru_title_main", resume: bool = True, full_reset: bool = False):
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.ru_title_archive import RuTitleArchiveImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = RuTitleArchiveImporter(session, query_key)
        await importer.run(resume=resume, full_reset=full_reset)
        logger.info(
            f"[{query_key}] Done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped, "
            f"{importer.errors} errors"
        )

    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Russian audiobook importer (title-based)")
    parser.add_argument("--reset", action="store_true", help="Reset cursor and reimport from scratch")
    args = parser.parse_args()

    full_reset = args.reset
    resume = not full_reset

    asyncio.run(run("ru_title_main", resume=resume, full_reset=full_reset))
