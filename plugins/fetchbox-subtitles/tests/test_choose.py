"""Choose subtitles…: OpenSubtitles' list in your languages; tick any, several of a
language included; ones downloaded are marked and counted; nothing already there is
written over."""

from __future__ import annotations

from typing import Any

from test_subtitles import SRT, FakeOpenSubtitles, _app

MINE = b"1\n00:00:01,000 --> 00:00:03,000\nMy own.\n"


async def _addon(app: Any) -> Any:
    from fetchbox_subtitles import Subtitles

    addon = app.host.loaded["subtitles"].addons["subtitles"]
    assert isinstance(addon, Subtitles)
    return addon


async def test_choose_one_several_or_none(fetchbox_app: Any) -> None:
    fake = FakeOpenSubtitles()
    fake.subtitles["en"] = [fake.hit(101, "en", moviehash_match=True),
                            fake.hit(102, "en", ai_translated=True),
                            fake.hit(103, "en", hearing_impaired=True)]  # fmt: skip
    fake.subtitles["fr"] = [fake.hit(201, "fr")]
    app, _seen = await _app(fetchbox_app, fake)
    f = await app.add_file("Dune", 2021, tmdb_id=438631, imported=False)
    item = f.item_ids[0]
    addon, ctx = await _addon(app), app.ctx("subtitles")
    f.path.with_suffix(".en.srt").write_bytes(MINE)  # already there: someone else's

    got = await addon.choose(ctx, item)
    assert [c.id for c in got.items] == ["en:101", "en:103", "en:102", "fr:201"]
    first = got.items[0]
    assert first.group == "English" and first.cells["Language"] == "English"
    assert "Timed to this file" in first.tags and "By people" in first.tags
    assert "By people" not in got.items[2].tags  # machine-translated
    assert "Hearing impaired" in got.items[1].tags
    assert got.note == "None downloaded for this file yet" and not any(c.mark for c in got.items)

    # none: nothing happens
    assert (await addon.download_chosen(ctx, item, []))["added"] == 0
    # two English and the French
    out = await addon.download_chosen(ctx, item, ["en:101", "en:103", "fr:201"])
    assert out["added"] == 3 and out["message"] == "3 subtitle file(s) downloaded"
    assert f.path.with_suffix(".en.srt").read_bytes() == MINE  # never written over
    assert f.path.with_name(f"{f.path.stem}.en.2.srt").read_bytes() == SRT
    assert f.path.with_name(f"{f.path.stem}.en.3.srt").read_bytes() == SRT
    assert f.path.with_suffix(".fr.srt").read_bytes() == SRT

    again = await addon.choose(ctx, item)
    assert again.note == "3 downloaded for this file"
    marks = {c.id: c.mark for c in again.items}
    assert marks == {"en:101": "Downloaded", "en:103": "Downloaded", "en:102": "",
                     "fr:201": "Downloaded"}  # fmt: skip
    # one already downloaded isn't downloaded again
    assert (await addon.download_chosen(ctx, item, ["en:101"]))["added"] == 0
