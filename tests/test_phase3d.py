"""Phase 3D: quote to contract to draft GST invoice."""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from backend import db, rate_card, sales
from tests.test_phase3a import Person, idp, me, person  # noqa: F401 - pytest fixtures

API = "/api/sales"
GSTIN_MH = "27AAPFU0939F1ZV"
MH = {"name": "Sample Client", "address": "Pune", "country": "India", "state_code": "27", "gstin": GSTIN_MH}
KA = {**MH, "state_code": "29", "gstin": None}
US = {"name": "Sample Abroad", "address": "Austin", "country": "United States"}
GPU = {"source": "rate_card", "item": "B300", "quantity": 64}
SETUP = {"source": "rate_card", "item": "Migration and setup", "quantity": 1}
TYPED = {
    "source": "typed", "description": "Support", "unit": "engineer", "billing": "monthly",
    "quantity": 2, "unit_price_inr": 100000.5,
}  # fmt: skip


def body(**changes: Any) -> dict[str, Any]:
    return {
        "title": "64 GPU cluster",
        "client": MH,
        "term_months": 36,
        "lines": [GPU, SETUP],
        "valid_until": (sales.today() + timedelta(days=30)).isoformat(),
        **changes,
    }


def ok(r: Any) -> dict[str, Any]:
    assert r.status_code == 200, r.text
    result: dict[str, Any] = r.json()
    return result


def make(app: TestClient, **changes: Any) -> str:
    return str(ok(app.post(f"{API}/quotes", json=body(**changes)))["quote_id"])


def contract(app: TestClient, start: date | None = None, **changes: Any) -> dict[str, Any]:
    """A signed contract, made the way staff make one."""
    q = make(app, **changes)
    ok(app.post(f"{API}/quotes/{q}/approve"))
    start = start or sales.today()
    c = ok(app.post(f"{API}/quotes/{q}/accept", json={"start_date": start.isoformat()}))
    return ok(app.post(f"{API}/contracts/{c['contract_id']}/sign", json=signature()))


def signature(**changes: Any) -> dict[str, Any]:
    return {"signer_name": "A. Sample", "signed_on": sales.today().isoformat(), "reference": "PAPER-1", **changes}


def invoice(client: TestClient, c: dict[str, Any], number: int) -> Any:
    return client.post(f"{API}/contracts/{c['contract_id']}/invoices", json={"period_no": number})


def refused(r: Any, text: str, status: int = 409) -> None:
    assert r.status_code == status and text in r.text, r.text


# ── Money and tax ──


def test_totals_for_a_client_in_the_same_state(test_client: TestClient) -> None:
    q = ok(test_client.post(f"{API}/quotes/preview", json=body()))
    monthly, once = 64 * 480 * 730 * 100, 1_200_000 * 100
    assert (q["monthly"], q["one_time"], q["currency"], q["tax_kind"]) == (monthly, once, "INR", "cgst_sgst")
    first = q["first_invoice"]
    assert [(t["name"], t["rate_pct"]) for t in first["taxes"]] == [("CGST", 9), ("SGST", 9)]
    assert first["total"] == (monthly + once) * 118 // 100
    assert q["contract_subtotal"] == monthly * 36 + once and q["is_sample"] is True


def test_other_state_and_abroad(test_client: TestClient) -> None:
    other = ok(test_client.post(f"{API}/quotes/preview", json=body(client=KA)))
    assert [(t["name"], t["rate_pct"]) for t in other["later_invoice"]["taxes"]] == [("IGST", 18)]
    abroad = ok(test_client.post(f"{API}/quotes/preview", json=body(client=US)))
    assert abroad["currency"] == "USD" and abroad["later_invoice"]["taxes"] == []
    assert abroad["monthly"] == round(64 * 480 * 730 / 85 * 100)


@pytest.mark.parametrize("client", [MH, KA, US])
@pytest.mark.parametrize("discount", [0, 7.35])
def test_contract_total_is_the_sum_of_its_invoices(test_client: TestClient, client: dict, discount: float) -> None:
    odd = {**TYPED, "quantity": 0.333, "unit_price_inr": 99.99}
    c = contract(test_client, client=client, discount_pct=discount, term_months=13, lines=[GPU, SETUP, TYPED, odd])
    totals = []
    for n in range(1, 14):
        inv = ok(invoice(test_client, c, n))["content"]
        assert inv["subtotal"] == sum(x["amount"] for x in inv["lines"])
        assert inv["total"] == inv["subtotal"] + sum(t["amount"] for t in inv["taxes"])
        totals.append(inv["total"])
    assert sum(totals) == c["content"]["contract_total"]
    refused(invoice(test_client, c, 14), "already has an invoice")


def test_paise_round_half_up() -> None:
    line = {"quantity": 1, "unit_price_inr": 0.125, "billing": "monthly"}
    assert sales.price_line(line, 0, "INR", 85)["amount"] == 13
    assert sales.with_tax(50, "cgst_sgst", 18)["taxes"][0]["amount"] == 5  # 4.5 paise
    assert sales.with_tax(50, "igst", 18)["total"] == 59


def test_zero_total_is_refused(test_client: TestClient) -> None:
    tiny = {**TYPED, "quantity": 0.0001, "unit_price_inr": 0.01}
    refused(test_client.post(f"{API}/quotes/preview", json=body(lines=[tiny])), "total is zero")


# ── Client details ──


@pytest.mark.parametrize(
    ("gstin", "valid"),
    [(GSTIN_MH, True), ("27AAPFU0939F1ZW", False), ("27AAPFU0939F1Z", False), ("AAAAPFU0939F1ZV", False), ("", False)],
)
def test_gstin_check(gstin: str, valid: bool) -> None:
    assert sales.gstin_is_valid(gstin) is valid


@pytest.mark.parametrize(
    ("client", "text"),
    [
        ({**MH, "state_code": None}, "Choose the client's state"),
        ({**MH, "state_code": "99"}, "Choose the client's state"),
        ({**MH, "gstin": "27AAPFU0939F1ZW"}, "not valid"),
        ({**MH, "state_code": "29"}, "different state"),
        ({**US, "state_code": "27"}, "only for clients in India"),
        ({**MH, "contact_email": "nope"}, "contact_email"),
        ({**MH, "name": "  "}, "name"),
    ],
)
def test_bad_client_details(test_client: TestClient, client: dict[str, Any], text: str) -> None:
    refused(test_client.post(f"{API}/quotes", json=body(client=client)), text, 422)


# ── Prices ──


def test_caller_cannot_set_a_rate_card_price(test_client: TestClient) -> None:
    line = {**GPU, "unit_price_inr": 1}
    assert test_client.post(f"{API}/quotes", json=body(lines=[line])).status_code == 422


def test_rate_card_limits_are_explained(test_client: TestClient) -> None:
    refused(test_client.post(f"{API}/quotes", json=body(term_months=6)), "starts at 12 months")
    refused(test_client.post(f"{API}/quotes", json=body(lines=[{**GPU, "item": "L4"}])), "no 3-year price")
    assert make(test_client, term_months=6, lines=[TYPED])


def test_typed_quote_needs_no_rate_card(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The rate card can be removed later without breaking sales."""

    def gone() -> None:
        raise AssertionError("the rate card was used")

    monkeypatch.setattr(rate_card, "load_active", gone)
    c = contract(test_client, lines=[TYPED])
    assert ok(invoice(test_client, c, 1))["content"]["is_sample"] is False


def test_changed_rate_card_blocks_approval(test_client: TestClient) -> None:
    q = make(test_client)
    card = rate_card.load_sample()
    card.gpus[1].inr_3yr = 999
    with db.get_state_conn() as conn:
        rate_card.save(conn, card, "Test")
    refused(test_client.post(f"{API}/quotes/{q}/approve"), "rate card changed")
    ok(test_client.put(f"{API}/quotes/{q}", json=body()))
    assert ok(test_client.post(f"{API}/quotes/{q}/approve"))["content"]["lines"][0]["unit_price_inr"] == 999


# ── Steps ──


def test_whole_deal(test_client: TestClient) -> None:
    c = contract(test_client)
    assert c["status"] == "active" and c["next_period"]["period_no"] == 1
    inv = ok(invoice(test_client, c, 1))
    assert inv["due_date"] == (sales.today() + timedelta(days=30)).isoformat() and len(inv["number"]) <= 16
    refused(invoice(test_client, c, 1), "already has an invoice")
    second = ok(invoice(test_client, c, 2))
    assert [x["description"] for x in second["content"]["lines"]] == ["B300 GPU"]  # setup is billed once
    pay = {"paid_on": sales.today().isoformat(), "reference": "UTR1"}
    refused(test_client.post(f"{API}/invoices/{inv['invoice_id']}/paid", json=pay), "approved invoice")
    ok(test_client.post(f"{API}/invoices/{inv['invoice_id']}/approve"))
    refused(test_client.post(f"{API}/invoices/{inv['invoice_id']}/void"), "credit note")
    assert ok(test_client.post(f"{API}/invoices/{inv['invoice_id']}/paid", json=pay))["status"] == "paid"
    out = ok(test_client.get(f"{API}/overview"))["outbox"]
    assert [(o["system"], o["event"]) for o in out[::-1]] == [
        ("crm", "quote_approved"), ("crm", "contract_signed"), ("erp", "invoice_approved"),
    ]  # fmt: skip
    assert out[0]["payload"]["total"] == inv["content"]["total"] / 100 and out[0]["payload"]["is_sample"] is True


def test_steps_out_of_order_are_refused(test_client: TestClient) -> None:
    q = make(test_client)
    start = {"start_date": sales.today().isoformat()}
    refused(test_client.post(f"{API}/quotes/{q}/accept", json=start), "Only an approved")
    ok(test_client.post(f"{API}/quotes/{q}/approve"))
    refused(test_client.post(f"{API}/quotes/{q}/approve"), "Only a draft")
    refused(test_client.put(f"{API}/quotes/{q}", json=body()), "Reopen")
    c = ok(test_client.post(f"{API}/quotes/{q}/accept", json=start))
    refused(test_client.post(f"{API}/quotes/{q}/accept", json=start), "Only an approved")
    refused(test_client.post(f"{API}/quotes/{q}/reopen"), "approved or declined")
    refused(invoice(test_client, c, 1), "after the contract is signed")
    ok(test_client.post(f"{API}/contracts/{c['contract_id']}/sign", json=signature()))
    refused(test_client.post(f"{API}/contracts/{c['contract_id']}/sign", json=signature()), "not waiting")


def test_decline_and_reopen(test_client: TestClient) -> None:
    q = make(test_client)
    ok(test_client.post(f"{API}/quotes/{q}/approve"))
    assert ok(test_client.post(f"{API}/quotes/{q}/decline"))["status"] == "declined"
    again = ok(test_client.post(f"{API}/quotes/{q}/reopen"))
    assert again["status"] == "draft" and again["approved_by"] is None


def test_cancel_stops_invoices_and_voids_drafts(test_client: TestClient) -> None:
    c = contract(test_client)
    kept, dropped = ok(invoice(test_client, c, 1)), ok(invoice(test_client, c, 2))
    ok(test_client.post(f"{API}/invoices/{kept['invoice_id']}/approve"))
    ok(test_client.post(f"{API}/contracts/{c['contract_id']}/cancel"))
    refused(invoice(test_client, c, 3), "stop if it is cancelled")
    status = {i["invoice_id"]: i["status"] for i in ok(test_client.get(f"{API}/overview"))["invoices"]}
    assert (status[kept["invoice_id"]], status[dropped["invoice_id"]]) == ("approved", "void")


def test_void_frees_the_month_but_not_the_number(test_client: TestClient) -> None:
    c = contract(test_client)
    first = ok(invoice(test_client, c, 1))
    ok(test_client.post(f"{API}/invoices/{first['invoice_id']}/void"))
    again = ok(invoice(test_client, c, 1))
    assert again["period_no"] == 1 and again["number"] != first["number"]


def test_dates_are_checked(test_client: TestClient) -> None:
    today = sales.today()
    for bad in (today - timedelta(days=1), today + timedelta(days=181)):
        refused(test_client.post(f"{API}/quotes", json=body(valid_until=bad.isoformat())), "next 180 days")
    q = make(test_client)
    ok(test_client.post(f"{API}/quotes/{q}/approve"))
    refused(test_client.post(f"{API}/quotes/{q}/accept", json={"start_date": "2020-01-01"}), "start date")
    c = ok(test_client.post(f"{API}/quotes/{q}/accept", json={"start_date": today.isoformat()}))
    future = signature(signed_on=(today + timedelta(days=1)).isoformat())
    refused(test_client.post(f"{API}/contracts/{c['contract_id']}/sign", json=future), "signing date")


def test_expired_quote_stops(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    draft, approved = make(test_client), make(test_client)
    ok(test_client.post(f"{API}/quotes/{approved}/approve"))
    later = sales.today() + timedelta(days=31)
    monkeypatch.setattr(sales, "today", lambda: later)
    refused(test_client.post(f"{API}/quotes/{draft}/approve"), "expired")
    refused(test_client.post(f"{API}/quotes/{approved}/accept", json={"start_date": later.isoformat()}), "expired")


def test_invoice_for_a_far_month_waits(test_client: TestClient) -> None:
    c = contract(test_client)
    ids = [ok(invoice(test_client, c, n))["invoice_id"] for n in (1, 2, 3)]
    ok(test_client.post(f"{API}/invoices/{ids[1]}/approve"))
    refused(test_client.post(f"{API}/invoices/{ids[2]}/approve"), "later month")


@pytest.mark.parametrize("start", [date(2027, 1, 31), date(2028, 2, 29), date(2027, 4, 1)])
def test_months_join_without_gaps(start: date) -> None:
    for n in range(1, 61):
        first, last = sales.period(start, n)
        assert first <= last and sales.period(start, n + 1)[0] == last + timedelta(days=1)
    assert sales.period(start, 12)[1] == sales.add_months(start, 12) - timedelta(days=1)


@pytest.mark.sqlite_file
def test_financial_year_and_numbers_after_a_reset(test_client: TestClient) -> None:
    assert [sales.fiscal_year(d) for d in (date(2027, 3, 31), date(2027, 4, 1))] == ["2627", "2728"]
    make(test_client)
    with db.get_state_conn() as conn:
        db.clear_runtime_data(conn)
    assert ok(test_client.post(f"{API}/quotes", json=body()))["number"].endswith("0002")


def test_unknown_records(test_client: TestClient) -> None:
    for url in ("quotes/x/approve", "contracts/x/cancel", "invoices/x/void"):
        assert test_client.post(f"{API}/{url}").status_code == 404
    refused(test_client.post(f"{API}/quotes", json=body(brief_id="BRF_NONE")), "no longer exists")


# ── Files ──


def pdf(r: Any) -> str:
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    return " ".join("\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages).split())


def test_pdfs_are_marked(test_client: TestClient) -> None:
    c = contract(test_client, notes="Line one\n<b>two</b>")
    inv = ok(invoice(test_client, c, 1))
    quote = pdf(test_client.get(f"{API}/quotes/{c['quote_id']}/pdf"))
    deal = pdf(test_client.get(f"{API}/contracts/{c['contract_id']}/pdf"))
    bill = pdf(test_client.get(f"{API}/invoices/{inv['invoice_id']}/pdf"))
    assert all(rate_card.SAMPLE_NOTICE in t and GSTIN_MH in t for t in (quote, deal, bill))
    assert "<b>two</b>" in quote and "NOT YET APPROVED" not in quote
    assert "NOT THE LEGAL CONTRACT" in deal and "PAPER-1" in deal
    assert sales.DRAFT_NOTICE in bill and "CGST at 9%" in bill and "998315" in bill and "to be added by ESDS" in bill
    assert rate_card.format_inr(inv["content"]["total"] / 100) in bill


def test_usd_pdf_and_no_sample_stamp(test_client: TestClient) -> None:
    q = make(test_client, client=US, lines=[TYPED])
    text = pdf(test_client.get(f"{API}/quotes/{q}/pdf"))
    assert "SAMPLE" not in text and "NOT YET APPROVED" in text and "₹85 per USD" in text and "ESDS finance" in text


def test_many_lines_fit(test_client: TestClient) -> None:
    lines = [{**TYPED, "description": f"Item {n} " + "long words " * 12} for n in range(60)]
    assert "Item 59" in pdf(test_client.get(f"{API}/quotes/{make(test_client, lines=lines)}/pdf"))


# ── People ──


def test_two_people_for_a_quote(person: Person) -> None:  # noqa: F811
    asha, olga, ben = person("asha", "presales"), person("olga", "ops_admin"), person("ben", "ops_admin")
    q = make(asha)
    assert asha.post(f"{API}/quotes/{q}/approve").status_code == 403
    ok(olga.put(f"{API}/quotes/{q}", json=body()))
    refused(olga.post(f"{API}/quotes/{q}/approve"), "Another Ops Admin")
    assert ok(ben.post(f"{API}/quotes/{q}/approve"))["approved_by"]


def test_sharing_a_quote(person: Person) -> None:  # noqa: F811
    olga, ben, cleo = person("olga", "ops_admin"), person("ben", "ops_admin"), person("cleo", "client_viewer")

    def share(q: str) -> Any:
        return olga.post(
            "/api/client-documents", json={"user_id": me(cleo)["user_id"], "title": "Quote", "quote_id": q}
        )

    sample, real = make(olga), make(olga, lines=[TYPED])
    refused(share(real), "Only an approved")
    ok(ben.post(f"{API}/quotes/{sample}/approve"))
    ok(ben.post(f"{API}/quotes/{real}/approve"))
    refused(share(sample), "SAMPLE")
    doc = ok(share(real))["document_id"]
    assert "Sample Client" in pdf(cleo.get(f"/api/client-documents/{doc}/download"))
    assert cleo.get(f"{API}/overview").status_code == 403


def test_audit_names_no_client_or_price(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    made = iter(range(100))
    monkeypatch.setattr(sales, "new_id", lambda prefix: f"{prefix}_480{next(made)}")  # an ID may look like a price
    c = contract(test_client)
    ok(invoice(test_client, c, 1))
    entries = test_client.get("/api/ops/audit").json()["entries"][:5]
    assert [e["action"] for e in entries] == [
        "prepare_invoice", "record_signature", "accept_quote", "approve_quote", "create_quote",
    ]  # fmt: skip
    # Besides who, when and which record, an entry holds nothing but the contract's ID
    link = {"contract_id": c["contract_id"]}
    assert [e["detail"] for e in entries] == [link, {}, link, {}, {}]
    assert [e["target_id"].split("_")[0] for e in entries] == ["INV", "CON", "QUO", "QUO", "QUO"]
    text = json.dumps(entries)
    assert not any(x in text for x in ("Sample Client", GSTIN_MH, "PAPER"))
