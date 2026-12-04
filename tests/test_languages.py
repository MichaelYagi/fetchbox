"""The languages people can read Fetchbox in are listed in one table on each side (the
server's fetchbox.core.reading, the web page's LANGUAGES): every place that names them
must agree, so adding a language (docs/translating.md) can't be done halfway."""

from __future__ import annotations

import re
import typing
from pathlib import Path

from fetchbox.core import wording
from fetchbox.core.reading import READING, UI_LANGUAGES

ROOT = Path(__file__).parents[1]
I18N = ROOT / "web" / "src" / "lib" / "i18n"


def _literal(model: type, field: str) -> set[str]:
    hint = model.model_fields[field].annotation  # type: ignore[attr-defined]
    args = {a for a in typing.get_args(hint) if a is not type(None)}
    inner = {x for a in args for x in (typing.get_args(a) or (a,))}
    return {x for x in inner if isinstance(x, str)}


def test_the_server_lists_the_same_languages_everywhere() -> None:
    from fetchbox.modules.auth.schemas import MePatch
    from fetchbox.modules.notifications import service as notifications
    from fetchbox.modules.notifications.router import TargetIn, TargetPatch

    assert UI_LANGUAGES[0] == "en" and set(READING) == set(UI_LANGUAGES) - {"en"}
    assert _literal(MePatch, "language") == set(UI_LANGUAGES)
    assert _literal(TargetIn, "language") == set(UI_LANGUAGES)
    assert _literal(TargetPatch, "language") == set(UI_LANGUAGES)
    others = set(READING)
    assert set(wording.RULES) == others and set(wording.SUBJECTS) == others
    assert set(wording.NOTICE_WORD) == others
    assert set(notifications._BY_LANGUAGE) == others
    assert {p.stem for p in (ROOT / "src" / "fetchbox" / "core" / "lang").glob("*.py")} == {
        "__init__",
        *others,
    }  # one text module per language
    for code, r in READING.items():
        assert r.code == code and r.tmdb.startswith(code) and len(r.tvdb) == 3


def test_the_web_page_lists_the_same_languages() -> None:
    index = (I18N / "index.svelte.ts").read_text(encoding="utf-8")
    listed = re.findall(
        r"\{ code: '([a-z]{2})', name: '[^']+', tmdb: '([a-z]{2}-[A-Z]{2})' \}", index
    )
    assert [c for c, _ in listed] == list(UI_LANGUAGES)
    for code, tag in listed[1:]:
        assert tag == READING[code].tmdb
        assert (I18N / code / "messages.ts").exists() and (I18N / code / "serverText.ts").exists()
        assert re.search(rf"^\t{code}: async \(\) =>", index, re.M), f"no pack for {code}"
