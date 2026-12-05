from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from fetchbox.app import create_app
from fetchbox.config import Settings, load_settings
from fetchbox.core.jobs import JobRunner

pytest_plugins = ["tests.pipeline"]


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for var in ("FETCHBOX_DATA_DIR", "FETCHBOX_PORT", "FETCHBOX_DB_URL", "FETCHBOX_HOST"):
        monkeypatch.delenv(var, raising=False)
    # Never touch the real Downloads folder or the public torrent network from tests.
    monkeypatch.setenv("FETCHBOX_DOWNLOADS_ROOT", str(tmp_path / "Downloads" / "Fetchbox"))
    monkeypatch.setenv("FETCHBOX_TORRENT_ISOLATED", "1")
    monkeypatch.setenv("FETCHBOX_SEED_INDEXERS", "0")  # tests never reach real sites
    # The free-space floor (5%, at least 20 GB) is about real libraries; CI runners can
    # have less free disk than that, which would hold every import back as low_space.
    from fetchbox.modules.storage import service as storage_service

    monkeypatch.setattr(storage_service, "FLOOR_MIN", 64 * 1024 * 1024)
    monkeypatch.setattr(storage_service, "FLOOR_SHARE", 0.0)
    return load_settings(tmp_path / "data")


@dataclass
class Running:
    app: FastAPI
    root_key: str  # the bootstrap `default` key with scope *

    def client(self, key: str | None = None, **kw: object) -> httpx.AsyncClient:
        """Client for /api/v1. `key=None` uses the root key; `key=""` sends no credentials."""
        headers = {} if key == "" else {"Authorization": f"Bearer {key or self.root_key}"}
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test/api/v1",
            headers=headers,
            **kw,  # type: ignore[arg-type]
        )


@pytest.fixture(autouse=True)
def _no_internet_for_metadata() -> Iterator[None]:
    """Without a TMDB key Fetchbox asks TVmaze and Wikidata: in tests, a fake of them (a
    test can still give discovery its own transport)."""
    from fetchbox.providers.metadata.deezer import Deezer
    from fetchbox.providers.metadata.open import OpenProvider
    from tests.fake_open import FakeOpen

    OpenProvider.default_transport = FakeOpen().transport
    # Deezer (artists' photos, looked up after an artist is added): knows no one
    Deezer.default_transport = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"data": []})
    )
    yield
    OpenProvider.default_transport = None
    Deezer.default_transport = None


@asynccontextmanager
async def running(
    settings: Settings, hooks: Sequence[Callable[[JobRunner], None]] = ()
) -> AsyncIterator[Running]:
    keys: list[str] = []
    app = create_app(settings, job_handler_hooks=hooks, on_bootstrap_key=keys.append)
    # Generous: slow CI runners (Windows) need more than the 5 s default to start the engine.
    async with LifespanManager(app, startup_timeout=60, shutdown_timeout=60):
        assert keys, "bootstrap key was not issued"
        yield Running(app, keys[0])


@pytest.fixture
async def server(settings: Settings) -> AsyncIterator[Running]:
    async with running(settings) as r:
        yield r


@pytest.fixture
async def client(server: Running) -> AsyncIterator[httpx.AsyncClient]:
    async with server.client() as c:
        yield c


# ---- shards: CI splits each OS's tests across machines --------------------------------------


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--shard",
        default=None,
        help="i/n: run only the i-th of n equal parts of the tests (every test is in one part)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    shard = config.getoption("--shard")
    if not shard:
        return
    i, n = (int(x) for x in str(shard).split("/"))
    if not 1 <= i <= n:
        raise pytest.UsageError(f"--shard {shard}: i must be 1..n")
    # by name, every n-th: the same split on every machine and worker, and a file's tests
    # (slow ones often sit together) spread across the parts
    order = sorted(item.nodeid for item in items)
    mine = {nodeid for k, nodeid in enumerate(order) if k % n == i - 1}
    dropped = [item for item in items if item.nodeid not in mine]
    items[:] = [item for item in items if item.nodeid in mine]
    config.hook.pytest_deselected(items=dropped)
