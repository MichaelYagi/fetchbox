"""The web UI rewords some of the server's English (web/src/lib/i18n/<language>.ts): each
English text there must still be one the server writes, so a changed message is noticed
here (it would otherwise just stay in English for Japanese readers); and the activity log's
Japanese covers every event the server words (MESSAGES)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fetchbox.core.reading import READING
from fetchbox.modules.system.activity import MESSAGES

ROOT = Path(__file__).parents[1]
I18N = ROOT / "web" / "src" / "lib" / "i18n"
OTHERS = sorted(READING)  # every language but English: each has its table


def _table(lang: str) -> str:
    return (I18N / f"{lang}.ts").read_text(encoding="utf-8")


# short words and HTTP titles the server writes as values (statuses, problem titles)
WORDS = {"ok", "online", "offline", "unmounted", "warning", "error", "degraded", "low_space"}


def _server_source() -> str:
    """The server's code, with adjacent string literals joined ("a " "b" -> "a b") and
    f-string expressions taken out ({x} -> nothing), as the rules' fragments are."""
    files = [
        *(ROOT / "src" / "fetchbox").rglob("*.py"),
        *(ROOT / "plugin-api" / "src").rglob("*.py"),
    ]
    text = "\n".join(p.read_text(encoding="utf-8") for p in files)
    text = re.sub(r"(['\"])\s*\n\s*f?(['\"])", "", text)  # implicit concatenation
    text = re.sub(r"(['\"])\s*\+\s*f?(['\"])", "", text)
    text = re.sub(r"\{[^{}\n]*\}", "", text)
    return text.replace("\\'", "'")


def _rules(lang: str) -> list[str]:
    body = _table(lang)
    table = body[body.index("export const server") : body.index("export const activity")]
    return [
        m.group(2).replace("\\'", "'")
        for m in re.finditer(r"^\t\[(['\"])((?:(?!\1)[^\\]|\\.)*)\1, ", table, re.M)
    ]


@pytest.mark.parametrize("lang", OTHERS)
def test_every_english_rule_is_one_the_server_writes(lang: str) -> None:
    source = _server_source()
    rules = _rules(lang)
    assert len(rules) > 80
    gone = []
    for rule in rules:
        if rule in WORDS:
            continue
        for fragment in re.split(r"\{\w+\}", rule):
            if len(fragment.strip(" ():;,.")) >= 3 and fragment not in source:
                gone.append((rule, fragment))
    assert not gone, f"server messages that changed (update web/src/lib/i18n/{lang}.ts): {gone!r}"


@pytest.mark.parametrize("lang", OTHERS)
def test_the_activity_log_is_worded_for_every_event(lang: str) -> None:
    body = _table(lang)
    japanese = set(
        re.findall(r"^\t'([\w.]+)': ", body[body.index("export const activity") :], re.M)
    )
    assert japanese == set(MESSAGES), {
        "not in Japanese": sorted(set(MESSAGES) - japanese),
        "no such event": sorted(japanese - set(MESSAGES)),
    }
    for event, english in MESSAGES.items():  # the same values, in another order perhaps
        ja = re.search(rf"^\t'{re.escape(event)}': ['\"](.*)['\"],?$", body, re.M)
        assert ja is not None
        assert set(re.findall(r"\{(\w+)\}", ja.group(1))) == set(
            re.findall(r"\{(\w+)\}", english)
        ), event


def test_every_notice_rule_is_one_the_server_writes() -> None:
    """The bell's notices (fetchbox.core.wording), checked as the web page's rules are."""
    from fetchbox.core.lang.ja import NOTICES
    from fetchbox.core.wording import notice

    source = _server_source()
    for english, _ in NOTICES:
        for fragment in re.split(r"\{\w+\}", english):
            if len(fragment.strip(" ():;,.")) >= 3:
                assert fragment in source, (english, fragment)
    assert notice("Dune was approved", "ja") == "Dune が承認されました"
    assert notice("Dune was approved", "en") == "Dune was approved"
    assert notice("something new", "ja") == "something new"  # not known: as written
    assert notice("Dune was approved", "ru") == "Dune: запрос одобрен"
    assert notice("Dune leaves in 3 days", "ru") == "Dune будет удалено через 3 дн."


@pytest.mark.parametrize("plugin", ["subtitles", "comics", "books"])
def test_a_plugins_translations_are_its_own_words(plugin: str) -> None:
    """A reference plugin's ``translations``: each English text is one it shows (in its
    code), with the same values in the translation."""
    import importlib
    import sys

    src = ROOT / "plugins" / f"fetchbox-{plugin}" / "src"
    sys.path.insert(0, str(src))
    try:
        module = importlib.import_module(f"fetchbox_{plugin}")
    finally:
        sys.path.remove(str(src))
    cls = next(v for v in vars(module).values() if getattr(v, "translations", None) and
               getattr(v, "fetchbox_api", None))  # fmt: skip
    code = "\n".join(p.read_text(encoding="utf-8") for p in src.rglob("*.py"))
    code = re.sub(r"(['\"])\s*\n\s*f?(['\"])", "", code)
    code = re.sub(r"\{[^{}\n]*\}", "", code)
    for lang, words in cls.translations.items():
        assert lang != "en" and words
        for english, other in words.items():
            assert set(re.findall(r"\{(\w+)\}", english)) == set(re.findall(r"\{(\w+)\}", other))
            for fragment in re.split(r"\{\w+\}", english):
                if fragment.strip(" ():;,."):
                    assert fragment in code, (plugin, english, fragment)
