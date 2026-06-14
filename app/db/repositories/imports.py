import json
from datetime import datetime
from typing import Optional
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import ImportJob, ImportCursor, ImportStatus


class ImportRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_job(self, source_name: str) -> ImportJob:
        job = ImportJob(source_name=source_name, status=ImportStatus.pending)
        self.session.add(job)
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def start_job(self, job_id: int) -> ImportJob:
        await self.session.execute(
            update(ImportJob)
            .where(ImportJob.id == job_id)
            .values(status=ImportStatus.running, started_at=datetime.utcnow())
        )
        await self.session.commit()
        result = await self.session.execute(select(ImportJob).where(ImportJob.id == job_id))
        return result.scalar_one()

    async def update_job_progress(self, job_id: int, **kwargs):
        await self.session.execute(
            update(ImportJob).where(ImportJob.id == job_id).values(**kwargs)
        )
        await self.session.commit()

    async def complete_job(self, job_id: int, **kwargs):
        await self.session.execute(
            update(ImportJob)
            .where(ImportJob.id == job_id)
            .values(status=ImportStatus.completed, completed_at=datetime.utcnow(), **kwargs)
        )
        await self.session.commit()

    async def fail_job(self, job_id: int, error: str):
        await self.session.execute(
            update(ImportJob)
            .where(ImportJob.id == job_id)
            .values(status=ImportStatus.failed, last_error=error, completed_at=datetime.utcnow())
        )
        await self.session.commit()

    async def get_cursor(self, source_name: str) -> Optional[dict]:
        result = await self.session.execute(
            select(ImportCursor).where(ImportCursor.source_name == source_name)
        )
        cursor = result.scalar_one_or_none()
        if cursor:
            return json.loads(cursor.cursor_value)
        return None

    async def save_cursor(self, source_name: str, data: dict):
        result = await self.session.execute(
            select(ImportCursor).where(ImportCursor.source_name == source_name)
        )
        cursor = result.scalar_one_or_none()
        if cursor:
            cursor.cursor_value = json.dumps(data)
            cursor.updated_at = datetime.utcnow()
        else:
            cursor = ImportCursor(source_name=source_name, cursor_value=json.dumps(data))
            self.session.add(cursor)
        await self.session.commit()

    async def clear_cursor(self, source_name: str):
        result = await self.session.execute(
            select(ImportCursor).where(ImportCursor.source_name == source_name)
        )
        cursor = result.scalar_one_or_none()
        if cursor:
            await self.session.delete(cursor)
            await self.session.commit()

    async def get_recent_jobs(self, limit: int = 10) -> list:
        result = await self.session.execute(
            select(ImportJob).order_by(ImportJob.created_at.desc()).limit(limit)
        )
        return list(result.scalars().all())
