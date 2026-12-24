"""Sales and billing: quotes, contracts and draft invoices. The rules live in `backend.sales`."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from backend import audit, sales, sales_pdf
from backend.auth import Principal, current_user
from backend.db import get_state_conn

router = APIRouter(prefix="/api/sales", tags=["sales"])


@contextmanager
def _work() -> Iterator[sqlite3.Connection]:
    """One transaction: the change, its hand-off record and its audit entry succeed or fail together."""
    try:
        with get_state_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    except sales.NotFoundError as exc:
        raise HTTPException(status_code=404, detail="This record does not exist.") from exc
    except sales.SalesError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _pdf(content: bytes, name: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"', "Cache-Control": "no-store"},
    )


@router.get("/overview")
def get_overview() -> dict[str, Any]:
    with get_state_conn() as conn:
        return sales.overview(conn)


@router.post("/quotes/preview")
def preview_quote(req: sales.QuoteInput) -> dict[str, Any]:
    """Price a quote without saving it, so the form always shows the server's own totals."""
    try:
        return sales.preview(req)
    except sales.SalesError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/quotes")
def create_quote(req: sales.QuoteInput, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        quote_id = sales.create_quote(conn, req, user)
        audit.record(conn, user, "create_quote", "quote", quote_id)
        return sales.get_quote(conn, quote_id)


@router.put("/quotes/{quote_id}")
def update_quote(quote_id: str, req: sales.QuoteInput, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.update_quote(conn, quote_id, req, user)
        audit.record(conn, user, "edit_quote", "quote", quote_id)
        return sales.get_quote(conn, quote_id)


@router.post("/quotes/{quote_id}/approve")
def approve_quote(quote_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.approve_quote(conn, quote_id, user)
        audit.record(conn, user, "approve_quote", "quote", quote_id)
        return sales.get_quote(conn, quote_id)


@router.post("/quotes/{quote_id}/reopen")
def reopen_quote(quote_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.reopen_quote(conn, quote_id)
        audit.record(conn, user, "reopen_quote", "quote", quote_id)
        return sales.get_quote(conn, quote_id)


@router.post("/quotes/{quote_id}/decline")
def decline_quote(quote_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.decline_quote(conn, quote_id)
        audit.record(conn, user, "decline_quote", "quote", quote_id)
        return sales.get_quote(conn, quote_id)


@router.post("/quotes/{quote_id}/accept")
def accept_quote(
    quote_id: str, req: sales.AcceptRequest, user: Principal = Depends(current_user)
) -> dict[str, Any]:
    """The client accepted. This creates the contract from the quote, with nothing typed again."""
    with _work() as conn:
        contract_id = sales.accept_quote(conn, quote_id, req.start_date)
        audit.record(conn, user, "accept_quote", "quote", quote_id, contract_id=contract_id)
        return sales.get_contract(conn, contract_id)


@router.get("/quotes/{quote_id}/pdf")
def download_quote(quote_id: str, user: Principal = Depends(current_user)) -> Response:
    with _work() as conn:
        quote = sales.get_quote(conn, quote_id)
        audit.record(conn, user, "export_quote", "quote", quote_id)
    return _pdf(sales_pdf.quote_pdf(quote), quote["number"])


@router.post("/contracts/{contract_id}/sign")
def sign_contract(
    contract_id: str, req: sales.SignatureRequest, user: Principal = Depends(current_user)
) -> dict[str, Any]:
    """Record a signature made outside this app. It does not sign anything itself."""
    with _work() as conn:
        sales.sign_contract(conn, contract_id, req)
        audit.record(conn, user, "record_signature", "contract", contract_id)
        return sales.get_contract(conn, contract_id)


@router.post("/contracts/{contract_id}/cancel")
def cancel_contract(contract_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.cancel_contract(conn, contract_id)
        audit.record(conn, user, "cancel_contract", "contract", contract_id)
        return sales.get_contract(conn, contract_id)


@router.get("/contracts/{contract_id}/pdf")
def download_contract(contract_id: str, user: Principal = Depends(current_user)) -> Response:
    with _work() as conn:
        contract = sales.get_contract(conn, contract_id)
        audit.record(conn, user, "export_contract", "contract", contract_id)
    return _pdf(sales_pdf.contract_pdf(contract), contract["number"])


@router.post("/contracts/{contract_id}/invoices")
def prepare_invoice(
    contract_id: str, req: sales.InvoiceRequest, user: Principal = Depends(current_user)
) -> dict[str, Any]:
    """Prepare the next month's draft. Sending the month stops a double click from making two."""
    with _work() as conn:
        invoice_id = sales.prepare_invoice(conn, contract_id, req.period_no)
        audit.record(conn, user, "prepare_invoice", "invoice", invoice_id, contract_id=contract_id)
        return sales.get_invoice(conn, invoice_id)


@router.post("/invoices/{invoice_id}/approve")
def approve_invoice(invoice_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.approve_invoice(conn, invoice_id, user)
        audit.record(conn, user, "approve_invoice", "invoice", invoice_id)
        return sales.get_invoice(conn, invoice_id)


@router.post("/invoices/{invoice_id}/paid")
def pay_invoice(
    invoice_id: str, req: sales.PaymentRequest, user: Principal = Depends(current_user)
) -> dict[str, Any]:
    with _work() as conn:
        sales.pay_invoice(conn, invoice_id, req)
        audit.record(conn, user, "record_payment", "invoice", invoice_id)
        return sales.get_invoice(conn, invoice_id)


@router.post("/invoices/{invoice_id}/void")
def void_invoice(invoice_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        sales.void_invoice(conn, invoice_id)
        audit.record(conn, user, "void_invoice", "invoice", invoice_id)
        return sales.get_invoice(conn, invoice_id)


@router.get("/invoices/{invoice_id}/pdf")
def download_invoice(invoice_id: str, user: Principal = Depends(current_user)) -> Response:
    with _work() as conn:
        invoice = sales.get_invoice(conn, invoice_id)
        audit.record(conn, user, "export_invoice", "invoice", invoice_id)
    return _pdf(sales_pdf.invoice_pdf(invoice), invoice["number"])
