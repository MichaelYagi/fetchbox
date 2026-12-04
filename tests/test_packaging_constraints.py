"""The desktop builds install with pip, constrained to uv.lock (packaging/constraints.txt):
the versions CI tested, not whatever was released that day. The file must match the lock."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ["uv", "export", "--frozen", "--no-dev", "--all-extras", "--no-emit-project",
          "--no-emit-workspace", "--no-hashes"]  # fmt: skip


def _pins(text: str) -> list[str]:
    return [
        ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    ]


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv isn't installed")
def test_constraints_match_the_lock() -> None:
    fresh = subprocess.run(EXPORT, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    kept = (ROOT / "packaging" / "constraints.txt").read_text(encoding="utf-8")
    assert _pins(kept) == _pins(fresh), (
        "packaging/constraints.txt is out of date: run "
        + " ".join(EXPORT)
        + " -o packaging/constraints.txt"
    )


def test_every_build_script_uses_them() -> None:
    for script in ("build-linux.sh", "build-macos.sh", "build-windows.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8")
        assert "-c packaging/constraints.txt" in text, script
