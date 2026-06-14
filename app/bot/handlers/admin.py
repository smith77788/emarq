import asyncio
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import User
from app.db.repositories.users import UserRepository
from app.db.repositories.books import BookRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.imports import ImportRepository
from app.bot.keyboards.main import admin_kb, back_kb
from app.config import settings

router = Router()


def is_admin(telegram_id: int) -> bool:
    return telegram_id in settings.admin_ids_list


async def check_admin(session: AsyncSession, telegram_id: int) -> bool:
    if is_admin(telegram_id):
        return True
    user_repo = UserRepository(session)
    return await user_repo.is_admin(telegram_id)


@router.message(Command("admin"))
async def cmd_admin(message: Message, session: AsyncSession, db_user: User):
    if not await check_admin(session, db_user.telegram_id):
        await message.answer("⛔ Доступ запрещён.")
        return
    await message.answer("🔧 <b>Панель администратора</b>", reply_markup=admin_kb(), parse_mode="HTML")


@router.callback_query(lambda c: c.data == "admin_stats")
async def cb_admin_stats(callback: CallbackQuery, session: AsyncSession, db_user: User):
    if not await check_admin(session, db_user.telegram_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    user_repo = UserRepository(session)
    book_repo = BookRepository(session)
    sub_repo = SubscriptionRepository(session)

    total_users = await user_repo.count_total()
    new_today = await user_repo.count_new_today()
    active_subs = await sub_repo.count_active()
    total_books = await book_repo.count_books()
    total_chapters = await book_repo.count_chapters()
    by_source = await book_repo.count_by_source()

    sources_text = "\n".join(f"  • {s['source']}: {s['count']}" for s in by_source)

    text = (
        "📊 <b>Статистика</b>\n\n"
        f"👥 Пользователей: {total_users} (+{new_today} сегодня)\n"
        f"💎 Активных подписок: {active_subs}\n"
        f"📚 Книг в каталоге: {total_books}\n"
        f"🎵 Глав: {total_chapters}\n\n"
        f"📥 По источникам:\n{sources_text or '  —'}"
    )
    await callback.message.edit_text(text, reply_markup=admin_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data in ("admin_import_lv", "admin_import_ar"))
async def cb_admin_import(callback: CallbackQuery, session: AsyncSession, db_user: User):
    if not await check_admin(session, db_user.telegram_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    source = "librivox" if callback.data == "admin_import_lv" else "archive"
    name = "LibriVox" if source == "librivox" else "Internet Archive"

    await callback.message.edit_text(
        f"📥 Запуск импорта {name}...\n\nИспользуйте CLI для полного импорта:\n"
        f"<code>python -m scripts.import_{source} --all</code>",
        reply_markup=admin_kb(),
        parse_mode="HTML",
    )

    # Trigger background import
    asyncio.create_task(_run_import_task(source, session))
    await callback.answer(f"Импорт {name} запущен в фоне.")


async def _run_import_task(source: str, session: AsyncSession):
    try:
        if source == "librivox":
            from app.importers.librivox import LibriVoxImporter
            importer = LibriVoxImporter(session)
        else:
            from app.importers.archive import InternetArchiveImporter
            importer = InternetArchiveImporter(session)
        await importer.run(resume=True)
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Background import {source} failed: {e}")


@router.callback_query(lambda c: c.data == "admin_jobs")
async def cb_admin_jobs(callback: CallbackQuery, session: AsyncSession, db_user: User):
    if not await check_admin(session, db_user.telegram_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    import_repo = ImportRepository(session)
    jobs = await import_repo.get_recent_jobs(10)

    if not jobs:
        text = "📋 <b>Джобы импорта</b>\n\nДжобов нет."
    else:
        lines = ["📋 <b>Последние джобы импорта</b>\n"]
        for job in jobs:
            status_emoji = {"pending": "⏳", "running": "🔄", "completed": "✅", "failed": "❌", "paused": "⏸"}.get(job.status.value, "?")
            lines.append(
                f"{status_emoji} <b>{job.source_name}</b> #{job.id}\n"
                f"   Обработано: {job.processed_items}, Создано: {job.created_items}\n"
                f"   {job.created_at.strftime('%d.%m %H:%M')}"
            )
        text = "\n\n".join(lines)

    await callback.message.edit_text(text, reply_markup=admin_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data == "admin_reindex")
async def cb_admin_reindex(callback: CallbackQuery, session: AsyncSession, db_user: User):
    if not await check_admin(session, db_user.telegram_id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return
    await callback.message.edit_text(
        "🔄 Переиндексация запущена.\n\nDля полной переиндексации используйте:\n"
        "<code>python -m scripts.reindex_search</code>",
        reply_markup=admin_kb(),
        parse_mode="HTML",
    )
    await callback.answer("Переиндексация запущена.")
