import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.importers.librivox import LibriVoxImporter
from app.db.repositories.books import BookRepository


MOCK_API_RESPONSE = {
    "books": [
        {
            "id": "1234",
            "title": "Adventures of Huckleberry Finn",
            "description": "A classic American novel.",
            "language": "English",
            "totaltimesecs": 7200,
            "url_librivox": "https://librivox.org/reader/1234",
            "url_iarchive": "https://archive.org/details/huck_finn",
            "authors": [
                {"first_name": "Mark", "last_name": "Twain"}
            ],
            "genres": [
                {"name": "Fiction"}
            ],
            "sections": [
                {
                    "id": "s1",
                    "section_number": 1,
                    "title": "Chapter 1",
                    "listen_url": "https://archive.org/download/huck_finn/ch01.mp3",
                    "playtime": "01:00:00",
                }
            ],
        }
    ]
}

MOCK_EMPTY_RESPONSE = {"books": []}


@pytest.mark.asyncio
async def test_librivox_import_creates_book(session):
    importer = LibriVoxImporter(session)

    call_count = 0

    async def mock_fetch_page(offset: int):
        nonlocal call_count
        call_count += 1
        if offset == 0:
            return MOCK_API_RESPONSE
        return MOCK_EMPTY_RESPONSE

    importer._fetch_page = mock_fetch_page

    source = await importer.book_repo.get_or_create_source(
        "librivox", "LibriVox", "https://librivox.org", "Public Domain"
    )

    # Run the core logic directly
    await importer._run_import(resume=False)

    repo = BookRepository(session)
    books, total = await repo.search(query="Huckleberry Finn")
    assert total >= 1
    assert books[0].title == "Adventures of Huckleberry Finn"


@pytest.mark.asyncio
async def test_librivox_import_idempotent(session):
    importer = LibriVoxImporter(session)
    call_count = 0

    async def mock_fetch_page(offset: int):
        nonlocal call_count
        call_count += 1
        if offset == 0 and call_count <= 2:
            return MOCK_API_RESPONSE
        return MOCK_EMPTY_RESPONSE

    importer._fetch_page = mock_fetch_page

    await importer._run_import(resume=False)
    created_first = importer.created

    # Second run — same data
    importer2 = LibriVoxImporter(session)
    importer2._fetch_page = mock_fetch_page
    await importer2._run_import(resume=False)

    repo = BookRepository(session)
    books, total = await repo.search(query="Huckleberry Finn")
    # Should still be 1 book (idempotent)
    assert total == 1


@pytest.mark.asyncio
async def test_librivox_skips_book_without_audio(session):
    importer = LibriVoxImporter(session)

    no_audio_response = {
        "books": [
            {
                "id": "9999",
                "title": "Book Without Audio",
                "language": "English",
                "totaltimesecs": 0,
                "authors": [],
                "genres": [],
                "sections": [],
            }
        ]
    }

    async def mock_fetch_page(offset: int):
        if offset == 0:
            return no_audio_response
        return MOCK_EMPTY_RESPONSE

    async def mock_fetch_sections(book_id: str):
        return []

    importer._fetch_page = mock_fetch_page
    importer._fetch_sections = mock_fetch_sections

    await importer._run_import(resume=False)

    assert importer.skipped >= 1
    repo = BookRepository(session)
    books, total = await repo.search(query="Book Without Audio")
    assert total == 0
