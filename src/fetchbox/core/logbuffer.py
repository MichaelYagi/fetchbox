"""The most recent log lines, in memory, for the live logs page: each with a number that
only goes up (so the page asks for "after N"), its level, and the area of Fetchbox it's
from. Filled as Fetchbox logs (secrets already redacted, as in the log file) and, at
start, from the end of the log file, so the page has history straight away."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from pathlib import Path
from typing import Any

KEEP = 5000  # lines kept in memory
LEVELS = ("debug", "info", "warning", "error", "critical")

# a logger's name (its module) -> the area it's shown under; first match wins
AREAS: tuple[tuple[str, str], ...] = (
    ("fetchbox.plugin", "Plugins"),
    ("fetchbox.modules.downloads", "Downloads"),
    ("fetchbox.providers.download_clients", "Downloads"),
    ("fetchbox.torrent", "Downloads"),
    ("fetchbox.modules.releases", "Search"),
    ("fetchbox.modules.sources", "Search"),
    ("fetchbox.modules.automation", "Search"),
    ("fetchbox.providers.indexers", "Search"),
    ("fetchbox.modules.library", "Library & imports"),
    ("fetchbox.modules.storage", "Library & imports"),
    ("fetchbox.modules.media", "Metadata"),
    ("fetchbox.modules.discovery", "Metadata"),
    ("fetchbox.providers.metadata", "Metadata"),
    ("fetchbox.modules.integrations", "Media servers"),
    ("fetchbox.providers.media_servers", "Media servers"),
    ("fetchbox.modules.watchlist", "Media servers"),
    ("fetchbox.modules.notifications", "Notifications"),
    ("fetchbox.providers.notifiers", "Notifications"),
    ("fetchbox.modules.auth", "Sign-in"),
    ("uvicorn", "Web server"),
)
OTHER = "System"


def area_of(logger: str) -> str:
    for prefix, area in AREAS:
        if logger.startswith(prefix):
            return area
    return OTHER


def all_areas() -> list[str]:
    return list(dict.fromkeys([a for _, a in AREAS] + [OTHER]))


class LogBuffer(logging.Handler):
    """Keeps the last ``KEEP`` lines, each a dict: seq, time, level, area, logger, event,
    fields (everything else on the line)."""

    def __init__(self, keep: int = KEEP) -> None:
        super().__init__(level=logging.DEBUG)
        self._lines: deque[dict[str, Any]] = deque(maxlen=keep)
        self._seq = 0
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            self.add(json.loads(line))
        except Exception:  # a log line that won't parse never stops logging
            self.handleError(record)

    def add(self, d: dict[str, Any]) -> None:
        logger = str(d.pop("logger", "") or "")
        entry: dict[str, Any] = {
            "time": str(d.pop("timestamp", "") or ""),
            "level": str(d.pop("level", "info") or "info").lower(),
            "logger": logger,
            "area": area_of(logger),
            "event": str(d.pop("event", "") or ""),
            "fields": d,
        }
        with self._lock:
            self._seq += 1
            entry["seq"] = self._seq
            self._lines.append(entry)

    def load_tail(self, path: Path, lines: int = 1000) -> None:
        """The end of the log file (from before this start), oldest first."""
        try:
            with path.open("rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - 2_000_000))
                tail = fh.read().decode("utf-8", errors="replace").splitlines()[-lines:]
        except OSError:
            return
        for raw in tail:
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if isinstance(d, dict):
                self.add(d)

    def since(
        self,
        after: int = 0,
        *,
        level: str | None = None,
        areas: set[str] | None = None,
        text: str = "",
        limit: int = 500,
    ) -> tuple[list[dict[str, Any]], int]:
        """Lines after ``after`` that pass the filters (the newest ``limit`` of them), and
        the last line's number (to ask from next time)."""
        floor = LEVELS.index(level) if level in LEVELS else 0
        needle = text.casefold().strip()
        with self._lock:
            lines = list(self._lines)
            last = self._seq
        out = []
        for e in lines:
            if e["seq"] <= after:
                continue
            if e["level"] in LEVELS and LEVELS.index(e["level"]) < floor:
                continue
            if areas and e["area"] not in areas:
                continue
            if needle and needle not in json.dumps(e, default=str).casefold():
                continue
            out.append(e)
        return out[-limit:], last


_buffer: LogBuffer | None = None


def buffer() -> LogBuffer:
    """The process's log buffer, on the root logger (made once)."""
    global _buffer
    if _buffer is None:
        import structlog

        from fetchbox.core.logging import shared_processors

        _buffer = LogBuffer()
        _buffer.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                foreign_pre_chain=shared_processors(),
                processors=[
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                    structlog.processors.JSONRenderer(),
                ],
            )
        )
    root = logging.getLogger()
    if _buffer not in root.handlers:
        root.addHandler(_buffer)
    return _buffer
