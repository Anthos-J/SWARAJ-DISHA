"""Internal operations routes: data freshness report and source link checks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend import freshness
from backend.schemas import FreshnessProbeRequest

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/freshness")
def get_freshness(stale_days: int = Query(default=30, ge=1, le=3650)) -> dict[str, Any]:
    """Ages of clean prices, sites and overlays, with the last check of each source link."""
    return freshness.freshness_report(stale_days)


@router.post("/freshness/probe")
def probe_freshness(req: FreshnessProbeRequest) -> dict[str, Any]:
    """Check up to 15 source links. The server picks them; callers cannot supply a URL."""
    try:
        return freshness.run_probe(req.limit)
    except freshness.ProbeBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
