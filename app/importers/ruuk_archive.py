"""
Импортёр аудиокниг на русском и украинском языке из Internet Archive.
Использует целевые запросы по языку + ключевым словам для аудиокниг.
"""
import re
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.importers.archive import InternetArchiveImporter

logger = logging.getLogger(__name__)

QUERIES = {
    "Russian": (
        "mediatype:audio AND language:Russian AND "
        "(subject:audiobook OR subject:аудиокнига OR subject:librivox OR "
        "collection:librivoxaudio OR collection:audio_bookspoetry) AND "
        "NOT subject:Bible AND NOT subject:bible AND NOT subject:religion AND "
        "NOT subject:sermon AND NOT subject:Библия AND NOT subject:Testament"
    ),
    "Ukrainian": (
        "mediatype:audio AND "
        "(language:Ukrainian OR language:Ukr OR language:Ukranian OR language:Українська) AND "
        "(subject:audiobook OR subject:аудіокнига OR subject:librivox OR "
        "collection:librivoxaudio OR collection:audio_bookspoetry) AND "
        "NOT subject:Bible AND NOT subject:bible AND NOT subject:religion AND "
        "NOT subject:sermon AND NOT subject:Testament"
    ),
}

JUNK_TITLE_RE = re.compile(
    r'Bible|Testament|Biblia|Bibliia|Psalm|Psalt'
    r'|Библия|Библии|Псалт|Завет|Evangelie|Евангели'
    r'|проповед|sermon|Prayer|revival|mennonit'
    r'|\.com-|\.org-\d|^http|^www\.',
    re.IGNORECASE,
)


class RuUkArchiveImporter(InternetArchiveImporter):
    """Импортёр с языковым фильтром для Russian/Ukrainian."""

    def __init__(self, session: AsyncSession, language: str = "Russian"):
        super().__init__(session)
        if language not in QUERIES:
            raise ValueError(f"language must be one of {list(QUERIES)}")
        self.language = language
        lang_slug = language.lower()
        self.source_name = f"archive_{lang_slug}"
        self.source_display_name = f"Internet Archive ({language})"
        self._query = QUERIES[language]

    async def _search_page(self, page: int) -> dict:
        from app.importers.archive import ARCHIVE_SEARCH, RESULTS_PER_PAGE

        params = {
            "q": self._query,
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
        title = doc.get("title", "")
        if JUNK_TITLE_RE.search(title):
            self.skipped += 1
            return
        await super()._process_item(doc, source_id)
