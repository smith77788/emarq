import asyncio
import logging
from typing import Optional
import httpx
from slugify import slugify
from tenacity import retry, stop_after_attempt, wait_exponential
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Book, Chapter, BookAuthor, BookGenre
from app.db.repositories.books import BookRepository
from app.importers.base import BaseImporter
from app.config import settings

logger = logging.getLogger(__name__)

LIBRIVOX_API = "https://librivox.org/api/feed/audiobooks"
RESULTS_PER_PAGE = 50


class LibriVoxImporter(BaseImporter):
    source_name = "librivox"
    source_display_name = "LibriVox"
    source_base_url = "https://librivox.org"
    source_license = "Public Domain"

    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.client = httpx.AsyncClient(timeout=60.0, follow_redirects=True)
        self.processed = 0
        self.created = 0
        self.updated = 0
        self.skipped = 0
        self.errors = 0

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=30))
    async def _fetch_page(self, offset: int) -> dict:
        params = {
            "format": "json",
            "fields": "id,title,description,language,num_sections,url_librivox,url_iarchive,"
                      "url_zip_file,totaltime,totaltimesecs,authors,genres,sections,url_other,"
                      "copyright_year,url_project,id",
            "extended": "1",
            "offset": offset,
            "limit": RESULTS_PER_PAGE,
        }
        resp = await self.client.get(LIBRIVOX_API, params=params)
        resp.raise_for_status()
        return resp.json()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=15))
    async def _fetch_sections(self, book_id: str) -> list:
        params = {
            "format": "json",
            "fields": "id,section_number,title,file_name,playtime,listen_url",
            "book_id": book_id,
        }
        resp = await self.client.get(
            "https://librivox.org/api/feed/audiotracks", params=params
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("sections", []) if isinstance(data, dict) else []

    async def _run_import(self, resume: bool = True):
        source = await self.book_repo.get_or_create_source(
            self.source_name, self.source_display_name,
            self.source_base_url, self.source_license
        )
        source_id = source.id  # cache as plain int — rollbacks expire ORM objects

        cursor = await self.import_repo.get_cursor(self.source_name) if resume else None
        offset = cursor.get("offset", 0) if cursor else 0
        self.processed = cursor.get("processed", 0) if cursor else 0
        self.created = cursor.get("created", 0) if cursor else 0

        logger.info(f"[LibriVox] Starting import from offset {offset}")

        while True:
            try:
                data = await self._fetch_page(offset)
            except Exception as e:
                logger.error(f"[LibriVox] Failed to fetch page at offset {offset}: {e}")
                self.errors += 1
                await asyncio.sleep(10)
                continue

            books_data = data.get("books", [])
            if not books_data:
                logger.info(f"[LibriVox] No more books at offset {offset}, import done")
                break

            for book_data in books_data:
                await self._process_book(book_data, source_id)
                self.processed += 1

            await self.import_repo.save_cursor(self.source_name, {
                "offset": offset,
                "processed": self.processed,
                "created": self.created,
            })

            await self._update_progress(
                self.processed, self.created, self.updated, self.skipped, self.errors
            )

            logger.info(f"[LibriVox] Processed {self.processed} books (offset={offset})")
            offset += RESULTS_PER_PAGE
            await asyncio.sleep(1)

        await self.import_repo.clear_cursor(self.source_name)
        await self.client.aclose()

    async def _process_book(self, data: dict, source_id: int):
        external_id = str(data.get("id", ""))
        if not external_id:
            self.skipped += 1
            return

        title = data.get("title", "").strip()
        if not title:
            self.skipped += 1
            return

        try:
            existing = await self.book_repo.get_book_by_external(source_id, external_id)

            # Parse duration
            total_secs = 0
            try:
                total_secs = float(data.get("totaltimesecs", 0) or 0)
            except (ValueError, TypeError):
                pass

            # Parse sections from data or fetch separately
            sections = data.get("sections", []) or []
            if not sections:
                try:
                    sections = await self._fetch_sections(external_id)
                    await asyncio.sleep(0.3)
                except Exception as e:
                    logger.debug(f"[LibriVox] Could not fetch sections for {external_id}: {e}")

            # Build audio URL from sections or archive
            valid_chapters = [
                s for s in sections
                if s.get("listen_url") and s["listen_url"] != "http://www.archive.org"
            ]

            if not valid_chapters:
                self.skipped += 1
                return

            if existing:
                await self._update_book(existing, data, valid_chapters, total_secs)
                self.updated += 1
            else:
                await self._create_book(source_id, external_id, title, data, valid_chapters, total_secs)
                self.created += 1

        except Exception as e:
            logger.error(f"[LibriVox] Error processing book {external_id}: {e}")
            await self.session.rollback()  # reset session so next book can proceed
            self.errors += 1

    async def _create_book(self, source_id: int, external_id: str, title: str,
                            data: dict, sections: list, total_secs: float):
        cover_url = self._extract_cover(data, external_id)
        book = Book(
            source_id=source_id,
            external_id=external_id,
            title=title,
            description=data.get("description", ""),
            language=data.get("language", "English"),
            cover_url=cover_url,
            source_url=data.get("url_librivox", f"https://librivox.org/reader/{external_id}"),
            license="Public Domain",
            total_duration=total_secs,
            is_visible=True,
        )
        self.session.add(book)
        await self.session.flush()
        book_id = book.id  # cache before nested rollbacks can expire the ORM object

        await self._link_authors(book_id, data.get("authors", []))
        await self._link_genres(book_id, data.get("genres", []))
        await self._create_chapters(book_id, sections)

        await self.session.commit()

    async def _update_book(self, book: Book, data: dict, sections: list, total_secs: float):
        book.title = data.get("title", book.title).strip()
        book.description = data.get("description", book.description)
        book.total_duration = total_secs
        book.is_visible = True

        existing_chapters_result = await self.session.execute(
            __import__('sqlalchemy').select(Chapter).where(Chapter.book_id == book.id)
        )
        existing = {ch.chapter_number: ch for ch in existing_chapters_result.scalars()}

        for section in sections:
            num = int(section.get("section_number", 0))
            audio_url = section.get("listen_url", "")
            if not audio_url or num in existing:
                continue
            ch = Chapter(
                book_id=book.id,
                external_id=str(section.get("id", "")),
                chapter_number=num,
                title=section.get("title", f"Chapter {num}"),
                audio_url=audio_url,
                duration=self._parse_duration(section.get("playtime", "")),
                is_available=True,
            )
            self.session.add(ch)

        await self.session.commit()

    async def _link_authors(self, book_id: int, authors: list):
        for author_data in authors:
            if not author_data:
                continue
            name = f"{author_data.get('first_name', '')} {author_data.get('last_name', '')}".strip()
            if not name:
                name = author_data.get("name", "Unknown")
            slug = slugify(name) or "unknown"
            author = await self.book_repo.get_or_create_author(name, slug)
            author_id = author.id  # cache before savepoint rollback can expire it
            try:
                async with self.session.begin_nested():
                    self.session.add(BookAuthor(book_id=book_id, author_id=author_id))
            except Exception:
                pass  # duplicate link — skip

    async def _link_genres(self, book_id: int, genres: list):
        for genre_data in genres:
            if not genre_data:
                continue
            name = genre_data.get("name", "").strip()
            if not name:
                continue
            slug = slugify(name) or "unknown"
            genre = await self.book_repo.get_or_create_genre(name, slug)
            genre_id = genre.id  # cache before savepoint rollback can expire it
            try:
                async with self.session.begin_nested():
                    self.session.add(BookGenre(book_id=book_id, genre_id=genre_id))
            except Exception:
                pass  # duplicate link — skip

    async def _create_chapters(self, book_id: int, sections: list):
        seen_nums: set = set()
        for section in sections:
            audio_url = section.get("listen_url", "")
            if not audio_url:
                continue
            num = int(section.get("section_number", 0))
            if num in seen_nums:
                continue
            seen_nums.add(num)
            ch = Chapter(
                book_id=book_id,
                external_id=str(section.get("id", "")),
                chapter_number=num,
                title=section.get("title", f"Chapter {num}"),
                audio_url=audio_url,
                duration=self._parse_duration(section.get("playtime", "")),
                is_available=True,
            )
            try:
                async with self.session.begin_nested():
                    self.session.add(ch)
            except Exception:
                pass  # chapter conflict — skip

    def _parse_duration(self, playtime: str) -> float:
        if not playtime:
            return 0
        try:
            parts = playtime.split(":")
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            elif len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
        except (ValueError, IndexError):
            pass
        return 0

    def _extract_cover(self, data: dict, external_id: str) -> str:
        # LibriVox doesn't have covers, use Internet Archive thumbnail
        archive_id = data.get("url_iarchive", "")
        if archive_id:
            archive_id = archive_id.rstrip("/").split("/")[-1]
            return f"https://archive.org/services/img/{archive_id}"
        return f"https://archive.org/services/img/librivox_{external_id}"
