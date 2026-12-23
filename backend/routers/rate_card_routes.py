"""ESDS rate card: see it, price a need with it, download it as Excel and replace it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from backend import audit, rate_card, rate_card_excel
from backend.auth import Principal, current_user
from backend.config import get_fx_rate
from backend.db import get_state_conn
from backend.engine import RateCardLineError, estimate_from_rate_card
from backend.schemas import RateCardEstimate, RateCardEstimateRequest, RateCardUploadResult

router = APIRouter(prefix="/api/rate-card", tags=["rate card"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("")
def get_rate_card() -> dict[str, Any]:
    card = rate_card.load_active()
    return {**card.model_dump(mode="json"), "is_expired": card.is_expired, "fx_usd_to_inr": get_fx_rate()}


@router.post("/estimate", response_model=RateCardEstimate)
def estimate(req: RateCardEstimateRequest) -> RateCardEstimate:
    """Price GPUs and services for one term, with other companies' public prices beside it."""
    try:
        return estimate_from_rate_card(req)
    except RateCardLineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/template")
def download_template(user: Principal = Depends(current_user)) -> Response:
    """The active card as Excel. Fill in prices and upload the same file."""
    card = rate_card.load_active()
    content = rate_card_excel.build_workbook(card)
    audit.record_now(user, "export_rate_card", "rate_card", card.card_id, is_sample=card.is_sample)
    name = "ESDS_Rate_Card_SAMPLE.xlsx" if card.is_sample else "ESDS_Rate_Card.xlsx"
    return Response(
        content=content,
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


@router.post("/upload", response_model=RateCardUploadResult)
def upload(
    file: UploadFile = File(...),
    confirm: bool = Form(default=False),
    user: Principal = Depends(current_user),
) -> RateCardUploadResult:
    """Check a filled-in template. It replaces the active card only when `confirm` is true."""
    try:
        # Read one byte past the limit, so an oversized upload is never held in memory whole
        card, problems = rate_card_excel.parse_workbook(file.file.read(rate_card_excel.MAX_FILE_BYTES + 1))
    except rate_card_excel.RateCardFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if card is None:
        return RateCardUploadResult(applied=False, problems=problems)

    same = [] if card.is_sample else rate_card.prices_same_as_sample(card)
    if same:
        # Marking the card REAL removes every SAMPLE label, so no made-up row may remain
        return RateCardUploadResult(
            applied=False,
            problems=[
                f"{label}: still has the made-up sample prices. Enter ESDS prices or delete the row." for label in same
            ],
        )
    if confirm:
        with get_state_conn() as conn:
            card_id = rate_card.save(conn, card, user.name)
            audit.record(
                conn,
                user,
                "replace_rate_card",
                "rate_card",
                card_id,
                is_sample=card.is_sample,
                gpus=len(card.gpus),
                services=len(card.services),
            )
    return RateCardUploadResult(
        applied=confirm,
        name=card.name,
        is_sample=card.is_sample,
        gpu_count=len(card.gpus),
        service_count=len(card.services),
    )
