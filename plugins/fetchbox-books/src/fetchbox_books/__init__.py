"""Books: a media kind for ebooks, with metadata from Open Library (no key needed).

On the Add page a book is found by its title or author (Open Library); it's downloaded from
your indexers' Books category and filed as "Frank Herbert/Dune (1965).epub" by default.
Each book is one title with one item (the book), like a movie.

How it plugs into Fetchbox (see the Comics plugin, which explains each step in detail):
search() finds books; title() gives the book (its author kept in ``extra``); queries() asks
the indexers for "Author Title" in the Books category; parse() reads release names (the
title part); name_tokens() fills in the file's place. Only the plugin API is used.
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

from fetchbox_books.names import parse
from fetchbox_books.openlibrary import COVERS, OpenLibrary, _year
from fetchbox_plugin import (
    Hit,
    Item,
    MediaKind,
    Naming,
    Parsed,
    Permission,
    Plugin,
    Qualities,
    Query,
    TitleDetails,
)

# Fetchbox: the indexer categories searched (Newznab/Torznab: Books > EBook, and Books)
EBOOKS = (7020, 7000)


class Books(MediaKind):
    id = "books"
    name = "Books"
    levels = ("book", "book")
    file_types = frozenset({".epub", ".azw3", ".azw", ".mobi", ".pdf"})
    qualities = Qualities(["EPUB", "AZW3", "MOBI", "PDF"])
    naming = Naming("{author}/{title} ({year})", tokens={"author", "title", "year"})
    categories = EBOOKS

    def _ol(self, ctx: Any) -> OpenLibrary:
        return OpenLibrary(ctx)

    async def search(self, ctx: Any, text: str) -> list[Hit]:
        """Books matching a title or an author; each shows its author and first year."""
        out = []
        for d in await self._ol(ctx).search(text):
            authors = ", ".join((d.get("author_name") or [])[:2])
            out.append(Hit(
                ref=d["key"].rsplit("/", 1)[-1], name=str(d.get("title") or ""),
                year=d.get("first_publish_year"), overview=f"by {authors}" if authors else "",
                poster_url=COVERS.format(d["cover_i"]) if d.get("cover_i") else None,
            ))  # fmt: skip
        return out

    async def title(self, ctx: Any, ref: str) -> TitleDetails:
        w = await self._ol(ctx).work(ref)
        desc = w.get("description")
        overview = desc.get("value", "") if isinstance(desc, dict) else str(desc or "")
        year = _year(w.get("first_publish_date"))
        covers = [c for c in w.get("covers") or [] if isinstance(c, int) and c > 0]
        name = str(w.get("title") or "")
        return TitleDetails(
            ref=ref, name=name, year=year, overview=overview[:2000],
            poster_url=COVERS.format(covers[0]) if covers else None,
            items=[Item(ref=ref, number=1.0, name=name,
                        released=date(year, 1, 1) if year else None)],
            extra={"author": w.get("_author") or ""},
        )  # fmt: skip

    def queries(self, title: TitleDetails, items: list[Item]) -> list[Query]:
        author = str(title.extra.get("author") or "")
        return [Query(f"{author} {title.name}".strip(), EBOOKS)]

    def parse(self, release_name: str) -> Parsed | None:
        return parse(release_name)

    def name_tokens(self, title: TitleDetails, item: Item) -> dict[str, object]:
        return {"author": title.extra.get("author") or "Unknown author", "title": title.name,
                "year": title.year or ""}  # fmt: skip


class BooksPlugin(Plugin):
    id = "books"
    name = "Books"
    description = "Ebooks found on Open Library, filed as EPUB, AZW3, MOBI or PDF."
    # Fetchbox: its words in other languages (plugin API 1.4; English shows where missing)
    translations: ClassVar[dict[str, dict[str, str]]] = {
        "ja": {
            "Books": "本",
            "book": "本",
            "Ebooks found on Open Library, filed as EPUB, AZW3, MOBI or PDF.": (
                "Open Library で見つけた電子書籍を EPUB、AZW3、MOBI、PDF で保存します。"
            ),
            "by {authors}": "著者：{authors}",  # noqa: RUF001
            "Unknown author": "著者不明",
            "Open Library doesn't have that book": "Open Library にその本はありません",
            "Open Library works": "Open Library に接続できます",
        },
        "ru": {
            "Books": "Книги",
            "book": "книга",
            "Ebooks found on Open Library, filed as EPUB, AZW3, MOBI or PDF.": (
                "Электронные книги из Open Library в EPUB, AZW3, MOBI или PDF."
            ),
            "by {authors}": "автор: {authors}",
            "Unknown author": "Автор неизвестен",
            "Open Library doesn't have that book": "В Open Library нет этой книги",  # noqa: RUF001
            "Open Library works": "Open Library работает",
        },
    }
    fetchbox_api = 1
    homepage = "https://github.com/MichaelYagi/fetchbox/tree/main/plugins/fetchbox-books"
    permissions: ClassVar[set[Permission]] = {Permission.NETWORK}
    contributes: ClassVar[list[type[Any]]] = [Books]
