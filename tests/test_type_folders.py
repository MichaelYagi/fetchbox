"""Music type folders (Settings > Library > Music naming): Artist/Single/Song 2 (1997)/...
as Lidarr's {Album Type} names them (MusicBrainz's primary type, singular), for new
downloads only; off by default. "Import what's already here" reads such a layout too."""

from __future__ import annotations

import shutil
from pathlib import Path

import httpx

from fetchbox.modules.library import music_files as mfiles
from fetchbox.modules.library.existing_music import scan_tree
from tests.conftest import Running
from tests.test_music_files import AUDIO

TRACK = mfiles.WantedTrack("t1", 1, 1, "Song 2", None)


def test_the_type_is_musicbrainzs_primary_type() -> None:
    assert mfiles.type_folder("Album", "album") == "Album"
    assert mfiles.type_folder("Single", "single") == "Single"
    assert mfiles.type_folder("EP", "ep") == "EP"
    assert mfiles.type_folder("Broadcast", "other") == "Broadcast"
    # a live album or a compilation is an Album (its primary type), as in Lidarr
    assert mfiles.type_folder("Album", "live") == "Album"
    assert mfiles.type_folder("Album", "compilation") == "Album"
    assert mfiles.type_folder("Something new", "other") == "Other"
    # an album added before its primary type was kept: from its kind
    assert mfiles.type_folder(None, "single") == "Single"
    assert mfiles.type_folder(None, "live") == "Album"


def test_the_path_with_and_without_type_folders() -> None:
    def path(**naming: object) -> str:
        n = mfiles.Naming(**naming)  # type: ignore[arg-type]
        return mfiles.track_path("Blur", "Song 2", 1997, TRACK, 1, ".FLAC", n,
                                 album_type="Single")  # fmt: skip

    assert path() == "Blur/Song 2 (1997)/01 - Song 2.flac"  # off: as before
    assert path(type_folders=True) == "Blur/Single/Song 2 (1997)/01 - Song 2.flac"
    assert path(type_folders=True, folder="artist/album") == "Blur/Single/Song 2/01 - Song 2.flac"
    # Artist - Album (Year): one folder per album, no artist folder to put types in
    assert path(type_folders=True, folder="artist - album (year)") == (
        "Blur - Song 2 (1997)/01 - Song 2.flac"
    )


def test_import_reads_a_type_folder_layout(tmp_path: Path) -> None:
    """Untagged files: the artist is the folder above the type folder, not "Single"."""
    for rel in ("Blur/Single/Song 2 (1997)/01 - Song 2.flac",
                "Blur/Albums/Parklife (1994)/01 - Girls & Boys.flac",
                "Portishead/Dummy (1994)/01 - Mysterons.flac"):  # fmt: skip
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(AUDIO / "flac16_1s.flac", tmp_path / rel)
    found = {(g["artist"], g["album"], g["year"]) for g in scan_tree(tmp_path)}
    assert found == {("Blur", "Song 2", "1997"), ("Blur", "Parklife", "1994"),
                     ("Portishead", "Dummy", "1994")}  # fmt: skip


async def test_the_setting(c: httpx.AsyncClient, server: Running) -> None:
    cfg = (await c.get("/system/config")).json()["config"]["music"]
    assert cfg["type_folders"] is False  # off unless chosen
    r = await c.patch("/system/config", json={"music": {"type_folders": True}})
    assert r.status_code == 200, r.text
    naming = server.app.state.library.music_naming()
    assert naming.type_folders is True and naming.folder == "artist/album (year)"
