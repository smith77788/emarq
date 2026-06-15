"""
Импорт русских и украинских аудиокниг из Internet Archive.

Usage:
    python -m scripts.import_ruuk --lang ru
    python -m scripts.import_ruuk --lang uk
    python -m scripts.import_ruuk --lang all   # оба языка поочерёдно
    python -m scripts.import_ruuk --lang ru --reset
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

LANG_MAP = {
    "ru": "Russian",
    "uk": "Ukrainian",
}


async def run_one(language: str, resume: bool = True, full_reset: bool = False):
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.ruuk_archive import RuUkArchiveImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = RuUkArchiveImporter(session, language=language)
        await importer.run(resume=resume, full_reset=full_reset)
        logger.info(
            f"[{language}] Done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped, "
            f"{importer.errors} errors"
        )

    await engine.dispose()


async def run_all(resume: bool = True, full_reset: bool = False):
    # Russian Archive.org source is too noisy — only Ukrainian is reliable
    for lang in ["Ukrainian"]:
        logger.info(f"=== Starting {lang} import ===")
        await run_one(lang, resume=resume, full_reset=full_reset)
        await asyncio.sleep(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Russian/Ukrainian audiobook importer")
    parser.add_argument("--lang", choices=["ru", "uk", "all"], default="all",
                        help="Language to import (ru=Russian, uk=Ukrainian, all=both)")
    parser.add_argument("--reset", action="store_true", help="Reset cursor and reimport")
    args = parser.parse_args()

    full_reset = args.reset
    resume = not full_reset

    if args.lang == "all":
        asyncio.run(run_all(resume=resume, full_reset=full_reset))
    else:
        language = LANG_MAP[args.lang]
        asyncio.run(run_one(language, resume=resume, full_reset=full_reset))
