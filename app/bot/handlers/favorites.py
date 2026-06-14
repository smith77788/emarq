from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import User
from app.db.repositories.books import FavoriteRepository, BookRepository, HistoryRepository
from app.bot.keyboards.main import catalog_kb, back_kb
from app.services.formatting import paginate_info

router = Router()


@router.message(Command("favorites"))
async def cmd_favorites(message: Message, session: AsyncSession, db_user: User):
    repo = FavoriteRepository(session)
    books, total = await repo.get_user_favorites(db_user.id, page=1)
    text = f"⭐ <b>Избранное</b>\n{paginate_info(total, 1)}"
    if not books:
        text = "⭐ <b>Избранное пусто.</b>\n\nДобавляйте книги из каталога!"
    kb = catalog_kb(books, 1, total) if books else back_kb()
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(lambda c: c.data == "favorites")
async def cb_favorites(callback: CallbackQuery, session: AsyncSession, db_user: User):
    repo = FavoriteRepository(session)
    books, total = await repo.get_user_favorites(db_user.id, page=1)
    text = f"⭐ <b>Избранное</b>\n{paginate_info(total, 1)}"
    if not books:
        text = "⭐ <b>Избранное пусто.</b>\n\nДобавляйте книги из каталога!"
    kb = catalog_kb(books, 1, total) if books else back_kb()
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("fav_toggle:"))
async def cb_fav_toggle(callback: CallbackQuery, session: AsyncSession, db_user: User):
    book_id = int(callback.data.split(":")[1])
    repo = FavoriteRepository(session)
    is_fav = await repo.is_favorite(db_user.id, book_id)

    if is_fav:
        await repo.remove(db_user.id, book_id)
        await callback.answer("Удалено из избранного.", show_alert=False)
    else:
        await repo.add(db_user.id, book_id)
        await callback.answer("Добавлено в избранное ⭐", show_alert=False)

    # Refresh book detail
    book_repo = BookRepository(session)
    book = await book_repo.get_by_id(book_id)
    if book:
        from app.db.repositories.subscriptions import SubscriptionRepository
        sub_repo = SubscriptionRepository(session)
        has_access = await sub_repo.has_active_subscription(db_user.id)
        chapters = await book_repo.get_chapters(book_id)
        new_is_fav = not is_fav
        resume_chapter_id = None
        if has_access:
            hist_repo = HistoryRepository(session)
            last = await hist_repo.get_last(db_user.id, book_id)
            if last and last.chapter_id:
                resume_chapter_id = last.chapter_id
        from app.services.formatting import format_book_card
        from app.bot.keyboards.main import book_detail_kb
        text = format_book_card(book, new_is_fav, has_access)
        kb = book_detail_kb(
            book_id, new_is_fav, has_access, len(chapters),
            resume_chapter_id=resume_chapter_id,
            source_url=book.source_url,
        )
        try:
            await callback.message.edit_caption(caption=text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            try:
                await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
            except Exception:
                pass


@router.message(Command("history"))
async def cmd_history(message: Message, session: AsyncSession, db_user: User):
    repo = HistoryRepository(session)
    books, total = await repo.get_user_history(db_user.id, page=1)
    text = f"🕐 <b>История прослушивания</b>\n{paginate_info(total, 1)}"
    if not books:
        text = "🕐 <b>История пуста.</b>\n\nНачните слушать книги!"
    kb = catalog_kb(books, 1, total) if books else back_kb()
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(lambda c: c.data == "history")
async def cb_history(callback: CallbackQuery, session: AsyncSession, db_user: User):
    repo = HistoryRepository(session)
    books, total = await repo.get_user_history(db_user.id, page=1)
    text = f"🕐 <b>История прослушивания</b>\n{paginate_info(total, 1)}"
    if not books:
        text = "🕐 <b>История пуста.</b>"
    kb = catalog_kb(books, 1, total) if books else back_kb()
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()
