import asyncio
import logging
from typing import List, Optional
import httpx
from slugify import slugify
from tenacity import retry, stop_after_attempt, wait_exponential
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Book, Chapter, BookAuthor, BookGenre
from app.importers.base import BaseImporter

logger = logging.getLogger(__name__)

ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_METADATA = "https://archive.org/metadata"
RESULTS_PER_PAGE = 50

ALLOWED_MEDIA_TYPES = {"audio/mpeg", "audio/ogg", "audio/mp4", "audio/x-m4b",
                        "audio/flac", "audio/wav", "audio/ogg; codecs=vorbis"}
AUDIO_EXTENSIONS = {".mp3", ".ogg", ".m4a", ".m4b", ".flac", ".wav", ".opus"}


class InternetArchiveImporter(BaseImporter):
    source_name = "archive"
    source_display_name = "Internet Archive"
    source_base_url = "https://archive.org"
    source_license = "Public Domain / Creative Commons"

    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.client = httpx.AsyncClient(timeout=60.0, follow_redirects=True)
        self.processed = 0
        self.created = 0
        self.updated = 0
        self.skipped = 0
        self.errors = 0

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=30))
    async def _search_page(self, page: int) -> dict:
        params = {
            "q": (
                "mediatype:audio AND "
                "(subject:audiobook OR subject:\"audio book\" OR subject:librivox OR "
                "subject:\"public domain\" OR collection:librivoxaudio OR "
                "collection:audio_bookspoetry)"
            ),
            "fl[]": "identifier,title,creator,description,language,subject,licenseurl,"
                     "date,runtime,avg_rating",
            "sort[]": "downloads desc",
            "rows": RESULTS_PER_PAGE,
            "page": page,
            "output": "json",
            "callback": "",
        }
        resp = await self.client.get(ARCHIVE_SEARCH, params=params)
        resp.raise_for_status()
        return resp.json()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=15))
    async def _fetch_metadata(self, identifier: str) -> dict:
        resp = await self.client.get(f"{ARCHIVE_METADATA}/{identifier}")
        resp.raise_for_status()
        return resp.json()

    async def _run_import(self, resume: bool = True):
        source = await self.book_repo.get_or_create_source(
            self.source_name, self.source_display_name,
            self.source_base_url, self.source_license
        )
        source_id = source.id  # cache as plain int — rollbacks expire ORM objects

        cursor = await self.import_repo.get_cursor(self.source_name) if resume else None
        page = cursor.get("page", 1) if cursor else 1
        self.processed = cursor.get("processed", 0) if cursor else 0
        self.created = cursor.get("created", 0) if cursor else 0

        logger.info(f"[Archive] Starting import from page {page}")

        while True:
            try:
                data = await self._search_page(page)
            except Exception as e:
                logger.error(f"[Archive] Failed to fetch page {page}: {e}")
                self.errors += 1
                await asyncio.sleep(15)
                continue

            docs = data.get("response", {}).get("docs", [])
            if not docs:
                logger.info(f"[Archive] No more results at page {page}, import done")
                break

            for doc in docs:
                await self._process_item(doc, source_id)
                self.processed += 1

            await self.import_repo.save_cursor(self.source_name, {
                "page": page,
                "processed": self.processed,
                "created": self.created,
            })

            await self._update_progress(
                self.processed, self.created, self.updated, self.skipped, self.errors
            )

            logger.info(f"[Archive] Page {page}: total processed={self.processed}")
            page += 1
            await asyncio.sleep(1.5)

        await self.import_repo.clear_cursor(self.source_name)
        await self.client.aclose()

    async def _process_item(self, doc: dict, source_id: int):
        identifier = doc.get("identifier", "")
        if not identifier:
            self.skipped += 1
            return

        title = doc.get("title", "").strip()
        if not title:
            self.skipped += 1
            return

        try:
            existing = await self.book_repo.get_book_by_external(source_id, identifier)

            # Fetch full metadata to get audio files
            try:
                meta = await self._fetch_metadata(identifier)
                await asyncio.sleep(0.5)
            except Exception as e:
                logger.debug(f"[Archive] Cannot fetch metadata for {identifier}: {e}")
                self.skipped += 1
                return

            audio_files = self._extract_audio_files(meta, identifier)
            if not audio_files:
                self.skipped += 1
                return

            license_url = self._extract_license(meta, doc)

            if existing:
                if not existing.is_visible:
                    existing.is_visible = True
                    await self.session.commit()
                self.updated += 1
            else:
                await self._create_book(source_id, identifier, title, doc, meta, audio_files, license_url)
                self.created += 1

        except Exception as e:
            logger.error(f"[Archive] Error processing {identifier}: {e}")
            await self.session.rollback()  # reset session so next item can proceed
            self.errors += 1

    async def _create_book(self, source_id: int, identifier: str, title: str,
                            doc: dict, meta: dict, audio_files: List[dict], license_url: str):
        description = self._extract_description(doc, meta)
        language = self._normalize_language(doc.get("language", ""))
        total_dur = self._estimate_duration(audio_files)

        book = Book(
            source_id=source_id,
            external_id=identifier,
            title=title,
            description=description,
            language=language or "English",
            cover_url=f"https://archive.org/services/img/{identifier}",
            source_url=f"https://archive.org/details/{identifier}",
            license=license_url or "Public Domain",
            total_duration=total_dur,
            is_visible=True,
        )
        self.session.add(book)
        await self.session.flush()
        book_id = book.id  # cache before nested rollbacks can expire the ORM object

        await self._link_creators(book_id, doc.get("creator", []) or meta.get("metadata", {}).get("creator", []))
        await self._link_subjects(book_id, doc.get("subject", []) or meta.get("metadata", {}).get("subject", []))
        await self._create_chapters(book_id, audio_files)
        await self.session.commit()

    def _extract_audio_files(self, meta: dict, identifier: str) -> List[dict]:
        files = meta.get("files", [])
        audio = []
        for f in files:
            name = f.get("name", "")
            ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
            fmt = f.get("format", "").lower()
            if ext in AUDIO_EXTENSIONS or "mp3" in fmt or "ogg" in fmt or "flac" in fmt:
                if f.get("source", "") == "derivative" and "64kb" not in name.lower():
                    continue
                url = f"https://archive.org/download/{identifier}/{name}"
                audio.append({
                    "name": name,
                    "url": url,
                    "size": int(f.get("size", 0) or 0),
                    "length": f.get("length", ""),
                    "title": f.get("title", name),
                })
        audio.sort(key=lambda x: x["name"])
        return audio[:200]  # cap at 200 chapters per book

    def _create_chapters_from_files(self, files: List[dict]) -> List[dict]:
        return files

    async def _create_chapters(self, book_id: int, audio_files: List[dict]):
        seen_nums: set = set()
        for i, f in enumerate(audio_files, start=1):
            if i in seen_nums:
                continue
            seen_nums.add(i)
            dur = self._parse_length(f.get("length", ""))
            ch = Chapter(
                book_id=book_id,
                chapter_number=i,
                title=f.get("title", f"Track {i}"),
                audio_url=f["url"],
                duration=dur,
                file_size=f.get("size", 0),
                is_available=True,
            )
            try:
                async with self.session.begin_nested():
                    self.session.add(ch)
            except Exception:
                pass  # chapter conflict — skip

    async def _link_creators(self, book_id: int, creators):
        if isinstance(creators, str):
            creators = [creators]
        for creator in (creators or []):
            if not creator:
                continue
            name = creator.strip()
            slug = slugify(name) or "unknown"
            author = await self.book_repo.get_or_create_author(name, slug)
            author_id = author.id  # cache before savepoint rollback can expire it
            try:
                async with self.session.begin_nested():
                    self.session.add(BookAuthor(book_id=book_id, author_id=author_id))
            except Exception:
                pass  # duplicate link — skip

    async def _link_subjects(self, book_id: int, subjects):
        if isinstance(subjects, str):
            subjects = [subjects]
        seen = set()
        for subj in (subjects or []):
            if not subj:
                continue
            name = subj.strip()[:200]
            if name.lower() in seen:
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

    def _extract_description(self, doc: dict, meta: dict) -> str:
        desc = doc.get("description", "")
        if not desc:
            meta_desc = meta.get("metadata", {}).get("description", "")
            if isinstance(meta_desc, list):
                desc = " ".join(meta_desc)
            else:
                desc = meta_desc or ""
        if isinstance(desc, list):
            desc = " ".join(desc)
        return str(desc)[:5000]

    def _extract_license(self, meta: dict, doc: dict) -> str:
        lic = meta.get("metadata", {}).get("licenseurl", "")
        if isinstance(lic, list):
            lic = lic[0] if lic else ""
        if not lic:
            lic = doc.get("licenseurl", "")
        return lic or "Public Domain"

    def _normalize_language(self, lang) -> str:
        if isinstance(lang, list):
            lang = lang[0] if lang else ""
        return str(lang).strip() if lang else "English"

    def _estimate_duration(self, audio_files: List[dict]) -> float:
        total = 0.0
        for f in audio_files:
            total += self._parse_length(f.get("length", ""))
        return total

    def _parse_length(self, length: str) -> float:
        if not length:
            return 0
        try:
            parts = str(length).split(":")
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            elif len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
            return float(length)
        except (ValueError, IndexError):
            return 0
