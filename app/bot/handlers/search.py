from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.repositories.books import BookRepository
from app.bot.keyboards.main import catalog_kb, search_filter_kb
from app.services.formatting import paginate_info

router = Router()


class SearchState(StatesGroup):
    waiting_query = State()
    waiting_lang_filter = State()
    waiting_genre_filter = State()


@router.message(Command("search"))
async def cmd_search(message: Message, state: FSMContext):
    await state.set_state(SearchState.waiting_query)
    data = await state.get_data()
    lang = data.get("lang_filter", "")
    genre = data.get("genre_filter", "")
    await message.answer(
        "🔍 <b>Поиск</b>\n\nВведите название книги или имя автора:",
        reply_markup=search_filter_kb(lang, genre),
        parse_mode="HTML",
    )


@router.callback_query(lambda c: c.data == "search")
async def cb_search(callback: CallbackQuery, state: FSMContext):
    await state.set_state(SearchState.waiting_query)
    data = await state.get_data()
    lang = data.get("lang_filter", "")
    genre = data.get("genre_filter", "")
    await callback.message.edit_text(
        "🔍 <b>Поиск</b>\n\nВведите название книги или имя автора:",
        reply_markup=search_filter_kb(lang, genre),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(SearchState.waiting_query)
async def process_search(message: Message, state: FSMContext, session: AsyncSession):
    query = message.text.strip()
    data = await state.get_data()
    lang = data.get("lang_filter", "")
    genre = data.get("genre_filter", "")
    page = 1

    repo = BookRepository(session)
    books, total = await repo.search(query=query, language=lang, genre=genre, page=page)

    await state.update_data(last_query=query, last_page=page)

    text = f"🔍 Результаты для «{query}»\n{paginate_info(total, page)}"
    if not books:
        text = f"🔍 По запросу «{query}» ничего не найдено."

    kb = catalog_kb(books, page, total)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(lambda c: c.data == "filter_lang")
async def cb_filter_lang(callback: CallbackQuery, state: FSMContext):
    await state.set_state(SearchState.waiting_lang_filter)
    await callback.message.edit_text(
        "🌍 Введите язык (например: English, Russian, German):\n\nОтправьте «-» для сброса фильтра.",
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(SearchState.waiting_lang_filter)
async def process_lang_filter(message: Message, state: FSMContext):
    lang = message.text.strip()
    if lang == "-":
        lang = ""
    await state.update_data(lang_filter=lang)
    await state.set_state(SearchState.waiting_query)
    data = await state.get_data()
    genre = data.get("genre_filter", "")
    await message.answer(
        f"✅ Язык {'сброшен' if not lang else f'установлен: {lang}'}\n\nВведите запрос для поиска:",
        reply_markup=search_filter_kb(lang, genre),
        parse_mode="HTML",
    )


@router.callback_query(lambda c: c.data == "filter_genre")
async def cb_filter_genre(callback: CallbackQuery, state: FSMContext):
    await state.set_state(SearchState.waiting_genre_filter)
    await callback.message.edit_text(
        "🎭 Введите жанр (например: fiction, mystery, romance):\n\nОтправьте «-» для сброса.",
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(SearchState.waiting_genre_filter)
async def process_genre_filter(message: Message, state: FSMContext):
    genre = message.text.strip()
    if genre == "-":
        genre = ""
    await state.update_data(genre_filter=genre)
    await state.set_state(SearchState.waiting_query)
    data = await state.get_data()
    lang = data.get("lang_filter", "")
    await message.answer(
        f"✅ Жанр {'сброшен' if not genre else f'установлен: {genre}'}\n\nВведите запрос для поиска:",
        reply_markup=search_filter_kb(lang, genre),
        parse_mode="HTML",
    )


@router.callback_query(lambda c: c.data == "search_reset")
async def cb_search_reset(callback: CallbackQuery, state: FSMContext):
    await state.update_data(lang_filter="", genre_filter="")
    await state.set_state(SearchState.waiting_query)
    await callback.message.edit_text(
        "🔄 Фильтры сброшены.\n\nВведите запрос для поиска:",
        reply_markup=search_filter_kb(),
        parse_mode="HTML",
    )
    await callback.answer()
