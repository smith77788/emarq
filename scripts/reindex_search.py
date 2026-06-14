"""
Reindex search: hide books with no available chapters, show books that have them.

Usage:
    python -m scripts.reindex_search
"""
import asyncio
import logging
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def run():
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Book, Chapter
    from sqlalchemy import select, update, func

    async with AsyncSessionLocal() as session:
        # Find books with no available chapters → hide
        subq = (
            select(Chapter.book_id)
            .where(Chapter.is_available == True)
            .group_by(Chapter.book_id)
            .having(func.count(Chapter.id) > 0)
        )
        result = await session.execute(
            update(Book).where(Book.id.not_in(subq)).values(is_visible=False).returning(Book.id)
        )
        hidden = len(result.fetchall())

        # Show books that now have chapters
        result2 = await session.execute(
            update(Book).where(Book.id.in_(subq)).values(is_visible=True).returning(Book.id)
        )
        shown = len(result2.fetchall())

        await session.commit()
        logger.info(f"Reindex done: {hidden} books hidden, {shown} books shown")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
