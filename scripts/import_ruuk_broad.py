"""
Широкий (три хвилі) імпорт російських та українських аудіокниг з Archive.org.

Хвиля 1 (archive_ru_lang):  ~2 200 записів — мова=Russian, без музики
Хвиля 2 (archive_uk_lang):  ~850 записів  — мова=Ukrainian, без музики
Хвиля 3 (archive_ruuk_tag): ~8 800 записів — тег аудиокнига/аудіокнига

Usage:
    python -m scripts.import_ruuk_broad               # всі три хвилі
    python -m scripts.import_ruuk_broad --wave 1      # тільки хвиля 1
    python -m scripts.import_ruuk_broad --wave 2
    python -m scripts.import_ruuk_broad --wave 3
    python -m scripts.import_ruuk_broad --reset       # скинути курсори і переімпортувати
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

WAVE_KEYS = ["archive_ru_lang", "archive_uk_lang", "archive_ruuk_tag"]


async def run_wave(source_key: str, resume: bool = True, full_reset: bool = False):
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.broad_ruuk import BroadRuUkImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = BroadRuUkImporter(session, source_key)
        await importer.run(resume=resume, full_reset=full_reset)
        logger.info(
            f"[{source_key}] Done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped, "
            f"{importer.errors} errors"
        )

    await engine.dispose()


async def run_all(resume: bool = True, full_reset: bool = False):
    for key in WAVE_KEYS:
        logger.info(f"=== Starting wave: {key} ===")
        await run_wave(key, resume=resume, full_reset=full_reset)
        await asyncio.sleep(5)
    logger.info("=== All three waves complete ===")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Broad Russian/Ukrainian Archive.org importer")
    parser.add_argument(
        "--wave", type=int, choices=[1, 2, 3],
        help="Run a single wave (1=ru_lang, 2=uk_lang, 3=ruuk_tag). Default: all three."
    )
    parser.add_argument("--reset", action="store_true", help="Reset cursors and reimport from scratch")
    args = parser.parse_args()

    full_reset = args.reset
    resume = not full_reset

    if args.wave:
        key = WAVE_KEYS[args.wave - 1]
        asyncio.run(run_wave(key, resume=resume, full_reset=full_reset))
    else:
        asyncio.run(run_all(resume=resume, full_reset=full_reset))
