"""
Check audio URLs and mark unavailable chapters.

Usage:
    python -m scripts.cleanup_unavailable_audio
    python -m scripts.cleanup_unavailable_audio --concurrency 10
"""
import asyncio
import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def check_url(client, chapter_id: int, url: str) -> tuple[int, bool]:
    try:
        resp = await client.head(url, timeout=10.0)
        return chapter_id, resp.status_code < 400
    except Exception:
        return chapter_id, False


async def run(concurrency: int = 5):
    import httpx
    from app.db.database import AsyncSessionLocal, engine
    from app.db.models import Chapter, Book
    from sqlalchemy import select, update

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Chapter.id, Chapter.audio_url, Chapter.book_id)
            .where(Chapter.is_available == True)
        )
        chapters = result.fetchall()
        logger.info(f"Checking {len(chapters)} chapters...")

        unavailable_ids = []
        sem = asyncio.Semaphore(concurrency)

        async def check_one(chid, url):
            async with sem:
                return await check_url(client, chid, url)

        async with httpx.AsyncClient(follow_redirects=True) as client:
            tasks = [check_one(ch.id, ch.audio_url) for ch in chapters]
            results = await asyncio.gather(*tasks, return_exceptions=True)

        for res in results:
            if isinstance(res, tuple):
                chid, ok = res
                if not ok:
                    unavailable_ids.append(chid)

        if unavailable_ids:
            await session.execute(
                update(Chapter).where(Chapter.id.in_(unavailable_ids)).values(is_available=False)
            )
            await session.commit()
            logger.info(f"Marked {len(unavailable_ids)} chapters as unavailable")

        # Reindex books
        from app.db.models import Base
        from sqlalchemy import func
        subq = (
            select(Chapter.book_id)
            .where(Chapter.is_available == True)
            .group_by(Chapter.book_id)
        )
        r = await session.execute(
            update(Book).where(Book.id.not_in(subq)).values(is_visible=False).returning(Book.id)
        )
        hidden = len(r.fetchall())
        await session.commit()
        logger.info(f"Hidden {hidden} books with no available chapters")

    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=5)
    args = parser.parse_args()
    asyncio.run(run(concurrency=args.concurrency))
