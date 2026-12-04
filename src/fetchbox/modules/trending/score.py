"""How well a release's name fits a title's: for a name that isn't exactly one of the
title's, but plainly is it ("JoJo's Bizarre Adventure (JoJo no Kimyou na Bouken)", "Detective
Conan Movie 29 - Fallen Angel of the Highway", "Hyouken no Majutsushi ga Sekai o Suberu II").

By words, not by rules for each way of naming:
- the release's name begins with the title's, and every word of the title's is in it (a
  long word may differ by a letter: "wo" and "o" are particles, left out);
- most of the release's words are the title's (what's left is tags, a number, another
  name);
- a number in the title's name is in the release's ("Toy Story 4" isn't "Toy Story 3");
- a short name ("Up", "Dune") is only ever matched exactly, never by fit.
Of several titles that fit, the best by a clear margin, else none (unsure: never a guess).
Used for Trending and the indexer search (what a card shows), never to grab: grabbing
compares names exactly."""

from __future__ import annotations

from collections.abc import Iterable

from fetchbox.modules.releases.parser import normalize_title

# words that carry nothing: articles, and Japanese particles ("Sekai o/wo Suberu")
STOP = frozenset(
    {"the", "a", "an", "of", "and", "no", "na", "wo", "o", "ga", "wa", "de", "to", "ni", "e"}
)
ROMAN = frozenset({"ii", "iii", "iv", "vi", "vii", "viii", "ix"})  # (not "x": Hunter x Hunter)
ACCEPT = 0.5  # the share of the release's words that are the title's, at least
MARGIN = 0.1  # how far ahead of the next title the best must be
SHORT = 8  # a title's name shorter than this (letters) is only matched exactly


def words(name: str) -> list[str]:
    return [w for w in normalize_title(name).split() if w not in STOP]


def _numbers(ws: Iterable[str]) -> set[str]:
    return {w for w in ws if w.isdigit() or w in ROMAN}


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 6 or abs(len(a) - len(b)) > 1:
        return False
    # one letter added, dropped or changed ("Kimyou"/"Kimyo", "Suberu"/"Subaru")
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) <= 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def fit(release: str, title: str) -> float | None:
    """How much of the release's name is the title's (0-1), or None: it isn't the title."""
    r, t = words(release), words(title)
    if len(t) < 2 or len("".join(t)) < SHORT or not r:
        return None
    if not _numbers(t) <= _numbers(r):
        return None
    if not _same(r[0], t[0]):
        return None  # the release's name begins with the title's
    if not all(any(_same(w, x) for x in r) for w in t):
        return None
    used = sum(1 for x in r if any(_same(w, x) for w in t))
    share = used / len(r)
    return share if share >= ACCEPT else None


def best[T](releases: list[str], titles: list[tuple[T, list[str]]]) -> T | None:
    """The title (with its names) the release's names fit best, by a clear margin."""
    scored: list[tuple[float, int, T]] = []
    for n, (title, names) in enumerate(titles):
        s = max((f for r in releases for t in names if t and (f := fit(r, t)) is not None),
                default=None)  # fmt: skip
        if s is not None:
            scored.append((s, n, title))
    if not scored:
        return None
    scored.sort(key=lambda x: (-x[0], x[1]))
    if len(scored) > 1 and scored[0][0] - scored[1][0] < MARGIN:
        return None
    return scored[0][2]
