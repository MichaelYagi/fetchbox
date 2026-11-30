"""Subtitles a file already has: beside it (any common naming) or inside it (MKV). They
count, nothing is downloaded for them, and nothing overwrites them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fetchbox_subtitles.existing import beside, inside
from test_subtitles import SRT, FakeOpenSubtitles, _app

MINE = b"1\n00:00:01,000 --> 00:00:03,000\nMy own subtitles.\n"


def _el(eid: int, body: bytes) -> bytes:
    """An EBML element: its id, its size (8 bytes), its body."""
    size = len(body) | (1 << 56)  # 8-byte size marker
    return eid.to_bytes((eid.bit_length() + 7) // 8, "big") + size.to_bytes(8, "big") + body


def mkv(tracks: list[tuple[int, str | None, bool]]) -> bytes:
    """A Matroska file's start: header, then a segment with its tracks (type, language,
    forced) and a cluster after them."""
    entries = b""
    for kind, lang, forced in tracks:
        body = _el(0x83, bytes([kind]))
        if lang is not None:
            body += _el(0x22B59C, lang.encode())
        if forced:
            body += _el(0x55AA, b"\x01")
        entries += _el(0xAE, body)
    segment = _el(0x1549A966, b"") + _el(0x1654AE6B, entries) + _el(0x1F43B675, b"\0" * 64)
    return _el(0x1A45DFA3, _el(0x4282, b"matroska")) + _el(0x18538067, segment)


def test_files_beside_it_in_any_common_naming(tmp_path: Path) -> None:
    video = tmp_path / "Dune (2021).mkv"
    video.write_bytes(b"x")
    for name in (
        "Dune (2021).eng.srt",
        "Dune (2021).French.sdh.ass",
        "Dune (2021).de.forced.srt",  # forced: signs only, doesn't count
        "Other film.es.srt",
        "Dune (2021).srt",
    ):  # another film; no language
        (tmp_path / name).write_bytes(b"1")  # fmt: skip
    assert beside(video, ["en", "fr", "de", "es"]) == {"en", "fr"}


def test_tracks_inside_an_mkv(tmp_path: Path) -> None:
    video = tmp_path / "Dune.mkv"
    # the video; English; French forced only; Spanish; one without a language (unknown)
    tracks = [(1, None, False), (17, "eng", False), (17, "fre", True), (17, "spa", False),
              (17, None, False)]  # fmt: skip
    video.write_bytes(mkv(tracks))
    assert inside(video, ["en", "fr", "es", "de"]) == {"en", "es"}
    # a track without a language counts as none (MKV says English; a guess isn't counted)
    unlabelled = tmp_path / "Unlabelled.mkv"
    unlabelled.write_bytes(mkv([(1, None, False), (17, None, False)]))
    assert inside(unlabelled, ["en"]) == set()
    assert inside(tmp_path / "missing.mkv", ["en"]) == set()
    mp4 = tmp_path / "Dune.mp4"
    mp4.write_bytes(b"\0" * 64)
    assert inside(mp4, ["en"]) == set()  # only MKV is read


async def test_subtitles_already_there_are_kept(fetchbox_app: Any) -> None:
    """From before Fetchbox: an English file (another naming) and a French one under the very
    name this plugin would write. Neither is downloaded or overwritten."""
    fake = FakeOpenSubtitles()
    fake.subtitles["fr"] = [fake.hit(202, "fr")]
    app, seen = await _app(fetchbox_app, fake)
    f = await app.add_file("Dune", 2021, tmdb_id=438631, imported=False)
    (f.path.parent / f"{f.path.stem}.eng.srt").write_bytes(MINE)
    f.path.with_suffix(".fr.srt").write_bytes(MINE)

    ran = await app.run("subtitles", "find_everywhere")
    assert ran.result is not None
    assert ran.result["message"] == "1 file(s) checked: all have subtitles in your languages."
    assert not [r for r in seen if r.url.path.endswith("/subtitles")]  # nothing searched
    assert f.path.with_suffix(".fr.srt").read_bytes() == MINE
    assert not f.path.with_suffix(".en.srt").exists()


async def test_a_track_inside_counts_unless_turned_off(fetchbox_app: Any) -> None:
    from fetchbox_subtitles import Subtitles

    app, _seen = await _app(fetchbox_app, FakeOpenSubtitles())  # English found, French not
    f = await app.add_file("Dune", 2021, tmdb_id=438631, imported=False)
    f.path.write_bytes(mkv([(1, None, False), (17, "eng", False)]))
    addon = app.host.loaded["subtitles"].addons["subtitles"]
    assert isinstance(addon, Subtitles)
    p = await addon.status(app.ctx("subtitles"), f.title_id)
    assert p.table and p.table[0]["English"] == "✓ (in the video)"
    await app.run("subtitles", "find_everywhere")
    assert not f.path.with_suffix(".en.srt").exists()  # the track counts

    addon.settings = addon.settings.model_copy(update={"count_embedded": False})
    await app.run("subtitles", "find_everywhere")
    assert f.path.with_suffix(".en.srt").read_bytes() == SRT  # now it's downloaded
