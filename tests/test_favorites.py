import pytest
from app.db.repositories.books import FavoriteRepository


@pytest.mark.asyncio
async def test_add_favorite(session, sample_user, sample_book):
    repo = FavoriteRepository(session)
    added = await repo.add(sample_user.id, sample_book.id)
    assert added is True
    assert await repo.is_favorite(sample_user.id, sample_book.id) is True


@pytest.mark.asyncio
async def test_add_favorite_idempotent(session, sample_user, sample_book):
    # Cache IDs before any rollback can expire the ORM objects
    user_id = sample_user.id
    book_id = sample_book.id
    repo = FavoriteRepository(session)
    await repo.add(user_id, book_id)
    # Second add should not raise, returns False
    result = await repo.add(user_id, book_id)
    assert result is False
    # Still only one entry
    books, total = await repo.get_user_favorites(user_id)
    assert total == 1


@pytest.mark.asyncio
async def test_remove_favorite(session, sample_user, sample_book):
    repo = FavoriteRepository(session)
    await repo.add(sample_user.id, sample_book.id)
    removed = await repo.remove(sample_user.id, sample_book.id)
    assert removed is True
    assert await repo.is_favorite(sample_user.id, sample_book.id) is False


@pytest.mark.asyncio
async def test_remove_nonexistent_favorite(session, sample_user, sample_book):
    repo = FavoriteRepository(session)
    result = await repo.remove(sample_user.id, sample_book.id)
    assert result is False


@pytest.mark.asyncio
async def test_get_user_favorites_empty(session, sample_user):
    repo = FavoriteRepository(session)
    books, total = await repo.get_user_favorites(sample_user.id)
    assert total == 0
    assert books == []


@pytest.mark.asyncio
async def test_get_user_favorites_returns_books(session, sample_user, sample_book):
    repo = FavoriteRepository(session)
    await repo.add(sample_user.id, sample_book.id)
    books, total = await repo.get_user_favorites(sample_user.id)
    assert total == 1
    assert books[0].id == sample_book.id
