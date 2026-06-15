import math
import re
from typing import List
from app.db.models import Book, Chapter


def _clean_html(text: str) -> str:
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'<[^>]+>', '', text)
    return text.strip()


def format_duration(seconds: float) -> str:
    if not seconds:
        return "—"
    seconds = int(seconds)
    h, m = divmod(seconds, 3600)
    m, s = divmod(m, 60)
    if h:
        return f"{h}ч {m}м"
    return f"{m}м {s}с"


def format_book_card(
    book: Book,
    is_favorite: bool = False,
    has_access: bool = False,
    chapter_count: int = 0,
    resume_chapter_title: str | None = None,
) -> str:
    authors = ", ".join(
        ba.author.name for ba in (book.book_authors or [])
    ) or "Неизвестный автор"
    genres = ", ".join(
        bg.genre.name for bg in (book.book_genres or [])
    ) or "—"
    duration = format_duration(book.total_duration or 0)
    source = book.source.display_name if book.source else "—"
    fav_mark = "⭐ " if is_favorite else ""
    lock = "" if has_access else " 🔒"
    chapters_info = f"{chapter_count} гл." if chapter_count else "—"

    text = (
        f"{fav_mark}📖 <b>{book.title}</b>{lock}\n\n"
        f"👤 <b>Автор:</b> {authors}\n"
        f"🌍 <b>Язык:</b> {book.language or '—'}\n"
        f"🎭 <b>Жанры:</b> {genres}\n"
        f"⏱ <b>Длительность:</b> {duration}\n"
        f"🎵 <b>Глав:</b> {chapters_info}\n"
        f"🔥 <b>Прослушиваний:</b> {book.listen_count or 0}\n"
        f"📚 <b>Источник:</b> {source}\n"
        f"⚖️ <b>Лицензия:</b> {book.license or 'Public Domain'}\n"
    )
    if resume_chapter_title:
        text += f"\n⏩ <i>Последнее: {resume_chapter_title}</i>\n"
    if book.description:
        desc = _clean_html(book.description)[:500]
        if len(_clean_html(book.description)) > 500:
            desc += "..."
        text += f"\n📝 {desc}"
    return text


def format_chapter_list(chapters: List[Chapter], current_page: int = 1,
                         per_page: int = 10) -> tuple[str, List[Chapter]]:
    start = (current_page - 1) * per_page
    page_chapters = chapters[start:start + per_page]
    text = f"📋 <b>Главы</b> ({len(chapters)} всего):\n\n"
    for ch in page_chapters:
        dur = format_duration(ch.duration or 0)
        text += f"  {ch.chapter_number}. {ch.title or f'Глава {ch.chapter_number}'} ({dur})\n"
    return text, page_chapters


def paginate_info(total: int, page: int, page_size: int = 10) -> str:
    total_pages = max(1, math.ceil(total / page_size))
    return f"Стр. {page}/{total_pages} • {total} книг"


def format_subscription_info(sub) -> str:
    if not sub:
        return "❌ Подписка не активна"
    return (
        f"✅ <b>Подписка активна</b>\n"
        f"📋 Тариф: {sub.plan.name}\n"
        f"📅 До: {sub.expires_at.strftime('%d.%m.%Y')}"
    )
