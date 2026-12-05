# ruff: noqa: RUF001, E501  (Japanese text: full-width punctuation, long lines)
"""Japanese, on the server: how the metadata sources name it, and what the server writes in
it. Fetchbox finds this file by its name (the language's code); copy it for another
language (docs/translating.md) and translate the strings, keeping each {placeholder}.

The web page's Japanese is web/src/lib/i18n/ja.ts."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

# ---- the language: how the sources name it ----------------------------------------------
TMDB = "ja-JP"  # TMDB's tag for it
TVDB = "jpn"  # TVDB's code for it
COUNTRY = "JP"  # where it's spoken (TVmaze lists shows' other names by country)
# its letters, when it isn't written in Latin ones (None otherwise): a person's name in
# them is their name in this language; OWN_LETTERS, only its own (kanji are Chinese too)
SCRIPT = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")  # kana, kanji
OWN_LETTERS = re.compile(r"[\u3040-\u30ff]")  # hiragana, katakana
# Wikidata's genre labels end saying "film", "TV series": taken off, as in English
GENRE_SUFFIX = re.compile(r"(映画|TVシリーズ|テレビシリーズ|テレビドラマ)$")
GENRE_FIXES = {"履歴": "歴史"}  # a source's wrong word -> the right one (TMDB's "History")

# ---- the bell's notices (and the emails and pushes people get of them) ----------------
# the notice's English as the server writes it, with {placeholders} for its values, and
# the same in this language

NOTICES: list[tuple[str, str]] = [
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
    ("{name} wasn't added: its source didn't answer for hours. Add it again later",
     "{name} は追加されませんでした。情報元が何時間も応答しませんでした。あとでもう一度追加してください"),
    ("{name} wasn't added: {why}", "{name} は追加されませんでした：{why}"),
    ("{name} by {artist} isn't on MusicBrainz, so it wasn't added: search the indexers for it on Add",
     "{artist} の {name} は MusicBrainz にないため追加されませんでした。「追加」でインデクサーを検索してください"),
    ("{name} by {artist} wasn't added: MusicBrainz didn't answer for hours. Add it again later",
     "{artist} の {name} は追加されませんでした。MusicBrainz が何時間も応答しませんでした。あとでもう一度追加してください"),
]  # fmt: skip

# an email's or push's subject (Fetchbox: …), by the notice's kind; NOTICE_WORD for any other
SUBJECTS: dict[str, str] = {
    "approved": "承認されました", "declined": "却下されました", "available": "見られます",
    "leaving": "まもなく削除", "removed": "削除されました", "have_it": "すでにあります",
    "kept": "残します", "new_request": "新しいリクエスト", "keep_asked": "残すよう頼まれました",
    "music_not_found": "追加できませんでした", "add_failed": "追加できませんでした", "music_failed": "追加できませんでした",
}  # fmt: skip
NOTICE_WORD = "お知らせ"

# ---- messages to notification targets (Settings > Notifications: Discord, email…) -----


def _year(d: dict[str, Any]) -> str:
    return f" ({d['year']})" if d.get("year") else ""


def _downloaded(d: dict[str, Any]) -> tuple[str, str]:
    al = d.get("album")
    if isinstance(al, dict) and al.get("name"):
        songs = al.get("songs") or []
        what = songs[0] if len(songs) == 1 else f"{al['name']}{_year(al)}"
        n = int(al.get("tracks") or 0)
        line = " · ".join(x for x in (f"{n} トラック" if n else "", d.get("quality")) if x)
        folder = str(d.get("path") or "").rsplit("/", 1)[0]
        return f"{d.get('name', '')} の {what} をダウンロードしました", "\n".join(
            x for x in (line, folder) if x
        )
    return f"{d.get('name', '')}{_year(d)} をダウンロードしました", "\n".join(
        x for x in (d.get("path"), d.get("quality")) if x
    )


_HEALTH = {"ok": "正常", "warning": "警告", "error": "エラー"}

# event -> (title, body), from the event's values (the same as the English in
# fetchbox.modules.notifications.service EVENTS)
EVENTS: dict[str, Callable[[dict[str, Any]], tuple[str, str]]] = {
    "import.completed": _downloaded,
    "file.upgraded": lambda d: (f"{d.get('name', '')} をアップグレードしました", d.get("path") or ""),
    "download.failed": lambda d: (
        f"ダウンロードに失敗しました：{d.get('name', '')}",
        (d.get("error") or "")
        + ("" if d.get("in_library") is False else "\nFetchbox が別のリリースを探します。"),
    ),
    "import.failed": lambda d: (f"{d.get('name', '')} を取り込めませんでした", d.get("error") or ""),
    "storage.offline": lambda d: (
        f"ライブラリフォルダがオフラインです：{d.get('name', '')}",
        f"{d.get('path', '')}\n{d.get('message', '')}".strip(),
    ),
    "storage.low_space": lambda d: (
        f"空き容量が不足しています：{d.get('name', '')}", d.get("message") or ""
    ),
    "search.refused": lambda d: (
        f"{d.get('what', '')} が見つかりましたが、どれも取得しませんでした",
        (d.get("text") or "")
        + "\nそのページで、大きいファイルを許可するか、リリースを選んでください。",
    ),
    "release.grabbed": lambda d: (
        f"{d.get('name', '')} を取得しました",
        " · ".join(x for x in (d.get("release_title"), d.get("quality"), d.get("indexer")) if x),
    ),
    "source.failed": lambda d: (
        f"インデクサーが失敗しています：{d.get('name', '')}", d.get("error") or ""
    ),
    "media_server.refresh_failed": lambda d: (
        f"{d.get('name', '')} は再スキャンできませんでした", d.get("error") or ""
    ),
    "system.health_changed": lambda d: (
        f"Fetchbox の状態：{_HEALTH.get(d.get('status', ''), d.get('status', ''))}",
        "詳しくは「設定 > このコンピューター」",
    ),
}  # fmt: skip
