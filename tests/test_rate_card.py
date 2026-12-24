"""ESDS rate card: sample labels, Excel in and out, price flow, and what it must never change."""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

from backend import db, engine, rate_card, rate_card_excel
from backend.schemas import ClientBriefInput

NASHIK, SYDNEY, PARTNER = "ESDS_002", "ESDS_001", "IND_003"
BRIEF: dict[str, Any] = {"gpu_label": "B300", "gpu_count": 64, "facility_ids": [NASHIK, SYDNEY, PARTNER]}


def book(card: rate_card.RateCard | None = None) -> Workbook:
    return load_workbook(io.BytesIO(rate_card_excel.build_workbook(card or rate_card.load_sample())))


def to_bytes(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def real_book() -> Workbook:
    """A template filled in with ESDS's own numbers."""
    wb = book()
    wb["Card details"]["B5"] = "Test card"
    wb["Card details"]["B6"] = "REAL"
    for name, columns in (("GPU prices", "BCD"), ("Services", "EFG")):
        ws = wb[name]
        for row in range(5, 5 + 15):
            for col in columns:
                if ws[f"{col}{row}"].value:
                    ws[f"{col}{row}"] = ws[f"{col}{row}"].value * 2
    return wb


def upload(client: TestClient, wb: Workbook | bytes, confirm: bool = True) -> Any:
    content = wb if isinstance(wb, bytes) else to_bytes(wb)
    return client.post(
        "/api/rate-card/upload", files={"file": ("card.xlsx", content)}, data={"confirm": str(confirm).lower()}
    )


def compare(client: TestClient, **changes: Any) -> dict[str, dict[str, Any]]:
    body = client.post("/api/compare/evaluate", json={**BRIEF, **changes}).json()
    return {r["match"]["facility_id"]: r["match"] for r in body["rows"]}


# ── The active card ──


def test_samples_are_used_and_marked_until_a_card_is_uploaded(test_client: TestClient) -> None:
    card = test_client.get("/api/rate-card").json()
    assert card["is_sample"] is True and card["card_id"] is None
    assert len(card["gpus"]) == 8 and card["services"] and card["fx_usd_to_inr"] == 85.0


def test_upload_replaces_samples_everywhere(test_client: TestClient) -> None:
    before = compare(test_client)[NASHIK]["pricing"]
    result = upload(test_client, real_book()).json()
    assert result["applied"] and result["problems"] == []
    card = test_client.get("/api/rate-card").json()
    assert card["is_sample"] is False and card["name"] == "Test card" and card["uploaded_by"]
    after = compare(test_client)[NASHIK]["pricing"]
    assert before["is_sample"] and not after["is_sample"]
    assert after["inr_per_gpu_hour"] == 2 * before["inr_per_gpu_hour"]


def test_check_without_confirm_changes_nothing(test_client: TestClient) -> None:
    result = upload(test_client, real_book(), confirm=False).json()
    assert result["applied"] is False and result["gpu_count"] == 8 and not result["problems"]
    assert test_client.get("/api/rate-card").json()["is_sample"] is True


def test_download_and_upload_round_trip(test_client: TestClient) -> None:
    upload(test_client, real_book())
    first = rate_card.load_active()
    r = test_client.get("/api/rate-card/template")
    assert "SAMPLE" not in r.headers["content-disposition"]
    assert upload(test_client, r.content).json()["applied"]
    second = rate_card.load_active()
    assert (second.gpus, second.services, second.name) == (first.gpus, first.services, first.name)


@pytest.mark.sqlite_file
def test_demo_reset_brings_samples_back(test_client: TestClient) -> None:
    upload(test_client, real_book())
    with db.get_state_conn() as conn:
        db.clear_runtime_data(conn)
    assert rate_card.load_active().is_sample


# ── Upload checks ──


def test_untouched_samples_cannot_become_real(test_client: TestClient) -> None:
    wb = book()
    wb["Card details"]["B6"] = "REAL"
    assert len(upload(test_client, wb).json()["problems"]) == 17
    # One leftover row is enough to refuse, because REAL removes every SAMPLE label
    wb = real_book()
    for col, value in zip("BCD", (820, 640, 560)):
        wb["GPU prices"][f"{col}5"] = value
    result = upload(test_client, wb).json()
    assert not result["applied"] and result["problems"][0].startswith("GB300: still has the made-up")
    for col in "ABCD":
        wb["GPU prices"][f"{col}5"] = None
    assert upload(test_client, wb).json()["applied"]


@pytest.mark.parametrize(
    ("sheet", "cell", "value", "expected"),
    [
        ("GPU prices", "B5", "₹480", "GPU prices, row 5: the 1-year price must be a number"),
        ("GPU prices", "C6", 0, "row 6: the 3-year price"),
        ("GPU prices", "C6", -4, "row 6: the 3-year price"),
        ("GPU prices", "D6", True, "row 6: the 5-year price"),
        ("GPU prices", "D6", 1e12, "less than or equal"),
        ("GPU prices", "A6", "GB300", "GB300 is listed twice"),
        ("GPU prices", "A6", "TurboChip", "not one this app knows"),
        ("Services", "D5", "Weekly", "Billing must be Monthly or One-time"),
        ("Services", "B6", "Managed security monitoring, 24×7", "listed twice"),
        ("Services", "B6", None, "name String should have at least 1 character"),
        ("Services", "B6", "x" * 101, "at most 100"),
        ("Card details", "B6", "maybe", "Status must be SAMPLE or REAL"),
        ("Card details", "B7", "next year", "must be a date"),
        ("Card details", "B7", date(2020, 1, 1), "in the past"),
        ("Card details", "B5", None, "name String"),
    ],
)
def test_bad_cells_are_named_and_refused(
    test_client: TestClient, sheet: str, cell: str, value: Any, expected: str
) -> None:
    wb = real_book()
    wb[sheet][cell] = value
    result = upload(test_client, wb).json()
    assert result["applied"] is False
    assert any(expected in p for p in result["problems"]), result["problems"]
    assert rate_card.load_active().is_sample


def test_all_problems_are_listed_together(test_client: TestClient) -> None:
    wb = real_book()
    wb["GPU prices"]["B5"], wb["GPU prices"]["A7"], wb["Services"]["D6"] = "x", "nope", "nope"
    assert len(upload(test_client, wb).json()["problems"]) == 3


def test_row_with_no_price_is_refused_and_gaps_are_allowed(test_client: TestClient) -> None:
    wb = real_book()
    ws = wb["GPU prices"]
    for col in "BCD":
        ws[f"{col}5"] = None
    assert "at least one price" in upload(test_client, wb).json()["problems"][0]
    for col in "ABCD":
        ws[f"{col}5"] = None  # a blank row in the middle is skipped, the rest still count
    ws["C6"] = None
    assert upload(test_client, wb).json()["gpu_count"] == 7
    assert compare(test_client)[NASHIK]["pricing"]["pricing_status"] == "enterprise_quote"
    assert compare(test_client, contract_months=60)[NASHIK]["pricing"]["usd_per_gpu_hour"]


@pytest.mark.parametrize("content", [b"", b"not excel", b"PK\x03\x04broken"])
def test_unreadable_files(test_client: TestClient, content: bytes) -> None:
    r = upload(test_client, content)
    assert r.status_code == 400 and "Excel" in r.json()["detail"]


def test_wrong_layout_and_size(test_client: TestClient) -> None:
    wb = book()
    del wb["Services"]
    assert "Services" in upload(test_client, wb).json()["detail"]
    wb = book()
    wb["GPU prices"]["A4"] = "Model"
    assert "heading row" in upload(test_client, wb).json()["detail"]
    assert upload(test_client, b"x" * 1_000_001).status_code == 400
    wb = book()
    wb["GPU prices"]["A600"] = "B300"
    wb["GPU prices"]["A501"] = "B300"
    assert "more than 500" in upload(test_client, wb).json()["detail"]


def test_formula_text_stays_text(test_client: TestClient) -> None:
    card = rate_card.load_sample()
    card.services[0].name = "=1+1"
    ws = book(card)["Services"]
    assert ws["B5"].value == "=1+1" and ws["B5"].data_type == "s"


# ── Prices in matching and comparison ──


@pytest.mark.parametrize(
    ("months", "years"), [(6, None), (12, 1), (24, 1), (35, 1), (36, 3), (59, 3), (60, 5), (120, 5)]
)
def test_term_for_months(months: int, years: int | None) -> None:
    assert rate_card.term_for_months(months) == years


def test_card_price_drives_cost_for_indian_esds_sites_only(test_client: TestClient) -> None:
    rows = compare(test_client)
    p, t = rows[NASHIK]["pricing"], rows[NASHIK]["tco"]
    assert (p["inr_per_gpu_hour"], p["commitment_tier"], p["is_sample"]) == (480, "rate_card_3yr", True)
    assert p["usd_per_gpu_hour"] == round(480 / 85, 4)
    assert t["base_rental_usd"] == pytest.approx(64 * 480 / 85 * 26280, rel=1e-4)
    assert rows[SYDNEY]["pricing"]["pricing_status"] == "enterprise_quote"
    assert not rows[PARTNER]["pricing"]["is_sample"] and rows[PARTNER]["pricing"]["inr_per_gpu_hour"] is None


def test_gpu_not_on_the_card_stays_enterprise_quote(test_client: TestClient) -> None:
    assert compare(test_client, gpu_label="MI355X")[NASHIK]["pricing"]["usd_per_gpu_hour"] is None


def test_card_never_changes_scores_order_or_market_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = ClientBriefInput(requested_gpu="B300", requested_gpu_count=64)

    def result() -> Any:
        r = engine.run_match(spec)
        scores = [(m.facility_id, m.fit_score, m.sub_scores, m.recommendation_badge) for m in r.matches]
        return scores, r.tco_summary, r.split_plan

    with_card = result()
    cheap = rate_card.load_sample()
    cheap.gpus = [rate_card.GpuRate(gpu_label="B300", inr_3yr=1)]
    monkeypatch.setattr(rate_card, "load_active", lambda: cheap)
    assert result() == with_card
    cheap.gpus = [rate_card.GpuRate(gpu_label="L4", inr_3yr=1)]
    assert result() == with_card


def test_expired_card_gives_no_price(test_client: TestClient) -> None:
    card = rate_card.load_sample().model_copy(update={"valid_until": date.today() - timedelta(days=3)})
    with db.get_state_conn() as conn:
        rate_card.save(conn, card, "Test")
    assert test_client.get("/api/rate-card").json()["is_expired"] is True
    assert compare(test_client)[NASHIK]["pricing"]["pricing_status"] == "enterprise_quote"
    r = test_client.post("/api/rate-card/estimate", json={"gpu_label": "B300", "gpu_count": 8})
    assert r.status_code == 400 and "expired" in r.json()["detail"]


# ── Estimate ──


@pytest.mark.parametrize(
    ("value", "text"),
    [(5, "₹5"), (480, "₹480"), (480.5, "₹480.50"), (9000, "₹9,000"), (85000, "₹85,000"),
     (100000, "₹1,00,000"), (1000000, "₹10,00,000"), (123456789, "₹12,34,56,789")],
)  # fmt: skip
def test_rupees_use_indian_commas(value: float, text: str) -> None:
    assert rate_card.format_inr(value) == text


def test_estimate_adds_up(test_client: TestClient) -> None:
    body = {
        "gpu_label": "B300",
        "gpu_count": 64,
        "term_years": 3,
        "services": [{"name": "Object storage", "quantity": 100}, {"name": "Migration and setup", "quantity": 1}],
    }
    e = test_client.post("/api/rate-card/estimate", json=body).json()
    assert [line["total_inr"] for line in e["lines"]] == [64 * 480 * 26280, 100 * 2200 * 36, 1_200_000]
    assert e["total_inr"] == sum(line["total_inr"] for line in e["lines"])
    assert e["total_usd"] == round(e["total_inr"] / 85, 2) and e["is_sample"] is True
    rates = [m["usd_per_gpu_hour"] for m in e["market"]]
    assert rates == sorted(rates) and len(rates) >= 3 and "ESDS" not in str(e["market"])
    top = e["market"][0]
    assert top["vs_esds_pct"] == pytest.approx((top["usd_per_gpu_hour"] * 85 / 480 - 1) * 100, abs=0.1)


def test_estimate_india_only_and_missing_prices(test_client: TestClient) -> None:
    def ask(**body: Any) -> Any:
        return test_client.post("/api/rate-card/estimate", json={"gpu_count": 8, "gpu_label": "B300", **body})

    assert {m["country"] for m in ask(india_only=True).json()["market"]} <= {"India"}
    missing = ask(gpu_label="MI355X").json()
    assert missing["total_inr"] is None and missing["esds_inr_per_gpu_hour"] is None and missing["gpu_label"] == "MI355X"
    assert ask(services=[{"name": "Nope", "quantity": 1}]).status_code == 400
    twice = [{"name": "Object storage", "quantity": 1}] * 2
    assert ask(services=twice).status_code == 400
    assert ask(term_years=2).status_code == 422 and ask(gpu_count=0).status_code == 422


def test_estimate_leaves_out_partner_wholesale(test_client: TestClient) -> None:
    claim = {
        "submission_type": "claim_existing_pin", "facility_id": PARTNER, "available_gpu_model": "B300",
        "available_gpu_count": 256, "wholesale_usd_hr": 1.2345, "contact_name": "T", "contact_email": "t@example.com",
    }  # fmt: skip
    sid = test_client.post("/api/partners/submissions", json=claim).json()["submission"]["submission_id"]
    assert test_client.post(f"/api/partners/submissions/{sid}/approve").json()["published"] is True
    r = test_client.post("/api/rate-card/estimate", json={"gpu_label": "B300", "gpu_count": 8})
    assert "1.2345" not in r.text


# ── Labels in files, sharing and the audit log ──


def excel_text(content: bytes) -> str:
    wb = load_workbook(io.BytesIO(content))
    return "\n".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None)


def test_exports_say_sample_until_real_prices_arrive(test_client: TestClient) -> None:
    def files() -> tuple[str, list[str]]:
        boq = test_client.post("/api/export/boq", json={**BRIEF, "contract_months": 60})
        pdf = test_client.post("/api/export/proposal-pdf", json=BRIEF)
        assert boq.status_code == pdf.status_code == 200
        return excel_text(boq.content), [p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages]

    boq, pages = files()
    assert "SAMPLE — not an ESDS price" in boq and rate_card.SAMPLE_NOTICE in boq and "60-Mo Rental" in boq
    assert len(pages) == 3 and all(rate_card.SAMPLE_NOTICE in p for p in pages)
    assert "₹480.00 on the rate card" in pages[2] and "ESDS 3-year rate" in pages[2]
    upload(test_client, real_book())
    boq, pages = files()
    assert "SAMPLE" not in boq and "ESDS Rate Card" in boq
    assert not any("SAMPLE" in p for p in pages) and "ESDS 3-year rate" in pages[1]


def test_files_without_esds_prices_are_not_stamped(test_client: TestClient) -> None:
    r = test_client.post("/api/export/boq", json={**BRIEF, "facility_ids": [PARTNER]})
    assert "SAMPLE" not in excel_text(r.content)


def test_template_is_labelled(test_client: TestClient) -> None:
    r = test_client.get("/api/rate-card/template")
    assert "SAMPLE" in r.headers["content-disposition"]
    for ws in load_workbook(io.BytesIO(r.content)):
        assert ws["A2"].value == rate_card.SAMPLE_NOTICE
        assert str(ws.cell(row=ws.max_row, column=1).value).startswith("Data: ")


def test_shared_files_hide_sample_prices(test_client: TestClient) -> None:
    hidden = {**BRIEF, "hide_sample_prices": True}
    text = excel_text(test_client.post("/api/export/boq", json=hidden).content)
    assert "SAMPLE" not in text and str(round(480 / 85, 4)) not in text
    upload(test_client, real_book())
    text = excel_text(test_client.post("/api/export/boq", json=hidden).content)
    assert "ESDS Rate Card" in text


def test_audit_has_no_prices_or_names(test_client: TestClient) -> None:
    upload(test_client, real_book())
    test_client.get("/api/rate-card/template")
    entries = test_client.get("/api/ops/audit").json()["entries"]
    assert [e["action"] for e in entries[:2]] == ["export_rate_card", "replace_rate_card"]
    assert entries[1]["detail"] == {"is_sample": False, "gpus": 8, "services": 9}
    assert not re.search(r"Test card|480|card\.xlsx", str(entries[:2]))
