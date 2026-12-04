"""The languages people can read Fetchbox in, other than English: one module each in
this package, named by the language's code (``ja.py``), found here on their own. Each
says how the metadata sources name its language and has what the server writes in it."""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from types import ModuleType
from typing import Any

# code -> its module ("ja" -> fetchbox.core.lang.ja); pt_BR.py would be "pt-BR"
MODULES: dict[str, ModuleType] = {
    info.name.replace("_", "-"): importlib.import_module(f"{__name__}.{info.name}")
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name)
    if not info.name.startswith("_")
}

NOTICES: dict[str, list[tuple[str, str]]] = {c: m.NOTICES for c, m in MODULES.items()}
SUBJECTS: dict[str, dict[str, str]] = {c: m.SUBJECTS for c, m in MODULES.items()}
NOTICE_WORD: dict[str, str] = {c: m.NOTICE_WORD for c, m in MODULES.items()}
EVENTS: dict[str, dict[str, Callable[[dict[str, Any]], tuple[str, str]]]] = {
    c: m.EVENTS for c, m in MODULES.items()
}
