"""
Импортёр аудиокниг на русском и украинском языке из Internet Archive.
Только Ukrainian — Russian-источник слишком зашумлён религиозным контентом.
"""
import re
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.importers.archive import InternetArchiveImporter

logger = logging.getLogger(__name__)

# Ukrainian query — ищем по тегам аудіокнига + язык, без религиозного контента
QUERIES = {
    "Ukrainian": (
        "mediatype:audio AND "
        "(language:Ukrainian OR language:Ukr OR language:Ukranian OR language:Українська) AND "
        "(subject:audiobook OR subject:аудіокнига OR subject:аудіокниги OR subject:аудіо OR "
        "subject:audiokniga OR subject:ukrainian_audiobook) AND "
        "NOT subject:Bible AND NOT subject:bible AND NOT subject:religion AND "
        "NOT subject:sermon AND NOT subject:Testament AND NOT subject:music AND "
        "NOT subject:Псалм AND NOT subject:Псалт AND NOT subject:church"
    ),
}

# Titles that indicate junk — skip before fetching metadata
JUNK_TITLE_RE = re.compile(
    r'Bible|Testament|Biblia|Bibliia|Psalm|Psalt'
    r'|Біблія|Псалт|Завіт|Євангел|Євангеліє'
    r'|проповед|sermon|Prayer|revival|mennonit'
    r'|\.com[-/]|\.org[-/\d]|^http|^www\.'
    r'|^\d{3,5}$'           # pure number codes
    r'|^[a-z]{1,5}\d{3,}$' # identifier-like codes
    r'|RAVE ZONE|HARDCORE|BANDOR|bandura|POLKA'
    r'|Folk Song|Ukrainian Folk|Народна пісня',
    re.IGNORECASE,
)

# Identifiers that indicate websites/junk — skip
JUNK_ID_RE = re.compile(
    r'\.narod\.ru|\.com$|\.org$|\.net$|\.ru$'
    r'|lcms|exb-|asd-|uucyc|av1611|ura-pobeda'
    r'|fishermans|vidno|mennonit|kupchino',
    re.IGNORECASE,
)


class RuUkArchiveImporter(InternetArchiveImporter):
    """Archive.org importer for Ukrainian audiobooks only."""

    def __init__(self, session: AsyncSession, language: str = "Ukrainian"):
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
        identifier = doc.get("identifier", "")
        title = doc.get("title", "")

        if JUNK_ID_RE.search(identifier):
            self.skipped += 1
            return
        if JUNK_TITLE_RE.search(title):
            self.skipped += 1
            return
        # Skip if title looks like a file identifier (no spaces, all lowercase/digits)
        if title and re.match(r'^[a-z0-9_\-]{1,30}$', title):
            self.skipped += 1
            return

        await super()._process_item(doc, source_id)
