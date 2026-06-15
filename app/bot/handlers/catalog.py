from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.db.models import User
from app.db.repositories.books import BookRepository, FavoriteRepository, HistoryRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.bot.keyboards.main import (
    catalog_lang_kb, catalog_kb, book_detail_kb, chapters_kb, back_kb,
    genre_select_kb, genre_catalog_kb, GENRE_GROUPS,
    GENRE_KEY_TO_SLUGS, GENRE_KEY_TO_LABEL,
    narrator_select_kb, narrator_catalog_kb, bestsellers_catalog_kb,
    NARRATOR_KEY_TO_SLUG, NARRATOR_KEY_TO_LABEL,
)
from app.services.formatting import format_book_card, format_duration, paginate_info

router = Router()
PER_PAGE = 10

# Коды языков для фильтрации
LANG_MAP = {
    "ru": "Russian",
    "uk": "Ukrainian",
    "all": "",
}
LANG_LABELS = {
    "ru": "🇷🇺 Русский",
    "uk": "🇺🇦 Украинский",
    "all": "🌐 Все языки",
}


async def _has_access(db_user: User, session: AsyncSession) -> bool:
    if settings.FREE_ACCESS:
        return True
    sub_repo = SubscriptionRepository(session)
    return await sub_repo.has_active_subscription(db_user.id)


async def _send_book_list(target, books, page, total, lang_code="all", edit=False):
    label = LANG_LABELS.get(lang_code, "")
    text = f"📚 <b>Каталог аудиокниг</b>  {label}\n{paginate_info(total, page)}\n\n"
    if not books:
        text += "Книг не найдено."
    kb = catalog_kb(books, page, total, PER_PAGE, lang_code=lang_code)
    if edit and hasattr(target, "message"):
        await _safe_edit(target, text, kb)
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(Command("catalog"))
async def cmd_catalog(message: Message):
    await message.answer("📚 <b>Каталог аудиокниг</b>\nВыберите язык:", reply_markup=catalog_lang_kb(), parse_mode="HTML")


async def _safe_edit(callback: CallbackQuery, text: str, reply_markup, parse_mode="HTML"):
    """Edit message text, handling photo messages by sending a new message instead."""
    try:
        await callback.message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    except Exception:
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)


@router.callback_query(lambda c: c.data == "catalog")
async def cb_catalog(callback: CallbackQuery):
    await _safe_edit(callback, "📚 <b>Каталог аудиокниг</b>\nВыберите язык:", catalog_lang_kb())
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("catalog_lang:"))
async def cb_catalog_lang(callback: CallbackQuery, session: AsyncSession):
    parts = callback.data.split(":")
    lang_code = parts[1] if len(parts) > 1 else "all"
    page = int(parts[2]) if len(parts) > 2 else 1
    lang = LANG_MAP.get(lang_code, "")

    repo = BookRepository(session)
    books, total = await repo.search(language=lang, page=page)
    await _send_book_list(callback, books, page, total, lang_code=lang_code, edit=True)
    await callback.answer()


@router.callback_query(lambda c: c.data == "catalog_genres")
async def cb_catalog_genres(callback: CallbackQuery):
    await _safe_edit(callback, "🎭 <b>Каталог по жанрам</b>\n\nВыберите жанр:", genre_select_kb())
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("catalog_genre:"))
async def cb_catalog_genre(callback: CallbackQuery, session: AsyncSession):
    parts = callback.data.split(":")
    genre_key = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1

    genre_slugs = GENRE_KEY_TO_SLUGS.get(genre_key, [genre_key])
    label = GENRE_KEY_TO_LABEL.get(genre_key, "📚 Жанр")

    repo = BookRepository(session)
    books, total = await repo.search(genre_slugs=genre_slugs, page=page)

    text = f"{label}\n{paginate_info(total, page)}\n\n"
    if not books:
        text += "Книг в этом жанре не найдено."

    kb = genre_catalog_kb(books, page, total, PER_PAGE, genre_key)
    await _safe_edit(callback, text, kb)
    await callback.answer()


@router.callback_query(lambda c: c.data == "catalog_narrators")
async def cb_catalog_narrators(callback: CallbackQuery):
    await _safe_edit(callback, "🎙 <b>Аудиокниги по чтецам</b>\n\nВыберите чтеца:", narrator_select_kb())
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("catalog_narrator:"))
async def cb_catalog_narrator(callback: CallbackQuery, session: AsyncSession):
    parts = callback.data.split(":")
    narrator_key = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1

    narrator_slug = NARRATOR_KEY_TO_SLUG.get(narrator_key, "")
    label = NARRATOR_KEY_TO_LABEL.get(narrator_key, "🎙 Чтецы")

    repo = BookRepository(session)
    if narrator_key == "all":
        books, total = await repo.search_source("ru_narrators", page=page)
    else:
        books, total = await repo.search(genre_slugs=[narrator_slug], page=page)

    text = f"{label}\n{paginate_info(total, page)}\n\n"
    if not books:
        text += "Книги не найдены."

    kb = narrator_catalog_kb(books, page, total, PER_PAGE, narrator_key)
    await _safe_edit(callback, text, kb)
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("catalog_bestsellers:"))
async def cb_catalog_bestsellers(callback: CallbackQuery, session: AsyncSession):
    parts = callback.data.split(":")
    page = int(parts[1]) if len(parts) > 1 else 1

    repo = BookRepository(session)
    books, total = await repo.search_source("ru_bestsellers", page=page)

    text = f"⭐ <b>Бестселлеры</b>\n{paginate_info(total, page)}\n\n"
    if not books:
        text += "Книги не найдены."

    kb = bestsellers_catalog_kb(books, page, total, PER_PAGE)
    await _safe_edit(callback, text, kb)
    await callback.answer()


@router.callback_query(lambda c: c.data == "popular")
async def cb_popular(callback: CallbackQuery, session: AsyncSession):
    repo = BookRepository(session)
    books = await repo.get_popular(limit=20)
    text = "🔥 <b>Популярные книги</b>\n\n"
    kb = catalog_kb(books, 1, len(books), len(books))
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data == "recent")
async def cb_recent(callback: CallbackQuery, session: AsyncSession):
    repo = BookRepository(session)
    books = await repo.get_recent(limit=20)
    text = "🆕 <b>Новые поступления</b>\n\n"
    kb = catalog_kb(books, 1, len(books), len(books))
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("book:"))
async def cb_book_detail(callback: CallbackQuery, session: AsyncSession, db_user: User):
    book_id = int(callback.data.split(":")[1])
    book_repo = BookRepository(session)
    fav_repo = FavoriteRepository(session)

    book = await book_repo.get_by_id(book_id)
    if not book:
        await callback.answer("Книга не найдена.", show_alert=True)
        return

    is_fav = await fav_repo.is_favorite(db_user.id, book_id)
    has_access = await _has_access(db_user, session)
    chapters = await book_repo.get_chapters(book_id)

    resume_chapter_id = None
    resume_chapter_title = None
    if has_access:
        hist_repo = HistoryRepository(session)
        last = await hist_repo.get_last(db_user.id, book_id)
        if last and last.chapter_id and last.chapter:
            resume_chapter_id = last.chapter_id
            resume_chapter_title = last.chapter.title or f"Глава {last.chapter.chapter_number}"

    text = format_book_card(
        book, is_fav, has_access,
        chapter_count=len(chapters),
        resume_chapter_title=resume_chapter_title,
    )
    kb = book_detail_kb(
        book_id, is_fav, has_access, len(chapters),
        resume_chapter_id=resume_chapter_id,
        source_url=book.source_url,
    )

    if book.cover_url:
        try:
            await callback.message.answer_photo(
                photo=book.cover_url,
                caption=text,
                reply_markup=kb,
                parse_mode="HTML",
            )
            await callback.message.delete()
        except Exception:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("chapters:"))
async def cb_chapters(callback: CallbackQuery, session: AsyncSession, db_user: User):
    parts = callback.data.split(":")
    book_id = int(parts[1])
    page = int(parts[2]) if len(parts) > 2 else 1

    if not await _has_access(db_user, session):
        await callback.answer("🔒 Нужна подписка для прослушивания.", show_alert=True)
        return

    book_repo = BookRepository(session)
    chapters = await book_repo.get_chapters(book_id)
    if not chapters:
        await callback.answer("Нет доступных глав.", show_alert=True)
        return

    per_page = 10
    start = (page - 1) * per_page
    page_chapters = chapters[start:start + per_page]
    total = len(chapters)

    book = await book_repo.get_by_id(book_id)
    text = f"📋 <b>{book.title if book else 'Книга'}</b>\nГлавы ({total}):"
    kb = chapters_kb(page_chapters, book_id, page, total, per_page)

    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("play:"))
async def cb_play_chapter(callback: CallbackQuery, session: AsyncSession, db_user: User):
    chapter_id = int(callback.data.split(":")[1])

    if not await _has_access(db_user, session):
        await callback.answer("🔒 Нужна подписка для прослушивания.", show_alert=True)
        return

    book_repo = BookRepository(session)
    chapter = await book_repo.get_chapter(chapter_id)
    if not chapter or not chapter.is_available:
        await callback.answer("Глава недоступна.", show_alert=True)
        return

    await book_repo.increment_listen_count(chapter.book_id)

    hist_repo = HistoryRepository(session)
    await hist_repo.upsert(db_user.id, chapter.book_id, chapter_id, 0)

    all_chapters = await book_repo.get_chapters(chapter.book_id)
    ids = [c.id for c in all_chapters]
    idx = ids.index(chapter_id) if chapter_id in ids else -1
    prev_id = ids[idx - 1] if idx > 0 else None
    next_id = ids[idx + 1] if idx >= 0 and idx < len(ids) - 1 else None

    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    nav_buttons = []
    if prev_id:
        nav_buttons.append(InlineKeyboardButton(text="⏮ Пред.", callback_data=f"play:{prev_id}"))
    nav_buttons.append(InlineKeyboardButton(text="📋 Главы", callback_data=f"chapters:{chapter.book_id}:1"))
    if next_id:
        nav_buttons.append(InlineKeyboardButton(text="След. ⏭", callback_data=f"play:{next_id}"))
    player_kb = InlineKeyboardMarkup(inline_keyboard=[
        nav_buttons,
        [InlineKeyboardButton(text="📖 К книге", callback_data=f"book:{chapter.book_id}")],
    ])

    dur = format_duration(chapter.duration or 0)
    title = chapter.title or f"Глава {chapter.chapter_number}"
    num_info = f"Глава {chapter.chapter_number}/{len(all_chapters)}"
    text = (
        f"▶️ <b>{title}</b>\n"
        f"📖 {num_info} • ⏱ {dur}\n\n"
        f"🔗 <a href=\"{chapter.audio_url}\">Открыть аудио напрямую</a>"
    )

    await callback.message.answer(text, parse_mode="HTML", reply_markup=player_kb,
                                   disable_web_page_preview=False)
    try:
        await callback.message.answer_audio(
            audio=chapter.audio_url,
            title=title,
            caption=f"📖 {num_info}",
        )
    except Exception:
        pass

    await callback.answer()
