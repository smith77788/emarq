"""
Targeted import of specific Russian audiobook titles from Archive.org.
Searches by exact Russian title for each requested book.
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

# Each tuple: (Russian title variants to search, original English title for logging)
TARGET_BOOKS = [
    (["48 законов власти", "Сорок восемь законов"], "48 Laws of Power"),
    (["Искусство обольщения", "Грин обольщение"], "The Art of Seduction"),
    (["33 стратегии войны", "Тридцать три стратегии"], "33 Strategies of War"),
    (["Мастерство Грин", "Мастерство Роберт Грин"], "Mastery"),
    (["Законы человеческой природы", "Человеческой природы Грин"], "Laws of Human Nature"),
    (["Государь Макиавелли", "Государь Никколо"], "The Prince"),
    (["Искусство войны Сунь-цзы", "Искусство войны Сунь цзы", "Сунь цзы"], "The Art of War"),
    (["Думай медленно решай быстро", "Канеман думай медленно"], "Thinking Fast and Slow"),
    (["Психология влияния Чалдини", "Чалдини влияние"], "Influence: Psychology of Persuasion"),
    (["Предсказуемая иррациональность", "Ариели иррациональность"], "Predictably Irrational"),
    (["Игры в которые играют люди", "Берн игры", "Эрик Берн"], "Games People Play"),
    (["Никаких компромиссов Восс", "Переговоры Восс"], "Never Split the Difference"),
    (["Переговоры без поражения", "Фишер переговоры"], "Getting to Yes"),
    (["Как завоёвывать друзей", "Как завоевывать друзей Карнеги", "Карнеги"], "How to Win Friends"),
    (["Думай и богатей Хилл", "Наполеон Хилл"], "Think and Grow Rich"),
    (["Богатый папа бедный папа", "Кийосаки"], "Rich Dad Poor Dad"),
    (["7 навыков высокоэффективных людей", "Кови навыки"], "7 Habits of Highly Effective People"),
    (["Атомные привычки Клир", "Джеймс Клир привычки"], "Atomic Habits"),
    (["Психология денег Морган Хаузел", "Хаузел деньги"], "The Psychology of Money"),
    (["Наедине с собой Марк Аврелий", "Марк Аврелий размышления"], "Meditations"),
    (["Сказать жизни Да Франкл", "Виктор Франкл", "Человек поиске смысла"], "Man's Search for Meaning"),
    (["Sapiens краткая история", "Юваль Харари сапиенс", "Харари"], "Sapiens"),
    (["50 й закон власти", "Пятидесятый закон Грин"], "The 50th Law"),
    (["Власть Грин 48", "Власть Роберт Грин"], "Power by Greene"),
    (["Скоростная полоса миллионера", "Дэнни Де Витт миллионер"], "Millionaire Fastlane"),
    (["В работу с головой Кэл Ньюпорт", "Deep Work Ньюпорт"], "Deep Work"),
    (["Тонкое искусство пофигизма", "Мэнсон пофигизм"], "Subtle Art of Not Giving F*ck"),
    (["Меня не сломать Дэвид Гоггинс", "Гоггинс", "Can t Hurt Me"], "Can't Hurt Me"),
    (["Экстремальная ответственность Уилинк", "Уилинк Лиф"], "Extreme Ownership"),
    (["Альманах Наваля Равиканта", "Naval Ravikant альманах"], "Almanack of Naval Ravikant"),
]


async def run():
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Base
    from app.importers.ru_bestsellers_archive import RuBestsellerImporter

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        importer = RuBestsellerImporter(session, "")
        importer.source_name = "ru_bestsellers"
        importer.source_display_name = "Internet Archive (Russian Bestsellers)"

        source = await importer.book_repo.get_or_create_source(
            importer.source_name, importer.source_display_name,
            "https://archive.org", "Public Domain / Creative Commons"
        )
        source_id = source.id

        found_total = 0
        for titles, eng_title in TARGET_BOOKS:
            found_this = 0
            for title_variant in titles:
                q = f'title:"{title_variant}" AND mediatype:audio'
                importer._current_query = q
                for page in range(1, 4):
                    try:
                        data = await importer._search_page(page)
                        docs = data.get("response", {}).get("docs", [])
                        if not docs:
                            break
                        logger.info(f"'{eng_title}' / '{title_variant}' page {page}: {len(docs)} results")
                        for d in docs:
                            if not d.get("language"):
                                d["language"] = "Russian"
                            await importer._process_item(d, source_id)
                            found_this += 1
                            await asyncio.sleep(0.2)
                    except Exception as e:
                        logger.error(f"Query failed: {e}")
                        break
                    await asyncio.sleep(1)
                await asyncio.sleep(1)

            if found_this == 0:
                logger.warning(f"⚠ NOT FOUND on Archive.org: {eng_title}")
            else:
                found_total += 1
            await asyncio.sleep(1.5)

        await importer.client.aclose()
        logger.info(
            f"Done: {importer.created} created, {importer.updated} updated, "
            f"{importer.skipped} skipped — {found_total}/{len(TARGET_BOOKS)} titles found"
        )

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
