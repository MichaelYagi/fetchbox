"""A person's notices (the bell, and their email or push) in their language: the notice's
English, as stored, reworded for someone who reads Fetchbox in another language. English
is never touched; a notice not known here stays as written.

A rule is the English with {placeholders} for its values (titles, names: kept as they
are), and the same with the values placed in the other language. Notifications to
Settings > Notifications (Discord, email, webhook) are worded from their event's values
instead (fetchbox.modules.notifications.service)."""

from __future__ import annotations

import re
from functools import cache

from fetchbox.core import lang
from fetchbox.core.reading import UI_LANGUAGES as LANGUAGES  # noqa: F401

# each language's text: fetchbox.core.lang
RULES = lang.NOTICES
SUBJECTS = lang.SUBJECTS
NOTICE_WORD = lang.NOTICE_WORD  # a subject for any other kind


@cache
def _compiled(lang: str) -> list[tuple[re.Pattern[str], list[str], str]]:
    out = []
    for english, other in RULES.get(lang, []):
        names: list[str] = []

        def slot(m: re.Match[str], names: list[str] = names) -> str:
            names.append(m.group(1))
            return "(.+?)"

        pattern = re.sub(r"\\\{(\w+)\\\}", slot, re.escape(english))
        out.append((re.compile(f"^{pattern}$", re.S), names, other))
    return out


def notice(text: str, lang: str | None) -> str:
    """A notice's text in ``lang`` (as stored in English, or when not known)."""
    if not text or not lang or lang not in RULES:
        return text
    for rx, names, other in _compiled(lang):
        m = rx.match(text)
        if m:
            return _fill(other, dict(zip(names, m.groups(), strict=True)))
    return text


def _fill(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda k: values.get(k.group(1), ""), template)


def subject(kind: str, lang: str | None, english: str) -> str:
    """An email's or push's subject word for a notice of ``kind`` (``english`` in English)."""
    if lang in SUBJECTS:
        return SUBJECTS[lang].get(kind, NOTICE_WORD[lang])
    return english
