from typing import Optional, List, Tuple
from sqlalchemy import select, func, or_, and_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, joinedload
from app.db.models import (
    Book, Chapter, Author, Genre, Source, BookAuthor, BookGenre,
    Favorite, ListeningHistory
)


PAGE_SIZE = 10


class BookRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    def _book_query(self):
        return (
            select(Book)
            .options(
                selectinload(Book.book_authors).selectinload(BookAuthor.author),
                selectinload(Book.book_genres).selectinload(BookGenre.genre),
                selectinload(Book.source),
            )
            .where(Book.is_visible == True)
        )

    async def get_by_id(self, book_id: int) -> Optional[Book]:
        result = await self.session.execute(
            self._book_query().where(Book.id == book_id)
        )
        return result.scalar_one_or_none()

    async def search(
        self,
        query: str = "",
        language: str = "",
        genre: str = "",
        genre_slugs: List[str] = None,
        source_name: str = "",
        min_duration: float = 0,
        max_duration: float = 0,
        page: int = 1,
    ) -> Tuple[List[Book], int]:
        q = self._book_query()
        filters = []
        if query:
            q = q.join(BookAuthor, isouter=True).join(Author, isouter=True)
            filters.append(
                or_(
                    Book.title.ilike(f"%{query}%"),
                    Author.name.ilike(f"%{query}%"),
                )
            )
        if language:
            if language.lower() == "ukrainian":
                filters.append(Book.language.in_(["Ukrainian", "ukr", "Ukranian", "uk", "Українська"]))
            elif language.lower() == "russian":
                filters.append(Book.language.in_(["Russian", "russian", "rus", "ru"]))
            else:
                filters.append(Book.language.ilike(language))
        # Support both genre_slugs (list) and legacy genre (single string)
        effective_slugs = genre_slugs if genre_slugs is not None else ([genre] if genre else None)
        if effective_slugs:
            genre_sub = (
                select(BookGenre.book_id)
                .join(Genre)
                .where(Genre.slug.in_(effective_slugs))
            )
            filters.append(Book.id.in_(genre_sub))
        if source_name:
            source_sub = select(Source.id).where(Source.name.ilike(source_name))
            filters.append(Book.source_id.in_(source_sub))
        if min_duration:
            filters.append(Book.total_duration >= min_duration)
        if max_duration:
            filters.append(Book.total_duration <= max_duration)
        if filters:
            q = q.where(and_(*filters))

        count_q = select(func.count()).select_from(q.subquery())
        total_result = await self.session.execute(count_q)
        total = total_result.scalar() or 0

        q = q.order_by(Book.title).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        result = await self.session.execute(q)
        books = list(result.unique().scalars().all())
        return books, total

    async def search_narrator(
        self,
        narrator_query: str = "",
        source_name: str = "",
        page: int = 1,
    ) -> Tuple[List[Book], int]:
        """Books by narrator — searches title+author for narrator name, or all narrator-source books."""
        q = self._book_query()
        filters = []
        if narrator_query:
            q = q.join(BookAuthor, isouter=True).join(Author, isouter=True)
            filters.append(
                or_(
                    Book.title.ilike(f"%{narrator_query}%"),
                    Author.name.ilike(f"%{narrator_query}%"),
                )
            )
        if source_name:
            source_sub = select(Source.id).where(Source.name == source_name)
            filters.append(Book.source_id.in_(source_sub))
        if filters:
            q = q.where(and_(*filters))

        count_q = select(func.count()).select_from(q.subquery())
        total_result = await self.session.execute(count_q)
        total = total_result.scalar() or 0

        q = q.order_by(Book.title).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        result = await self.session.execute(q)
        return list(result.unique().scalars().all()), total

    async def search_source(
        self,
        source_name: str,
        page: int = 1,
    ) -> Tuple[List[Book], int]:
        """All books from a specific source, alphabetically."""
        q = self._book_query()
        source_sub = select(Source.id).where(Source.name == source_name)
        q = q.where(Book.source_id.in_(source_sub))

        count_q = select(func.count()).select_from(q.subquery())
        total_result = await self.session.execute(count_q)
        total = total_result.scalar() or 0

        q = q.order_by(Book.title).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        result = await self.session.execute(q)
        return list(result.unique().scalars().all()), total

    async def get_popular(self, limit: int = 10) -> List[Book]:
        result = await self.session.execute(
            self._book_query().order_by(Book.listen_count.desc()).limit(limit)
        )
        return list(result.unique().scalars().all())

    async def get_recent(self, limit: int = 10) -> List[Book]:
        result = await self.session.execute(
            self._book_query().order_by(Book.created_at.desc()).limit(limit)
        )
        return list(result.unique().scalars().all())

    async def get_chapters(self, book_id: int) -> List[Chapter]:
        result = await self.session.execute(
            select(Chapter)
            .where(Chapter.book_id == book_id, Chapter.is_available == True)
            .order_by(Chapter.chapter_number)
        )
        return list(result.scalars().all())

    async def get_chapter(self, chapter_id: int) -> Optional[Chapter]:
        result = await self.session.execute(
            select(Chapter).where(Chapter.id == chapter_id)
        )
        return result.scalar_one_or_none()

    async def increment_listen_count(self, book_id: int):
        await self.session.execute(
            update(Book).where(Book.id == book_id).values(listen_count=Book.listen_count + 1)
        )
        await self.session.commit()

    async def count_books(self) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(Book).where(Book.is_visible == True)
        )
        return result.scalar() or 0

    async def count_chapters(self) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(Chapter).where(Chapter.is_available == True)
        )
        return result.scalar() or 0

    async def hide_book(self, book_id: int):
        await self.session.execute(
            update(Book).where(Book.id == book_id).values(is_visible=False)
        )
        await self.session.commit()

    async def get_or_create_source(self, name: str, display_name: str,
                                    base_url: str = "", license: str = "") -> Source:
        result = await self.session.execute(select(Source).where(Source.name == name))
        src = result.scalar_one_or_none()
        if not src:
            src = Source(name=name, display_name=display_name, base_url=base_url, license=license)
            self.session.add(src)
            await self.session.flush()
        return src

    async def get_or_create_author(self, name: str, slug: str) -> Author:
        result = await self.session.execute(select(Author).where(Author.slug == slug))
        author = result.scalar_one_or_none()
        if not author:
            author = Author(name=name, slug=slug)
            self.session.add(author)
            await self.session.flush()
        return author

    async def get_or_create_genre(self, name: str, slug: str) -> Genre:
        result = await self.session.execute(select(Genre).where(Genre.slug == slug))
        genre = result.scalar_one_or_none()
        if not genre:
            genre = Genre(name=name, slug=slug)
            self.session.add(genre)
            await self.session.flush()
        return genre

    async def get_book_by_external(self, source_id: int, external_id: str) -> Optional[Book]:
        result = await self.session.execute(
            select(Book).where(Book.source_id == source_id, Book.external_id == external_id)
        )
        return result.scalar_one_or_none()

    async def count_by_source(self) -> List[dict]:
        result = await self.session.execute(
            select(Source.display_name, func.count(Book.id))
            .join(Book, isouter=True)
            .group_by(Source.id, Source.display_name)
        )
        return [{"source": row[0], "count": row[1]} for row in result.all()]

    async def get_popular_genres(self, min_books: int = 2) -> List[dict]:
        """Get genres that have at least min_books books."""
        result = await self.session.execute(
            select(Genre.name, Genre.slug, func.count(BookGenre.book_id).label("cnt"))
            .join(BookGenre, BookGenre.genre_id == Genre.id)
            .join(Book, Book.id == BookGenre.book_id)
            .where(Book.is_visible == True)
            .group_by(Genre.id, Genre.name, Genre.slug)
            .having(func.count(BookGenre.book_id) >= min_books)
            .order_by(func.count(BookGenre.book_id).desc())
        )
        return [{"name": r[0], "slug": r[1], "count": r[2]} for r in result.all()]


class FavoriteRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def add(self, user_id: int, book_id: int) -> bool:
        from sqlalchemy.exc import IntegrityError
        fav = Favorite(user_id=user_id, book_id=book_id)
        self.session.add(fav)
        try:
            await self.session.commit()
            return True
        except IntegrityError:
            await self.session.rollback()
            return False

    async def remove(self, user_id: int, book_id: int) -> bool:
        result = await self.session.execute(
            select(Favorite).where(Favorite.user_id == user_id, Favorite.book_id == book_id)
        )
        fav = result.scalar_one_or_none()
        if fav:
            await self.session.delete(fav)
            await self.session.commit()
            return True
        return False

    async def is_favorite(self, user_id: int, book_id: int) -> bool:
        result = await self.session.execute(
            select(Favorite).where(Favorite.user_id == user_id, Favorite.book_id == book_id)
        )
        return result.scalar_one_or_none() is not None

    async def get_user_favorites(self, user_id: int, page: int = 1) -> Tuple[List[Book], int]:
        from sqlalchemy.orm import selectinload
        q = (
            select(Book)
            .join(Favorite, Favorite.book_id == Book.id)
            .options(
                selectinload(Book.book_authors).selectinload(BookAuthor.author),
                selectinload(Book.source),
            )
            .where(Favorite.user_id == user_id, Book.is_visible == True)
            .order_by(Favorite.created_at.desc())
        )
        count_result = await self.session.execute(select(func.count()).select_from(q.subquery()))
        total = count_result.scalar() or 0
        q = q.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        result = await self.session.execute(q)
        return list(result.unique().scalars().all()), total


class HistoryRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def upsert(self, user_id: int, book_id: int, chapter_id: Optional[int],
                      position_seconds: float):
        from datetime import datetime
        result = await self.session.execute(
            select(ListeningHistory).where(
                ListeningHistory.user_id == user_id,
                ListeningHistory.book_id == book_id,
            )
        )
        entry = result.scalar_one_or_none()
        if entry:
            entry.chapter_id = chapter_id
            entry.position_seconds = position_seconds
            entry.listened_at = datetime.utcnow()
        else:
            entry = ListeningHistory(
                user_id=user_id, book_id=book_id,
                chapter_id=chapter_id, position_seconds=position_seconds
            )
            self.session.add(entry)
        await self.session.commit()

    async def get_last(self, user_id: int, book_id: int) -> Optional[ListeningHistory]:
        result = await self.session.execute(
            select(ListeningHistory)
            .options(joinedload(ListeningHistory.chapter))
            .where(ListeningHistory.user_id == user_id, ListeningHistory.book_id == book_id)
        )
        return result.scalar_one_or_none()

    async def get_user_history(self, user_id: int, page: int = 1) -> Tuple[List[Book], int]:
        q = (
            select(Book)
            .join(ListeningHistory, ListeningHistory.book_id == Book.id)
            .options(
                selectinload(Book.book_authors).selectinload(BookAuthor.author),
                selectinload(Book.source),
            )
            .where(ListeningHistory.user_id == user_id, Book.is_visible == True)
            .order_by(ListeningHistory.listened_at.desc())
        )
        count_result = await self.session.execute(select(func.count()).select_from(q.subquery()))
        total = count_result.scalar() or 0
        q = q.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        result = await self.session.execute(q)
        return list(result.unique().scalars().all()), total
