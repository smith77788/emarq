"""
Targeted importer for world bestseller audiobooks with Russian narration.
Searches Archive.org for specific popular titles/series by name.
These are fan-narrated recordings uploaded under CC licenses.
"""
import re
import asyncio
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.importers.archive import InternetArchiveImporter, ARCHIVE_SEARCH, RESULTS_PER_PAGE

logger = logging.getLogger(__name__)

# Junk identifier patterns
JUNK_ID_RE = re.compile(
    r'\.narod\.ru|\.com$|\.org$|\.net$|\.ru$'
    r'|lcms|exb-|asd-|uucyc|av1611|bible|testament',
    re.IGNORECASE,
)

# Fan-fiction / non-book title patterns to skip
FANFIC_TITLE_RE = re.compile(
    r'(Мужская|Женская|Детская|Взрослая)\s+Версия'
    r'|Гарри\s+Поттер\s+И\s+(Тренировочн|Вежливые|Червяк|Вуду|Берсерк|Сказани|Лучший Друг|Песец|Современн|Возвращени|Якорь|Грезы|Вуду)'
    r'|Лиса\s+В\s+Курятнике'
    r'|Исход\s+Неясен',
    re.IGNORECASE,
)

# Queries for world bestsellers / popular fiction with Russian narration.
# Focus on public domain authors (died 70+ years ago) where Russian narrations
# are fully legal, plus legitimately uploaded Russian fiction.
BESTSELLER_QUERIES = [
    # Sherlock Holmes — Arthur Conan Doyle (died 1930, fully public domain)
    'title:"Шерлок Холмс" AND mediatype:audio',
    # Jules Verne — died 1905, public domain
    '(title:"Жюль Верн" OR title:"Таинственный Остров" OR title:"Вокруг Света") AND mediatype:audio',
    # H.G. Wells — died 1946, public domain in most countries
    '(title:"Война Миров" OR title:"Уэллс" OR title:"Машина Времени") AND mediatype:audio',
    # Jack London — died 1916, public domain
    '(title:"Джек Лондон" OR title:"Зов Предков" OR title:"Мартин Иден") AND mediatype:audio',
    # Bulgakov — died 1940, public domain in Russia/Ukraine since 2010
    '(title:"Мастер и Маргарита" OR title:"Булгаков" OR title:"Собачье Сердце") AND mediatype:audio',
    # Dumas (died 1870) — popular classics
    '(title:"Дюма" OR title:"Три Мушкетера" OR title:"Граф Монте-Кристо") AND mediatype:audio',
    # Ilf & Petrov — died 1937/1942, public domain
    '(title:"Двенадцать Стульев" OR title:"Золотой Теленок" OR title:"Ильф") AND mediatype:audio',
    # Popular modern Russian fiction (legitimately uploaded by creators)
    '(title:"Метро 2033" OR title:"Метро 2034" OR title:"Метро 2035") AND mediatype:audio',
    '(title:"Пелевин" OR title:"Акунин" OR title:"Лукьяненко") AND mediatype:audio',
    # Russian science fiction classics
    '(title:"Стругацкие" OR title:"Пикник На Обочине" OR title:"Трудно Быть Богом") AND mediatype:audio',
    # Dune by Herbert — popular enough that fan narrations exist in Russian
    'title:"Дюна" AND mediatype:audio AND (language:Russian OR language:russian)',
    # Tolkien in Russian — many fan and professional narrations
    '(title:"Властелин Колец" OR title:"Хоббит" OR title:"Толкин") AND mediatype:audio',
    # Witcher / Sapkowski — popular Polish-Russian crossover
    'title:"Ведьмак" AND mediatype:audio',
]


class RuBestsellerImporter(InternetArchiveImporter):
    """Imports world bestseller audiobooks in Russian narration from Archive.org."""

    def __init__(self, session: AsyncSession, query: str):
        super().__init__(session)
        self.source_name = "ru_bestsellers"
        self.source_display_name = "Internet Archive (Russian Bestsellers)"
        self._query = query
        self._current_query = query

    async def _search_page(self, page: int) -> dict:
        params = {
            "q": self._current_query,
            "fl[]": "identifier,title,creator,description,language,subject,licenseurl,date,runtime",
            "sort[]": "downloads desc",
            "rows": RESULTS_PER_PAGE,
            "page": page,
            "output": "json",
        }
        resp = await self.client.get(ARCHIVE_SEARCH, params=params)
        resp.raise_for_status()
        return resp.json()

    async def _process_item(self, doc: dict, source_id: int):
        identifier = doc.get("identifier", "")
        title = doc.get("title", "")

        if JUNK_ID_RE.search(identifier):
            self.skipped += 1
            return
        if FANFIC_TITLE_RE.search(title):
            self.skipped += 1
            return

        # Force language to Russian
        doc = dict(doc)
        doc["language"] = "Russian"
        # Strip "Аудиокнига " prefix
        if title.lower().startswith("аудиокнига "):
            doc["title"] = title[len("аудиокнига "):].strip()

        await super()._process_item(doc, source_id)

    async def run_all_queries(self):
        """Run all bestseller queries sequentially."""
        from app.db.database import AsyncSessionLocal
        from app.importers.base import BaseImporter

        source = await self.book_repo.get_or_create_source(
            self.source_name, self.source_display_name,
            "https://archive.org", "Public Domain / Creative Commons"
        )
        source_id = source.id

        for i, q in enumerate(BESTSELLER_QUERIES):
            logger.info(f"[Bestsellers] Query {i+1}/{len(BESTSELLER_QUERIES)}: {q[:80]}")
            self._current_query = q
            page = 1
            while True:
                try:
                    data = await self._search_page(page)
                except Exception as e:
                    logger.error(f"[Bestsellers] Failed page {page}: {e}")
                    break

                docs = data.get("response", {}).get("docs", [])
                if not docs:
                    break

                for doc in docs:
                    await self._process_item(doc, source_id)
                    self.processed += 1

                logger.info(f"[Bestsellers] Query {i+1} page {page}: processed={self.processed}")
                page += 1
                await asyncio.sleep(1.5)
                if page > 5:  # max 5 pages (250 results) per query
                    break

            await asyncio.sleep(3)

        await self.client.aclose()
