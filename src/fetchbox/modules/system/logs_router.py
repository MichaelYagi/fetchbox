"""/system/logs: the live logs page (the recent lines, by level, area and text), and the
log files to download (credentials scrubbed, as in the diagnostics zip)."""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from fetchbox.core.logbuffer import LEVELS, all_areas, buffer
from fetchbox.core.state import State
from fetchbox.modules.auth.deps import require

router = APIRouter(prefix="/system/logs", tags=["system"])
_read = [Depends(require("system:read"))]


class LogLineOut(BaseModel):
    seq: int = Field(description="Only goes up: ask for lines after the last one you have")
    time: str
    level: str
    area: str = Field(description="Where in Fetchbox it's from: Downloads, Search, …")
    logger: str
    event: str
    fields: dict[str, Any] = Field(default_factory=dict, description="Everything else on it")


class LogsOut(BaseModel):
    lines: list[LogLineOut]
    last: int = Field(description="The newest line's number (ask after it next time)")
    areas: list[str] = Field(description="Every area there is, for the filters")
    levels: list[str]


@router.get("", response_model=LogsOut, dependencies=_read)
async def recent_logs(
    after: int = Query(0, ge=0, description="Only lines after this number"),
    level: str | None = Query(None, description="This level and worse: debug … critical"),
    areas: str | None = Query(None, description="Comma separated: Downloads,Search"),
    q: str = Query("", max_length=200, description="Text anywhere in the line"),
    limit: int = Query(500, ge=1, le=2000),
) -> LogsOut:
    """The recent log lines (the last few thousand), newest last; filtered."""
    wanted = {a.strip() for a in (areas or "").split(",") if a.strip()} or None
    lines, last = buffer().since(after, level=level, areas=wanted, text=q, limit=limit)
    return LogsOut(lines=[LogLineOut(**x) for x in lines], last=last, areas=all_areas(),
                   levels=list(LEVELS))  # fmt: skip


@router.get(
    "/download",
    dependencies=_read,
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
async def download_logs(state: State) -> Response:
    """Every log file (the current one and the older ones it rotated into), in a zip;
    credentials scrubbed."""
    from fetchbox.modules.system.router import redact

    logs = state.data_dir / "logs"

    def pack() -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(logs.glob("fetchbox.log*")) if logs.is_dir() else []:
                if f.is_file():
                    z.writestr(f.name, redact(f.read_text(encoding="utf-8", errors="replace")))
        return out.getvalue()

    data = await asyncio.to_thread(pack)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Response(
        data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="fetchbox-logs-{stamp}.zip"'},
    )
