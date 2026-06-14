from datetime import datetime, timedelta
from typing import Optional, List
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.db.models import Subscription, SubscriptionPlan, Payment, SubscriptionStatus, PaymentStatus


class SubscriptionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_plans(self) -> List[SubscriptionPlan]:
        result = await self.session.execute(
            select(SubscriptionPlan).where(SubscriptionPlan.is_active == True).order_by(SubscriptionPlan.duration_days)
        )
        return list(result.scalars().all())

    async def get_plan(self, plan_id: int) -> Optional[SubscriptionPlan]:
        result = await self.session.execute(
            select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id)
        )
        return result.scalar_one_or_none()

    async def get_active_subscription(self, user_id: int) -> Optional[Subscription]:
        now = datetime.utcnow()
        result = await self.session.execute(
            select(Subscription)
            .options(selectinload(Subscription.plan))
            .where(
                Subscription.user_id == user_id,
                Subscription.status == SubscriptionStatus.active,
                Subscription.expires_at > now,
            )
            .order_by(Subscription.expires_at.desc())
        )
        return result.scalar_one_or_none()

    async def has_active_subscription(self, user_id: int) -> bool:
        sub = await self.get_active_subscription(user_id)
        return sub is not None

    async def create_subscription(self, user_id: int, plan_id: int) -> Subscription:
        plan = await self.get_plan(plan_id)
        now = datetime.utcnow()
        sub = Subscription(
            user_id=user_id,
            plan_id=plan_id,
            status=SubscriptionStatus.active,
            started_at=now,
            expires_at=now + timedelta(days=plan.duration_days),
        )
        self.session.add(sub)
        await self.session.commit()
        await self.session.refresh(sub)
        return sub

    async def create_payment(self, user_id: int, plan_id: int, amount: int,
                              currency: str, payload: str) -> Payment:
        payment = Payment(
            user_id=user_id,
            plan_id=plan_id,
            amount=amount,
            currency=currency,
            status=PaymentStatus.pending,
            payload=payload,
        )
        self.session.add(payment)
        await self.session.commit()
        await self.session.refresh(payment)
        return payment

    async def complete_payment(self, payload: str, telegram_charge_id: str,
                                provider_charge_id: str) -> Optional[Payment]:
        result = await self.session.execute(
            select(Payment).where(Payment.payload == payload)
        )
        payment = result.scalar_one_or_none()
        if not payment:
            return None
        payment.status = PaymentStatus.completed
        payment.telegram_payment_charge_id = telegram_charge_id
        payment.provider_payment_charge_id = provider_charge_id
        sub = await self.create_subscription(payment.user_id, payment.plan_id)
        payment.subscription_id = sub.id
        await self.session.commit()
        return payment

    async def count_active(self) -> int:
        now = datetime.utcnow()
        result = await self.session.execute(
            select(func.count()).select_from(Subscription).where(
                Subscription.status == SubscriptionStatus.active,
                Subscription.expires_at > now,
            )
        )
        return result.scalar() or 0

    async def expire_old_subscriptions(self) -> int:
        now = datetime.utcnow()
        from sqlalchemy import update
        result = await self.session.execute(
            update(Subscription)
            .where(Subscription.status == SubscriptionStatus.active, Subscription.expires_at <= now)
            .values(status=SubscriptionStatus.expired)
        )
        await self.session.commit()
        return result.rowcount
