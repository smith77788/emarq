"""
Import popular self-help, psychology, and business audiobooks in Russian.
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

SELFHELP_QUERIES = [
    # Power / Strategy (Robert Greene)
    '(title:"48 законов власти" OR title:"Законов Власти" OR title:"Искусство обольщения" OR title:"33 стратегии") AND mediatype:audio',
    '(title:"Мастерство Грин" OR title:"Законы человеческой природы" OR title:"50 й закон" OR title:"Власть Грин") AND mediatype:audio',
    # Philosophy / ancient wisdom
    '(title:"Государь Макиавелли" OR title:"Государь" OR title:"Искусство войны" OR title:"Наедине с собой") AND mediatype:audio',
    # Psychology / decision making
    '(title:"Думай медленно" OR title:"Психология влияния" OR title:"Предсказуемая иррациональность") AND mediatype:audio',
    '(title:"Игры в которые играют люди" OR title:"Берн Эрик" OR title:"Никаких компромиссов") AND mediatype:audio',
    # Negotiation / communication
    '(title:"Переговоры без поражения" OR title:"Как завоёвывать друзей" OR title:"Как завоевывать") AND mediatype:audio',
    # Success / Money
    '(title:"Думай и богатей" OR title:"Богатый папа бедный папа" OR title:"7 навыков") AND mediatype:audio',
    '(title:"Атомные привычки" OR title:"Психология денег" OR title:"Скоростная полоса") AND mediatype:audio',
    # Meaning / Sapiens
    '(title:"Сказать жизни Да" OR title:"Франкл" OR title:"Sapiens" OR title:"Краткая история человечества") AND mediatype:audio',
    # Productivity / work
    '(title:"В работу с головой" OR title:"Тонкое искусство пофигизма" OR title:"Меня не сломать") AND mediatype:audio',
    '(title:"Экстремальная ответственность" OR title:"Альманах Наваля" OR title:"Naval Ravikant") AND mediatype:audio',
    # Broader self-help Russian
    'subject:"саморазвитие" AND mediatype:audio AND (language:Russian OR language:russian)',
    'subject:"психология" AND mediatype:audio AND (language:Russian OR language:russian)',
    'subject:"бизнес" AND mediatype:audio AND (language:Russian OR language:russian)',
]


async def run():
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.ru_bestsellers_archive import RuBestsellerImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = RuBestsellerImporter(session, SELFHELP_QUERIES[0])
        importer.source_name = "ru_bestsellers"
        importer.source_display_name = "Internet Archive (Russian Bestsellers)"

        source = await importer.book_repo.get_or_create_source(
            importer.source_name, importer.source_display_name,
            "https://archive.org", "Public Domain / Creative Commons"
        )
        source_id = source.id

        for q in SELFHELP_QUERIES:
            importer._current_query = q
            for page in range(1, 4):
                try:
                    data = await importer._search_page(page)
                    docs = data.get("response", {}).get("docs", [])
                    if not docs:
                        break
                    logger.info(f"Query '{q[:60]}' page {page}: {len(docs)} results")
                    for d in docs:
                        if not d.get("language"):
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
