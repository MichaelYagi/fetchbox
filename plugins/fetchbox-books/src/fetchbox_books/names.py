"""Reading ebook release names: "Frank Herbert - Dune (1965) [EPUB]", "Herbert, Frank -
Dune.epub", "Dune by Frank Herbert (retail) (azw3)".

The book's title is what Fetchbox compares with the wanted book's (exactly, once tidied:
case, punctuation, a leading "The" aside), so this returns the title part only: after
"Author - ", or before " by Author". Audiobooks (MP3, M4B) aren't ebooks: None; nor are
comics' and manga's volumes ("Name v01 (2026) (Digital)", no ebook file type said). Anything it
can't read is None too: Fetchbox calls this for every release an indexer returns.
"""

from __future__ import annotations

import re

from fetchbox_plugin import Parsed

QUALITIES = {"epub": "EPUB", "azw3": "AZW3", "azw": "AZW3", "mobi": "MOBI", "pdf": "PDF"}
NOT_EBOOKS = re.compile(r"\b(audiobook|audio\s*book|mp3|m4b|m4a|flac|unabridged|narrated)\b",
                        re.I)  # fmt: skip
YEAR = re.compile(r"[(\[](\d{4})[)\]]")
NOISE = re.compile(r"\s*[(\[][^)\]]*[)\]]")  # (retail), [EPUB], (1965)
# A comic's or manga's volume ("Clevatess - The King of Dark Beasts v01 (2026) (Digital)",
# "Vol. 3", "v01-03"), not an ebook's name, unless it says an ebook's file type
VOLUME = re.compile(r"(?:^|\s)(?:v|vol\.?\s*|volume\s+)\d{1,3}(?:\s*-\s*v?\d{1,3})?\b", re.I)
# comics' scans: "(Digital)", a manga's chapter or volume updates, a comic's file type
# ("Purgatorio cbr italian"), "c2c" (cover to cover), "fumetti" (Italian: comics)
COMIC_WORDS = re.compile(r"\(digital\)|\b(?:manga|cb[rz7]|c2c|fumetti)\b", re.I)
EBOOK = re.compile(r"\b(epub|azw3?|mobi)\b", re.I)
BY = re.compile(r"^(?P<title>.+?)\s+by\s+(?P<author>[^-]+)$", re.I)


def parse(release_name: str) -> Parsed | None:
    name = release_name.strip()
    if NOT_EBOOKS.search(name):
        return None
    if (VOLUME.search(name) or COMIC_WORDS.search(name)) and not EBOOK.search(name):
        return None  # a comic's or manga's (the Comics plugin's)
    stem, dot, ext = name.rpartition(".")
    quality = QUALITIES.get(ext.lower()) if dot else None
    if not dot or (quality is None and len(ext) > 4):
        stem = name  # an indexer's name, not a file name
    if quality is None:
        found = [QUALITIES[w.lower()] for w in re.findall(r"\b(epub|azw3?|mobi|pdf)\b", stem, re.I)]
        quality = found[0] if found else None
    year_m = YEAR.search(stem)
    words = NOISE.sub("", stem).replace("_", " ")
    words = re.sub(r"\b(epub|azw3?|mobi|pdf|retail|ebook|e-book)\b", "", words, flags=re.I)
    words = re.sub(r"\s{2,}", " ", words).strip(" .-")
    if "." in words and " " not in words:  # Frank.Herbert.-.Dune
        words = words.replace(".", " ").strip()
    title = None
    if " - " in words:
        title = words.split(" - ", 1)[1].strip()  # Author - Title (the usual way)
    elif m := BY.match(words):
        title = m["title"].strip()
    if not title or len(title) > 200:
        return None
    return Parsed(title=title, numbers=(1.0,), year=int(year_m[1]) if year_m else None,
                  quality=quality)  # fmt: skip
