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
    assert b["guard"] == {"interface": None, "address": None, "kill_switch": True, "paused": None,
                          "following": None}  # fmt: skip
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


def test_what_counts_as_a_connected_vpn() -> None:
    """Agnostic: by what the connection is (a tunnel with an address), whichever VPN app."""
    for name in ("utun4", "tun0", "wg0", "ppp0", "ProtonVPN", "NordLynx", "Mullvad", "wintun"):
        assert builtin.looks_like_vpn(name), name
    for name in ("en0", "eth0", "bridge100", "lo0", "Wi-Fi", "anpi0"):
        assert not builtin.looks_like_vpn(name), name
    # Tailscale and ZeroTier: private networks between your own devices, not internet VPNs
    assert builtin.is_private_overlay("100.101.102.103")
    assert builtin.is_private_overlay("fd7a:115c:a1e0::1")
    assert not builtin.is_private_overlay("10.2.0.2") and not builtin.is_private_overlay(None)
    assert builtin._family("utun4") == builtin._family("utun12") == "utun"


class _Stats:
    isup = True


def _network(monkeypatch: pytest.MonkeyPatch, addresses: dict[str, str | None]) -> None:
    """Stand-in network connections: name -> address (None: none)."""
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {n: _Stats() for n in addresses})
    monkeypatch.setattr(builtin, "interface_address", lambda name: addresses.get(name))


def test_connected_vpns_leave_out_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    _network(monkeypatch, {"utun0": None, "utun3": None, "utun4": "10.2.0.2",
                           "utun7": "100.88.1.2",  # Tailscale
                           "en0": "192.168.0.199", "lo0": "127.0.0.1"})  # fmt: skip
    assert builtin.connected_vpns() == [("utun4", "10.2.0.2")]


async def test_the_list_puts_the_connected_vpn_first(
    c: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As a Mac shows them: macOS's own tunnels (utun0-3, no address) before the real VPN
    by name; it goes first, marked, and they go last."""
    _network(monkeypatch, {"utun0": None, "utun1": None, "utun2": None, "utun3": None,
                           "utun4": "10.2.0.2", "utun7": "100.88.1.2", "en0": "192.168.0.199",
                           "bridge100": "192.168.64.1", "en1": None,
                           "lo0": "127.0.0.1"})  # fmt: skip
    rows = (await c.get("/system/network-interfaces")).json()
    names = [r["name"] for r in rows]
    assert names[0] == "utun4" and rows[0]["connected_vpn"] is True
    assert [r["name"] for r in rows if r["connected_vpn"]] == ["utun4"]
    tailscale = next(r for r in rows if r["name"] == "utun7")
    assert tailscale["private_network"] is True and tailscale["connected_vpn"] is False
    # connections with an address before those without
    first_none = next(i for i, r in enumerate(rows) if r["address"] is None)
    assert all(r["address"] is None for r in rows[first_none:])


async def test_the_guard_follows_the_vpn_to_its_new_name(
    c: httpx.AsyncClient, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Mac's VPN reconnects as utun5 instead of utun4: the guard moves to it rather than
    leaving every torrent paused. Only when exactly one VPN of that kind is connected."""
    b = await _builtin(c)
    _network(monkeypatch, {"utun4": "10.2.0.2", "en0": "192.168.0.199"})
    r = await c.patch(f"/download-clients/{b['id']}", json={"settings": {"interface": "utun4"}})
    assert r.status_code == 200, r.text
    engine = server.app.state.downloads.clients[b["id"]]
    engine.check_interface()
    g = (await _builtin(c))["guard"]
    assert (g["interface"], g["address"], g["following"], g["paused"]) == (
        "utun4", "10.2.0.2", None, None)  # fmt: skip

    _network(monkeypatch, {"utun4": None, "en0": "192.168.0.199"})  # the VPN drops
    engine.check_interface()
    assert (await _builtin(c))["guard"]["paused"]  # kill switch: nothing else to use

    # back as utun5, with a Tailscale tunnel and the home connection about: utun5 it is
    _network(monkeypatch, {"utun5": "10.2.0.9", "utun7": "100.88.1.2", "en0": "192.168.0.199"})
    engine.check_interface()
    g = (await _builtin(c))["guard"]
    assert (g["following"], g["address"], g["paused"]) == ("utun5", "10.2.0.9", None)
    assert engine._s().get_settings()["outgoing_interfaces"] == "10.2.0.9"  # bound there
    health = await _engine_health(c)
    assert health["status"] == "ok" and "utun5, as utun4 came back" in health["message"]

    # it drops again and two VPNs of that kind come up: which? none: paused
    _network(monkeypatch, {"utun6": "10.2.0.10", "utun8": "10.8.0.2", "en0": "192.168.0.199"})
    engine.check_interface()
    g = (await _builtin(c))["guard"]
    assert g["paused"] and g["address"] is None

    # never the home connection, whatever happens
    _network(monkeypatch, {"en0": "192.168.0.199"})
    engine.check_interface()
    assert (await _builtin(c))["guard"]["paused"]

    # the chosen one returns: back on it
    _network(monkeypatch, {"utun4": "10.2.0.2", "en0": "192.168.0.199"})
    engine.check_interface()
    g = (await _builtin(c))["guard"]
    assert (g["following"], g["address"], g["paused"]) == (None, "10.2.0.2", None)


async def test_a_non_vpn_choice_is_never_swapped(
    c: httpx.AsyncClient, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chose a connection that isn't VPN-like (eth1, say): when it drops, nothing else
    stands in for it."""
    b = await _builtin(c)
    _network(monkeypatch, {"eth1": "10.9.0.2", "utun5": "10.2.0.9"})
    await c.patch(f"/download-clients/{b['id']}", json={"settings": {"interface": "eth1"}})
    engine = server.app.state.downloads.clients[b["id"]]
    _network(monkeypatch, {"eth1": None, "utun5": "10.2.0.9"})
    engine.check_interface()
    g = (await _builtin(c))["guard"]
    assert g["paused"] and g["following"] is None
