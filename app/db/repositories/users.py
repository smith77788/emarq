from datetime import datetime
from typing import Optional, List
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import User, AdminUser


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create(self, telegram_id: int, **kwargs) -> tuple[User, bool]:
        result = await self.session.execute(select(User).where(User.telegram_id == telegram_id))
        user = result.scalar_one_or_none()
        if user:
            return user, False
        user = User(telegram_id=telegram_id, **kwargs)
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user, True

    async def get_by_telegram_id(self, telegram_id: int) -> Optional[User]:
        result = await self.session.execute(select(User).where(User.telegram_id == telegram_id))
        return result.scalar_one_or_none()

    async def update(self, user: User, **kwargs) -> User:
        for k, v in kwargs.items():
            setattr(user, k, v)
        await self.session.commit()
        return user

    async def count_total(self) -> int:
        from sqlalchemy import func
        result = await self.session.execute(select(func.count()).select_from(User))
        return result.scalar() or 0

    async def count_new_today(self) -> int:
        from sqlalchemy import func
        today = datetime.utcnow().date()
        result = await self.session.execute(
            select(func.count()).select_from(User).where(func.date(User.created_at) == today)
        )
        return result.scalar() or 0

    async def is_admin(self, telegram_id: int) -> bool:
        result = await self.session.execute(
            select(AdminUser).where(AdminUser.telegram_id == telegram_id)
        )
        return result.scalar_one_or_none() is not None

    async def add_admin(self, telegram_id: int, username: Optional[str] = None, is_super: bool = False) -> AdminUser:
        admin = AdminUser(telegram_id=telegram_id, username=username, is_super=is_super)
        self.session.add(admin)
        await self.session.commit()
        await self.session.refresh(admin)
        return admin

    async def list_admins(self) -> List[AdminUser]:
        result = await self.session.execute(select(AdminUser))
        return list(result.scalars().all())
