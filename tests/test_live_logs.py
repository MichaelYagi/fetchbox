"""The live logs page: recent lines by level, area and text, each with a number that only
goes up; and the log files as a zip, credentials scrubbed."""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path
from typing import Any

import httpx

from fetchbox.core.logbuffer import LogBuffer, area_of
from tests.conftest import Running


def _line(level: str, logger: str, event: str, **kw: Any) -> dict[str, Any]:
    return {"timestamp": "2026-11-30T10:00:00Z", "level": level, "logger": logger,
            "event": event, **kw}  # fmt: skip


def test_areas() -> None:
    assert area_of("fetchbox.modules.downloads.service") == "Downloads"
    assert area_of("fetchbox.providers.indexers.torznab") == "Search"
    assert area_of("fetchbox.plugin") == "Plugins"
    assert area_of("fetchbox.providers.media_servers.jellyfin") == "Media servers"
    assert area_of("uvicorn.error") == "Web server"
    assert area_of("fetchbox.app") == "System"


def test_filters_and_numbers(tmp_path: Path) -> None:
    b = LogBuffer(keep=3)
    b.add(_line("info", "fetchbox.modules.downloads", "download.started", name="Dune"))
    b.add(_line("warning", "fetchbox.modules.releases.search", "search.slow"))
    b.add(_line("error", "fetchbox.modules.downloads", "download.failed", name="Severance"))
    lines, last = b.since(0)
    assert [x["seq"] for x in lines] == [1, 2, 3] and last == 3
    assert [x["event"] for x in b.since(0, level="warning")[0]] == [
        "search.slow",
        "download.failed",
    ]
    assert [x["event"] for x in b.since(0, areas={"Downloads"})[0]] == [
        "download.started",
        "download.failed",
    ]
    assert [x["event"] for x in b.since(0, text="severance")[0]] == ["download.failed"]
    assert b.since(3) == ([], 3)  # nothing new
    b.add(_line("info", "fetchbox.app", "started"))  # the oldest goes: 3 kept
    assert [x["seq"] for x in b.since(0)[0]] == [2, 3, 4]
    assert b.since(0)[0][-1]["fields"] == {}  # what's left of the line

    log = tmp_path / "fetchbox.log"
    log.write_text("\n".join([json.dumps(_line("info", "fetchbox.app", "one")), "not json",
                              json.dumps(_line("error", "uvicorn.error", "two"))]))  # fmt: skip
    b2 = LogBuffer()
    b2.load_tail(log)
    assert [(x["event"], x["area"]) for x in b2.since(0)[0]] == [
        ("one", "System"),
        ("two", "Web server"),
    ]


async def test_the_live_logs_api(server: Running, c: httpx.AsyncClient) -> None:
    first = (await c.get("/system/logs")).json()
    assert "Downloads" in first["areas"] and first["levels"][0] == "debug"
    # (as every log line reaches it: through the standard logging the app sets up)
    logging.getLogger("fetchbox.modules.downloads.service").warning("download.stalled")
    got = (await c.get("/system/logs", params={"after": first["last"], "level": "warning",
                                               "areas": "Downloads"})).json()  # fmt: skip
    [line] = [x for x in got["lines"] if x["event"] == "download.stalled"]
    assert line["area"] == "Downloads" and line["level"] == "warning"
    assert line["time"] and line["logger"] == "fetchbox.modules.downloads.service"
    again = (
        await c.get("/system/logs", params={"after": got["last"], "areas": "Downloads"})
    ).json()
    assert again["lines"] == []


async def test_download_the_log_files(server: Running, c: httpx.AsyncClient, settings: Any) -> None:
    logs = settings.data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "fetchbox.log").write_text(
        '{"event": "x", "url": "http://idx?apikey=abcdef1234567890"}\n'
    )
    (logs / "fetchbox.log.1").write_text('{"event": "older"}\n')
    r = await c.get("/system/logs/download")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "fetchbox-logs-" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(z.namelist()) == ["fetchbox.log", "fetchbox.log.1"]
    assert "abcdef1234567890" not in z.read("fetchbox.log").decode()
