"""A plugin's chooser (API 1.2): its list for an item, the ticked ids to its apply method as
a job, listed with the plugin; refused when the plugin isn't running."""

from __future__ import annotations

from typing import Any, ClassVar

import httpx
import pytest

from fetchbox_plugin import Addon, Choice, Choices, Plugin, chooser
from tests.conftest import Running
from tests.torrents import until

GOT: list[tuple[str, list[str]]] = []


class Picker(Addon):
    id = "picker"
    name = "Picker"

    @chooser("Pick some…", on="item", apply="take")
    async def offer(self, ctx: Any, item: str) -> Choices:
        return Choices(
            ["Name", "Size"],
            [Choice("a", {"Name": "Alpha", "Size": 1}, tags=["Good"], group="One", mark="Done"),
             Choice("b", {"Name": "Beta", "Size": 2}, group="Two")],
            filters=["Good"], note="1 done", intro=f"for {item}",
        )  # fmt: skip

    async def take(self, ctx: Any, item: str, ids: list[str]) -> dict[str, Any]:
        GOT.append((item, ids))
        return {"message": f"took {len(ids)}"}


class PickerPlugin(Plugin):
    id = "picker"
    name = "Picker"
    contributes: ClassVar[list[type[Any]]] = [Picker]


def test_a_chooser_needs_its_apply_method() -> None:
    with pytest.raises(ValueError):
        chooser("x", apply="")
    with pytest.raises(ValueError):
        chooser("x", apply="take", on="library")


async def test_a_chooser_from_list_to_job(server: Running, c: httpx.AsyncClient) -> None:
    GOT.clear()
    host = server.app.state.plugins.host
    await host.load(PickerPlugin)
    try:
        assert ("picker", "offer") in host.loaded["picker"].choosers
        got = await host.choices("picker", "picker", "offer", "I1")
        assert [x.id for x in got.items] == ["a", "b"] and got.intro == "for I1"
        job_id = await host.choose("picker", "picker", "offer", "I1", ["b"])
        assert job_id

        async def done() -> bool:
            return (await c.get(f"/jobs/{job_id}")).json()["status"] == "succeeded"

        await until(done, within=10)
        assert GOT == [("I1", ["b"])]
        assert (await c.get(f"/jobs/{job_id}")).json()["result"]["message"] == "took 1"
        with pytest.raises(LookupError):
            await host.choices("picker", "picker", "nope", "I1")
        # the API: only for a plugin Fetchbox has installed
        r = await c.get("/plugins/picker/choosers/picker/offer", params={"item": "I1"})
        assert r.status_code == 404
    finally:
        await host.unload("picker")
    with pytest.raises(LookupError):
        await host.choose("picker", "picker", "offer", "I1", ["a"])
