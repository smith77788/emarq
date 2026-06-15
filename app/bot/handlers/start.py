from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import User
from app.db.repositories.subscriptions import SubscriptionRepository
from app.bot.keyboards.main import main_menu_kb
from app.services.formatting import format_subscription_info

router = Router()

WELCOME_TEXT = (
    "🎧 <b>AudioBook Bot</b>\n\n"
    "Аудиокниги на русском и украинском языках — бесплатно.\n\n"
    "🇺🇦 <b>Українські:</b> Мураками, Толкін, Остен, Гувер, Браун, Гейнлайн...\n"
    "🇷🇺 <b>Русские:</b> Достоевский, Тургенев, Пушкин, Чехов...\n\n"
    "📚 Каталог → выбрать язык или жанр\n"
    "🔍 Поиск → найти книгу по названию или автору\n\n"
    "▶️ Доступ бесплатный — слушайте без ограничений!\n\n"
    "Выберите раздел:"
)


@router.message(Command("start"))
async def cmd_start(message: Message, session: AsyncSession, db_user: User):
    await message.answer(WELCOME_TEXT, reply_markup=main_menu_kb(), parse_mode="HTML")


@router.callback_query(lambda c: c.data == "start")
async def cb_start(callback: CallbackQuery, session: AsyncSession, db_user: User):
    await callback.message.edit_text(WELCOME_TEXT, reply_markup=main_menu_kb(), parse_mode="HTML")
    await callback.answer()


@router.message(Command("help"))
async def cmd_help(message: Message):
    text = (
        "📚 <b>Команды бота:</b>\n\n"
        "/start — Главное меню\n"
        "/catalog — Каталог книг\n"
        "/search — Поиск\n"
        "/favorites — Избранное\n"
        "/history — История прослушивания\n"
        "/subscribe — Подписка\n"
        "/profile — Профиль\n"
        "/admin — Панель администратора\n"
        "/help — Справка"
    )
    await message.answer(text, parse_mode="HTML")


@router.message(Command("profile"))
async def cmd_profile(message: Message, session: AsyncSession, db_user: User):
    sub_repo = SubscriptionRepository(session)
    sub = await sub_repo.get_active_subscription(db_user.id)
    name = db_user.first_name or "Пользователь"
    sub_info = format_subscription_info(sub)
    text = (
        f"👤 <b>Профиль</b>\n\n"
        f"Имя: {name}\n"
        f"ID: {db_user.telegram_id}\n\n"
        f"{sub_info}"
    )
    from app.bot.keyboards.main import back_kb
    await message.answer(text, reply_markup=back_kb(), parse_mode="HTML")


@router.callback_query(lambda c: c.data == "profile")
async def cb_profile(callback: CallbackQuery, session: AsyncSession, db_user: User):
    sub_repo = SubscriptionRepository(session)
    sub = await sub_repo.get_active_subscription(db_user.id)
    name = db_user.first_name or "Пользователь"
    sub_info = format_subscription_info(sub)
    text = (
        f"👤 <b>Профиль</b>\n\n"
        f"Имя: {name}\n"
        f"ID: {db_user.telegram_id}\n\n"
        f"{sub_info}"
    )
    from app.bot.keyboards.main import back_kb
    await callback.message.edit_text(text, reply_markup=back_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data == "noop")
async def cb_noop(callback: CallbackQuery):
    await callback.answer()
