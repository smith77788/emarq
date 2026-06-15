from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📚 Каталог", callback_data="catalog"),
         InlineKeyboardButton(text="🔍 Поиск", callback_data="search")],
        [InlineKeyboardButton(text="⭐ Избранное", callback_data="favorites"),
         InlineKeyboardButton(text="🕐 История", callback_data="history")],
        [InlineKeyboardButton(text="🔥 Популярное", callback_data="popular"),
         InlineKeyboardButton(text="🆕 Новинки", callback_data="recent")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="profile")],
    ])


def back_kb(callback: str = "start") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data=callback)]
    ])


def subscribe_plans_kb(plans: list) -> InlineKeyboardMarkup:
    buttons = []
    for plan in plans:
        price_str = f"{plan.price // 100} {plan.currency}"
        buttons.append([
            InlineKeyboardButton(
                text=f"💳 {plan.name} — {price_str}",
                callback_data=f"buy_plan:{plan.id}"
            )
        ])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="start")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def catalog_lang_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🇷🇺 Русские", callback_data="catalog_lang:ru:1"),
            InlineKeyboardButton(text="🇺🇦 Українські", callback_data="catalog_lang:uk:1"),
        ],
        [InlineKeyboardButton(text="⭐ Бестселлеры", callback_data="catalog_bestsellers:1")],
        [InlineKeyboardButton(text="🎙 По чтецам", callback_data="catalog_narrators")],
        [InlineKeyboardButton(text="🎭 По жанрам", callback_data="catalog_genres")],
        [InlineKeyboardButton(text="🌐 Все книги", callback_data="catalog_lang:all:1")],
        [InlineKeyboardButton(text="◀️ Меню", callback_data="start")],
    ])


# Genre groups: (display label, internal key, list of slugs to match)
GENRE_GROUPS = [
    ("📜 Поэзия", "poetry", ["poetry"]),
    ("🏛 Мифы и легенды", "myths", ["myths-legends-fairy-tales"]),
    ("📖 Проза", "fiction", ["general-fiction", "literary-fiction", "literary-criticism"]),
    ("💝 Романтика", "romance", ["romance"]),
    ("😄 Юмор и сатира", "humor", ["humorous-fiction", "satire"]),
    ("📚 Классическая", "classic", ["published-1800-1900", "published-1900-onward", "single-author-collections"]),
    ("🎭 Рассказы", "stories", ["short-stories", "short-works", "anthologies", "dramatic-readings"]),
    ("⚔️ Война и история", "war", ["war-military", "biography-autobiography"]),
]


def genre_select_kb() -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for label, key, slugs in GENRE_GROUPS:
        # Use short key in callback data to stay under Telegram's 64-byte limit
        row.append(InlineKeyboardButton(text=label, callback_data=f"catalog_genre:{key}:1"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# Build lookup maps for handler use
GENRE_KEY_TO_SLUGS = {key: slugs for _, key, slugs in GENRE_GROUPS}
GENRE_KEY_TO_LABEL = {key: label for label, key, _ in GENRE_GROUPS}

# Famous narrators: (display label, short key, genre slug for filtering)
NARRATOR_GROUPS = [
    ("🎤 Сергей Чонишвили",  "cn",  "narrator-cn"),
    ("🎤 Игорь Князев",      "kn",  "narrator-kn"),
    ("🎤 Александр Клюквин", "kl",  "narrator-kl"),
    ("🎙 Все записи чтецов", "all", ""),
]
NARRATOR_KEY_TO_SLUG = {key: slug for _, key, slug in NARRATOR_GROUPS}
NARRATOR_KEY_TO_LABEL = {key: label for label, key, _ in NARRATOR_GROUPS}


# Words that indicate a channel/publisher name rather than a real author
_CHANNEL_WORDS = {
    "audiobook", "аудіокниг", "аудіо", "exo", "шарков", "корисн",
    "krapka", "audiobooks", "aurally", "books", "детектив",
}


def _book_btn_text(book) -> str:
    """Build button label: 'LastName — Title' when a real author is found."""
    title = book.title
    real_author = None
    for ba in (book.book_authors or []):
        name = (ba.author.name or "") if ba.author else ""
        lower = name.lower()
        if name and not any(w in lower for w in _CHANNEL_WORDS):
            real_author = name
            break

    if real_author:
        parts = real_author.split()
        last = parts[-1][:14] if parts else ""
        return f"📖 {last} — {title[:34]}"
    return f"📖 {title[:44]}"


def catalog_kb(books: list, page: int, total: int, page_size: int = 10,
               lang_code: str = "all", back_callback: str = "catalog") -> InlineKeyboardMarkup:
    buttons = []
    for book in books:
        buttons.append([
            InlineKeyboardButton(text=_book_btn_text(book), callback_data=f"book:{book.id}")
        ])
    nav = []
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > 1:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"catalog_lang:{lang_code}:{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"catalog_lang:{lang_code}:{page+1}"))
    if nav:
        buttons.append(nav)
    buttons.append([
        InlineKeyboardButton(text="🎭 По жанрам", callback_data="catalog_genres"),
        InlineKeyboardButton(text="◀️ Меню", callback_data="start"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def genre_catalog_kb(books: list, page: int, total: int, page_size: int = 10,
                     genre_key: str = "") -> InlineKeyboardMarkup:
    """Like catalog_kb but pagination and back button are genre-aware."""
    buttons = []
    for book in books:
        buttons.append([
            InlineKeyboardButton(text=_book_btn_text(book), callback_data=f"book:{book.id}")
        ])
    nav = []
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > 1:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"catalog_genre:{genre_key}:{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"catalog_genre:{genre_key}:{page+1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog_genres")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def narrator_select_kb() -> InlineKeyboardMarkup:
    buttons = []
    for label, key, _ in NARRATOR_GROUPS:
        buttons.append([InlineKeyboardButton(text=label, callback_data=f"catalog_narrator:{key}:1")])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def narrator_catalog_kb(books: list, page: int, total: int, page_size: int = 10,
                        narrator_key: str = "") -> InlineKeyboardMarkup:
    buttons = []
    for book in books:
        buttons.append([
            InlineKeyboardButton(text=_book_btn_text(book), callback_data=f"book:{book.id}")
        ])
    nav = []
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > 1:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"catalog_narrator:{narrator_key}:{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"catalog_narrator:{narrator_key}:{page+1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog_narrators")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def bestsellers_catalog_kb(books: list, page: int, total: int, page_size: int = 10) -> InlineKeyboardMarkup:
    buttons = []
    for book in books:
        buttons.append([
            InlineKeyboardButton(text=_book_btn_text(book), callback_data=f"book:{book.id}")
        ])
    nav = []
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > 1:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"catalog_bestsellers:{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"catalog_bestsellers:{page+1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def book_detail_kb(
    book_id: int,
    is_favorite: bool,
    has_access: bool,
    chapter_count: int,
    resume_chapter_id: int | None = None,
    source_url: str | None = None,
) -> InlineKeyboardMarkup:
    buttons = []
    if has_access and chapter_count > 0:
        if resume_chapter_id:
            buttons.append([
                InlineKeyboardButton(text="⏩ Продолжить", callback_data=f"play:{resume_chapter_id}"),
                InlineKeyboardButton(text="📋 Все главы", callback_data=f"chapters:{book_id}:1"),
            ])
        else:
            buttons.append([InlineKeyboardButton(text="▶️ Слушать", callback_data=f"chapters:{book_id}:1")])
    elif not has_access:
        buttons.append([InlineKeyboardButton(text="🔒 Оформить подписку", callback_data="subscribe")])
    fav_text = "★ Убрать из избранного" if is_favorite else "☆ В избранное"
    buttons.append([InlineKeyboardButton(text=fav_text, callback_data=f"fav_toggle:{book_id}")])
    if source_url:
        buttons.append([InlineKeyboardButton(text="🔗 Открыть источник", url=source_url)])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def chapters_kb(chapters: list, book_id: int, current_page: int,
                 total: int, per_page: int = 10) -> InlineKeyboardMarkup:
    buttons = []
    for ch in chapters:
        title = (ch.title or f"Глава {ch.chapter_number}")[:40]
        buttons.append([
            InlineKeyboardButton(text=f"▶ {title}", callback_data=f"play:{ch.id}")
        ])
    nav = []
    total_pages = max(1, (total + per_page - 1) // per_page)
    if current_page > 1:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"chapters:{book_id}:{current_page-1}"))
    nav.append(InlineKeyboardButton(text=f"{current_page}/{total_pages}", callback_data="noop"))
    if current_page < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"chapters:{book_id}:{current_page+1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="◀️ К книге", callback_data=f"book:{book_id}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def search_filter_kb(current_lang: str = "", current_genre: str = "") -> InlineKeyboardMarkup:
    lang_text = f"🌍 Язык: {current_lang}" if current_lang else "🌍 Все языки"
    genre_text = f"🎭 Жанр: {current_genre}" if current_genre else "🎭 Все жанры"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=lang_text, callback_data="filter_lang"),
         InlineKeyboardButton(text=genre_text, callback_data="filter_genre")],
        [InlineKeyboardButton(text="🔄 Сбросить фильтры", callback_data="search_reset")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="start")],
    ])


def admin_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="📥 LibriVox импорт", callback_data="admin_import_lv"),
         InlineKeyboardButton(text="📥 Archive импорт", callback_data="admin_import_ar")],
        [InlineKeyboardButton(text="🔄 Переиндексация", callback_data="admin_reindex")],
        [InlineKeyboardButton(text="📋 Последние джобы", callback_data="admin_jobs")],
        [InlineKeyboardButton(text="◀️ Меню", callback_data="start")],
    ])
