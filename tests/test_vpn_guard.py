"""The VPN guard as you see it: the built-in engine limited to one network interface (a
VPN's), its kill switch on the health page, and the IP check."""

from __future__ import annotations

import socket
from typing import Any

import httpx
import psutil
import pytest

from fetchbox.providers.download_clients import builtin
from tests.conftest import Running


def _loopback() -> str:
    """This computer's loopback interface (lo, lo0, ...): a stand-in VPN, on any OS."""
    for name, addrs in psutil.net_if_addrs().items():
        if any(a.family == socket.AF_INET and a.address == "127.0.0.1" for a in addrs):
            return name
    pytest.skip("no loopback interface with 127.0.0.1")


async def _builtin(c: httpx.AsyncClient) -> dict[str, Any]:
    out: dict[str, Any] = next(
        x for x in (await c.get("/download-clients")).json() if x["kind"] == "builtin"
    )
    return out


async def _engine_health(c: httpx.AsyncClient) -> dict[str, Any]:
    checks = (await c.get("/system/health")).json()["checks"]
    out: dict[str, Any] = next(x for x in checks if x["name"] == "torrent_engine")
    return out


async def test_the_guard_shows_and_the_kill_switch_warns(
    c: httpx.AsyncClient, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = await _builtin(c)
    assert b["guard"] == {"interface": None, "address": None, "kill_switch": True, "paused": None}
    vpn = _loopback()
    r = await c.patch(f"/download-clients/{b['id']}", json={"settings": {"interface": vpn}})
    assert r.status_code == 200, r.text
    b = await _builtin(c)
    assert (b["guard"]["interface"], b["guard"]["address"]) == (vpn, "127.0.0.1")
    health = await _engine_health(c)
    assert health["status"] == "ok" and f"only through {vpn} (127.0.0.1)" in health["message"]

    engine = server.app.state.downloads.clients[b["id"]]
    monkeypatch.setattr(builtin, "interface_address", lambda name: None)  # the VPN drops
    engine.check_interface()
    b = await _builtin(c)
    assert b["guard"]["paused"] and "kill switch" in b["guard"]["paused"]
    health = await _engine_health(c)  # the guard at work: a warning, not a failure
    assert health["status"] == "warning" and "paused" in health["message"]

    monkeypatch.setattr(builtin, "interface_address", lambda name: "127.0.0.1")  # it's back
    engine.check_interface()
    assert (await _builtin(c))["guard"]["paused"] is None
    assert (await _engine_health(c))["status"] == "ok"


async def test_the_ip_check_compares_the_vpns_address_with_the_usual_one(
    c: httpx.AsyncClient, server: Running
) -> None:
    b = await _builtin(c)
    r = await c.post(f"/download-clients/{b['id']}/ip-check")
    assert r.status_code == 409 and "choose one first" in r.text  # no interface yet

    asked: list[str | None] = []

    def through(local: str | None) -> httpx.AsyncBaseTransport:
        asked.append(local)
        ip = "203.0.113.7" if local else "198.51.100.1"  # the VPN's, and the usual one
        return httpx.MockTransport(lambda req: httpx.Response(200, json={"ip": ip}))

    server.app.state.downloads.ip_transport = through
    await c.patch(f"/download-clients/{b['id']}", json={"settings": {"interface": _loopback()}})
    r = await c.post(f"/download-clients/{b['id']}/ip-check")
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["through_vpn"], out["usual"], out["protected"]) == (
        "203.0.113.7", "198.51.100.1", True)  # fmt: skip
    assert asked == ["127.0.0.1", None]  # asked once from the interface's address, once not

    def same(local: str | None) -> httpx.AsyncBaseTransport:  # a VPN that isn't routing
        return httpx.MockTransport(lambda req: httpx.Response(200, json={"ip": "198.51.100.1"}))

    server.app.state.downloads.ip_transport = same
    assert (await c.post(f"/download-clients/{b['id']}/ip-check")).json()["protected"] is False
    other = next(x for x in (await c.get("/download-clients")).json() if x["kind"] == "direct")
    assert (await c.post(f"/download-clients/{other['id']}/ip-check")).status_code == 409
