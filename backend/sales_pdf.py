"""Quote, contract summary and draft invoice as PDF. Amounts come from `sales`; nothing is recalculated."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, SimpleDocTemplate, Spacer, Table, TableStyle

from backend.engine import HOURS_PER_MONTH
from backend.pdf_exporter import (
    BODY,
    CELL,
    CELL_BOLD,
    CELL_RIGHT,
    CONTENT_WIDTH,
    EYEBROW,
    H2,
    HEAD,
    HEAD_RIGHT,
    MARGIN,
    SAMPLE,
    SMALL,
    STAMP,
    STAMP_RED,
    TITLE,
    _canvas,
    _p,
    _register_fonts,
    _table,
)
from backend.rate_card import format_inr
from backend.sales import DRAFT_NOTICE, GST_STATES, seller

BILLING_LABELS = {"hourly": f"hour, {HOURS_PER_MONTH} hours a month", "monthly": "month", "one_time": "once"}
TAX_NOTES = {
    "cgst_sgst": "Same state as ESDS, so central and state GST apply.",
    "igst": "Different state from ESDS, so integrated GST applies.",
    "export": "Client outside India: shown without GST, as an export. ESDS finance must confirm this.",
}


def _money(minor: int, currency: str) -> str:
    return format_inr(minor / 100) if currency == "INR" else f"${minor / 100:,.2f}"


def _day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y")


def _stamp(text: str) -> Table:
    box = Table([[_p(text, STAMP)]], colWidths=[CONTENT_WIDTH])
    box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), STAMP_RED),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.white),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return box


def _parties(client: dict[str, Any]) -> Table:
    me = seller()
    ours = [me["legal_name"], me["address"], f"GSTIN: {me['gstin'] or 'to be added by ESDS'}"]
    theirs = [client["name"], client["address"], client["country"]]
    if client["state_code"]:
        theirs[-1] = f"{GST_STATES[client['state_code']]} ({client['state_code']}), India"
        theirs.append(f"GSTIN: {client['gstin'] or 'not given'}")
    if client["contact_name"] or client["contact_email"]:
        theirs.append(" · ".join(x for x in (client["contact_name"], client["contact_email"]) if x))

    def cell(title: str, rows: list[str]) -> list[Any]:
        return [_p(title, HEAD), _p(rows[0], CELL_BOLD), *[_p(r) for r in rows[1:]]]

    return Table(
        [[cell("From", ours), cell("To", theirs)]],
        colWidths=[CONTENT_WIDTH / 2] * 2,
        style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)],
    )


def _lines(content: dict[str, Any], amount_heading: str) -> Table:
    currency, fx = content["currency"], content["fx_usd_to_inr"]
    rows = [[_p("Item", HEAD), _p("Quantity", HEAD_RIGHT), _p("Unit price", HEAD_RIGHT), _p(amount_heading, HEAD_RIGHT)]]
    for line in content["lines"]:
        item = [_p(line["description"], CELL_BOLD), _p(f"Per {line['unit']}, per {BILLING_LABELS[line['billing']]}"
                if line["billing"] != "one_time" else f"Per {line['unit']}, one-time", SMALL)]  # fmt: skip
        if line["is_sample"]:
            item.append(_p("SAMPLE PRICE", SAMPLE))
        unit = line["unit_price_inr"]
        rows.append(
            [
                item,
                _p(f"{line['quantity']:,g}", CELL_RIGHT),
                _p(format_inr(unit) if currency == "INR" else f"${unit / fx:,.4f}", CELL_RIGHT),
                _p(_money(line["amount"], currency), CELL_RIGHT),
            ]
        )
    return _table(rows, [CONTENT_WIDTH * x for x in (0.49, 0.12, 0.17, 0.22)])


def _facts(rows: list[tuple[str, str]]) -> Table:
    body = [[_p(a, CELL_BOLD), _p(b, CELL)] for a, b in rows]
    return _table([[_p("Detail", HEAD), _p("Value", HEAD)], *body], [CONTENT_WIDTH * 0.35, CONTENT_WIDTH * 0.65])


def _sum_rows(rows: list[tuple[str, str]]) -> Table:
    body = [[_p(a, CELL_BOLD if i == len(rows) - 1 else CELL), _p(b, CELL_RIGHT)] for i, (a, b) in enumerate(rows)]
    return _table([[_p("Total", HEAD), _p("", HEAD)], *body], [CONTENT_WIDTH * 0.7, CONTENT_WIDTH * 0.3])


def _invoice_sums(invoice: dict[str, Any], currency: str) -> list[tuple[str, str]]:
    return [
        ("Before tax", _money(invoice["subtotal"], currency)),
        *[(f"{t['name']} at {t['rate_pct']:g}%", _money(t["amount"], currency)) for t in invoice["taxes"]],
        ("Total", _money(invoice["total"], currency)),
    ]


def _notes(content: dict[str, Any]) -> list[str]:
    notes = [TAX_NOTES[content["tax_kind"]]]
    if content["discount_pct"]:
        notes.append(f"Amounts include a {content['discount_pct']:g}% discount on the unit prices.")
    if content["currency"] == "USD":
        notes.append(f"Prices are set in rupees and fixed at ₹{content['fx_usd_to_inr']:g} per USD for the whole contract.")
    return notes


def _build(title: str, flow: list[Any], is_sample: bool) -> bytes:
    buf = io.BytesIO()
    SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=MARGIN - 6,
        rightMargin=MARGIN - 6,
        topMargin=13 * mm,
        bottomMargin=17 * mm,
        title=title,
        author="ESDS Software Solution",
        creator="SWARAJ DISHA",
    ).build(flow, canvasmaker=_canvas(False, is_sample))
    return buf.getvalue()


def quote_pdf(quote: dict[str, Any]) -> bytes:
    _register_fonts()
    c, currency = quote["content"], quote["content"]["currency"]
    months = c["term_months"]
    flow: list[Any] = [_p("QUOTE", EYEBROW), _p(c["title"], TITLE), Spacer(1, 4)]
    if quote["status"] == "draft":
        flow += [_stamp("DRAFT. NOT YET APPROVED BY ESDS."), Spacer(1, 6)]
    sums = [("Each month, before tax", _money(c["monthly"], currency))] if c["monthly"] else []
    if c["one_time"]:
        sums.append(("One-time, before tax", _money(c["one_time"], currency)))
    sums += [
        (f"{months}-month contract, before tax", _money(c["contract_subtotal"], currency)),
        (f"{months}-month contract, {'no GST' if c['tax_kind'] == 'export' else 'with GST'}", _money(c["contract_total"], currency)),
    ]
    flow += [
        _p(f"{quote['number']} · valid until {_day(c['valid_until'])} · {months}-month term", BODY),
        Spacer(1, 8),
        _parties(c["client"]),
        _p("Prices", H2),
        _lines(c, "Amount"),
        Spacer(1, 3),
        _p("Amount is for one month, or once for one-time items.", SMALL),
        Spacer(1, 8),
        KeepTogether([_sum_rows(sums), Spacer(1, 4), *[_p(n, SMALL) for n in _notes(c)]]),
    ]
    if c["notes"]:
        flow += [_p("Notes", H2), *[_p(line, BODY) for line in c["notes"].splitlines() if line.strip()]]
    return _build(f"Quote {quote['number']}", flow, c["is_sample"])


def contract_pdf(contract: dict[str, Any]) -> bytes:
    _register_fonts()
    c, currency = contract["content"], contract["content"]["currency"]
    signed = (
        f"{contract['signer_name']}, {_day(contract['signed_on'])}, reference {contract['signature_reference']}"
        if contract["signed_on"]
        else "Not signed yet"
    )
    flow: list[Any] = [
        _p("CONTRACT SUMMARY", EYEBROW),
        _p(c["title"], TITLE),
        Spacer(1, 4),
        _stamp("SUMMARY ONLY. NOT THE LEGAL CONTRACT."),
        Spacer(1, 8),
        _parties(c["client"]),
        _p("Agreement", H2),
        _facts(
            [
                ("Contract number", contract["number"]),
                ("From quote", c["quote_number"]),
                ("Status", "Cancelled" if contract["status"] == "cancelled" else contract["status"].replace("_", " ").capitalize()),
                ("Runs", f"{_day(contract['start_date'])} to {_day(contract['end_date'])}, {c['term_months']} months"),
                ("Billing", f"{c['invoice_count']} invoice{'s' if c['invoice_count'] > 1 else ''}, in advance, due in {seller()['payment_days']} days"),
                ("Signature recorded", signed),
            ]
        ),
        _p("Prices", H2),
        _lines(c, "Amount"),
        Spacer(1, 8),
        KeepTogether(
            [
                _sum_rows(
                    [
                        ("Whole contract, before tax", _money(c["contract_subtotal"], currency)),
                        ("Whole contract", _money(c["contract_total"], currency)),
                    ]
                ),
                Spacer(1, 4),
                *[_p(n, SMALL) for n in _notes(c)],
                _p("The legal terms must come from ESDS. This page only repeats what was agreed in the quote.", SMALL),
            ]
        ),
    ]
    return _build(f"Contract summary {contract['number']}", flow, c["is_sample"])


def invoice_pdf(invoice: dict[str, Any]) -> bytes:
    _register_fonts()
    c = invoice["content"]
    stamp = "VOID. " + DRAFT_NOTICE if invoice["status"] == "void" else DRAFT_NOTICE
    client = c["client"]
    place = f"{GST_STATES[client['state_code']]} ({client['state_code']})" if client["state_code"] else client["country"]
    flow: list[Any] = [
        _p("DRAFT INVOICE", EYEBROW),
        _p(invoice["number"], TITLE),
        Spacer(1, 4),
        _stamp(stamp),
        Spacer(1, 8),
        _parties(client),
        _p("Details", H2),
        _facts(
            [
                ("Contract", c["contract_number"]),
                ("Invoice date", _day(invoice["period_start"])),
                ("For", f"{_day(invoice['period_start'])} to {_day(invoice['period_end'])} (month {invoice['period_no']})"),
                ("Due", _day(invoice["due_date"])),
                ("Place of supply", place),
                ("Service code (SAC)", seller()["sac"]),
            ]
        ),
        _p("Charges", H2),
        _lines(c, "Amount"),
        Spacer(1, 8),
        KeepTogether(
            [
                _sum_rows(_invoice_sums(c, c["currency"])),
                Spacer(1, 4),
                *[_p(n, SMALL) for n in _notes(c)],
                _p("ESDS's accounts software issues the real invoice, with its own number. Tax treatment needs approval by ESDS finance.", SMALL),
            ]
        ),
    ]
    return _build(f"Draft invoice {invoice['number']}", flow, c["is_sample"])
