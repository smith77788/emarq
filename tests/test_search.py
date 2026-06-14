import pytest
from app.db.repositories.books import BookRepository
from app.db.models import Book, Source, Author, Genre, BookAuthor, BookGenre, Chapter


@pytest.mark.asyncio
async def test_search_by_title(session, sample_book):
    repo = BookRepository(session)
    books, total = await repo.search(query="Tom Sawyer")
    assert total >= 1
    assert any(b.id == sample_book.id for b in books)


@pytest.mark.asyncio
async def test_search_by_author(session, sample_book):
    repo = BookRepository(session)
    books, total = await repo.search(query="Mark Twain")
    assert total >= 1


@pytest.mark.asyncio
async def test_search_by_language(session, sample_book):
    repo = BookRepository(session)
    books, total = await repo.search(language="English")
    assert total >= 1


@pytest.mark.asyncio
async def test_search_no_results(session, sample_book):
    repo = BookRepository(session)
    books, total = await repo.search(query="ZZZNORESULTZZZ")
    assert total == 0
    assert books == []


@pytest.mark.asyncio
async def test_search_pagination(session, sample_source):
    repo = BookRepository(session)
    # Add 15 books
    for i in range(15):
        b = Book(
            source_id=sample_source.id,
            external_id=f"pagtest-{i}",
            title=f"Pagination Test Book {i}",
            language="English",
            is_visible=True,
        )
        session.add(b)
        await session.flush()
        ch = Chapter(
            book_id=b.id, chapter_number=1,
            title="Ch 1", audio_url="http://example.com/audio.mp3", is_available=True
        )
        session.add(ch)
    await session.commit()

    books_p1, total = await repo.search(page=1)
    assert total >= 15
    assert len(books_p1) == 10

    books_p2, _ = await repo.search(page=2)
    assert len(books_p2) >= 5


@pytest.mark.asyncio
async def test_search_by_genre(session, sample_book):
    repo = BookRepository(session)
    books, total = await repo.search(genre="fiction")
    assert total >= 1


@pytest.mark.asyncio
async def test_get_popular(session, sample_book):
    repo = BookRepository(session)
    await repo.increment_listen_count(sample_book.id)
    popular = await repo.get_popular(limit=5)
    assert len(popular) >= 1
    assert popular[0].listen_count >= 1


@pytest.mark.asyncio
async def test_get_recent(session, sample_book):
    repo = BookRepository(session)
    recent = await repo.get_recent(limit=5)
    assert len(recent) >= 1
