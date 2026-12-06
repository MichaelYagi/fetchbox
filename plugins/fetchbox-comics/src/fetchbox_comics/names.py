"""Reading comic release names: "Saga 061 (2023) (Digital) (Zone-Empire).cbz",
"The Walking Dead #193 (2019).cbr", "Saga v01 001-006 (2012).cbz".

Fetchbox calls this (through Comics.parse) for every release an indexer or RSS feed
returns, so it must be quick and never assume a name is a comic: anything it can't read is
None. tests/cases.txt is a table of real names and what each should read as; `fetchbox
plugin test` checks every line.
"""

from __future__ import annotations

import re

from fetchbox_plugin import Parsed

# The file type in a name is its quality: these names are Comics.qualities' names, which is
# how Fetchbox ranks releases and decides upgrades
QUALITY = {".cbz": "CBZ", ".cbr": "CBR", ".cb7": "CB7", ".pdf": "PDF"}
# Series name, an optional volume, the issue number or run, "(of 12)", the year
ISSUE = re.compile(
    r"^(?P<title>.+?)"
    r"(?:\s+v(?:ol(?:ume)?)?\.?\s*(?P<volume>\d{1,3}))?"  # v01, Vol. 1
    r"\s+#?(?P<first>\d{1,4}(?:\.\d)?)(?:\s*-\s*#?(?P<last>\d{1,4}))?"  # 061, #61, 001-006
    r"(?:\s+\(of\s+\d+\))?"  # (of 12)
    r"(?:\s+\((?P<year>\d{4})\))?",
    re.IGNORECASE,
)
# A manga volume, "Clevatess v01 (2026)", "Vol. 3", "v01-03": ComicVine lists a manga's
# volumes as its issues (v01 is #1), so a volume with no issue number after it is that issue
VOLUME = re.compile(
    r"^(?P<title>.+?)\s+v(?:ol(?:ume)?)?\.?\s*(?P<first>\d{1,3})(?:\s*-\s*v?(?P<last>\d{1,3}))?"
    r"(?:\s+\((?P<year>\d{4})\))?(?:\s+\(|\s*$)",
    re.IGNORECASE,
)
ARCHIVE = re.compile(r"\.(?:rar|zip|7z)$", re.I)
# A site's name before it ("13DL.APP-", "[CUBE] "): not the series'
SITE = re.compile(r"^\s*(?:\[[^\]]{1,20}\]\s*|[\w-]+\.(?:app|com|net|org|to|me|cc)\s*-\s*)+", re.I)
# A Japanese release's volumes, "第01-14巻" ("v01-14"), and its romanised name after it in
# brackets ("[Kuroneko to Majo no Kyoshitsu vol 01-16]"): its Japanese name is the series'
JA_VOLUMES = re.compile(r"\s*第\s*(?P<first>\d{1,3})(?:\s*[-~\uff5e]\s*(?P<last>\d{1,3}))?\s*巻")
BRACKETS = re.compile(r"\s*\[[^\]]*\]\s*$")
# The language a scan is in, said after its name ("Purgatorio cbr italian"): not the name
LANGUAGE = re.compile(
    r"\s+(?:italian|ita|english|eng|french|german|spanish|c2c|cb[rz]|digital)\b.*$", re.I
)
# The same words last of all, after its number ("PLANETES - vol 04 cbr italian")
TRAILING = re.compile(
    r"(?:\s+(?:italian|ita|english|eng|french|german|spanish|c2c|cb[rz7]|pdf))+\s*$", re.I
)
# Says it's a comic's file, numbered or not ("Inferno cbr italian")
COMIC_FILE = re.compile(r"\b(?:cb[rz7]|c2c|fumetti)\b", re.I)
# A full-width bracketed note after a Japanese name, "(コミック)" ("comic"): not the name
JA_NOTE = re.compile(r"\s*\uff08[^\uff09]*\uff09\s*$")
# Not comics: ebooks and audiobooks (a light novel's "v01 [Audiobook]", "Dune.epub")
NOT_COMICS = re.compile(
    r"\b(epub|azw3?|mobi|audiobook|audio\s*book|mp3|m4b|flac|\d+\s*khz)\b", re.I
)
# Collected editions and annuals: not single issues of the series, so never grabbed for one
NOT_ISSUES = re.compile(r"\b(tpb|trade paperback|omnibus|annual|hc|hardcover|sketchbook)\b", re.I)
# The scanner/release group at the end, "(Zone-Empire)": kept for the release's history
GROUP = re.compile(r"\((?P<group>[^()]*-[^()]*|[A-Za-z]+-Empire|Zone-Empire)\)\s*$")


def parse(release_name: str) -> Parsed | None:
    """Issues and issue runs; collected editions (TPB, omnibus) and annuals aren't issues.

    Fetchbox uses the result like this: `title` must match the series' name (case and
    punctuation aside), each of `numbers` that's a wanted issue is covered by the release
    (a run, "001-006", covers six), `quality` must be one the title accepts, and `year`
    rules out another series of the same name."""
    # (an archive's: "… vol 01-11.rar", what's in it unsaid)
    name = ARCHIVE.sub("", release_name.strip())
    stem, dot, ext = name.rpartition(".")
    if not dot or f".{ext.lower()}" not in QUALITY:
        quality, stem = None, name  # an indexer's name, without a file type
    else:
        quality = QUALITY[f".{ext.lower()}"]
    if NOT_ISSUES.search(stem) or NOT_COMICS.search(release_name):
        return None
    stem = SITE.sub("", stem.replace("_", " ")).strip()
    stem = TRAILING.sub("", stem) or stem  # "PLANETES - vol 04 cbr italian"
    if ja := JA_VOLUMES.search(stem):  # 黒猫と魔女の教室 第01-16巻 [Kuroneko … vol 01-16]
        vols = f"v{ja['first']}" + (f"-{ja['last']}" if ja["last"] else "")
        name = JA_NOTE.sub("", stem[: ja.start()].strip())
        stem = f"{name} {vols} {BRACKETS.sub('', stem[ja.end() :]).strip()}"
        stem = stem.strip()
    # a volume with no issue number after it (a manga's), else an issue or run
    m = VOLUME.match(stem) or ISSUE.match(stem)
    if not m or not m["title"].strip():
        if COMIC_FILE.search(release_name) and (title := LANGUAGE.sub("", stem).strip(" -")):
            # a comic's file with no number ("Inferno cbr italian"): the series, no issue
            group = GROUP.search(stem)
            return Parsed(title=title, quality=quality,
                          release_group=group["group"] if group else None)  # fmt: skip
        return None
    first = float(m["first"])
    last = float(m["last"]) if m["last"] else first
    clean = stem.replace("_", " ").strip()
    hashed = clean[: m.start("first")].endswith("#")
    if (
        not hashed
        and not m["last"]
        and not m["year"]
        and 1900 <= first <= 2099
        and first.is_integer()
    ):
        # "Dracula 1982": its year, not issue #1982 (series that long write "#1982")
        group = GROUP.search(stem)
        return Parsed(title=_english(m["title"].strip(" -")), year=int(first), quality=quality,
                      release_group=group["group"] if group else None)  # fmt: skip
    title = _english(m["title"].strip(" -"))
    if not hashed and m["last"] and all(1900 <= n <= 2099 for n in (first, last)):
        # "Name (1928-1940, 1956-2026)": the years it ran, not issues 1956 to 2026
        return Parsed(title=re.sub(r"\s*[(,].*$", "", title) or title, quality=quality)
    if last < first or last - first > 200:
        return None  # backwards, or a run too long to be real: not something to grab
    numbers = (
        (first,) if first == last else tuple(float(n) for n in range(int(first), int(last) + 1))
    )
    group = GROUP.search(stem)
    return Parsed(
        title=title,
        numbers=numbers,
        year=int(m["year"]) if m["year"] else None,
        quality=quality,
        release_group=group["group"] if group else None,
    )


def _english(title: str) -> str:
    """A manga's two names, "Jikan Teishi Yuusha | Time Stop Hero": its English one, the
    name ComicVine knows it by."""
    return title.rsplit(" | ", 1)[-1].strip() or title


# Surely a comic's, wherever it's filed: a volume ("v01", "Vol. 3", "第01巻"), a comic's
# file type or scan ("cbz", "c2c", "fumetti"), a scan's "(Digital)"
SURELY = re.compile(
    r"(?:^|\s)(?:v|vol\.?\s*|volume\s+)\d{1,3}\b|第\s*\d{1,3}.{0,6}巻|\(digital\)", re.I
)


def claims(release_name: str) -> bool:
    if NOT_COMICS.search(release_name):
        return False
    if not (SURELY.search(release_name) or COMIC_FILE.search(release_name)):
        return False
    return parse(release_name) is not None
