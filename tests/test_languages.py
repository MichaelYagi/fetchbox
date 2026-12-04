"""The languages people can read Fetchbox in: two files each, found on their own (the
server's src/fetchbox/core/lang/<code>.py, the web page's web/src/lib/i18n/<code>.ts).
Each must have the other, and say what it needs to (docs/translating.md)."""

from __future__ import annotations

import re
from pathlib import Path

from fetchbox.core import lang
from fetchbox.core.reading import READING, UI_LANGUAGES

ROOT = Path(__file__).parents[1]
I18N = ROOT / "web" / "src" / "lib" / "i18n"
CODE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")


def _web_languages() -> dict[str, str]:
    """code -> its web file's text (en.ts, the source, aside)."""
    return {p.stem: p.read_text(encoding="utf-8") for p in I18N.glob("*.ts")
            if CODE.match(p.stem) and p.stem != "en"}  # fmt: skip


def test_each_language_has_both_files() -> None:
    server = set(lang.MODULES)
    assert server == set(_web_languages()), "a language with only one of its two files"
    assert ("en", *sorted(server)) == UI_LANGUAGES and set(READING) == server


def test_each_server_file_says_what_it_needs_to() -> None:
    for code, m in lang.MODULES.items():
        assert CODE.match(code)
        assert m.TMDB.startswith(code.split("-")[0]) and len(m.TVDB) == 3 and len(m.COUNTRY) == 2
        assert m.NOTICES and m.SUBJECTS and m.NOTICE_WORD and m.EVENTS, code


def test_each_web_file_says_what_it_needs_to() -> None:
    for code, text in _web_languages().items():
        for export in ("messages: Messages", "server: [string, string][]",
                       "activity: Record<string, string>", "tmdb"):  # fmt: skip
            # (style: only for a language the page's own fonts don't show well)
            assert f"export const {export}" in text, (code, export)
        tag = re.search(r"^export const tmdb = '([^']+)';$", text, re.M)
        assert tag is not None and tag.group(1) == lang.MODULES[code].TMDB, code


def test_the_api_lists_and_takes_the_languages() -> None:
    """The account's and notification targets' language: any of them (and only them)."""
    from pydantic import ValidationError

    from fetchbox.modules.auth.schemas import MePatch
    from fetchbox.modules.notifications.router import TargetIn, TargetPatch

    for model in (MePatch, TargetIn, TargetPatch):
        schema = model.model_json_schema()["properties"]["language"]
        enums = [s.get("enum") for s in schema.get("anyOf", [schema]) if "enum" in s]
        assert enums == [list(UI_LANGUAGES)], model
    for code in UI_LANGUAGES:
        assert MePatch(language=code).language == code
    try:
        MePatch(language="xx")
    except ValidationError:
        pass
    else:
        raise AssertionError("an unknown language was taken")
