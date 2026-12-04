# ruff: noqa: RUF001, E501  (Japanese text: full-width punctuation, long lines)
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

from fetchbox.core.reading import UI_LANGUAGES as LANGUAGES  # noqa: F401

NOTICES_JA: list[tuple[str, str]] = [
    ("{who} requested {name}", "{who} さんが {name} をリクエストしました"),
    ("{name} from your watchlist is already in {where}", "ウォッチリストの {name} はすでに {where} にあります"),
    ("{who} asks to keep {name}", "{who} さんが {name} を残すよう頼んでいます"),
    ("{name} was approved", "{name} が承認されました"),
    ("{who} can't see the library {name} goes to ({folder}): share it with them in {server}",
     "{who} さんは {name} の入るライブラリ（{folder}）を見られません。{server} で共有してください"),
    ("{name} was declined: {why}", "{name} は却下されました：{why}"),
    ("{name} was declined", "{name} は却下されました"),
    ("{name} will be kept for good", "{name} はずっと残ります"),
    ("{name} is kept until {date}", "{name} は {date} まで残ります"),
    ("{name} is kept", "{name} は残ります"),
    ("{name} is ready: watch it in {app}", "{name} の準備ができました。{app} で見られます"),
    ("{name} is ready", "{name} の準備ができました"),
    ("{name} leaves in {n} days", "{name} はあと {n} 日で削除されます"),
    ("{name} leaves in {n} day", "{name} はあと {n} 日で削除されます"),
    ("{name} was removed", "{name} は削除されました"),
    ("{name} is back", "{name} が戻りました"),
]  # fmt: skip

# an email's or push's subject (Fetchbox: …), by the notice's kind
SUBJECTS_JA = {
    "approved": "承認されました", "declined": "却下されました", "available": "見られます",
    "leaving": "まもなく削除", "removed": "削除されました", "have_it": "すでにあります",
    "kept": "残します", "new_request": "新しいリクエスト", "keep_asked": "残すよう頼まれました",
}  # fmt: skip

RULES = {"ja": NOTICES_JA}
SUBJECTS = {"ja": SUBJECTS_JA}
NOTICE_WORD = {"ja": "お知らせ"}  # a subject for a kind not listed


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
