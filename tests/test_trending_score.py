"""The fit of a release's name to a title's: what Trending and the indexer search use when
a name isn't exactly one of the title's."""

from __future__ import annotations

import pytest

from fetchbox.modules.trending.score import best, fit


@pytest.mark.parametrize(
    ("release", "title"),
    [
        ("JoJo's Bizarre Adventure (JoJo no Kimyou na Bouken)", "JoJo's Bizarre Adventure"),
        ("Detective Conan Movie 29 - Fallen Angel of the Highway",
         "Detective Conan: Fallen Angel of the Highway"),
        ("Hyouken no Majutsushi ga Sekai o Suberu II",
         "Hyouken no Majutsushi ga Sekai wo Suberu"),
        ("Her Blue Sky BD", "Her Blue Sky"),
        ("Hunter x Hunter (Pilot)", "Hunter × Hunter Pilot"),
    ],
)  # fmt: skip
def test_names_that_are_the_title(release: str, title: str) -> None:
    assert fit(release, title) is not None


@pytest.mark.parametrize(
    ("release", "title"),
    [
        ("Toy Story 3", "Toy Story 4"),  # another number: another film
        ("Rocky III", "Rocky II"),
        ("Dunes", "Dune"),  # short: exactly, or not at all
        ("Up", "Us"),
        ("Obscure Film (Director's Cut)", "Director's Cut"),  # it doesn't begin with it
        ("Star Trek Strange New Worlds Lower Decks", "Star Trek"),  # mostly something else
        ("Dune Part Two", "Dune: Part One"),
        ("Lupin the Third Movie 3 - Fallen Angel of the Highway",
         "Detective Conan: Fallen Angel of the Highway"),
        ("Jimmy Fallon", "The Tonight Show Starring Jimmy Fallon"),
    ],
)  # fmt: skip
def test_names_that_arent(release: str, title: str) -> None:
    assert fit(release, title) is None


def test_the_best_by_a_clear_margin() -> None:
    titles = [("trek", ["Star Trek"]), ("picard", ["Star Trek: Picard"])]
    assert best(["Star Trek Picard S03E01"], titles) == "picard"
    # two that fit as well: unsure
    twins = [("a", ["Hunter x Hunter"]), ("b", ["Hunter x Hunter"])]
    assert best(["Hunter x Hunter"], twins) is None
    assert best(["Nothing Like It At All"], titles) is None
