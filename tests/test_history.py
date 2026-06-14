import pytest
from app.db.repositories.books import HistoryRepository


@pytest.mark.asyncio
async def test_history_upsert_creates_entry(session, sample_user, sample_book):
    repo = HistoryRepository(session)
    await repo.upsert(sample_user.id, sample_book.id, chapter_id=None, position_seconds=120.0)
    entry = await repo.get_last(sample_user.id, sample_book.id)
    assert entry is not None
    assert entry.position_seconds == 120.0


@pytest.mark.asyncio
async def test_history_upsert_updates_position(session, sample_user, sample_book):
    repo = HistoryRepository(session)
    await repo.upsert(sample_user.id, sample_book.id, chapter_id=None, position_seconds=60.0)
    await repo.upsert(sample_user.id, sample_book.id, chapter_id=None, position_seconds=300.0)

    entry = await repo.get_last(sample_user.id, sample_book.id)
    assert entry.position_seconds == 300.0


@pytest.mark.asyncio
async def test_history_records_chapter(session, sample_user, sample_book):
    from app.db.models import Chapter
    from sqlalchemy import select
    result = await session.execute(
        select(Chapter).where(Chapter.book_id == sample_book.id)
    )
    chapter = result.scalar_one_or_none()
    assert chapter is not None

    repo = HistoryRepository(session)
    await repo.upsert(sample_user.id, sample_book.id, chapter_id=chapter.id, position_seconds=500.0)
    entry = await repo.get_last(sample_user.id, sample_book.id)
    assert entry.chapter_id == chapter.id
    assert entry.position_seconds == 500.0


@pytest.mark.asyncio
async def test_history_get_user_history_empty(session, sample_user):
    repo = HistoryRepository(session)
    books, total = await repo.get_user_history(sample_user.id)
    assert total == 0
    assert books == []


@pytest.mark.asyncio
async def test_history_get_user_history_returns_books(session, sample_user, sample_book):
    repo = HistoryRepository(session)
    await repo.upsert(sample_user.id, sample_book.id, chapter_id=None, position_seconds=0)
    books, total = await repo.get_user_history(sample_user.id)
    assert total == 1
    assert books[0].id == sample_book.id


@pytest.mark.asyncio
async def test_resume_from_last_position(session, sample_user, sample_book):
    from app.db.models import Chapter
    from sqlalchemy import select
    result = await session.execute(
        select(Chapter).where(Chapter.book_id == sample_book.id)
    )
    chapter = result.scalar_one_or_none()

    repo = HistoryRepository(session)
    await repo.upsert(sample_user.id, sample_book.id, chapter.id, 750.5)

    # Simulate "continue from last position"
    last = await repo.get_last(sample_user.id, sample_book.id)
    assert last is not None
    assert last.chapter_id == chapter.id
    assert last.position_seconds == 750.5
