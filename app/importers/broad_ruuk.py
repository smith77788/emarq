"""
Максимально широкий імпорт російських та українських аудіокниг.
Три хвилі пошуку для максимального покриття.
"""
import asyncio
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.importers.archive import InternetArchiveImporter, ARCHIVE_SEARCH, RESULTS_PER_PAGE

logger = logging.getLogger(__name__)

# Теги предметів, що вказують на музику — такі пропускаємо
MUSIC_SUBJECTS = {
    "music", "jazz", "rock", "pop", "classical", "folk music",
    "музыка", "музика", "песни", "пісні", "концерт", "альбом",
    "electronic", "hip-hop", "rap", "punk", "metal", "blues",
}

QUERIES = {
    # Хвиля 1: за мовою, без явної музики
    "archive_ru_lang": (
        "mediatype:audio AND language:Russian AND NOT subject:music "
        "AND NOT subject:jazz AND NOT subject:rock AND NOT subject:Музыка AND NOT subject:Песни"
    ),
    # Хвиля 2: українською мовою
    "archive_uk_lang": (
        "mediatype:audio AND "
        "(language:Ukrainian OR language:Ukr OR language:Ukranian OR language:Українська) "
        "AND NOT subject:music AND NOT subject:jazz AND NOT subject:rock"
    ),
    # Хвиля 3: тег «аудиокнига» — незалежно від мови (переважно рос/укр)
    "archive_ruuk_tag": (
        "mediatype:audio AND "
        "(subject:аудиокнига OR subject:аудиокниги OR subject:audiokniga OR "
        "subject:аудіокнига OR subject:аудіокниги OR subject:audiobook_russian OR "
        "subject:audiobook_ukraine)"
    ),
}


class BroadRuUkImporter(InternetArchiveImporter):
    """
    Широкий імпорт аудіокниг з Archive.org.
    source_key визначає хвилю (один з ключів QUERIES).
    """

    def __init__(self, session: AsyncSession, source_key: str):
        super().__init__(session)
        if source_key not in QUERIES:
            raise ValueError(f"source_key must be one of {list(QUERIES)}")
        self.source_name = source_key
        self.source_display_name = f"Internet Archive ({source_key})"
        self._query = QUERIES[source_key]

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
        """Пропускаємо очевидну музику перед завантаженням метаданих."""
        subjects = doc.get("subject", [])
        if isinstance(subjects, str):
            subjects = [subjects]
        subjects_lower = {s.lower() for s in (subjects or [])}
        if subjects_lower & MUSIC_SUBJECTS:
            self.skipped += 1
            return
        await super()._process_item(doc, source_id)

    def _extract_audio_files(self, meta: dict, identifier: str):
        """Менш суворий фільтр — не вимагаємо '64kb' у назві файлу."""
        import os
        from app.importers.archive import AUDIO_EXTENSIONS

        files = meta.get("files", [])
        audio = []
        for f in files:
            name = f.get("name", "")
            ext = os.path.splitext(name)[1].lower()
            fmt = f.get("format", "").lower()
            if ext not in AUDIO_EXTENSIONS and "mp3" not in fmt and "ogg" not in fmt:
                continue
            # Пропускаємо лише service-файли (sample, preview)
            if any(kw in name.lower() for kw in ("sample", "preview", "trailer", "_clip")):
                continue
            url = f"https://archive.org/download/{identifier}/{name}"
            audio.append({
                "name": name,
                "url": url,
                "size": int(f.get("size", 0) or 0),
                "length": f.get("length", ""),
                "title": f.get("title", name),
            })
        audio.sort(key=lambda x: x["name"])
        return audio[:300]
