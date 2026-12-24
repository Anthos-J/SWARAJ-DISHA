"""Files that ESDS shares with a signed-in client. Each is a fixed copy, always the client-safe version."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from backend import audit, sales, sales_pdf
from backend.auth import CLIENT_VIEWER, Principal, current_user
from backend.db import get_state_conn, new_id, utc_now_iso
from backend.exporter import InvalidShortlistError, generate_boq_workbook
from backend.pdf_exporter import generate_proposal_pdf
from backend.schemas import ClientDocumentShare

router = APIRouter(prefix="/api/client-documents", tags=["client documents"])

LIST_FIELDS = "d.document_id, d.title, d.filename, d.created_at"


@router.get("")
def list_documents(user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Staff see every shared file and who has it. A client sees only their own active files."""
    with get_state_conn() as conn:
        if user.is_staff:
            rows = conn.execute(
                f"SELECT {LIST_FIELDS}, d.user_id, d.revoked_at, d.shared_by, u.name AS shared_with "
                "FROM client_documents d JOIN app_users u ON u.user_id = d.user_id ORDER BY d.created_at DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {LIST_FIELDS} FROM client_documents d "
                "WHERE d.user_id = ? AND d.revoked_at IS NULL ORDER BY d.created_at DESC",
                (user.user_id,),
            ).fetchall()
    return {"documents": [dict(r) for r in rows]}


@router.get("/recipients")
def list_recipients() -> dict[str, Any]:
    """Clients who have signed in at least once, so a file can be shared with them."""
    with get_state_conn() as conn:
        rows = conn.execute(
            "SELECT user_id, name, email, roles FROM app_users WHERE is_disabled = 0 ORDER BY name"
        ).fetchall()
    return {
        "recipients": [
            {k: r[k] for k in ("user_id", "name", "email")}
            for r in rows
            if CLIENT_VIEWER in r["roles"].split(",")
        ]
    }


def _shareable_quote(quote_id: str) -> tuple[bytes, str]:
    """A client may see only an approved quote, and never one with made-up prices."""
    try:
        with get_state_conn() as conn:
            quote = sales.get_quote(conn, quote_id)
    except sales.NotFoundError as exc:
        raise HTTPException(status_code=404, detail="This quote does not exist.") from exc
    if quote["status"] not in ("approved", "accepted") or quote["is_expired"]:
        raise HTTPException(status_code=409, detail="Only an approved quote that is still valid can be shared.")
    if quote["content"]["is_sample"]:
        raise HTTPException(status_code=409, detail="This quote has SAMPLE prices, so it cannot go to a client.")
    return sales_pdf.quote_pdf(quote), f"{quote['number']}.pdf"


@router.post("")
def share_document(req: ClientDocumentShare, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Build the client-safe file on the server and share that exact copy with one client."""
    with get_state_conn() as conn:
        client = conn.execute(
            "SELECT roles FROM app_users WHERE user_id = ? AND is_disabled = 0", (req.user_id,)
        ).fetchone()
    if client is None or CLIENT_VIEWER not in client["roles"].split(","):
        raise HTTPException(status_code=400, detail="Choose a client who has signed in.")

    try:
        # Whatever the caller sent, a client never gets the margin, partner names or sample prices
        if req.proposal is not None:
            content = generate_proposal_pdf(
                req.proposal.model_copy(
                    update={
                        "include_internal_margin": False,
                        "reveal_partner_names": False,
                        "hide_sample_prices": True,
                    }
                )
            )
            media_type, filename = "application/pdf", "ESDS_AI_Factory_Proposal.pdf"
        elif req.quote_id is not None:
            content, filename = _shareable_quote(req.quote_id)
            media_type = "application/pdf"
        else:
            assert req.boq is not None  # ClientDocumentShare requires exactly one
            content = generate_boq_workbook(
                req.boq.model_copy(
                    update={
                        "include_internal_sheet": False,
                        "reveal_partner_names": False,
                        "hide_sample_prices": True,
                    }
                )
            )
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            filename = "ESDS_AI_Factory_BoQ.xlsx"
    except InvalidShortlistError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    document_id = new_id("DOC")
    now = utc_now_iso()
    with get_state_conn() as conn:
        conn.execute(
            "INSERT INTO client_documents (document_id, user_id, title, filename, media_type, content, "
            "shared_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (document_id, req.user_id, req.title, filename, media_type, content, user.name, now),
        )
        audit.record(conn, user, "share_document", "client_document", document_id, shared_with=req.user_id)
    return {"document_id": document_id, "title": req.title, "filename": filename, "created_at": now}


@router.get("/{document_id}/download")
def download_document(document_id: str, user: Principal = Depends(current_user)) -> Response:
    with get_state_conn() as conn:
        row = conn.execute(
            "SELECT * FROM client_documents WHERE document_id = ?", (document_id,)
        ).fetchone()
        # The same answer for "not yours" and "does not exist", so IDs cannot be guessed
        if row is None or (not user.is_staff and (row["user_id"] != user.user_id or row["revoked_at"])):
            raise HTTPException(status_code=404, detail="This file is not available.")
        audit.record(conn, user, "download_document", "client_document", document_id)
    return Response(
        content=row["content"],
        media_type=row["media_type"],
        headers={
            "Content-Disposition": f'attachment; filename="{row["filename"]}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/{document_id}/revoke")
def revoke_document(document_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Stop sharing. Copies the client already downloaded stay with them."""
    with get_state_conn() as conn:
        hit = conn.execute(
            "UPDATE client_documents SET revoked_at = ? WHERE document_id = ? AND revoked_at IS NULL",
            (utc_now_iso(), document_id),
        )
        if hit.rowcount == 0:
            raise HTTPException(status_code=404, detail="No active shared file has this ID.")
        audit.record(conn, user, "revoke_document", "client_document", document_id)
    return {"document_id": document_id, "status": "revoked"}
