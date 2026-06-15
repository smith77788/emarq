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

# Popular series/authors to search for (Russian titles of world bestsellers)
# Each tuple: (search_query, genre_hint)
BESTSELLER_QUERIES = [
    # Fantasy & Sci-Fi classics
    'title:"Гарри Поттер" AND mediatype:audio',
    'title:"Властелин Колец" AND mediatype:audio',
    'title:"Гарри Поттер" AND mediatype:audio',
    'title:"Дюна" AND mediatype:audio',
    'title:"Ведьмак" AND mediatype:audio',
    'title:"Игра Престолов" AND mediatype:audio',
    'title:"Темная Башня" AND mediatype:audio',
    'title:"Метро 2033" AND mediatype:audio',
    # Popular Russian fantasy series already on Archive.org
    '(title:"Кодекс Охотника" OR title:"Боярская сотня") AND mediatype:audio',
    '(title:"Идеальный Мир" OR title:"Темный Лекарь") AND mediatype:audio',
    # Thrillers & detective
    'title:"Шерлок Холмс" AND mediatype:audio',
    '(title:"Агата Кристи" OR title:"Эркюль Пуаро") AND mediatype:audio',
    # Classic Russian literature (narrated versions)
    '(title:"Мастер и Маргарита" OR title:"Булгаков") AND mediatype:audio',
    '(title:"Собачье Сердце" OR title:"Дни Турбиных") AND mediatype:audio',
    # Modern popular fiction
    '(title:"Пелевин" OR title:"Акунин") AND mediatype:audio',
    '(title:"Аудиокнига" OR title:"аудио книга") AND (subject:fantasy OR subject:фантастика) AND mediatype:audio AND (language:Russian OR language:russian OR language:rus)',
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
