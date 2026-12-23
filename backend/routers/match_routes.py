"""Client Brief parsing, matchmaking, and saved brief replay routes."""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from backend.db import get_state_conn
from backend.engine import client_rate_for, evaluate_shortlist, run_match, to_client_view
from backend.rfp_parser import MAX_PDF_BYTES, PdfLimitError, parse_brief
from backend.schemas import (
    MAX_BRIEF_CHARS,
    ClientBriefInput,
    CompareEvaluateRequest,
    CompareResponse,
    CompareRow,
    MatchResponse,
    ParsedBriefResponse,
    SavedBriefSummary,
)

router = APIRouter(prefix="/api/briefs", tags=["matchmaking"])
compare_router = APIRouter(prefix="/api/compare", tags=["matchmaking"])


@router.post("/parse", response_model=ParsedBriefResponse)
async def parse_client_brief(
    request: Request,
    raw_text: Optional[str] = Form(default=None),
    is_confidential: bool = Form(default=False),
    file: Optional[UploadFile] = File(default=None),
) -> ParsedBriefResponse:
    """Accept either JSON {raw_text, is_confidential} or multipart form with PDF file."""
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="The request is not valid JSON.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="Send a JSON object with raw_text.")
        raw_text = str(body.get("raw_text") or body.get("text") or "")
        is_confidential = bool(body.get("is_confidential", False))
        file = None
    if raw_text and len(raw_text) > MAX_BRIEF_CHARS:
        raise HTTPException(
            status_code=413, detail=f"The brief is longer than {MAX_BRIEF_CHARS:,} characters."
        )

    # Read one byte past the limit, so an oversized upload is never held in memory whole
    pdf_bytes = await file.read(MAX_PDF_BYTES + 1) if file is not None else None
    try:
        # PDF and AI parsing can take seconds, so keep other requests moving meanwhile
        return await run_in_threadpool(
            parse_brief, raw_text=raw_text, pdf_bytes=pdf_bytes, is_confidential=is_confidential
        )
    except PdfLimitError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc


@router.post("/match", response_model=MatchResponse)
def match_client_brief(spec: ClientBriefInput) -> MatchResponse:
    """Run deterministic engine, persist brief into app_state.db, return full match package."""
    result = run_match(spec)
    raw_text = spec.raw_input_text or (
        f"{spec.workload_type} | {spec.model_params_b}B params | "
        f"{result.sizing.gpu_count}x {result.sizing.selected_gpu} | "
        f"{spec.ownership_mode} | {spec.residency_country or spec.target_region or 'Global'}"
    )

    with get_state_conn() as conn:
        conn.execute(
            """
            INSERT INTO client_briefs (
                brief_id, client_name, is_confidential, raw_input_text,
                parsed_spec_json, sizing_output_json, top_matches_json,
                split_plan_json, estimated_3yr_value_usd, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result.brief_id,
                spec.client_name,
                1 if spec.is_confidential else 0,
                raw_text,
                json.dumps(spec.model_dump()),
                json.dumps(result.sizing.model_dump()),
                json.dumps([m.model_dump() for m in result.matches]),
                json.dumps(result.split_plan.model_dump()) if result.split_plan else None,
                result.tco_summary.estimated_3yr_deal_value_usd,
                result.created_at,
            ),
        )
    return result


@compare_router.post("/evaluate", response_model=CompareResponse)
def evaluate_comparison(req: CompareEvaluateRequest) -> CompareResponse:
    """Score and price a shortlist with the match engine, for the comparison page.

    The client view withholds partner wholesale rates. Facilities that no longer exist, or
    are captive intel, are listed in `unavailable_facility_ids` so a saved shortlist that
    contains a rolled-back site still loads.
    """
    spec = req.to_brief()
    result = evaluate_shortlist(spec, req.facility_ids)
    rows: list[CompareRow] = []
    for m in result.matches:
        client = to_client_view(m, result.sizing, spec, req.brokerage_scenario)
        is_live = m.pricing.price_source == "partner_verified_live"
        rows.append(
            CompareRow(
                match=m if req.view == "brokerage" else client,
                in_brief_scope=m.facility_id in result.in_scope_ids,
                client_rate_usd_hr=(
                    client_rate_for(m.pricing.usd_per_gpu_hour, req.brokerage_scenario)
                    if is_live
                    else None
                ),
                client_total_usd=(
                    client.tco.total_rental_usd if is_live and req.brokerage_scenario else None
                ),
            )
        )
    turnkey = result.matches[0].tco if result.matches else None
    return CompareResponse(
        view=req.view,
        sizing=result.sizing,
        contract_months=spec.contract_months,
        turnkey_capex_usd=turnkey.turnkey_capex_usd if turnkey else None,
        turnkey_colocation_opex_usd=turnkey.turnkey_colocation_opex_usd if turnkey else None,
        turnkey_total_usd=turnkey.turnkey_total_usd if turnkey else None,
        rows=rows,
        unavailable_facility_ids=result.unavailable_ids,
    )


@router.get("")
def list_saved_briefs() -> dict[str, Any]:
    """List saved client briefs from app_state.db for replay and audit."""
    with get_state_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM client_briefs ORDER BY created_at DESC LIMIT 50"
        ).fetchall()

    summaries: list[dict[str, Any]] = []
    for r in rows:
        spec = json.loads(r["parsed_spec_json"])
        sizing = json.loads(r["sizing_output_json"])
        matches = json.loads(r["top_matches_json"])
        summaries.append(
            SavedBriefSummary(
                brief_id=r["brief_id"],
                client_name=r["client_name"],
                is_confidential=bool(r["is_confidential"]),
                raw_input_text=r["raw_input_text"],
                workload_type=str(spec.get("workload_type") or "pre_training"),
                requested_gpu=str(sizing.get("selected_gpu") or spec.get("requested_gpu") or "B300"),
                gpu_count=int(sizing.get("gpu_count") or 0),
                cluster_power_mw=float(sizing.get("cluster_power_mw") or 0.0),
                residency_country=spec.get("residency_country") or spec.get("target_region"),
                estimated_3yr_value_usd=r["estimated_3yr_value_usd"],
                has_split_plan=r["split_plan_json"] is not None,
                top_match_name=matches[0]["site_name"] if matches else None,
                created_at=r["created_at"],
            ).model_dump()
        )
    return {"briefs": summaries, "count": len(summaries)}


@router.get("/{brief_id}")
def get_saved_brief(brief_id: str) -> dict[str, Any]:
    """Fetch full persisted brief payload for instant map/rail replay."""
    with get_state_conn() as conn:
        row = conn.execute(
            "SELECT * FROM client_briefs WHERE brief_id = ?", (brief_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Brief '{brief_id}' not found.")

    return {
        "brief_id": row["brief_id"],
        "client_name": row["client_name"],
        "is_confidential": bool(row["is_confidential"]),
        "raw_input_text": row["raw_input_text"],
        "parsed_spec": json.loads(row["parsed_spec_json"]),
        "sizing": json.loads(row["sizing_output_json"]),
        "matches": json.loads(row["top_matches_json"]),
        "split_plan": json.loads(row["split_plan_json"]) if row["split_plan_json"] else None,
        "estimated_3yr_value_usd": row["estimated_3yr_value_usd"],
        "created_at": row["created_at"],
    }
