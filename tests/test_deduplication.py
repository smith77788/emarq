import pytest
from app.db.models import Book, Chapter, Source
from app.db.repositories.books import BookRepository


@pytest.mark.asyncio
async def test_no_duplicate_books(session, sample_source):
    repo = BookRepository(session)

    book1 = Book(
        source_id=sample_source.id,
        external_id="dedup-001",
        title="Unique Book",
        language="English",
        is_visible=True,
    )
    session.add(book1)
    await session.flush()
    session.add(Chapter(book_id=book1.id, chapter_number=1,
                         audio_url="http://x.com/a.mp3", is_available=True))
    await session.commit()

    # Attempt to get or detect duplicate by external_id
    existing = await repo.get_book_by_external(sample_source.id, "dedup-001")
    assert existing is not None
    assert existing.title == "Unique Book"

    # Should not create a second one
    books, total = await repo.search(query="Unique Book")
    assert total == 1


@pytest.mark.asyncio
async def test_different_sources_same_title_not_duplicate(session):
    repo = BookRepository(session)

    src1 = await repo.get_or_create_source("src1", "Source 1")
    src2 = await repo.get_or_create_source("src2", "Source 2")

    for src in (src1, src2):
        b = Book(
            source_id=src.id,
            external_id="same-external-id",
            title="Same Title Different Source",
            is_visible=True,
        )
        session.add(b)
        await session.flush()
        session.add(Chapter(book_id=b.id, chapter_number=1,
                             audio_url="http://x.com/a.mp3", is_available=True))

    await session.commit()

    existing_src1 = await repo.get_book_by_external(src1.id, "same-external-id")
    existing_src2 = await repo.get_book_by_external(src2.id, "same-external-id")
    assert existing_src1 is not None
    assert existing_src2 is not None
    assert existing_src1.id != existing_src2.id


@pytest.mark.asyncio
async def test_hidden_book_not_in_catalog(session, sample_source):
    repo = BookRepository(session)

    book = Book(
        source_id=sample_source.id,
        external_id="hidden-001",
        title="Hidden Book",
        is_visible=False,
    )
    session.add(book)
    await session.commit()

    books, total = await repo.search(query="Hidden Book")
    assert total == 0


@pytest.mark.asyncio
async def test_book_with_no_chapters_can_be_hidden(session, sample_source):
    repo = BookRepository(session)

    book = Book(
        source_id=sample_source.id,
        external_id="nochapters-001",
        title="No Chapters Book",
        is_visible=True,
    )
    session.add(book)
    await session.commit()

    chapters = await repo.get_chapters(book.id)
    assert len(chapters) == 0
    # Reindex would hide this — verify hide works
    await repo.hide_book(book.id)
    books, total = await repo.search(query="No Chapters Book")
    assert total == 0
