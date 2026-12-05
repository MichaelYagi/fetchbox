# ruff: noqa: RUF001, E501  (Russian text: Cyrillic letters that look Latin, long lines)
"""Russian, on the server: how the metadata sources name it, and what the server writes in
it. Fetchbox finds this file by its name (the language's code); a first pass, not yet
reviewed by a native speaker.

The web page's Russian is web/src/lib/i18n/ru.ts."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

# ---- the language: how the sources name it ----------------------------------------------
TMDB = "ru-RU"  # TMDB's tag for it
TVDB = "rus"  # TVDB's code for it
COUNTRY = "RU"  # where it's spoken (TVmaze lists shows' other names by country)
# its letters (Cyrillic): a person's name in them is their name in Russian
SCRIPT = re.compile(r"[\u0400-\u04ff]")
# (Wikidata's Russian genre labels, "драматический фильм", are kept as they are: taking
# "фильм" off would leave an adjective)

# ---- the bell's notices (and the emails and pushes people get of them) ----------------
# the notice's English as the server writes it, with {placeholders} for its values, and
# the same in this language

NOTICES: list[tuple[str, str]] = [
    ("{who} requested {name}", "{who} запрашивает {name}"),
    ("{name} from your watchlist is already in {where}", "{name} из вашего списка просмотра уже есть в {where}"),
    ("{who} asks to keep {name}", "{who} просит оставить {name}"),
    ("{name} was approved", "{name}: запрос одобрен"),
    ("{who} can't see the library {name} goes to ({folder}): share it with them in {server}",
     "{who} не видит библиотеку, куда попадает {name} ({folder}): откройте им доступ в {server}"),
    ("{name} was declined: {why}", "{name}: запрос отклонён: {why}"),
    ("{name} was declined", "{name}: запрос отклонён"),
    ("{name} will be kept for good", "{name} останется навсегда"),
    ("{name} is kept until {date}", "{name} останется до {date}"),
    ("{name} is kept", "{name} останется"),
    ("{name} is ready: watch it in {app}", "{name} готово: смотрите в {app}"),
    ("{name} is ready", "{name} готово"),
    ("{name} leaves in {n} days", "{name} будет удалено через {n} дн."),
    ("{name} leaves in {n} day", "{name} будет удалено через {n} дн."),
    ("{name} was removed", "{name} удалено"),
    ("{name} is back", "{name} снова здесь"),
    ("{name} wasn't added: its source didn't answer for hours. Add it again later",
     "{name} не добавлено: источник не отвечал несколько часов. Добавьте ещё раз позже"),
    ("{name} wasn't added: {why}", "{name} не добавлено: {why}"),
    ("{name} by {artist} isn't on MusicBrainz, so it wasn't added: search the indexers for it on Add",
     "{name} ({artist}) нет в MusicBrainz, поэтому не добавлено: найдите в индексаторах на странице «Добавить»"),
    ("{name} by {artist} wasn't added: MusicBrainz didn't answer for hours. Add it again later",
     "{name} ({artist}) не добавлено: MusicBrainz не отвечал несколько часов. Добавьте ещё раз позже"),
]  # fmt: skip

# an email's or push's subject (Fetchbox: …), by the notice's kind; NOTICE_WORD for any other
SUBJECTS: dict[str, str] = {
    "approved": "Одобрено", "declined": "Отклонено", "available": "Готово к просмотру",
    "leaving": "Скоро будет удалено", "removed": "Удалено", "have_it": "Уже есть",
    "kept": "Останется", "new_request": "Новый запрос", "keep_asked": "Просят оставить",
    "music_not_found": "Не добавлено", "add_failed": "Не добавлено", "music_failed": "Не добавлено",
}  # fmt: skip
NOTICE_WORD = "Уведомление"

# ---- messages to notification targets (Settings > Notifications: Discord, email…) -----


def _year(d: dict[str, Any]) -> str:
    return f" ({d['year']})" if d.get("year") else ""


def _tracks(n: int) -> str:
    """1 трек, 2 трека, 5 треков."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} трек"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} трека"
    return f"{n} треков"


def _downloaded(d: dict[str, Any]) -> tuple[str, str]:
    al = d.get("album")
    if isinstance(al, dict) and al.get("name"):
        songs = al.get("songs") or []
        what = songs[0] if len(songs) == 1 else f"{al['name']}{_year(al)}"
        n = int(al.get("tracks") or 0)
        line = " · ".join(x for x in (_tracks(n) if n else "", d.get("quality")) if x)
        folder = str(d.get("path") or "").rsplit("/", 1)[0]
        return f"Скачано: {what} — {d.get('name', '')}", "\n".join(x for x in (line, folder) if x)
    return f"Скачано: {d.get('name', '')}{_year(d)}", "\n".join(
        x for x in (d.get("path"), d.get("quality")) if x
    )


_HEALTH = {"ok": "в порядке", "warning": "предупреждение", "error": "ошибка"}

# event -> (title, body), from the event's values (the same as the English in
# fetchbox.modules.notifications.service EVENTS)
EVENTS: dict[str, Callable[[dict[str, Any]], tuple[str, str]]] = {
    "import.completed": _downloaded,
    "file.upgraded": lambda d: (f"Улучшено: {d.get('name', '')}", d.get("path") or ""),
    "download.failed": lambda d: (
        f"Загрузка не удалась: {d.get('name', '')}",
        (d.get("error") or "")
        + ("" if d.get("in_library") is False else "\nFetchbox поищет другой релиз."),
    ),
    "import.failed": lambda d: (f"Не удалось импортировать {d.get('name', '')}", d.get("error") or ""),
    "storage.offline": lambda d: (
        f"Папка библиотеки не в сети: {d.get('name', '')}",
        f"{d.get('path', '')}\n{d.get('message', '')}".strip(),
    ),
    "storage.low_space": lambda d: (
        f"Мало места: {d.get('name', '')}", d.get("message") or ""
    ),
    "search.refused": lambda d: (
        f"Найдено {d.get('what', '')}, но ничего не взято",
        (d.get("text") or "")
        + "\nНа его странице разрешите файлы побольше или выберите релиз.",
    ),
    "release.grabbed": lambda d: (
        f"Захвачено: {d.get('name', '')}",
        " · ".join(x for x in (d.get("release_title"), d.get("quality"), d.get("indexer")) if x),
    ),
    "source.failed": lambda d: (
        f"Индексатор не работает: {d.get('name', '')}", d.get("error") or ""
    ),
    "media_server.refresh_failed": lambda d: (
        f"{d.get('name', '')} не удалось пересканировать", d.get("error") or ""
    ),
    "system.health_changed": lambda d: (
        f"Состояние Fetchbox: {_HEALTH.get(d.get('status', ''), d.get('status', ''))}",
        "Подробности: «Настройки > Этот компьютер»",
    ),
}  # fmt: skip
