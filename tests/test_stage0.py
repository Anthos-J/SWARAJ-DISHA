"""Regression tests for the Stage 0 findings (F-01 to F-15) in the roadmap."""

from __future__ import annotations

import io
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfWriter

from backend import config, db, rfp_parser
from backend.engine import run_match
from backend.schemas import ClientBriefInput

WHOLESALE = 3.3713  # distinctive, so a leak is easy to find in any response
BENCHMARK_FIELDS = ("fair_price_eval", "benchmark", "p25_usd_hr", "p75_usd_hr", "ml_predicted", "delta_pct")

# Mirrors EXECUTIVE_PRESETS in frontend/src/utils/formatters.js
PRESETS: dict[str, dict[str, Any]] = {
    "bfsi": {
        "client_name": "Confidential Indian Tier-1 BFSI Bank",
        "is_confidential": True,
        "workload_type": "pre_training",
        "model_params_b": 70,
        "concurrent_users": 25000,
        "precision": "bf16",
        "requested_gpu": "B300",
        "requested_gpu_count": 64,
        "ownership_mode": "rent_cloud",
        "target_region": "India",
        "residency_country": "India",
        "compliance_required": ["RBI", "MeitY", "India_Data_Residency"],
        "timeline_weeks": 13,
        "contract_months": 36,
    },
    "hybrid": {
        "client_name": "IndicGenAI Multilingual Research Lab",
        "is_confidential": False,
        "workload_type": "hybrid_train_infer",
        "model_params_b": 70,
        "concurrent_users": 1500000,
        "precision": "fp8",
        "requested_gpu": "B300",
        "requested_gpu_count": None,
        "ownership_mode": "rent_cloud",
        "target_region": "India",
        "residency_country": "India",
        "compliance_required": ["India_Data_Residency", "MeitY"],
        "timeline_weeks": 16,
        "contract_months": 36,
    },
    "build": {
        "client_name": "Confidential Industrial Conglomerate",
        "is_confidential": True,
        "workload_type": "pre_training",
        "model_params_b": 120,
        "concurrent_users": 10000,
        "precision": "bf16",
        "requested_gpu": "GB200",
        "requested_gpu_count": 128,
        "ownership_mode": "build_own",
        "target_region": "Global",
        "residency_country": None,
        "compliance_required": ["ISO27001"],
        "timeline_weeks": 24,
        "contract_months": 36,
    },
}
SCENARIO = {"gpu_label": "B300", "gpu_count": 64, "contract_months": 36, "wholesale_usd_hr": 4.0}


# ── Helpers ──


def approve_overlay(client: TestClient, **overrides: Any) -> dict[str, Any]:
    payload = {
        "submission_type": "claim_existing_pin",
        "facility_id": "IND_003",
        "available_gpu_model": "B300",
        "available_gpu_count": 256,
        "wholesale_usd_hr": WHOLESALE,
        "commitment_offered": "reserved_3yr_plus",
        "handover_weeks": 4,
        "interconnect_confirmed": "InfiniBand",
        "contact_name": "Ops",
        "contact_email": "ops@example.com",
        **overrides,
    }
    sub = client.post("/api/partners/submissions", json=payload)
    assert sub.status_code == 200, sub.text
    done = client.post(f"/api/partners/submissions/{sub.json()['submission']['submission_id']}/approve")
    assert done.status_code == 200, done.text
    return done.json()["overlay"]


def new_live_site(client: TestClient, **overrides: Any) -> dict[str, Any]:
    return approve_overlay(
        client,
        **{
            "submission_type": "new_facility",
            "facility_id": None,
            "provider_name": "Test Cloud",
            "site_name": "Test Pod",
            "country": "India",
            "city_or_region": "Pune",
            "lat": 18.52,
            "lng": 73.85,
            **overrides,
        },
    )


def shortlist_payload(match: dict[str, Any], ids: list[str], **extra: Any) -> dict[str, Any]:
    """The same fields ComparisonTCO.jsx sends for a brief."""
    spec, sizing = match["spec"], match["sizing"]
    keep = (
        "client_name is_confidential compliance_required workload_type model_params_b concurrent_users "
        "precision ownership_mode target_region residency_country include_depin include_consumer "
        "timeline_weeks contract_months storage_network_uplift_pct managed_aiops_pct"
    ).split()
    return {
        **{k: spec[k] for k in keep},
        "facility_ids": ids,
        "gpu_label": sizing["selected_gpu"],
        "gpu_count": sizing["gpu_count"],
        **extra,
    }


def match(client: TestClient, preset: str = "bfsi", **overrides: Any) -> dict[str, Any]:
    resp = client.post("/api/briefs/match", json={**PRESETS[preset], **overrides})
    assert resp.status_code == 200, resp.text
    return resp.json()


def by_id(result: dict[str, Any], fid: str) -> dict[str, Any]:
    return next(m for m in result["matches"] if m["facility_id"] == fid)


def export(client: TestClient, payload: dict[str, Any]) -> Any:
    # These tests look rows up by site name, which client files hide by default (decision D2)
    resp = client.post("/api/export/boq", json={"reveal_partner_names": True, **payload})
    assert resp.status_code == 200, resp.text
    return load_workbook(io.BytesIO(resp.content))


def boq_rows(wb: Any, sheet: str) -> list[dict[str, Any]]:
    ws = wb[sheet]
    head = [c.value for c in ws[4]]
    rows = []
    for row in ws.iter_rows(min_row=5, values_only=True):
        if row[0] is None:
            break
        rows.append(dict(zip(head, row)))
    return rows


def create_rfq(client: TestClient, **overrides: Any) -> Any:
    return client.post(
        "/api/rfq/create",
        json={
            "facility_ids": ["IND_001", "IND_003"],
            "client_label": "Zenith Bank",
            "is_confidential": True,
            "gpu_label": "B300",
            "gpu_count": 64,
            "contract_months": 36,
            "timeline_weeks": 13,
            **overrides,
        },
    )


QUOTE = {
    "quoted_usd_hr": 4.4,
    "commitment_offered": "3-Year Reserved",
    "handover_weeks": 6,
    "sla_uptime_pct": 99.9,
}


# ── 0.1 Test isolation (F-01, F-02) ──


@pytest.mark.sqlite_file
def test_tests_never_use_the_real_state_db(state_db: Path) -> None:
    real = (db.REPO_ROOT / "backend" / "app_state.db").resolve()
    with db.get_state_conn() as conn:
        used = Path(conn.execute("PRAGMA database_list").fetchone()["file"]).resolve()
    assert used == state_db.resolve()
    assert used != real


# ── 0.2 One evaluation path (F-04, F-05) ──


@pytest.mark.parametrize("with_overlay", [False, True])
@pytest.mark.parametrize("preset", list(PRESETS))
def test_boq_and_compare_equal_match(test_client: TestClient, preset: str, with_overlay: bool) -> None:
    if with_overlay:
        fid = "IND_003" if preset != "build" else match(test_client, preset)["matches"][3]["facility_id"]
        gpu = PRESETS[preset]["requested_gpu"]
        approve_overlay(test_client, facility_id=fid, available_gpu_model=gpu)
    result = match(test_client, preset)
    top = result["matches"][:5]
    # Reversed, so equal order proves the ranking and not the input order
    payload = shortlist_payload(result, [m["facility_id"] for m in reversed(top)])
    expected = [(m["facility_id"], m["fit_score"]) for m in top]

    sheet = boq_rows(export(test_client, payload), "Executive Shortlist")
    assert [(r["Facility ID"], r["Fit Score"]) for r in sheet] == expected
    for row, m in zip(sheet, top):
        assert [row["HW (30%)"], row["Ready (25%)"], row["TCO (20%)"], row["Comp (15%)"], row["Trust (10%)"]] == [
            m["sub_scores"][k] for k in ("hardware", "readiness", "tco", "compliance", "trust")
        ]

    compare = test_client.post("/api/compare/evaluate", json={**payload, "view": "brokerage"}).json()
    assert [(r["match"]["facility_id"], r["match"]["fit_score"]) for r in compare["rows"]] == expected
    assert [r["match"]["tco"] for r in compare["rows"]] == [m["tco"] for m in top]


def test_shortlist_keeps_match_order_when_the_best_site_is_missing(test_client: TestClient) -> None:
    result = match(test_client)
    subset = [m["facility_id"] for m in result["matches"]][2:7]
    rows = test_client.post(
        "/api/compare/evaluate", json=shortlist_payload(result, sorted(subset))
    ).json()["rows"]
    assert [r["match"]["facility_id"] for r in rows] == subset


# ── 0.3 SKU-safe overlays (F-03) ──


def test_other_gpu_overlay_changes_only_trust(test_client: TestClient) -> None:
    before = by_id(run_match(ClientBriefInput(**PRESETS["bfsi"]), top_k=300).model_dump(), "IND_008")
    approve_overlay(
        test_client,
        facility_id="IND_008",
        available_gpu_model="A100 80GB",
        wholesale_usd_hr=0.9,
        commitment_offered="spot",
    )
    after = by_id(run_match(ClientBriefInput(**PRESETS["bfsi"]), top_k=300).model_dump(), "IND_008")
    assert after["pricing"] == before["pricing"]
    assert after["tco"] == before["tco"]
    for dim in ("hardware", "readiness", "tco", "compliance"):
        assert after["sub_scores"][dim] == before["sub_scores"][dim]
    assert after["sub_scores"]["trust"] == min(100.0, before["sub_scores"]["trust"] + 10)


@pytest.mark.parametrize("model", ["B300", "b300"])
def test_same_gpu_overlay_applies(test_client: TestClient, model: str) -> None:
    approve_overlay(test_client, available_gpu_model=model)
    m = by_id(match(test_client), "IND_003")
    assert m["pricing"]["usd_per_gpu_hour"] == WHOLESALE
    assert m["pricing"]["price_source"] == "partner_verified_live"
    assert m["pricing"]["interconnect"] == "InfiniBand"
    assert m["sub_scores"]["readiness"] >= 92


@pytest.mark.parametrize("tier", ["spot", "indicative_quote"])
def test_uncommitted_live_rate_never_drives_tco(test_client: TestClient, tier: str) -> None:
    before = by_id(match(test_client), "IND_003")["pricing"]["usd_per_gpu_hour"]
    approve_overlay(test_client, commitment_offered=tier, wholesale_usd_hr=0.5)
    after = by_id(match(test_client), "IND_003")
    assert after["pricing"]["usd_per_gpu_hour"] == before
    assert after["pricing"]["price_source"] == "atlas_clean"


def test_unknown_handover_is_not_called_confirmed(test_client: TestClient) -> None:
    approve_overlay(test_client, handover_weeks=None)
    text = " ".join(by_id(match(test_client), "IND_003")["reasons"])
    assert "confirm handover via RFQ" in text
    assert "confirmed SLA" not in text


# ── 0.4 Comparison endpoint (F-06) ──


def test_match_compare_and_boq_agree_for_a_live_site(test_client: TestClient) -> None:
    approve_overlay(test_client)
    result = match(test_client)
    m = by_id(result, "IND_003")
    payload = shortlist_payload(result, ["IND_003", "IND_001"], brokerage_scenario=SCENARIO)
    row = next(
        r
        for r in test_client.post("/api/compare/evaluate", json={**payload, "view": "brokerage"}).json()["rows"]
        if r["match"]["facility_id"] == "IND_003"
    )
    assert row["match"]["pricing"]["usd_per_gpu_hour"] == m["pricing"]["usd_per_gpu_hour"] == WHOLESALE
    assert row["match"]["tco"]["total_rental_usd"] == m["tco"]["total_rental_usd"]

    client_row = next(
        r
        for r in test_client.post("/api/compare/evaluate", json=payload).json()["rows"]
        if r["match"]["facility_id"] == "IND_003"
    )
    tco = next(
        r
        for r in boq_rows(export(test_client, payload), "3-Year Rent vs Build TCO")
        if m["site_name"] in r["Provider / Site"]
    )
    assert tco["Pricing Status"] == "ESDS Client Rate"
    assert tco["Rate ($/GPU-hr)"] == row["client_rate_usd_hr"] == client_row["match"]["pricing"]["usd_per_gpu_hour"]
    assert tco["36-Mo Rental ($)"] == pytest.approx(row["client_total_usd"], abs=0.02)
    # Default attach stack is 8 + 5 + 4 + 3 plus the spread
    markup = test_client.post("/api/brokerage/simulate", json=SCENARIO).json()["total_markup_pct"]
    assert row["client_rate_usd_hr"] == pytest.approx(WHOLESALE * (1 + markup / 100), abs=1e-4)


def test_compare_reports_unknown_and_captive_ids(test_client: TestClient) -> None:
    with db.get_atlas_conn() as conn:
        captive = conn.execute(
            "SELECT facility_id FROM facilities WHERE supply_bucket = 'captive_intel' LIMIT 1"
        ).fetchone()[0]
    body = test_client.post(
        "/api/compare/evaluate", json={"facility_ids": ["IND_001", captive, "NOPE_1"]}
    ).json()
    assert [r["match"]["facility_id"] for r in body["rows"]] == ["IND_001"]
    assert sorted(body["unavailable_facility_ids"]) == sorted([captive, "NOPE_1"])


# ── 0.5 Carry the brief through (F-07) ──


def test_build_preset_exports_its_own_requirements(test_client: TestClient) -> None:
    result = match(test_client, "build")
    assert result["spec"]["compliance_required"] == ["ISO27001"]
    assert result["spec"]["timeline_weeks"] == 24
    wb = export(test_client, shortlist_payload(result, [m["facility_id"] for m in result["matches"][:3]]))
    sheet = {r["Parameter / Checklist Item"]: r["Required Value / Verification Note"] for r in boq_rows(wb, "Blind RFQ Spec Sheet")}
    assert sheet["Required Jurisdictions / Tags"] == "ISO27001"
    assert sheet["Target Handover Timeline"].startswith("24 weeks")
    assert sheet["Ownership Mode"].startswith("Build")
    text = " ".join(str(v) for v in sheet.values())
    assert "RBI" not in text and "MeitY" not in text


def test_large_long_brief_is_not_cut(test_client: TestClient) -> None:
    result = match(test_client, requested_gpu_count=1024, contract_months=60)
    body = test_client.post(
        "/api/compare/evaluate", json=shortlist_payload(result, ["IND_001", "IND_003"])
    ).json()
    assert body["sizing"]["gpu_count"] == 1024
    assert body["contract_months"] == 60
    assert body["rows"][0]["match"]["tco"]["total_hours"] == 60 * 730


def test_comparison_page_has_no_hard_coded_brief() -> None:
    src = db.REPO_ROOT / "frontend" / "src" / "components"
    page = (src / "ComparisonTCO.jsx").read_text(encoding="utf-8")
    for bad in ("RBI", "MeitY", "timeline_weeks: 13", "COMMITMENT_PRIORITY", "Math.min(512"):
        assert bad not in page
    deal_room = (src / "BlindRFQDealRoom.jsx").read_text(encoding="utf-8")
    assert "gpuCount: rfqDetail" in deal_room and "contractMonths: rfqDetail" in deal_room


# ── 0.6 Client-safe data (F-08) ──


@pytest.mark.parametrize("new_site", [False, True])
def test_no_wholesale_in_map_dossier_or_client_view(test_client: TestClient, new_site: bool) -> None:
    ov = new_live_site(test_client) if new_site else approve_overlay(test_client)
    fid = ov["facility_id"]
    needle = str(WHOLESALE)

    text = test_client.get("/api/map").text
    assert needle not in text and "wholesale" not in text and "live_submission_id" not in text
    assert needle not in test_client.get("/api/providers").text
    dossier = test_client.get(f"/api/facilities/{fid}").text
    assert needle not in dossier and "wholesale" not in dossier
    assert needle in test_client.get(f"/api/facilities/{fid}?include_wholesale=true").text

    result = match(test_client)
    payload = shortlist_payload(result, [fid, "IND_001"])
    client_view = test_client.post("/api/compare/evaluate", json=payload)
    assert needle not in client_view.text and "wholesale" not in client_view.text
    row = next(r["match"] for r in client_view.json()["rows"] if r["match"]["facility_id"] == fid)
    assert row["pricing"]["usd_per_gpu_hour"] is None
    assert row["tco"]["total_rental_usd"] is None and row["tco"]["payback_month"] is None


@pytest.mark.parametrize("with_rate", [False, True])
def test_client_boq_never_contains_wholesale(test_client: TestClient, with_rate: bool) -> None:
    approve_overlay(test_client)
    result = match(test_client)
    extra: dict[str, Any] = {"brokerage_scenario": SCENARIO, "include_internal_sheet": False} if with_rate else {}
    wb = export(test_client, shortlist_payload(result, ["IND_003", "IND_001"], **extra))
    assert "ESDS Brokerage Margin" not in wb.sheetnames
    totals = {WHOLESALE, by_id(result, "IND_003")["tco"]["total_rental_usd"], by_id(result, "IND_003")["tco"]["rental_12m_usd"]}
    for ws in wb.worksheets:
        for cell in (c for row in ws.iter_rows() for c in row if c.value is not None):
            assert cell.value not in totals, f"{ws.title}!{cell.coordinate}"
            assert str(WHOLESALE) not in str(cell.value) and "$3.37" not in str(cell.value)
    site = by_id(result, "IND_003")["site_name"]
    tco = next(r for r in boq_rows(wb, "3-Year Rent vs Build TCO") if site in r["Provider / Site"])
    assert tco["Pricing Status"] == ("ESDS Client Rate" if with_rate else "Enterprise Quote")


def test_reasons_and_split_plan_never_quote_wholesale(test_client: TestClient) -> None:
    approve_overlay(test_client)
    for preset in ("bfsi", "hybrid"):
        result = match(test_client, preset)
        shown = str([m["reasons"] + m["risks"] for m in result["matches"]]) + str(result["split_plan"])
        assert "3.37" not in shown


# ── 0.7 Supplier-safe data (F-09, F-11) ──


def test_supplier_sees_only_own_submission(test_client: TestClient) -> None:
    rfq = create_rfq(
        test_client, supplier_notes="Liquid cooling preferred.", internal_notes="Zenith Bank will pay 5.10"
    ).json()
    token = rfq["dispatches"][0]["token"]
    test_client.post(f"/api/rfq/token/{rfq['dispatches'][1]['token']}/quote", json={**QUOTE, "quoted_usd_hr": 3.8765})
    posted = test_client.post(f"/api/rfq/token/{token}/quote", json=QUOTE)
    assert posted.status_code == 200
    viewed = test_client.get(f"/api/rfq/token/{token}")
    for text in (posted.text, viewed.text):
        assert "Zenith" not in text and "5.10" not in text and "internal_notes" not in text
        assert "3.8765" not in text and rfq["rfq_id"] not in text
        assert not any(f in text for f in BENCHMARK_FIELDS)
    assert viewed.json()["spec_snapshot"]["supplier_notes"] == "Liquid cooling preferred."
    assert viewed.json()["existing_quote"]["quoted_usd_hr"] == 4.4

    internal = test_client.get(f"/api/rfq/{rfq['rfq_id']}").json()
    assert internal["spec_snapshot"]["internal_notes"] == "Zenith Bank will pay 5.10"
    assert all(d["fair_price_eval"]["benchmark_usd_hr"] > 0 for d in internal["dispatches"])


def test_old_notes_field_is_internal(test_client: TestClient) -> None:
    rfq = create_rfq(test_client, notes="Zenith Bank budget").json()
    assert "Zenith" not in test_client.get(f"/api/rfq/token/{rfq['dispatches'][0]['token']}").text
    # RFQs stored before Stage 0 kept free text under `notes`
    with db.get_state_conn() as conn:
        spec = json.loads(conn.execute("SELECT spec_snapshot_json FROM rfq_packs").fetchone()[0])
        conn.execute("UPDATE rfq_packs SET spec_snapshot_json = ?", (json.dumps(spec | {"notes": "Zenith legacy"}),))
    assert "Zenith" not in test_client.get(f"/api/rfq/token/{rfq['dispatches'][0]['token']}").text


@pytest.mark.parametrize("notes", ["For Zenith Bank only", "deploy in ZENITH's cage"])
def test_client_name_in_supplier_notes_warns(test_client: TestClient, notes: str) -> None:
    before = test_client.get("/api/rfq/list").json()["count"]
    blocked = create_rfq(test_client, supplier_notes=notes)
    assert blocked.status_code == 409 and "Zenith" in blocked.json()["detail"]
    assert test_client.get("/api/rfq/list").json()["count"] == before
    assert create_rfq(test_client, supplier_notes=notes, acknowledge_name_warning=True).status_code == 200


def test_generic_words_do_not_warn(test_client: TestClient) -> None:
    ok = create_rfq(
        test_client,
        client_label="Confidential Indian Tier-1 BFSI Bank",
        supplier_notes="Indian data centre, tier-1 power, bank-grade security.",
    )
    assert ok.status_code == 200, ok.text
    # The full name always warns, even when each word alone is generic
    full = create_rfq(
        test_client,
        client_label="Confidential Indian Tier-1 BFSI Bank",
        supplier_notes="For confidential Indian tier-1 BFSI bank.",
    )
    assert full.status_code == 409


def test_closed_rfq_link_stops_working(test_client: TestClient) -> None:
    rfq = create_rfq(test_client).json()
    token = rfq["dispatches"][0]["token"]
    assert test_client.post(f"/api/rfq/token/{token}/quote", json=QUOTE).status_code == 200
    assert test_client.post(f"/api/rfq/{rfq['rfq_id']}/close").json()["status"] == "closed"
    assert test_client.get(f"/api/rfq/token/{token}").status_code == 410
    assert test_client.post(f"/api/rfq/token/{token}/quote", json=QUOTE).status_code == 410
    detail = test_client.get(f"/api/rfq/{rfq['rfq_id']}").json()
    assert detail["status"] == "closed"
    assert detail["dispatches"][0]["quoted_usd_hr"] == 4.4
    assert test_client.post("/api/rfq/RFQ_NOPE/close").status_code == 404


def test_claim_form_gets_verdict_without_benchmark(test_client: TestClient) -> None:
    check = test_client.post(
        "/api/partners/price-check",
        json={"gpu_label": "B300", "commitment_tier": "reserved_3yr_plus", "quoted_usd_hr": 1.0},
    )
    assert check.json() == {
        "gpu_label": "B300",
        "commitment_tier": "reserved_3yr_plus",
        "verdict": "Strong Deal",
    }
    sub = test_client.post(
        "/api/partners/submissions",
        json={
            "submission_type": "claim_existing_pin",
            "facility_id": "IND_003",
            "available_gpu_model": "B300",
            "available_gpu_count": 64,
            "wholesale_usd_hr": 4.8,
            "contact_name": "Ops",
            "contact_email": "ops@example.com",
        },
    ).json()
    assert set(sub["fair_price_eval"]) == {"gpu_label", "commitment_tier", "verdict"}
    assert set(sub["submission"]["fair_price_eval"]) == {"gpu_label", "commitment_tier", "verdict"}
    queue = test_client.get("/api/partners/submissions").json()["submissions"]
    assert queue[0]["fair_price_eval"]["benchmark_usd_hr"] > 0  # ESDS Ops still sees it


# ── 0.8 Keep confidential text local (F-10) ──


def test_confidential_brief_never_reaches_an_llm(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_llm(text: str, is_confidential: bool) -> ClientBriefInput:
        calls.append(text)
        return ClientBriefInput(is_confidential=is_confidential)

    monkeypatch.setattr(rfp_parser, "_try_gemini_parse", fake_llm)
    monkeypatch.setattr(rfp_parser, "_try_groq_parse", fake_llm)
    secret = {"raw_text": "Zenith Bank needs 64 B300 GPUs", "is_confidential": True}
    as_json = test_client.post("/api/briefs/parse", json=secret).json()
    as_form = test_client.post("/api/briefs/parse", data={**secret, "is_confidential": "true"}, files={"x": b""}).json()
    assert calls == []
    assert as_json["parser_mode"] == as_form["parser_mode"] == "deterministic_fallback"

    public = test_client.post("/api/briefs/parse", json={**secret, "is_confidential": False}).json()
    assert len(calls) == 1 and public["parser_mode"] == "llm"


def _pdf(pages: int) -> bytes:
    writer, buf = PdfWriter(), io.BytesIO()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    writer.write(buf)
    return buf.getvalue()


def test_pdf_limits(test_client: TestClient) -> None:
    def upload(content: bytes) -> int:
        return test_client.post(
            "/api/briefs/parse",
            data={"raw_text": "64 B300 GPUs", "is_confidential": "true"},
            files={"file": ("rfp.pdf", content, "application/pdf")},
        ).status_code

    assert upload(_pdf(100)) == 200
    assert upload(_pdf(101)) == 413
    assert upload(b"%PDF-1.4" + b"0" * (10 * 1024 * 1024)) == 413


# ── 0.9 Permanent live IDs (F-12) ──


def test_live_ids_are_never_reused_and_rfqs_keep_their_site(test_client: TestClient) -> None:
    first = new_live_site(test_client, provider_name="First Cloud", site_name="First Pod")
    assert first["facility_id"] == "LIVE_001"
    rfq = create_rfq(test_client, facility_ids=["LIVE_001"]).json()
    assert test_client.delete(f"/api/partners/overlays/{first['overlay_id']}").status_code == 200
    second = new_live_site(test_client, provider_name="Second Cloud", site_name="Second Pod", country="Japan")
    assert second["facility_id"] == "LIVE_002"
    disp = test_client.get(f"/api/rfq/{rfq['rfq_id']}").json()["dispatches"][0]
    assert (disp["site_name"], disp["country"]) == ("First Pod", "India")


def test_rollback_without_any_rfq_still_burns_the_id(test_client: TestClient) -> None:
    ov = new_live_site(test_client)
    test_client.delete(f"/api/partners/overlays/{ov['overlay_id']}")
    assert new_live_site(test_client)["facility_id"] == "LIVE_002"


def test_old_database_is_upgraded_without_losing_data(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    db.init_state_db(path, seed=False)
    with sqlite3.connect(path) as raw:  # rebuild the pre-Stage 0 shape
        raw.execute("DROP TABLE id_counters")
        for col in ("site_name", "country", "supply_bucket"):
            raw.execute(f"ALTER TABLE rfq_dispatches DROP COLUMN {col}")
        raw.execute("INSERT INTO rfq_packs VALUES ('R1', NULL, 'CODE', '{}', 'open', 'now')")
        raw.execute(
            "INSERT INTO rfq_dispatches (dispatch_id, rfq_id, token, facility_id, provider_id, provider_name,"
            " status, updated_at) VALUES ('D1', 'R1', 'tok', 'LIVE_004', 'P', 'Prov', 'pending', 'now')"
        )
    raw.close()
    db.init_state_db(path, seed=False)
    db.init_state_db(path, seed=False)  # safe to run on every start
    with db.get_state_conn(path) as conn:
        row = conn.execute("SELECT * FROM rfq_dispatches").fetchone()
        assert row["provider_name"] == "Prov" and row["site_name"] is None
        assert db.next_live_facility_id(conn) == "LIVE_005"


# ── 0.10 Safe spreadsheets (F-13) ──


@pytest.mark.parametrize("name", ["=1+1 Evil", "+SUM(A1)", "-2+3", "@cmd"])
def test_external_text_is_never_a_formula(test_client: TestClient, name: str) -> None:
    fid = new_live_site(test_client, provider_name=name, site_name=name)["facility_id"]
    wb = export(
        test_client,
        {
            "facility_ids": [fid, "IND_001"],
            "client_name": name,
            "anonymized_code": name,
            "is_confidential": False,
            "compliance_required": [name],
            "brokerage_scenario": SCENARIO,
            "brokerage_items": [{"provider_name": name, "wholesale_usd_hr": 4.0}],
        },
    )
    for ws in wb.worksheets[:3]:
        for cell in (c for row in ws.iter_rows() for c in row):
            assert cell.data_type != "f", f"{ws.title}!{cell.coordinate} = {cell.value}"
    ws4 = wb["ESDS Brokerage Margin"]
    hits = [c for row in ws4.iter_rows() for c in row if c.value == name]
    assert hits and all(c.data_type == "s" for c in hits)
    assert wb["Executive Shortlist"]["C6"].value == name or wb["Executive Shortlist"]["C5"].value == name


def _evaluate(ws: Any, ref: str, depth: int = 0) -> Any:
    """Tiny evaluator for the margin sheet's own formulas (+ - * / SUM IF)."""
    assert depth < 30
    value = ws[ref].value
    if not (isinstance(value, str) and ws[ref].data_type == "f"):
        return value
    expr = value[1:].replace("$", "")

    def rng(m: re.Match[str]) -> str:
        cells = [c.coordinate for row in ws[m.group(1)] for c in row]
        return "(" + "+".join(f"({_evaluate(ws, c, depth + 1)!r})" for c in cells) + ")"

    expr = re.sub(r"SUM\(([A-Z]+\d+:[A-Z]+\d+)\)", rng, expr)
    expr = re.sub(r"\b([A-Z]+\d+)\b", lambda m: repr(_evaluate(ws, m.group(1), depth + 1)), expr)
    cond = re.fullmatch(r"IF\((.+?)=(.+?),(.+),(.+)\)", expr)
    if cond:
        expr = f"({cond.group(3)}) if {cond.group(1)}=={cond.group(2)} else ({cond.group(4)})"
    return eval(expr, {"__builtins__": {}})  # noqa: S307 - our own generated formulas


def test_margin_sheet_formulas_calculate(test_client: TestClient) -> None:
    ws = export(
        test_client,
        {
            "facility_ids": ["IND_001"],
            "brokerage_scenario": SCENARIO,
            "brokerage_items": [{"provider_name": "A", "wholesale_usd_hr": 4.0}],
        },
    )["ESDS Brokerage Margin"]
    formulas = [c.coordinate for row in ws.iter_rows() for c in row if c.data_type == "f"]
    values = {ref: _evaluate(ws, ref) for ref in formulas}
    assert len(values) > 10 and all(isinstance(v, (int, float)) for v in values.values())
    sim = test_client.post("/api/brokerage/simulate", json=SCENARIO).json()
    for key in ("wholesale_total_usd", "total_uplift_usd", "client_total_usd"):
        assert any(v == pytest.approx(sim[key], rel=1e-9) for v in values.values()), key
    # The multi-vendor row uses the same markup as the main calculation
    vendor = next(c.row for row in ws.iter_rows() for c in row if c.value == "A" and c.column == 1)
    assert values[f"D{vendor}"] == pytest.approx(sim["client_total_usd"], rel=1e-9)


@pytest.mark.parametrize("bad", ["captive", "NOPE_1"])
def test_export_and_rfq_reject_bad_ids(test_client: TestClient, bad: str) -> None:
    if bad == "captive":
        with db.get_atlas_conn() as conn:
            bad = conn.execute(
                "SELECT facility_id FROM facilities WHERE supply_bucket = 'captive_intel' LIMIT 1"
            ).fetchone()[0]
    assert test_client.post("/api/export/boq", json={"facility_ids": ["IND_001", bad]}).status_code == 400
    assert create_rfq(test_client, facility_ids=["IND_001", bad]).status_code == 400


def test_unicode_reference_code_exports(test_client: TestClient) -> None:
    export(test_client, {"facility_ids": ["IND_001"], "anonymized_code": 'बैंक "X"\r\n'})


# ── 0.11 Config order (F-14) ──


def test_one_fx_rate_everywhere(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for rate in ("91.5", "85"):
        monkeypatch.setenv("USD_TO_INR_RATE", rate)
        radar = test_client.get("/api/analytics/demand-radar").json()
        desk = test_client.post("/api/brokerage/simulate", json=SCENARIO).json()
        ui = test_client.get("/api/brokerage/defaults").json()
        assert f'"usd_to_inr_rate": {float(rate)}' in str(radar).replace("'", '"')
        assert desk["fx_usd_to_inr"] == ui["fx_usd_to_inr"] == float(rate)


@pytest.mark.parametrize("bad", ["", "abc", "nan", "inf", "0", "-3"])
def test_bad_fx_rate_falls_back(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("USD_TO_INR_RATE", bad)
    assert config.get_fx_rate() == 85.0


def test_dotenv_is_loaded_before_db_paths_are_read(tmp_path: Path) -> None:
    """A fresh process with a stub `.env` loader proves the import order."""
    code = (
        "import os, dotenv\n"
        "def fake(*a, **k): os.environ['STATE_DB_PATH'] = r'%s'; os.environ['USD_TO_INR_RATE'] = '90'\n"
        "dotenv.load_dotenv = fake\n"
        "import backend.main\n"
        "from backend import config, db\n"
        "print(db.STATE_DB_PATH, config.get_fx_rate())\n" % (tmp_path / "env.db")
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=db.REPO_ROOT, capture_output=True, text=True, timeout=60, check=True
    ).stdout
    assert out.strip() == f"{tmp_path / 'env.db'} 90.0"


# ── 0.12 Honest form defaults (F-15) ──


def test_quote_needs_real_numbers_and_defaults_to_unverified(test_client: TestClient) -> None:
    token = create_rfq(test_client).json()["dispatches"][0]["token"]
    for field in QUOTE:
        partial = {k: v for k, v in QUOTE.items() if k != field}
        assert test_client.post(f"/api/rfq/token/{token}/quote", json=partial).status_code == 422
    done = test_client.post(f"/api/rfq/token/{token}/quote", json=QUOTE).json()["dispatch"]
    assert done["interconnect_confirmed"] == "unverified_confirm_rfq"
    assert done["spare_node_pct"] is None


def test_supplier_forms_start_blank_and_have_no_internal_link() -> None:
    src = db.REPO_ROOT / "frontend" / "src" / "components"
    quote = (src / "VendorQuotePage.jsx").read_text(encoding="utf-8")
    claim = (src / "PartnerClaimPage.jsx").read_text(encoding="utf-8")
    for field in ("quoted_usd_hr", "handover_weeks", "sla_uptime_pct"):
        assert f"{field}: ''," in quote
    for field in ("wholesale_usd_hr", "handover_weeks", "available_gpu_count", "available_gpu_model"):
        assert f"{field}: ''," in claim
    for page in (quote, claim):
        assert "interconnect_confirmed: 'unverified_confirm_rfq'" in page
        assert 'href="/"' not in page
        assert "benchmark_usd_hr" not in page
