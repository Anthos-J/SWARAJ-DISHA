"""Quote to contract to draft GST invoice.

Rules that hold everywhere:
- Prices are in rupees. Every amount is stored in the smallest unit (paise or cents), so totals add up.
- Clients in India pay in INR. Clients abroad pay in USD at the rate fixed when the quote was saved.
- Nothing here is a tax invoice. Final numbers and e-invoices belong to ESDS's accounts software.
- `rate_card_price` is the only link to the rate card. Without a card, prices can still be typed in.
"""

from __future__ import annotations

import calendar
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend import rate_card
from backend.auth import Principal
from backend.config import IST, get_fx_rate
from backend.db import new_id, utc_now_iso
from backend.engine import HOURS_PER_MONTH, normalize_gpu_label
from backend.schemas import IdText, ShortText

SELLER_PATH = Path(__file__).resolve().parent / "reference" / "seller_profile.json"
DRAFT_NOTICE = "DRAFT. NOT A TAX INVOICE."
MAX_APPROVE_AHEAD_DAYS = 31

GST_STATES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
}  # fmt: skip
GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

Billing = Literal["hourly", "monthly", "one_time"]
Currency = Literal["INR", "USD"]
TaxKind = Literal["cgst_sgst", "igst", "export"]


class SalesError(ValueError):
    """A step that is not allowed now. The message is safe to show."""


class NotFoundError(LookupError):
    pass


# ── What people send ──


def gstin_is_valid(gstin: str) -> bool:
    """Check the 15-character pattern and the check character at the end."""
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", gstin):
        return False
    total = 0
    for i, char in enumerate(gstin[:14]):
        product = GSTIN_CHARS.index(char) * (1 + i % 2)
        total += product // 36 + product % 36
    return gstin[14] == GSTIN_CHARS[-total % 36]


class ClientDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    contact_name: ShortText = ""
    contact_email: str = Field(default="", max_length=200, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    address: str = Field(min_length=1, max_length=400)
    country: str = Field(default="India", min_length=1, max_length=80)
    state_code: Optional[str] = Field(default=None, max_length=2)
    gstin: Optional[str] = Field(default=None, max_length=20)

    @field_validator("state_code", "gstin")
    @classmethod
    def empty_is_none(cls, v: Optional[str]) -> Optional[str]:
        return v.upper() if v else None

    @model_validator(mode="after")
    def tax_details_agree(self) -> ClientDetails:
        if self.country.lower() == "india":
            self.country = "India"
            if self.state_code not in GST_STATES:
                raise ValueError("Choose the client's state. It decides which GST applies.")
            if self.gstin and not gstin_is_valid(self.gstin):
                raise ValueError("This GSTIN is not valid. Check it for a typing mistake.")
            if self.gstin and self.gstin[:2] != self.state_code:
                raise ValueError("The GSTIN belongs to a different state.")
        elif self.state_code or self.gstin:
            raise ValueError("State and GSTIN are only for clients in India.")
        return self

    @property
    def currency(self) -> Currency:
        return "INR" if self.country == "India" else "USD"


class RateCardLine(BaseModel):
    """The server looks up the price, so the caller cannot send a wrong one."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["rate_card"]
    item: str = Field(min_length=1, max_length=100)  # a GPU model or a service name
    quantity: float = Field(gt=0, le=1_000_000)


class TypedLine(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: Literal["typed"]
    description: str = Field(min_length=1, max_length=160)
    unit: str = Field(min_length=1, max_length=60)
    billing: Billing
    quantity: float = Field(gt=0, le=1_000_000)
    unit_price_inr: float = Field(gt=0, le=1_000_000_000)


class QuoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160)
    client: ClientDetails
    term_months: int = Field(ge=1, le=120)
    lines: list[RateCardLine | TypedLine] = Field(min_length=1, max_length=60)
    discount_pct: float = Field(default=0, ge=0, le=50)
    valid_until: date
    notes: str = Field(default="", max_length=2000)
    brief_id: Optional[IdText] = None


class AcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date


class SignatureRequest(BaseModel):
    """A record of a signature made outside this app. This is not an electronic signature."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    signer_name: str = Field(min_length=1, max_length=120)
    signed_on: date
    reference: str = Field(min_length=1, max_length=120)


class InvoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_no: int = Field(ge=1, le=120)


class PaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    paid_on: date
    reference: str = Field(min_length=1, max_length=120)


# ── Money ──


def today() -> date:
    return datetime.now(IST).date()


def seller() -> dict[str, Any]:
    profile: dict[str, Any] = json.loads(SELLER_PATH.read_text(encoding="utf-8"))
    profile.pop("_note", None)
    return profile


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _dec(value: float) -> Decimal:
    return Decimal(str(value))


def tax_kind(client: ClientDetails, seller_state: str) -> TaxKind:
    if client.country != "India":
        return "export"
    return "cgst_sgst" if client.state_code == seller_state else "igst"


def with_tax(subtotal: int, kind: TaxKind, rate_pct: float) -> dict[str, Any]:
    """GST on one invoice. Central and state GST are each half the rate, rounded separately."""
    rate = _dec(rate_pct) / 100
    if kind == "cgst_sgst":
        half = _round(subtotal * rate / 2)
        taxes = [("CGST", rate_pct / 2, half), ("SGST", rate_pct / 2, half)]
    elif kind == "igst":
        taxes = [("IGST", rate_pct, _round(subtotal * rate))]
    else:
        taxes = []
    return {
        "subtotal": subtotal,
        "taxes": [{"name": n, "rate_pct": r, "amount": a} for n, r, a in taxes],
        "total": subtotal + sum(a for _, _, a in taxes),
    }


def price_line(line: dict[str, Any], discount_pct: float, currency: Currency, fx: float) -> dict[str, Any]:
    """Add the amount for one billing period: a month, or once for one-time items."""
    amount = _dec(line["quantity"]) * _dec(line["unit_price_inr"]) * (100 - _dec(discount_pct)) / 100
    if line["billing"] == "hourly":
        amount *= HOURS_PER_MONTH
    if currency == "USD":
        amount /= _dec(fx)
    return {**line, "amount": _round(amount * 100)}


def price_quote(
    client: ClientDetails, lines: list[dict[str, Any]], months: int, discount_pct: float, fx: float
) -> dict[str, Any]:
    """Every total for a quote. The contract total is exactly the sum of its invoices."""
    profile = seller()
    kind = tax_kind(client, profile["state_code"])
    rate = profile["gst_rate_pct"]
    priced = [price_line(line, discount_pct, client.currency, fx) for line in lines]
    monthly = sum(x["amount"] for x in priced if x["billing"] != "one_time")
    one_time = sum(x["amount"] for x in priced if x["billing"] == "one_time")
    first = with_tax(monthly + one_time, kind, rate)
    later = with_tax(monthly, kind, rate)
    # A quote with only one-time items is billed once
    invoices = months if monthly else 1
    return {
        "currency": client.currency,
        "fx_usd_to_inr": fx,
        "tax_kind": kind,
        "lines": priced,
        "monthly": monthly,
        "one_time": one_time,
        "first_invoice": first,
        "later_invoice": later,
        "invoice_count": invoices,
        "contract_subtotal": first["subtotal"] + later["subtotal"] * (invoices - 1),
        "contract_total": first["total"] + later["total"] * (invoices - 1),
    }


# ── The one link to the rate card ──


def rate_card_price(item: str, months: int) -> dict[str, Any]:
    """Today's rate-card price for a GPU or a service, as a quote line without a quantity."""
    card = rate_card.load_active()
    years = rate_card.term_for_months(months)
    if card.is_expired:
        raise SalesError("The rate card has expired. Upload a new one, or type the prices in.")
    if years is None:
        raise SalesError("The rate card starts at 12 months. For a shorter term, type the prices in.")
    label = normalize_gpu_label(item)
    price = card.gpu_rate(label, years)
    if price is not None:
        found: dict[str, Any] = {"description": f"{label} GPU", "unit": "GPU", "billing": "hourly"}
    else:
        service = next((s for s in card.services if s.name == item), None)
        price = service.price(years) if service else None
        if service is None or price is None:
            raise SalesError(f"{item[:60]} has no {years}-year price on the rate card. Type the price in.")
        found = {"description": service.name, "unit": service.unit, "billing": service.billing}
    return {**found, "unit_price_inr": price, "item": item, "source": "rate_card", "is_sample": card.is_sample}


def resolve_lines(req: QuoteInput) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for line in req.lines:
        if isinstance(line, RateCardLine):
            lines.append({**rate_card_price(line.item, req.term_months), "quantity": line.quantity})
        else:
            lines.append({**line.model_dump(), "item": None, "is_sample": False})
    return lines


def preview(req: QuoteInput) -> dict[str, Any]:
    """The full content of a quote, priced now and not saved."""
    lines = resolve_lines(req)
    totals = price_quote(req.client, lines, req.term_months, req.discount_pct, get_fx_rate())
    if totals["contract_subtotal"] <= 0:
        raise SalesError("The total is zero. Check the quantities and prices.")
    return {
        **req.model_dump(mode="json", exclude={"lines"}),
        **totals,
        "is_sample": any(line["is_sample"] for line in lines),
    }


# ── Storage ──


def next_number(conn: sqlite3.Connection, name: str) -> int:
    """Counters live in `id_counters`, which a demo reset keeps, so a number is never reused."""
    row = conn.execute(
        "INSERT INTO id_counters (name, last_value) VALUES (?, 1) "
        "ON CONFLICT(name) DO UPDATE SET last_value = id_counters.last_value + 1 RETURNING last_value",
        (name,),
    ).fetchone()
    return int(row[0])


def fiscal_year(day: date) -> str:
    """Indian financial year, April to March: 24 Dec 2026 is "2627"."""
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def add_months(day: date, months: int) -> date:
    """The same day in a later month, or that month's last day."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def period(start: date, number: int) -> tuple[date, date]:
    return add_months(start, number - 1), add_months(start, number) - timedelta(days=1)


def _one(conn: sqlite3.Connection, table: str, key: str, value: str) -> dict[str, Any]:
    row = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (value,)).fetchone()
    if row is None:
        raise NotFoundError
    data = dict(row)
    data["content"] = json.loads(data.pop("content_json"))
    return data


def get_quote(conn: sqlite3.Connection, quote_id: str) -> dict[str, Any]:
    quote = _one(conn, "sales_quotes", "quote_id", quote_id)
    quote["is_expired"] = (
        quote["status"] in ("draft", "approved") and date.fromisoformat(quote["content"]["valid_until"]) < today()
    )
    return quote


def get_contract(conn: sqlite3.Connection, contract_id: str) -> dict[str, Any]:
    contract = _one(conn, "sales_contracts", "contract_id", contract_id)
    contract["next_period"] = _next_period(conn, contract)
    return contract


def get_invoice(conn: sqlite3.Connection, invoice_id: str) -> dict[str, Any]:
    invoice = _one(conn, "sales_invoices", "invoice_id", invoice_id)
    invoice["is_overdue"] = invoice["status"] == "approved" and date.fromisoformat(invoice["due_date"]) < today()
    return invoice


def _next_period(conn: sqlite3.Connection, contract: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The earliest month without an invoice. A voided draft frees its month again."""
    if contract["status"] != "active":
        return None
    billed = {
        r[0]
        for r in conn.execute(
            "SELECT period_no FROM sales_invoices WHERE contract_id = ? AND status != 'void'",
            (contract["contract_id"],),
        )
    }
    number = next((n for n in range(1, contract["content"]["invoice_count"] + 1) if n not in billed), None)
    if number is None:
        return None
    first, last = invoice_period(contract, number)
    return {"period_no": number, "period_start": first.isoformat(), "period_end": last.isoformat()}


def invoice_period(contract: dict[str, Any], number: int) -> tuple[date, date]:
    return period(date.fromisoformat(contract["start_date"]), number)


def _move(
    conn: sqlite3.Connection, table: str, key: str, value: str, old: str, new: str, **changes: Any
) -> None:
    """Change a status only from the expected one, so two people cannot both do the same step."""
    fields = {"status": new, **changes}
    hit = conn.execute(
        f"UPDATE {table} SET {', '.join(f'{f} = ?' for f in fields)} WHERE {key} = ? AND status = ?",
        (*fields.values(), value, old),
    )
    if hit.rowcount == 0:
        raise SalesError("This has already changed. Reload the page to see its current state.")


def _hand_off(
    conn: sqlite3.Connection, system: Literal["crm", "erp"], event: str, target_id: str, payload: dict[str, Any]
) -> None:
    """Record what a real connection would send. Nothing leaves this computer."""
    conn.execute(
        "INSERT INTO sales_outbox (system, event, target_id, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
        (system, event, target_id, json.dumps(payload), utc_now_iso()),
    )


# ── Quotes ──


def _check_quote(conn: sqlite3.Connection, req: QuoteInput) -> dict[str, Any]:
    if not today() <= req.valid_until <= today() + timedelta(days=180):
        raise SalesError("Valid until must be a date in the next 180 days.")
    if req.brief_id and not conn.execute(
        "SELECT 1 FROM client_briefs WHERE brief_id = ?", (req.brief_id,)
    ).fetchone():
        raise SalesError("The client brief for this quote no longer exists.")
    return preview(req)


def create_quote(conn: sqlite3.Connection, req: QuoteInput, user: Principal) -> str:
    content = _check_quote(conn, req)
    quote_id, now = new_id("QUO"), utc_now_iso()
    year = fiscal_year(today())
    number = f"ESDS-Q-{year}-{next_number(conn, f'quote_{year}'):04d}"
    conn.execute(
        "INSERT INTO sales_quotes (quote_id, number, status, content_json, edited_by_id, edited_by, created_at, "
        "updated_at) VALUES (?, ?, 'draft', ?, ?, ?, ?, ?)",
        (quote_id, number, json.dumps(content), user.user_id, user.name, now, now),
    )
    return quote_id


def update_quote(conn: sqlite3.Connection, quote_id: str, req: QuoteInput, user: Principal) -> None:
    quote = get_quote(conn, quote_id)
    if quote["status"] != "draft":
        raise SalesError("Only a draft can be edited. Reopen the quote first.")
    content = _check_quote(conn, req)
    _move(
        conn, "sales_quotes", "quote_id", quote_id, "draft", "draft",
        content_json=json.dumps(content), edited_by_id=user.user_id, edited_by=user.name, updated_at=utc_now_iso(),
    )  # fmt: skip


def approve_quote(conn: sqlite3.Connection, quote_id: str, user: Principal) -> None:
    """A second person checks the price. The demo has no accounts, so one person can do both there."""
    quote = get_quote(conn, quote_id)
    content = quote["content"]
    if quote["status"] != "draft":
        raise SalesError("Only a draft can be approved.")
    if quote["is_expired"]:
        raise SalesError("This quote has expired. Edit it and choose a new date.")
    if quote["edited_by_id"] == user.user_id and not user.is_demo:
        raise SalesError("Another Ops Admin must approve a quote that you edited.")
    for line in content["lines"]:
        if line["source"] != "rate_card":
            continue
        now = rate_card_price(line["item"], content["term_months"])
        if any(now[k] != line[k] for k in now):
            raise SalesError("The rate card changed after this quote was saved. Edit and save it to use the new prices.")
    _move(
        conn, "sales_quotes", "quote_id", quote_id, "draft", "approved",
        approved_by=user.name, updated_at=utc_now_iso(),
    )  # fmt: skip
    _hand_off(conn, "crm", "quote_approved", quote["number"], _summary(quote["number"], content))


def reopen_quote(conn: sqlite3.Connection, quote_id: str) -> None:
    quote = get_quote(conn, quote_id)
    if quote["status"] not in ("approved", "declined"):
        raise SalesError("Only an approved or declined quote can be reopened.")
    _move(
        conn, "sales_quotes", "quote_id", quote_id, quote["status"], "draft",
        approved_by=None, updated_at=utc_now_iso(),
    )  # fmt: skip


def decline_quote(conn: sqlite3.Connection, quote_id: str) -> None:
    get_quote(conn, quote_id)
    _move(conn, "sales_quotes", "quote_id", quote_id, "approved", "declined", updated_at=utc_now_iso())


def accept_quote(conn: sqlite3.Connection, quote_id: str, start: date) -> str:
    """The client said yes. The contract keeps a copy of the quote, so later price changes cannot touch it."""
    quote = get_quote(conn, quote_id)
    if quote["status"] != "approved":
        raise SalesError("Only an approved quote can be accepted.")
    if quote["is_expired"]:
        raise SalesError("This quote has expired. Reopen it, choose a new date and approve it again.")
    if not today() - timedelta(days=31) <= start <= today() + timedelta(days=366):
        raise SalesError("The start date must be within the last month or the next year.")
    _move(conn, "sales_quotes", "quote_id", quote_id, "approved", "accepted", updated_at=utc_now_iso())
    contract_id = new_id("CON")
    year = fiscal_year(today())
    conn.execute(
        "INSERT INTO sales_contracts (contract_id, number, quote_id, status, content_json, start_date, end_date, "
        "created_at) VALUES (?, ?, ?, 'awaiting_signature', ?, ?, ?, ?)",
        (
            contract_id,
            f"ESDS-C-{year}-{next_number(conn, f'contract_{year}'):04d}",
            quote_id,
            json.dumps({**quote["content"], "quote_number": quote["number"]}),
            start.isoformat(),
            (add_months(start, quote["content"]["term_months"]) - timedelta(days=1)).isoformat(),
            utc_now_iso(),
        ),
    )
    return contract_id


def _summary(number: str, content: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": number,
        "is_sample": content["is_sample"],
        "client": content["client"],
        "currency": content["currency"],
        "term_months": content["term_months"],
        "contract_value_before_tax": content["contract_subtotal"] / 100,
    }


# ── Contracts ──


def sign_contract(conn: sqlite3.Connection, contract_id: str, req: SignatureRequest) -> None:
    contract = get_contract(conn, contract_id)
    if contract["status"] != "awaiting_signature":
        raise SalesError("This contract is not waiting for a signature.")
    if not today() - timedelta(days=366) <= req.signed_on <= today():
        raise SalesError("The signing date must be in the past year, and not in the future.")
    _move(
        conn, "sales_contracts", "contract_id", contract_id, "awaiting_signature", "active",
        signer_name=req.signer_name, signed_on=req.signed_on.isoformat(), signature_reference=req.reference,
    )  # fmt: skip
    _hand_off(
        conn, "crm", "contract_signed", contract["number"],
        {**_summary(contract["number"], contract["content"]), "start_date": contract["start_date"]},
    )  # fmt: skip


def cancel_contract(conn: sqlite3.Connection, contract_id: str) -> None:
    """Stops new invoices and voids drafts. Approved invoices stay: they need a credit note in accounts."""
    contract = get_contract(conn, contract_id)
    if contract["status"] == "cancelled":
        raise SalesError("This contract is already cancelled.")
    _move(conn, "sales_contracts", "contract_id", contract_id, contract["status"], "cancelled")
    conn.execute(
        "UPDATE sales_invoices SET status = 'void' WHERE contract_id = ? AND status = 'draft'", (contract_id,)
    )


# ── Draft invoices ──


def prepare_invoice(conn: sqlite3.Connection, contract_id: str, number: int) -> str:
    contract = get_contract(conn, contract_id)
    if contract["status"] != "active":
        raise SalesError("Invoices start after the contract is signed, and stop if it is cancelled.")
    if contract["next_period"] is None or contract["next_period"]["period_no"] != number:
        raise SalesError("That month already has an invoice. Reload the page to see the next one.")
    content = contract["content"]
    first, last = invoice_period(contract, number)
    totals = content["first_invoice"] if number == 1 else content["later_invoice"]
    invoice = {
        "client": content["client"],
        "currency": content["currency"],
        "fx_usd_to_inr": content["fx_usd_to_inr"],
        "tax_kind": content["tax_kind"],
        "discount_pct": content["discount_pct"],
        "is_sample": content["is_sample"],
        "contract_number": contract["number"],
        "lines": [x for x in content["lines"] if number == 1 or x["billing"] != "one_time"],
        **totals,
    }
    invoice_id, year = new_id("INV"), fiscal_year(first)
    conn.execute(
        "INSERT INTO sales_invoices (invoice_id, number, contract_id, period_no, status, content_json, period_start, "
        "period_end, due_date, created_at) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
        (
            invoice_id,
            f"DRAFT-{year}-{next_number(conn, f'invoice_{year}'):04d}",
            contract_id,
            number,
            json.dumps(invoice),
            first.isoformat(),
            last.isoformat(),
            (first + timedelta(days=seller()["payment_days"])).isoformat(),
            utc_now_iso(),
        ),
    )
    return invoice_id


def approve_invoice(conn: sqlite3.Connection, invoice_id: str, user: Principal) -> None:
    invoice = get_invoice(conn, invoice_id)
    if invoice["status"] != "draft":
        raise SalesError("Only a draft invoice can be approved.")
    if date.fromisoformat(invoice["period_start"]) > today() + timedelta(days=MAX_APPROVE_AHEAD_DAYS):
        raise SalesError("This invoice is for a later month. Approve it within a month of its start.")
    _move(conn, "sales_invoices", "invoice_id", invoice_id, "draft", "approved", approved_by=user.name)
    content = invoice["content"]
    _hand_off(
        conn, "erp", "invoice_approved", invoice["number"],
        {
            "draft_number": invoice["number"],
            "is_sample": content["is_sample"],
            "client": content["client"],
            "contract": content["contract_number"],
            "invoice_date": invoice["period_start"],
            "due_date": invoice["due_date"],
            "sac": seller()["sac"],
            "currency": content["currency"],
            "subtotal": content["subtotal"] / 100,
            "taxes": [{**t, "amount": t["amount"] / 100} for t in content["taxes"]],
            "total": content["total"] / 100,
        },
    )  # fmt: skip


def pay_invoice(conn: sqlite3.Connection, invoice_id: str, req: PaymentRequest) -> None:
    invoice = get_invoice(conn, invoice_id)
    if invoice["status"] != "approved":
        raise SalesError("Only an approved invoice can be marked as paid.")
    if not today() - timedelta(days=366) <= req.paid_on <= today():
        raise SalesError("The payment date must be in the past year, and not in the future.")
    _move(
        conn, "sales_invoices", "invoice_id", invoice_id, "approved", "paid",
        paid_on=req.paid_on.isoformat(), payment_reference=req.reference,
    )  # fmt: skip


def void_invoice(conn: sqlite3.Connection, invoice_id: str) -> None:
    invoice = get_invoice(conn, invoice_id)
    if invoice["status"] != "draft":
        raise SalesError("Only a draft can be voided. After approval, make a credit note in the accounts software.")
    _move(conn, "sales_invoices", "invoice_id", invoice_id, "draft", "void")


# ── Lists ──


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    """Everything the page lists, newest first."""

    def load(table: str, key: str, getter: Any) -> list[dict[str, Any]]:
        ids = conn.execute(f"SELECT {key} FROM {table} ORDER BY rowid DESC LIMIT 200").fetchall()
        return [getter(conn, r[0]) for r in ids]

    outbox = conn.execute("SELECT * FROM sales_outbox ORDER BY outbox_id DESC LIMIT 100").fetchall()
    return {
        "seller": seller(),
        "states": GST_STATES,
        "today": today().isoformat(),
        "quotes": load("sales_quotes", "quote_id", get_quote),
        "contracts": load("sales_contracts", "contract_id", get_contract),
        "invoices": load("sales_invoices", "invoice_id", get_invoice),
        "outbox": [
            {**{k: r[k] for k in r.keys() if k != "payload_json"}, "payload": json.loads(r["payload_json"])}
            for r in outbox
        ],
    }
