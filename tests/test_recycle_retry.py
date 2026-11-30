"""A file an upgrade replaced goes to the recycle folder; one still open (Windows: a torrent
letting go of it) is tried again for a few seconds, and one that still can't go is reported
in Activity rather than left behind silently."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from fetchbox.modules.library import service as library_service
from fetchbox.providers.storage import StorageError
from tests.conftest import Running


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(library_service, "DISCARD_RETRIES", (0.01, 0.01, 0.01))


def _flaky(server: Running, monkeypatch: pytest.MonkeyPatch, fails: int, kind: str) -> list[str]:
    calls: list[str] = []
    local = server.app.state.library.storage.local

    async def delete(path: str, *, recycle_dir: str | None = None) -> str | None:
        calls.append(path)
        if len(calls) <= fails:
            raise StorageError(kind, "rename: The process cannot access the file")
        return None

    monkeypatch.setattr(local, "delete", delete)
    return calls


async def test_a_file_still_open_is_moved_once_its_let_go(
    server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _flaky(server, monkeypatch, fails=2, kind="permission")
    assert await server.app.state.library._discard("/lib/Old.mp3", "/lib/.recycle") is True
    assert len(calls) == 3


async def test_one_that_never_lets_go_is_reported(
    server: Running, c: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _flaky(server, monkeypatch, fails=99, kind="permission")
    assert await server.app.state.library._discard("/lib/Old.mp3", "/lib/.recycle") is False
    assert len(calls) == 3  # tried, then given up

    async def reported() -> bool:
        rows = (await c.get("/activity", params={"limit": 20})).json()["items"]
        return any((a["category"], a["action"]) == ("recycle", "failed") for a in rows)

    from tests.torrents import until

    await until(reported, within=5)
    rows = (await c.get("/activity", params={"limit": 20})).json()["items"]
    row: Any = next(a for a in rows if (a["category"], a["action"]) == ("recycle", "failed"))
    assert "Old.mp3" in row["message"] and row["outcome"] == "failure"


async def test_no_waiting_on_what_waiting_cant_fix(
    server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _flaky(server, monkeypatch, fails=99, kind="no_space")
    assert await server.app.state.library._discard("/lib/Old.mp3", None) is False
    assert len(calls) == 1
