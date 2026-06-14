from typing import Callable, Dict, Any, Awaitable
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.repositories.users import UserRepository
from app.services.redis import check_rate_limit


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        session: AsyncSession = data.get("session")
        if not session:
            return await handler(event, data)

        user_obj = None
        if isinstance(event, Message):
            user_obj = event.from_user
        elif isinstance(event, CallbackQuery):
            user_obj = event.from_user

        if user_obj:
            repo = UserRepository(session)
            user, _ = await repo.get_or_create(
                telegram_id=user_obj.id,
                username=user_obj.username,
                first_name=user_obj.first_name,
                last_name=user_obj.last_name,
                language_code=user_obj.language_code,
            )
            data["db_user"] = user

            if user.is_banned:
                if isinstance(event, Message):
                    await event.answer("Вы заблокированы.")
                elif isinstance(event, CallbackQuery):
                    await event.answer("Вы заблокированы.", show_alert=True)
                return

        return await handler(event, data)


class RateLimitMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user_id = None
        if isinstance(event, Message):
            user_id = event.from_user.id if event.from_user else None
        elif isinstance(event, CallbackQuery):
            user_id = event.from_user.id if event.from_user else None

        if user_id:
            allowed = await check_rate_limit(user_id)
            if not allowed:
                if isinstance(event, Message):
                    await event.answer("⚠️ Слишком много запросов. Подождите немного.")
                elif isinstance(event, CallbackQuery):
                    await event.answer("⚠️ Слишком много запросов.", show_alert=True)
                return

        return await handler(event, data)
