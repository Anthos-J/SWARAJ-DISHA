"""Sovereignty scorecard route."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend.schemas import SovereigntyScorecardRequest, SovereigntyScorecardResponse
from backend.sovereignty import UnknownFacilityError, build_scorecard

router = APIRouter(prefix="/api/sovereignty", tags=["sovereignty"])


@router.post("/scorecard", response_model=SovereigntyScorecardResponse)
def sovereignty_scorecard(req: SovereigntyScorecardRequest) -> SovereigntyScorecardResponse:
    """Score 1-5 sites for residency, control, regulation, audit, INR billing and operations."""
    try:
        return build_scorecard(req)
    except UnknownFacilityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
