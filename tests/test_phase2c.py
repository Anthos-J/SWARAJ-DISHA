"""Phase 2C: sovereignty scorecard, client-safe partner names and the proposal PDF."""

from __future__ import annotations

import io
import json
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader

from backend import db, sovereignty
from backend.pdf_exporter import ATTRIBUTION, INTERNAL_STAMP, LEGAL_LINE
from tests.test_stage0 import (
    PRESETS,
    SCENARIO,
    WHOLESALE,
    approve_overlay,
    boq_rows,
    create_rfq,
    match,
    new_live_site,
    shortlist_payload,
)

PDF_URL = "/api/export/proposal-pdf"


def score(client: TestClient, *ids: str, **extra: Any) -> dict[str, Any]:
    resp = client.post("/api/sovereignty/scorecard", json={"facility_ids": list(ids), **extra})
    assert resp.status_code == 200, resp.text
    return resp.json()


def site(client: TestClient, fid: str, **extra: Any) -> dict[str, Any]:
    return score(client, fid, **extra)["sites"][0]


def pillar(card: dict[str, Any], key: str) -> dict[str, Any]:
    return next(p for p in card["pillars"] if p["key"] == key)


def all_matchable_ids() -> list[str]:
    with db.get_atlas_conn() as conn:
        return [r[0] for r in conn.execute("SELECT facility_id FROM facilities WHERE is_matchable = 1")]


def captive_id() -> str:
    with db.get_atlas_conn() as conn:
        return conn.execute(
            "SELECT facility_id FROM facilities WHERE supply_bucket = 'captive_intel' LIMIT 1"
        ).fetchone()[0]


def proposal(client: TestClient, payload: dict[str, Any]) -> tuple[PdfReader, list[str], Any]:
    resp = client.post(PDF_URL, json=payload)
    assert resp.status_code == 200, resp.text
    reader = PdfReader(io.BytesIO(resp.content))
    return reader, [re.sub(r"\s+", " ", p.extract_text()) for p in reader.pages], resp


# ── Reference data ──


def test_registers_are_complete() -> None:
    for entry in sovereignty.load_regulations().values():
        assert entry["claim"] and entry["source_url"].startswith("https://") and entry["date_checked"]
        assert entry["approver"] is None  # D5: only a named person at ESDS may fill this in
    with db.get_atlas_conn() as conn:
        known = {r[0] for r in conn.execute("SELECT provider_id FROM providers")}
        used = {
            t.strip().lower()
            for r in conn.execute("SELECT compliance_tags FROM facilities WHERE is_matchable = 1")
            for t in (r[0] or "").split(";")
            if t.strip()
        }
    operators = sovereignty.load_operators()
    assert set(operators) <= known
    for op in operators.values():
        assert op["source_url"].startswith("https://")
        assert (op["parent_country"] is None) == (op["control"] in ("undisclosed", "joint_venture"))
    tags, labels = sovereignty.load_tag_dictionary()
    assert used <= set(tags)
    required = {t for sets in sovereignty.REQUIRED_TAGS.values() for req in sets.values() for t in req}
    assert required <= set(labels)


def test_only_some_tag_kinds_earn_points() -> None:
    tags, _ = sovereignty.load_tag_dictionary()
    for name, meaning in tags.items():
        if meaning["kind"] in ("listing", "geography", "descriptor"):
            assert meaning["satisfies"] == [], name
    assert sovereignty._tag_credit("RBI", ["BFSI", "Not_RBI", "RBI_Pending"], []) == (0.0, "none")
    assert sovereignty._tag_credit("RBI", ["rbi"], [])[0] == 1.0
    assert sovereignty._tag_credit("MeitY", ["MeitY_Aligned"], [])[0] == 0.5


# ── Scoring rules ──


def test_weights_and_band_edges() -> None:
    assert sum(w for _, _, w in sovereignty.PILLARS) == 100
    assert [sovereignty.band_for(x) for x in (54, 54.9, 55, 79, 79.9, 80)] == [
        "Gap", "Gap", "Conditional", "Conditional", "Conditional", "Pass",
    ]


@pytest.mark.parametrize(
    ("fid", "overall", "band"),
    [("ESDS_002", 95.5, "Pass"), ("IND_006", 91.5, "Pass"), ("IND_001", 79.5, "Conditional"), ("AMC_019", 46.0, "Gap")],
)
def test_frozen_bfsi_scores(test_client: TestClient, fid: str, overall: float, band: str) -> None:
    card = site(test_client, fid, sector="bfsi")
    assert (card["overall_score"], card["overall_band"]) == (overall, band)


def test_esds_expected_results(test_client: TestClient) -> None:
    for fid in ("ESDS_005", "ESDS_006"):
        assert "RBI outsourcing compliance: not listed." in pillar(
            site(test_client, fid, sector="bfsi"), "regulatory_alignment"
        )["gaps"]
    for fid in ("ESDS_007", "ESDS_008"):
        card = site(test_client, fid, sector="bfsi")
        assert pillar(card, "operations")["band"] == "Gap"
        assert any("aligned, not empanelled" in g for g in pillar(card, "regulatory_alignment")["gaps"])
        assert card["overall_score"] >= 80 and card["overall_band"] == "Conditional"
    sydney = site(test_client, "ESDS_001")
    assert pillar(sydney, "data_residency")["band"] == "Gap" and sydney["overall_band"] != "Pass"


@pytest.mark.parametrize("target", ["India", "EU", "Germany", "UAE", "Saudi Arabia", "Japan"])
def test_rules_hold_for_every_site(test_client: TestClient, target: str) -> None:
    ids = all_matchable_ids()
    for start in range(0, len(ids), 5):
        for card in score(test_client, *ids[start : start + 5], target_residency=target, sector="bfsi")["sites"]:
            fid = card["facility_id"]
            assert card["overall_with_wrapper"] >= card["overall_without_wrapper"], fid
            assert all(0 <= p["score"] <= 100 for p in card["pillars"]), fid
            if pillar(card, "data_residency")["band"] != "Pass" or pillar(card, "operations")["band"] == "Gap":
                assert card["band_without_wrapper"] != "Pass" and card["band_with_wrapper"] != "Pass", fid


def test_wrapper_changes_only_control_and_billing(test_client: TestClient) -> None:
    plain = site(test_client, "IND_014", sector="bfsi")
    wrapped = site(test_client, "IND_014", sector="bfsi", include_esds_wrapper=True)
    changed = {a["key"] for a, b in zip(plain["pillars"], wrapped["pillars"]) if a["score"] != b["score"]}
    assert changed == {"control_jurisdiction", "inr_billing"}
    assert pillar(wrapped, "control_jurisdiction")["score"] == 52 and pillar(wrapped, "inr_billing")["score"] == 80
    assert wrapped["overall_score"] == plain["overall_with_wrapper"]


def test_foreign_parent_is_not_treated_as_indian(test_client: TestClient) -> None:
    for fid, country in (("IND_001", "Cayman Islands"), ("IND_005", "United States"), ("IND_014", "Japan")):
        control = pillar(site(test_client, fid), "control_jurisdiction")
        assert control["score"] == 40 and country in control["gaps"][0]
    for fid in ("AMC_008", "IND_015"):  # unknown owner, shared control
        assert pillar(site(test_client, fid), "control_jurisdiction")["score"] == 60
    # The Indian operator earns no home advantage when data must stay in the EU
    assert pillar(site(test_client, "ESDS_002", target_residency="EU"), "control_jurisdiction")["score"] == 40


def test_partner_text_never_counts_as_certified(test_client: TestClient) -> None:
    fid = new_live_site(test_client, compliance_notes="RBI, MeitY, India_Data_Residency")["facility_id"]
    card = pillar(site(test_client, fid, sector="bfsi"), "regulatory_alignment")
    assert card["score"] == 70  # every requirement at half credit
    assert any(e["text"].startswith("Partner-stated, not independently verified") for e in card["evidence"])
    other = new_live_site(test_client, provider_name="B", site_name="B", compliance_notes="We are not RBI approved")
    assert pillar(site(test_client, other["facility_id"], sector="bfsi"), "regulatory_alignment")["score"] == 40


def test_partner_notes_do_not_raise_a_listed_site_above_half_credit(test_client: TestClient) -> None:
    before = pillar(site(test_client, "IND_003", sector="bfsi"), "regulatory_alignment")["score"]
    approve_overlay(test_client, compliance_notes="RBI; MeitY")
    after = pillar(site(test_client, "IND_003", sector="bfsi"), "regulatory_alignment")["score"]
    assert (before, after) == (60, 80)


def test_undefined_target_scores_60_and_cites_nothing(test_client: TestClient) -> None:
    result = score(test_client, "ESDS_002", target_residency="Japan")
    assert pillar(result["sites"][0], "regulatory_alignment")["score"] == 60 and result["citations"] == []


def test_citations_come_from_the_register_and_skip_superseded(test_client: TestClient) -> None:
    result = score(test_client, "ESDS_002", sector="bfsi")
    ids = {c["id"] for c in result["citations"]}
    assert "IN-RBI-OUTSOURCING-2025" in ids and "IN-RBI-IT-OUTSOURCING-2023" not in ids
    assert ids <= set(sovereignty.load_regulations())
    assert not any("RBI" in c["id"] for c in score(test_client, "ESDS_002")["citations"])


def test_bad_requests_are_rejected(test_client: TestClient) -> None:
    url = "/api/sovereignty/scorecard"
    for bad in (captive_id(), "NOPE_1"):
        assert test_client.post(url, json={"facility_ids": ["ESDS_002", bad]}).status_code == 400
        assert test_client.post(PDF_URL, json={"facility_ids": ["ESDS_002", bad]}).status_code == 400
    assert test_client.post(url, json={"facility_ids": []}).status_code == 422
    assert test_client.post(url, json={"facility_ids": ["ESDS_002"] * 6}).status_code == 422
    assert test_client.post(url, json={"facility_ids": ["ESDS_002"], "sector": "space"}).status_code == 422


def test_split_plan_scores_both_legs(test_client: TestClient) -> None:
    plan = match(test_client, "hybrid")["split_plan"]
    result = score(
        test_client,
        "ESDS_002",
        split_training_facility_id=plan["training_leg"]["facility_id"],
        split_inference_facility_id=plan["inference_leg"]["facility_id"],
    )
    split = result["split_plan"]
    assert "de-identified data only" in split["label"]
    assert split["training"]["overall_band"] == "Gap" and split["inference"]["overall_band"] == "Pass"
    assert len(result["sites"]) == 1


# ── RFQ checklist ──


def test_checklist_never_names_a_site_or_partner(test_client: TestClient) -> None:
    ids = [f for f in all_matchable_ids() if f.startswith("IND_")]
    for start in range(0, len(ids), 5):
        result = score(test_client, *ids[start : start + 5], sector="bfsi")
        text = " ".join(result["rfq_checklist"])
        for card in result["sites"]:
            assert card["provider_name"] not in text and card["site_name"] not in text


def test_checklist_reaches_the_supplier_and_is_name_checked(test_client: TestClient) -> None:
    questions = score(test_client, "IND_001", sector="bfsi")["rfq_checklist"]
    created = create_rfq(test_client, sovereignty_questions=questions)
    assert created.status_code == 200, created.text
    token = created.json()["dispatches"][0]["token"]
    shown = test_client.get(f"/api/rfq/token/{token}").json()["spec_snapshot"]["mandatory_rfq_checklist"]
    assert set(questions) <= set(shown) and len(shown) == len(questions) + 4
    named = create_rfq(test_client, client_label="Zenithra Bank", sovereignty_questions=["Will Zenithra audit you?"])
    assert named.status_code == 409


# ── Client files: partner names (D2) ──


def test_client_boq_hides_partner_names(test_client: TestClient) -> None:
    result = match(test_client)
    ids = ["ESDS_002", "IND_001", "IND_007"]
    payload = shortlist_payload(result, ids)

    def text(**extra: Any) -> str:
        resp = test_client.post("/api/export/boq", json={**payload, **extra})
        wb = load_workbook(io.BytesIO(resp.content))
        return " ".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None)

    hidden = text()
    assert "ESDS Nashik DC" in hidden and "Partner A" in hidden and "Partner B" in hidden
    for secret in ("Yotta", "Cyfuture", "IND_001", "IND_007"):
        assert secret not in hidden
        assert secret in text(reveal_partner_names=True)
    assert "Yotta" in text(brokerage_scenario=SCENARIO)  # internal workbook
    assert "Yotta" not in text(brokerage_scenario=SCENARIO, include_internal_sheet=False)


# ── Proposal PDF ──


@pytest.mark.parametrize("preset", list(PRESETS))
@pytest.mark.parametrize("with_rate", [False, True])
def test_client_pdf_is_three_safe_pages(test_client: TestClient, preset: str, with_rate: bool) -> None:
    approve_overlay(test_client)
    result = match(test_client, preset)
    ids = list(dict.fromkeys(["IND_003", *(m["facility_id"] for m in result["matches"])]))[:5]
    extra: dict[str, Any] = {"brokerage_scenario": SCENARIO} if with_rate else {}
    reader, pages, resp = proposal(test_client, shortlist_payload(result, ids, **extra))
    assert len(pages) == 3 and "INTERNAL" not in resp.headers["content-disposition"]
    for i, page in enumerate(pages, start=1):
        assert ATTRIBUTION in page and LEGAL_LINE in page and f"Page {i} of 3" in page

    everything = (" ".join(pages) + str(dict(reader.metadata or {}))).lower()
    for word in ("margin", "spread", "wholesale", "markup", "internal", str(WHOLESALE), "$3.37"):
        assert word not in everything, word
    with db.get_atlas_conn() as conn:
        partners = [
            r[0].lower()
            for r in conn.execute("SELECT provider_name FROM providers WHERE supply_bucket != 'esds_native'")
        ]
    # Names that are ordinary words or sources in the footer would match by accident
    leaked = [p for p in partners if re.search(rf"(?<!\w){re.escape(p)}(?!\w)", everything)]
    assert leaked == []
    for m in result["matches"]:
        if m["facility_id"] in ids and not m["is_esds_native"]:
            assert m["site_name"].lower() not in everything and m["facility_id"].lower() not in everything
    if PRESETS[preset].get("is_confidential"):
        assert PRESETS[preset]["client_name"].lower() not in everything
    assert "₹85 per USD" in pages[2]


def test_pdf_totals_match_excel_and_screen(test_client: TestClient) -> None:
    result = match(test_client)
    # The rate card covers ESDS sites in India, so Sydney is the site without a price
    payload = shortlist_payload(result, ["ESDS_001", "IND_001"])
    _, pages, _ = proposal(test_client, payload)
    row = next(
        r["match"]
        for r in test_client.post("/api/compare/evaluate", json=payload).json()["rows"]
        if r["match"]["facility_id"] == "IND_001"
    )
    wb = load_workbook(io.BytesIO(test_client.post("/api/export/boq", json=payload).content))
    excel = next(r for r in boq_rows(wb, "3-Year Rent vs Build TCO") if "Partner A" in r["Provider / Site"])
    total = row["tco"]["total_rental_usd"]
    assert excel["36-Mo Rental ($)"] == pytest.approx(total, abs=0.02)
    assert f"${total:,.0f}" in pages[2] and f"₹{total * 85 / 1e7:,.2f} Cr" in pages[2]
    assert f"${row['tco']['turnkey_total_usd']:,.0f}" in pages[2]
    assert "Enterprise Quote" in pages[2] and "$0" not in pages[2]


def test_pdf_scorecard_matches_the_screen(test_client: TestClient) -> None:
    result = match(test_client)
    card = site(test_client, "IND_001", sector="bfsi")
    _, pages, _ = proposal(test_client, shortlist_payload(result, ["ESDS_002", "IND_001"]))
    assert f"{card['overall_band']} {card['overall_score']:.1f}" in pages[1]
    assert "banking & financial services" in pages[1] and "RBI (Commercial Banks" in pages[1]


def test_internal_pdf_adds_one_stamped_page(test_client: TestClient) -> None:
    payload = shortlist_payload(match(test_client), ["IND_001"])
    assert test_client.post(PDF_URL, json={**payload, "include_internal_margin": True}).status_code == 400
    _, pages, resp = proposal(
        test_client,
        {**payload, "include_internal_margin": True, "reveal_partner_names": True, "brokerage_scenario": SCENARIO},
    )
    assert len(pages) == 4 and all(INTERNAL_STAMP in p for p in pages)
    assert "INTERNAL" in resp.headers["content-disposition"] and "Yotta" in pages[1]
    sim = test_client.post("/api/brokerage/simulate", json=SCENARIO).json()
    for key in ("wholesale_total_usd", "total_uplift_usd", "client_total_usd"):
        assert f"${sim[key]:,.2f}" in pages[3]
    assert f"{sim['gross_margin_pct']:.2f}%" in pages[3]


def test_pdf_survives_awkward_text(test_client: TestClient) -> None:
    long_name = "Very Long Site Name " * 11
    fid = new_live_site(test_client, provider_name="<b>A&B</b>", site_name=long_name.strip())["facility_id"]
    _, pages, _ = proposal(
        test_client,
        {
            "facility_ids": [fid, "IND_001", "IND_009", "IND_013", "IND_014"],
            "client_name": 'बैंक <font size="90">& Co\x07',
            "is_confidential": False,
            "reveal_partner_names": True,
            "compliance_required": ["<i>x</i>"],
        },
    )
    assert '<font size="90">& Co' in pages[0] and "<i>x</i>" in pages[0]


def test_response_is_json_safe_and_has_no_wholesale(test_client: TestClient) -> None:
    approve_overlay(test_client)
    assert "3.3713" not in json.dumps(score(test_client, "IND_003", sector="bfsi"))
