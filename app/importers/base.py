import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.repositories.imports import ImportRepository
from app.db.repositories.books import BookRepository

logger = logging.getLogger(__name__)


class BaseImporter(ABC):
    source_name: str = ""
    source_display_name: str = ""
    source_base_url: str = ""
    source_license: str = "Public Domain"

    def __init__(self, session: AsyncSession):
        self.session = session
        self.import_repo = ImportRepository(session)
        self.book_repo = BookRepository(session)
        self.job_id: Optional[int] = None

    async def run(self, resume: bool = True, full_reset: bool = False):
        if full_reset:
            await self.import_repo.clear_cursor(self.source_name)

        job = await self.import_repo.create_job(self.source_name)
        self.job_id = job.id
        await self.import_repo.start_job(self.job_id)
        logger.info(f"[{self.source_name}] Import job #{self.job_id} started")

        try:
            await self._run_import(resume=resume)
            await self.import_repo.complete_job(self.job_id)
            logger.info(f"[{self.source_name}] Import job #{self.job_id} completed")
        except Exception as e:
            logger.exception(f"[{self.source_name}] Import job #{self.job_id} failed: {e}")
            await self.import_repo.fail_job(self.job_id, str(e))
            raise

    @abstractmethod
    async def _run_import(self, resume: bool = True):
        pass

    async def _update_progress(self, processed: int, created: int = 0,
                                updated: int = 0, skipped: int = 0, errors: int = 0):
        if self.job_id:
            await self.import_repo.update_job_progress(
                self.job_id,
                processed_items=processed,
                created_items=created,
                updated_items=updated,
                skipped_items=skipped,
                error_count=errors,
            )
