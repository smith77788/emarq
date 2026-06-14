import asyncio
import os
import pytest
import pytest_asyncio

# Set env vars before any app import so pydantic-settings picks them up
os.environ.setdefault("BOT_TOKEN", "1234567890:test_bot_token_placeholder")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.db.database import Base
from app.db.models import (
    User, SubscriptionPlan, Source, Author, Genre, Book,
    BookAuthor, Chapter
)

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="function")
async def engine():
    eng = create_async_engine(TEST_DB_URL, echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await eng.dispose()


@pytest_asyncio.fixture(scope="function")
async def session(engine):
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as sess:
        yield sess


@pytest_asyncio.fixture
async def sample_user(session):
    user = User(telegram_id=123456789, username="testuser", first_name="Test")
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


@pytest_asyncio.fixture
async def sample_plans(session):
    plans = [
        SubscriptionPlan(name="1 месяц", duration_days=30, price=29900, currency="RUB"),
        SubscriptionPlan(name="3 месяца", duration_days=90, price=69900, currency="RUB"),
        SubscriptionPlan(name="12 месяцев", duration_days=365, price=199900, currency="RUB"),
    ]
    session.add_all(plans)
    await session.commit()
    return plans


@pytest_asyncio.fixture
async def sample_source(session):
    source = Source(name="librivox", display_name="LibriVox",
                    base_url="https://librivox.org", license="Public Domain")
    session.add(source)
    await session.commit()
    await session.refresh(source)
    return source


@pytest_asyncio.fixture
async def sample_book(session, sample_source):
    author = Author(name="Mark Twain", slug="mark-twain")
    session.add(author)
    await session.flush()

    genre = Genre(name="Fiction", slug="fiction")
    session.add(genre)
    await session.flush()

    book = Book(
        source_id=sample_source.id,
        external_id="test-001",
        title="Adventures of Tom Sawyer",
        language="English",
        total_duration=3600.0,
        is_visible=True,
        license="Public Domain",
    )
    session.add(book)
    await session.flush()

    session.add(BookAuthor(book_id=book.id, author_id=author.id))
    from app.db.models import BookGenre
    session.add(BookGenre(book_id=book.id, genre_id=genre.id))

    chapter = Chapter(
        book_id=book.id,
        chapter_number=1,
        title="Chapter 1",
        audio_url="https://archive.org/download/tom_sawyer/ch01.mp3",
        duration=1800.0,
        is_available=True,
    )
    session.add(chapter)
    await session.commit()
    await session.refresh(book)
    return book
