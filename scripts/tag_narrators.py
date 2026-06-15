"""
Tag books from ru_narrators source with narrator genre slugs.
Creates genres: narrator-cn, narrator-kl, narrator-kn
"""
import asyncio
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# Rules: (narrator_slug, list of regex patterns to match against book title)
# Order matters — first match wins
NARRATOR_RULES = [
    ("narrator-cn", [
        re.compile(r'чонишвили', re.I),
    ]),
    ("narrator-kn", [
        re.compile(r'князев', re.I),
        re.compile(r'стивен\s+кинг.*(пост\s+сдал|мёртвая\s+зона)', re.I),
    ]),
    ("narrator-kl", [
        re.compile(r'клюквин', re.I),
        re.compile(r'^гоголь\s+николай', re.I),
        re.compile(r'^крапивин\s+владислав', re.I),
        re.compile(r'^грибоедов', re.I),
        re.compile(r'^(ильф|дюма|войнович)', re.I),
        re.compile(r'^дойль\s+артур', re.I),
        re.compile(r'^маргарет\s+митчелл', re.I),
        re.compile(r'^капоте', re.I),
        re.compile(r'^некрасов', re.I),
        re.compile(r'^островский', re.I),
        re.compile(r'^кристи\s+агата\s*.*(зло\s+под\s+солнцем|место\s+назначения)', re.I),
    ]),
]

NARRATOR_DISPLAY = {
    "narrator-cn": "Сергей Чонишвили",
    "narrator-kl": "Александр Клюквин",
    "narrator-kn": "Игорь Князев",
}


def classify_book(title: str, author_names: list[str]) -> str | None:
    combined = title + " " + " ".join(author_names)
    for slug, patterns in NARRATOR_RULES:
        for pat in patterns:
            if pat.search(combined):
                return slug
    return None


async def run():
    from app.db.database import AsyncSessionLocal
    from sqlalchemy import select, text
    from app.db.models import Book, Source, BookAuthor, Author, Genre, BookGenre

    async with AsyncSessionLocal() as session:
        # Get source id
        r = await session.execute(select(Source).where(Source.name == "ru_narrators"))
        src = r.scalar_one_or_none()
        if not src:
            print("No ru_narrators source found. Run import_ru_narrators.py first.")
            return
        source_id = src.id
        print(f"ru_narrators source id: {source_id}")

        # Ensure narrator genres exist
        genres = {}
        for slug, display in NARRATOR_DISPLAY.items():
            r = await session.execute(select(Genre).where(Genre.slug == slug))
            g = r.scalar_one_or_none()
            if not g:
                g = Genre(name=display, slug=slug)
                session.add(g)
                await session.flush()
                print(f"Created genre: {slug}")
            genres[slug] = g

        # Get all books from ru_narrators with their authors
        r = await session.execute(
            select(Book).where(Book.source_id == source_id, Book.is_visible == True)
        )
        books = list(r.scalars().all())
        print(f"Found {len(books)} visible books in ru_narrators source")

        tagged = {slug: 0 for slug in NARRATOR_DISPLAY}
        untagged = []

        for book in books:
            # Get author names
            r_auth = await session.execute(
                select(Author.name)
                .join(BookAuthor, BookAuthor.author_id == Author.id)
                .where(BookAuthor.book_id == book.id)
            )
            author_names = [row[0] for row in r_auth.fetchall() if row[0]]

            narrator_slug = classify_book(book.title, author_names)

            if narrator_slug:
                genre = genres[narrator_slug]
                # Check if already tagged
                r_existing = await session.execute(
                    select(BookGenre).where(
                        BookGenre.book_id == book.id,
                        BookGenre.genre_id == genre.id,
                    )
                )
                if not r_existing.scalar_one_or_none():
                    session.add(BookGenre(book_id=book.id, genre_id=genre.id))
                    tagged[narrator_slug] += 1
            else:
                untagged.append(book.title[:60])

        await session.commit()
        print("\nTagging results:")
        for slug, count in tagged.items():
            print(f"  {NARRATOR_DISPLAY[slug]}: {count} newly tagged")
        print(f"\nUntagged ({len(untagged)} books):")
        for t in untagged[:20]:
            print(f"  {t}")


if __name__ == "__main__":
    asyncio.run(run())
