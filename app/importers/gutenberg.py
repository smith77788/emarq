import asyncio
import logging
from typing import Optional, List
import httpx
from slugify import slugify
from tenacity import retry, stop_after_attempt, wait_exponential
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Book, Chapter, BookAuthor, BookGenre
from app.importers.base import BaseImporter

logger = logging.getLogger(__name__)

GUTENDEX_API = "https://gutendex.com/books"
LIBRIVOX_SEARCH = "https://librivox.org/api/feed/audiobooks"


class GutenbergMetadataImporter(BaseImporter):
    """
    Uses Gutendex API (Project Gutenberg metadata) to find books that have
    LibriVox audio versions. Only creates entries when an audio source is found.
    """
    source_name = "gutenberg"
    source_display_name = "Project Gutenberg / LibriVox"
    source_base_url = "https://www.gutenberg.org"
    source_license = "Public Domain"

    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.client = httpx.AsyncClient(timeout=60.0, follow_redirects=True)
        self.processed = 0
        self.created = 0
        self.skipped = 0
        self.errors = 0

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=30))
    async def _fetch_page(self, url: str) -> dict:
        resp = await self.client.get(url)
        resp.raise_for_status()
        return resp.json()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=15))
    async def _find_librivox_audio(self, title: str, author: str) -> Optional[dict]:
        """Search LibriVox API for audio version of a Gutenberg book."""
        params = {
            "format": "json",
            "title": title[:50],
            "extended": "1",
            "fields": "id,title,url_librivox,url_iarchive,totaltimesecs,sections,authors",
            "limit": 3,
        }
        try:
            resp = await self.client.get(LIBRIVOX_SEARCH, params=params)
            resp.raise_for_status()
            data = resp.json()
            books = data.get("books", []) if isinstance(data, dict) else []
            for book in books:
                lv_authors = book.get("authors", [])
                lv_sections = book.get("sections", [])
                if lv_sections and len(lv_sections) > 0:
                    return book
        except Exception:
            pass
        return None

    async def _run_import(self, resume: bool = True):
        lv_source = await self.book_repo.get_or_create_source(
            "librivox", "LibriVox", "https://librivox.org", "Public Domain"
        )
        lv_source_id = lv_source.id  # cache as plain int — rollbacks expire ORM objects
        gut_source = await self.book_repo.get_or_create_source(
            self.source_name, self.source_display_name,
            self.source_base_url, self.source_license
        )
        gut_source_id = gut_source.id  # cache as plain int

        cursor = await self.import_repo.get_cursor(self.source_name) if resume else None
        next_url = cursor.get("next_url", GUTENDEX_API) if cursor else GUTENDEX_API
        self.processed = cursor.get("processed", 0) if cursor else 0

        logger.info(f"[Gutenberg] Starting import from {next_url}")

        while next_url:
            try:
                data = await self._fetch_page(next_url)
            except Exception as e:
                logger.error(f"[Gutenberg] Failed to fetch {next_url}: {e}")
                self.errors += 1
                await asyncio.sleep(10)
                break

            results = data.get("results", [])
            for book_data in results:
                await self._process_book(book_data, lv_source_id, gut_source_id)
                self.processed += 1

            next_url = data.get("next")
            await self.import_repo.save_cursor(self.source_name, {
                "next_url": next_url or "",
                "processed": self.processed,
            })
            await self._update_progress(self.processed, self.created, 0, self.skipped, self.errors)
            logger.info(f"[Gutenberg] Processed {self.processed}, next={next_url}")
            await asyncio.sleep(1)

        await self.import_repo.clear_cursor(self.source_name)
        await self.client.aclose()

    async def _process_book(self, data: dict, lv_source_id: int, gut_source_id: int):
        gut_id = str(data.get("id", ""))
        if not gut_id:
            self.skipped += 1
            return

        title = data.get("title", "").strip()
        if not title:
            self.skipped += 1
            return

        # Check copyright - only public domain
        if data.get("copyright", True):
            self.skipped += 1
            return

        authors_data = data.get("authors", [])
        author_name = authors_data[0].get("name", "") if authors_data else ""

        try:
            # Check if already in librivox collection (to avoid duplicates)
            existing_gut = await self.book_repo.get_book_by_external(gut_source_id, gut_id)
            if existing_gut:
                self.skipped += 1
                return

            # Try to find LibriVox audio
            lv_book = await self._find_librivox_audio(title, author_name)
            await asyncio.sleep(0.5)

            if not lv_book:
                self.skipped += 1
                return

            lv_id = str(lv_book.get("id", ""))
            if not lv_id:
                self.skipped += 1
                return

            # Check if LibriVox book already imported
            existing_lv = await self.book_repo.get_book_by_external(lv_source_id, lv_id)
            if existing_lv:
                self.skipped += 1
                return

            sections = lv_book.get("sections", [])
            valid_sections = [s for s in sections if s.get("listen_url")]
            if not valid_sections:
                self.skipped += 1
                return

            # Create the book linked to LibriVox source with Gutenberg metadata
            gut_cover = self._extract_cover(data)
            description = self._build_description(data, lv_book)

            book = Book(
                source_id=lv_source_id,
                external_id=lv_id,
                title=title,
                description=description,
                language=self._extract_language(data),
                cover_url=gut_cover,
                source_url=lv_book.get("url_librivox", f"https://librivox.org/reader/{lv_id}"),
                license="Public Domain",
                total_duration=float(lv_book.get("totaltimesecs", 0) or 0),
                is_visible=True,
            )
            self.session.add(book)
            await self.session.flush()
            book_id = book.id  # cache before nested rollbacks can expire the ORM object

            await self._link_authors(book_id, authors_data)
            await self._link_subjects(book_id, data.get("subjects", []))
            await self._link_bookshelves(book_id, data.get("bookshelves", []))
            await self._create_chapters(book_id, valid_sections)
            await self.session.commit()
            self.created += 1

        except Exception as e:
            logger.error(f"[Gutenberg] Error processing {gut_id}: {e}")
            await self.session.rollback()
            self.errors += 1

    async def _link_authors(self, book_id: int, authors: list):
        from app.db.models import BookAuthor
        for a in authors:
            name = a.get("name", "").strip()
            if not name:
                continue
            # Gutenberg has "Last, First" format — normalize
            if "," in name:
                parts = name.split(",", 1)
                name = f"{parts[1].strip()} {parts[0].strip()}"
            slug = slugify(name) or "unknown"
            author = await self.book_repo.get_or_create_author(name, slug)
            author_id = author.id  # cache before savepoint rollback can expire it
            try:
                async with self.session.begin_nested():
                    self.session.add(BookAuthor(book_id=book_id, author_id=author_id))
            except Exception:
                pass  # duplicate link — skip

    async def _link_subjects(self, book_id: int, subjects: list):
        from app.db.models import BookGenre
        seen = set()
        for subj in subjects:
            name = subj.strip()[:200]
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            slug = slugify(name) or "unknown"
            if not slug:
                continue
            genre = await self.book_repo.get_or_create_genre(name, slug)
            genre_id = genre.id  # cache before savepoint rollback can expire it
            try:
                async with self.session.begin_nested():
                    self.session.add(BookGenre(book_id=book_id, genre_id=genre_id))
            except Exception:
                pass  # duplicate link — skip

    async def _link_bookshelves(self, book_id: int, shelves: list):
        await self._link_subjects(book_id, shelves)

    async def _create_chapters(self, book_id: int, sections: list):
        from app.db.models import Chapter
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
            self.session.add(ch)

    def _extract_cover(self, data: dict) -> str:
        formats = data.get("formats", {})
        for key in formats:
            if "image" in key.lower() or "cover" in key.lower():
                return formats[key]
        return ""

    def _extract_language(self, data: dict) -> str:
        langs = data.get("languages", [])
        return langs[0] if langs else "en"

    def _build_description(self, gut_data: dict, lv_data: dict) -> str:
        desc = lv_data.get("description", "") or ""
        if not desc:
            desc = f"Public domain audiobook from LibriVox. Gutenberg ID: {gut_data.get('id', '')}."
        return desc[:5000]

    def _parse_duration(self, playtime: str) -> float:
        if not playtime:
            return 0
        try:
            parts = str(playtime).split(":")
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            elif len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
        except (ValueError, IndexError):
            pass
        return 0
