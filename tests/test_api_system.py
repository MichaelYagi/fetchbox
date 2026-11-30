from __future__ import annotations

import httpx

from fetchbox import migrations
from tests.conftest import Running


async def test_version(client: httpx.AsyncClient) -> None:
    r = await client.get("/system/version")
    assert r.status_code == 200
    assert r.json()["libtorrent"]


async def test_status_reports_schema_at_head(client: httpx.AsyncClient) -> None:
    body = (await client.get("/system/status")).json()
    assert body["database"] == "sqlite"
    assert body["schema_revision"] == migrations.head_revision()


async def test_health_ok_and_emits_change(client: httpx.AsyncClient, server: Running) -> None:
    bus = server.app.state.fb.bus
    sub = bus.subscribe("system.health_changed")
    body = (await client.get("/system/health")).json()
    # A fresh install has no indexer: that warns (with a fix link). No TMDB key is fine:
    # movies and shows are looked up key-free.
    checks = {c["name"]: c for c in body["checks"]}
    assert checks["indexers"]["status"] == "warning" and checks["indexers"]["fix_url"]
    assert checks["metadata"]["status"] == "ok" and "no key needed" in checks["metadata"]["message"]
    assert {n for n, c in checks.items() if c["status"] != "ok"} == {"indexers"}
    assert {"database", "torrent_engine"} <= set(checks)
    assert body["status"] == "warning"
    events = []
    while not sub.queue.empty():
        events.append(sub.queue.get_nowait())
    assert events and events[-1].data["status"] == "warning"  # (startup's check may come first)
    await client.get("/system/health")
    assert sub.queue.empty()  # unchanged status -> no new event


async def test_problem_details_404(client: httpx.AsyncClient) -> None:
    r = await client.get("/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "instance": "/api/v1/nope",
    }


async def test_openapi_served(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    assert spec["openapi"].startswith("3.1")
    assert "/api/v1/system/health" in spec["paths"]


async def test_sqlite_wal_enabled(server: Running) -> None:
    from sqlalchemy import text

    db = server.app.state.fb.db
    async with db.engine.connect() as conn:
        assert (await conn.execute(text("PRAGMA journal_mode"))).scalar() == "wal"
        assert (await conn.execute(text("PRAGMA foreign_keys"))).scalar() == 1
        assert (await conn.execute(text("PRAGMA busy_timeout"))).scalar() == 30000


async def test_the_setup_status(client: httpx.AsyncClient) -> None:
    """A fresh install: the setup opens by itself until it's finished or skipped; what each
    step has set up already."""
    s = (await client.get("/system/setup")).json()
    assert s["show"] is True and s["dismissed"] is False
    assert (s["tmdb"], s["indexers"], s["download_clients"], s["titles"]) == (False, 0, 0, 0)
    assert {f["media_kind"] for f in s["folders"]} == {"movie", "series", "music"}
    assert all(f["etag"] and f["path"] for f in s["folders"])
    # skipped (or finished): it doesn't open by itself again
    r = await client.patch("/system/config", json={"setup": {"dismissed": True}})
    assert r.status_code == 200
    s = (await client.get("/system/setup")).json()
    assert s["show"] is False and s["dismissed"] is True
