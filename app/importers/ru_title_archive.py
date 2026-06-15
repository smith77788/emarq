"""
Targeted Russian audiobook importer: searches Archive.org for items with
Cyrillic 'аудиокнига' in the title. Language metadata on Archive.org is
unreliable — many Russian audiobooks are tagged as 'English'. We force
language='Russian' for all items here.
"""
import re
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.importers.archive import InternetArchiveImporter, ARCHIVE_SEARCH, RESULTS_PER_PAGE

logger = logging.getLogger(__name__)

# Identifiers that clearly indicate websites/junk
JUNK_ID_RE = re.compile(
    r'\.narod\.ru|\.com$|\.org$|\.net$|\.ru$'
    r'|lcms|exb-|asd-|uucyc|av1611|ura-pobeda'
    r'|fishermans|vidno|mennonit|kupchino'
    r'|bible|biblia|testament|gospell',
    re.IGNORECASE,
)

# Titles that are clearly NOT audiobooks
JUNK_TITLE_RE = re.compile(
    r'Bible|Testament|Biblia|Psalm|Psalt'
    r'|Біблія|Псалт|Завіт|Євангел|Євангеліє'
    r'|проповед|sermon|Prayer|revival|mennonit'
    r'|\.com[-/]|\.org[-/\d]|^http|^www\.'
    r'|^\d{3,5}$'
    r'|^[a-z]{1,5}\d{3,}$'
    r'|RAVE ZONE|HARDCORE|BANDOR|bandura|POLKA'
    r'|Folk Song|Народна пісня|шансон'
    r'|^\d{2,3}\s'      # "001 Введение"
    r'|Псалм|Псал\s'
    r'|библи[яи]',
    re.IGNORECASE,
)

# Subjects that clearly mean music or religion — skip
JUNK_SUBJECTS = {
    "music", "jazz", "rock", "folk music", "classical music",
    "музыка", "музика", "песни", "пісні", "концерт", "альбом",
    "шансон", "religion", "bible", "sermon", "church",
    "библия", "проповедь", "религия", "евангелие",
}

# Archive.org queries for Russian audiobooks by title
QUERIES = {
    # Primary: title contains аудиокнига (Russian word)
    "ru_title_main": (
        'title:"аудиокнига" AND mediatype:audio'
    ),
    # Secondary: title contains аудиокнига + extra modern terms
    "ru_title_modern": (
        '(title:"аудио книга" OR title:"audio kniga") AND mediatype:audio AND '
        '(language:Russian OR language:russian OR language:rus)'
    ),
}


class RuTitleArchiveImporter(InternetArchiveImporter):
    """Imports Russian audiobooks by searching for Cyrillic 'аудиокнига' in title."""

    def __init__(self, session: AsyncSession, query_key: str = "ru_title_main"):
        super().__init__(session)
        if query_key not in QUERIES:
            raise ValueError(f"query_key must be one of {list(QUERIES)}")
        self.source_name = query_key
        self.source_display_name = "Internet Archive (Russian)"
        self._query = QUERIES[query_key]

    async def _search_page(self, page: int) -> dict:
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

        subjects = doc.get("subject", [])
        if isinstance(subjects, str):
            subjects = [subjects]
        subjects_lower = {s.lower() for s in (subjects or [])}
        if subjects_lower & JUNK_SUBJECTS:
            self.skipped += 1
            return

        # Force language to Russian — Archive.org metadata is wrong for many items
        doc = dict(doc)
        doc["language"] = "Russian"
        # Strip "Аудиокнига " prefix from title if present
        raw_title = doc.get("title", "")
        if raw_title.lower().startswith("аудиокнига "):
            doc["title"] = raw_title[len("аудиокнига "):].strip()

        await super()._process_item(doc, source_id)
