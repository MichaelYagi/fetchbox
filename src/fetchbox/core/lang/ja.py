# ruff: noqa: RUF001, E501  (Japanese text: full-width punctuation, long lines)
"""Japanese: what the server writes in it. Only text: copy this file for another
language (docs/translating.md) and translate the strings, keeping each {placeholder}.

The web page's Japanese is in web/src/lib/i18n/ja/."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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
]  # fmt: skip

# an email's or push's subject (Fetchbox: …), by the notice's kind; NOTICE_WORD for any other
SUBJECTS: dict[str, str] = {
    "approved": "承認されました", "declined": "却下されました", "available": "見られます",
    "leaving": "まもなく削除", "removed": "削除されました", "have_it": "すでにあります",
    "kept": "残します", "new_request": "新しいリクエスト", "keep_asked": "残すよう頼まれました",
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
        (d.get("error") or "") + "\nFetchbox が別のリリースを探します。",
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
