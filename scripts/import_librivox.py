"""
Usage:
    python -m scripts.import_librivox --all
    python -m scripts.import_librivox --resume
    python -m scripts.import_librivox --reset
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
    from app.importers.librivox import LibriVoxImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = LibriVoxImporter(session)
        await importer.run(resume=resume, full_reset=full_reset)
        logger.info(
            f"LibriVox import done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped, "
            f"{importer.errors} errors"
        )

    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="LibriVox importer")
    parser.add_argument("--all", action="store_true", help="Import all books (resume if cursor exists)")
    parser.add_argument("--resume", action="store_true", help="Resume from last saved cursor")
    parser.add_argument("--reset", action="store_true", help="Full reset: clear cursor and reimport")
    args = parser.parse_args()

    if args.reset:
        asyncio.run(run(resume=False, full_reset=True))
    elif args.all or args.resume:
        asyncio.run(run(resume=True))
    else:
        parser.print_help()
