"""
LibriVox importer filtered to Russian and Ukrainian books only.
Overrides _process_book to skip books in other languages.
"""
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.importers.librivox import LibriVoxImporter

logger = logging.getLogger(__name__)

TARGET_LANGUAGES = {"Russian", "Ukrainian", "Ukranian"}


class LibriVoxRuUkImporter(LibriVoxImporter):
    """Imports only Russian and Ukrainian books from LibriVox."""

    source_name = "librivox"  # same source — deduplication via UNIQUE(source_id, external_id)
    source_display_name = "LibriVox"

    def __init__(self, session: AsyncSession):
        super().__init__(session)

    async def _process_book(self, data: dict, source_id: int):
        lang = data.get("language", "")
        if lang not in TARGET_LANGUAGES:
            self.skipped += 1
            return
        await super()._process_book(data, source_id)
