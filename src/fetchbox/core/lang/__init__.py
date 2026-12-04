"""What the server writes in each language people can read Fetchbox in (not English: the
code's own text). One module per language, nothing but text; listed here once."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fetchbox.core.lang import ja

_ALL = {"ja": ja}

NOTICES: dict[str, list[tuple[str, str]]] = {c: m.NOTICES for c, m in _ALL.items()}
SUBJECTS: dict[str, dict[str, str]] = {c: m.SUBJECTS for c, m in _ALL.items()}
NOTICE_WORD: dict[str, str] = {c: m.NOTICE_WORD for c, m in _ALL.items()}
EVENTS: dict[str, dict[str, Callable[[dict[str, Any]], tuple[str, str]]]] = {
    c: m.EVENTS for c, m in _ALL.items()
}
