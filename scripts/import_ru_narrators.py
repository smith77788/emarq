"""
Import audiobooks narrated by specific famous Russian narrators:
  - Сергей Чонишвили
  - Игорь Князев
  - Александр Клюквин

These narrators have very few recordings freely available on Archive.org —
most of their professional work is sold on Litres, Storytel, etc.
We import everything we can find and also search broadly for more.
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

# Archive.org identifiers confirmed to be narrated by our target narrators
KNOWN_ITEMS = [
    # Сергей Чонишвили
    ("01-russkiy-les",          "Жизнь насекомых (Пелевин)", "Russian"),
    ("01_20260505_202605",      "Свет горизонта (Пелевин)", "Russian"),
    ("12_20260506",             "Empire V (Пелевин)", "Russian"),
    ("20250603_20250603_1559",  "Татьяна Устинова — У Меня Зазвонил Телефон", "Russian"),
    ("20240515_20240515_1242",  "Брусницын — Алексей Петрович", "Russian"),
    # Игорь Князев
    ("08-31",                   "Стивен Кинг — Пост сдал", "Russian"),
    ("1-01-04_202602",          "Стивен Кинг — Мёртвая зона", "Russian"),
    ("kristi-desyat-negrityat", "Агата Кристи — Десять негритят", "Russian"),
    # Александр Клюквин
    ("0018_20260505",           "Пелевин — Бэтман Аполло", "Russian"),
]

# Narrator search queries — description/subject fields capture the most recordings
# because uploaders put narrator names in description, not always in creator field
NARRATOR_QUERIES = [
    # Чонишвили: title/creator/subject AND description fields
    '(creator:"Чонишвили" OR title:"Чонишвили" OR subject:"Чонишвили") AND mediatype:audio',
    '(description:"Чонишвили") AND mediatype:audio',
    # Игорь Князев
    '(creator:"Игорь Князев" OR title:"Игорь Князев" OR description:"Игорь Князев") AND mediatype:audio',
    '(description:"Князев Игорь" OR subject:"Князев Игорь") AND mediatype:audio',
    # Александр Клюквин — 46 recordings in description field!
    '(creator:"Клюквин" OR title:"Клюквин" OR subject:"Клюквин") AND mediatype:audio',
    '(description:"Клюквин") AND mediatype:audio',
    # Additional pattern: "читает ФИО"
    'title:"читает Чонишвили" AND mediatype:audio',
    'title:"читает Клюквин" AND mediatype:audio',
    'title:"читает Князев" AND mediatype:audio',
]


async def run():
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.ru_bestsellers_archive import RuBestsellerImporter
    import httpx

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = RuBestsellerImporter(session, "")
        importer.source_name = "ru_narrators"
        importer.source_display_name = "Internet Archive (Russian Narrators)"

        source = await importer.book_repo.get_or_create_source(
            importer.source_name, importer.source_display_name,
            "https://archive.org", "Public Domain / Creative Commons"
        )
        source_id = source.id

        # Import known items directly
        logger.info(f"Importing {len(KNOWN_ITEMS)} known narrator recordings...")
        for identifier, fallback_title, lang in KNOWN_ITEMS:
            try:
                meta = await importer._fetch_metadata(identifier)
                doc = {
                    "identifier": identifier,
                    "title": meta.get("metadata", {}).get("title", fallback_title) or fallback_title,
                    "language": lang,
                    "creator": meta.get("metadata", {}).get("creator", ""),
                    "description": meta.get("metadata", {}).get("description", ""),
                    "subject": meta.get("metadata", {}).get("subject", []),
                    "licenseurl": meta.get("metadata", {}).get("licenseurl", ""),
                }
                await importer._process_item(doc, source_id)
                logger.info(f"  ✓ {doc['title'][:60]}")
                await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"  ✗ {identifier}: {e}")

        # Run search queries — paginate up to 5 pages (250 results) per query
        logger.info("Running narrator search queries...")
        for q in NARRATOR_QUERIES:
            importer._current_query = q
            for page in range(1, 6):
                try:
                    data = await importer._search_page(page)
                    docs = data.get("response", {}).get("docs", [])
                    if not docs:
                        break
                    logger.info(f"Query '{q[:55]}' page {page}: {len(docs)} results")
                    for d in docs:
                        d["language"] = "Russian"
                        await importer._process_item(d, source_id)
                        await asyncio.sleep(0.3)
                except Exception as e:
                    logger.error(f"Query failed: {e}")
                    break
                await asyncio.sleep(1.5)
            await asyncio.sleep(2)

        await importer.client.aclose()
        logger.info(
            f"Done: {importer.created} created, "
            f"{importer.updated} updated, {importer.skipped} skipped"
        )

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
