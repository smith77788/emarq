"""
Импорт русских и украинских книг из LibriVox.
Сканирует весь каталог LibriVox и сохраняет только Russian/Ukrainian.

Usage:
    python -m scripts.import_ruuk_librivox
    python -m scripts.import_ruuk_librivox --reset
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


async def run(resume: bool = True, full_reset: bool = False):
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.librivox_ruuk import LibriVoxRuUkImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = LibriVoxRuUkImporter(session)
        # Use a separate cursor key so it doesn't conflict with the main librivox import
        importer.source_name_cursor = "librivox_ruuk"
        await importer.run(resume=resume, full_reset=full_reset)
        logger.info(
            f"LibriVox RuUk done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped, "
            f"{importer.errors} errors"
        )

    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(resume=not args.reset, full_reset=args.reset))
