import pytest
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.books import BookRepository


@pytest.mark.asyncio
async def test_no_access_without_subscription(session, sample_user, sample_book):
    sub_repo = SubscriptionRepository(session)
    has_access = await sub_repo.has_active_subscription(sample_user.id)
    assert has_access is False


@pytest.mark.asyncio
async def test_access_with_subscription(session, sample_user, sample_plans, sample_book):
    sub_repo = SubscriptionRepository(session)
    await sub_repo.create_subscription(sample_user.id, sample_plans[0].id)
    has_access = await sub_repo.has_active_subscription(sample_user.id)
    assert has_access is True


@pytest.mark.asyncio
async def test_chapters_available_for_subscriber(session, sample_user, sample_plans, sample_book):
    sub_repo = SubscriptionRepository(session)
    book_repo = BookRepository(session)

    await sub_repo.create_subscription(sample_user.id, sample_plans[0].id)
    chapters = await book_repo.get_chapters(sample_book.id)
    assert len(chapters) > 0


@pytest.mark.asyncio
async def test_book_visible_in_catalog(session, sample_book):
    book_repo = BookRepository(session)
    books, total = await book_repo.search(page=1)
    assert total >= 1
    ids = [b.id for b in books]
    assert sample_book.id in ids
