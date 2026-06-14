import pytest
from datetime import datetime, timedelta
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.models import SubscriptionStatus


@pytest.mark.asyncio
async def test_create_subscription(session, sample_user, sample_plans):
    repo = SubscriptionRepository(session)
    plan = sample_plans[0]  # 1 month
    sub = await repo.create_subscription(sample_user.id, plan.id)

    assert sub.user_id == sample_user.id
    assert sub.plan_id == plan.id
    assert sub.status == SubscriptionStatus.active
    assert sub.expires_at > datetime.utcnow()


@pytest.mark.asyncio
async def test_has_active_subscription_true(session, sample_user, sample_plans):
    repo = SubscriptionRepository(session)
    await repo.create_subscription(sample_user.id, sample_plans[0].id)
    assert await repo.has_active_subscription(sample_user.id) is True


@pytest.mark.asyncio
async def test_has_active_subscription_false(session, sample_user):
    repo = SubscriptionRepository(session)
    assert await repo.has_active_subscription(sample_user.id) is False


@pytest.mark.asyncio
async def test_get_plans(session, sample_plans):
    repo = SubscriptionRepository(session)
    plans = await repo.get_plans()
    assert len(plans) == 3
    assert plans[0].duration_days == 30
    assert plans[1].duration_days == 90
    assert plans[2].duration_days == 365


@pytest.mark.asyncio
async def test_expire_subscriptions(session, sample_user, sample_plans):
    from app.db.models import Subscription
    repo = SubscriptionRepository(session)
    plan = sample_plans[0]
    # Create an already-expired subscription
    sub = Subscription(
        user_id=sample_user.id,
        plan_id=plan.id,
        status=SubscriptionStatus.active,
        started_at=datetime.utcnow() - timedelta(days=60),
        expires_at=datetime.utcnow() - timedelta(days=30),
    )
    session.add(sub)
    await session.commit()

    expired = await repo.expire_old_subscriptions()
    assert expired == 1
    assert await repo.has_active_subscription(sample_user.id) is False


@pytest.mark.asyncio
async def test_create_and_complete_payment(session, sample_user, sample_plans):
    repo = SubscriptionRepository(session)
    plan = sample_plans[1]
    payload = f"sub_{sample_user.id}_{plan.id}_abc123"

    payment = await repo.create_payment(
        user_id=sample_user.id,
        plan_id=plan.id,
        amount=plan.price,
        currency="RUB",
        payload=payload,
    )
    assert payment.status.value == "pending"

    completed = await repo.complete_payment(
        payload=payload,
        telegram_charge_id="TG_CHARGE_123",
        provider_charge_id="PROVIDER_CHARGE_456",
    )
    assert completed is not None
    assert completed.status.value == "completed"
    assert await repo.has_active_subscription(sample_user.id) is True
