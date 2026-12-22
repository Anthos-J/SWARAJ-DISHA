"""Automated tests for Phase 2: Modules 2A (Pricing ML + Brokerage Margin) & 2B (Partner Live Overlay).

Verifies all 5 approved Phase 2 safeguards plus atlas.db immutability.
"""

from __future__ import annotations

import hashlib
import io
import sqlite3
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.db import ATLAS_DB_PATH, STATE_DB_PATH, get_state_conn, init_state_db
from backend.engine import compute_brokerage_margin
from backend.main import app
from backend.pricing_ml import get_pricing_evaluator
from backend.schemas import BrokerageSimulationRequest

client = TestClient(app)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.fixture(autouse=True)
def _ensure_state_db():
    init_state_db(seed=True)
    yield


def _cleanup_submission_and_overlay(sub_ids: list[str], overlay_ids: list[str]) -> None:
    with get_state_conn(STATE_DB_PATH) as conn:
        for oid in overlay_ids:
            conn.execute("DELETE FROM live_facility_overlays WHERE overlay_id = ?", (oid,))
        for sid in sub_ids:
            conn.execute("DELETE FROM live_facility_overlays WHERE submission_id = ?", (sid,))
            conn.execute("DELETE FROM partner_submissions WHERE submission_id = ?", (sid,))


def _cleanup_rfq(rfq_id: str) -> None:
    with get_state_conn(STATE_DB_PATH) as conn:
        conn.execute("DELETE FROM rfq_packs WHERE rfq_id = ?", (rfq_id,))


# ── Module 2A: Fair-Market Quote ML Tests ──


def test_pricing_ml_clean_training_and_strict_join() -> None:
    """Safeguard #4: Exact 1,021 clean rows and exact 327 imputed rows via amcompute_gpu_label."""
    ev = get_pricing_evaluator()
    stats = ev.get_model_stats()
    assert stats.training_rows == 1021
    assert stats.outlier_rows_excluded == 68
    assert stats.imputed_row_count == 327
    assert stats.cv_r2 >= 0.70
    assert stats.cv_mae_usd_hr <= 1.25


def test_pricing_ml_ground_truth_vectors() -> None:
    ev = get_pricing_evaluator()

    # B300 reserved_3yr_plus (n=14, empirical median=$5.05)
    low = ev.evaluate_quote("B300", "reserved_3yr_plus", 4.10)
    assert low.sample_count == 14
    assert low.method == "empirical_plus_ml"
    assert low.verdict == "Strong Deal"
    assert low.delta_pct == pytest.approx(-18.8, abs=0.2)

    mid = ev.evaluate_quote("B300", "reserved_3yr_plus", 5.05)
    assert mid.verdict == "Fair Market"
    assert abs(mid.delta_pct) <= 0.5

    high = ev.evaluate_quote("B300", "reserved_3yr_plus", 8.50)
    assert high.verdict == "Above Market"
    assert high.delta_pct > 50.0

    # Sparse SKUs (<5 samples) -> ml_ridge_estimate
    gb200 = ev.evaluate_quote("GB200", "reserved_3yr_plus", 5.20)
    assert gb200.sample_count < 5
    assert gb200.method == "ml_ridge_estimate"
    assert gb200.benchmark_usd_hr > 0
    assert gb200.verdict == "Fair Market"

    mi355_fair = ev.evaluate_quote("MI355X", "reserved_1yr", 3.80)
    assert mi355_fair.sample_count < 5
    assert mi355_fair.method == "ml_ridge_estimate"
    assert mi355_fair.benchmark_usd_hr > 0
    # Strict Ridge+StandardScaler pipeline yields ~$4.14/hr benchmark -> $3.80 (-8.1%) is Fair Market
    assert mi355_fair.verdict == "Fair Market"
    mi355_strong = ev.evaluate_quote("MI355X", "reserved_1yr", 3.50)
    assert mi355_strong.verdict == "Strong Deal"
    mi355_high = ev.evaluate_quote("MI355X", "reserved_1yr", 5.50)
    assert mi355_high.verdict == "Above Market"

    # H100 SXM reserved_1yr (n=10, empirical median=$2.465)
    h100 = ev.evaluate_quote("H100 SXM", "reserved_1yr", 2.50)
    assert h100.sample_count == 10
    assert h100.method == "empirical_plus_ml"
    assert h100.verdict == "Fair Market"


def test_pricing_endpoints_and_validation() -> None:
    stats_resp = client.get("/api/pricing/model-stats")
    assert stats_resp.status_code == 200
    assert stats_resp.json()["training_rows"] == 1021
    assert stats_resp.json()["imputed_row_count"] == 327

    ok_resp = client.post(
        "/api/pricing/evaluate-quote",
        json={"gpu_label": "B300", "commitment_tier": "reserved_3yr_plus", "quoted_usd_hr": 4.10},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["verdict"] == "Strong Deal"

    bad_resp = client.post(
        "/api/pricing/evaluate-quote",
        json={"gpu_label": "B300", "commitment_tier": "reserved_3yr_plus", "quoted_usd_hr": 0},
    )
    assert bad_resp.status_code == 422


# ── Module 2A: Brokerage Margin & Excel 3-vs-4 Sheet Export ──


def test_brokerage_margin_worked_example() -> None:
    req = BrokerageSimulationRequest(
        gpu_label="B300",
        gpu_count=64,
        contract_months=36,
        wholesale_usd_hr=4.10,
        fx_usd_to_inr=85.0,
        wholesale_spread_pct=6.0,
        include_swaraj_portable_cloud=True,
        include_swaraj_bodhi_aiops=True,
        include_managed_security=True,
        include_fx_hedge_buffer=True,
    )
    res = compute_brokerage_margin(req)
    assert res.total_gpu_hours == 1681920
    assert res.wholesale_total_usd == pytest.approx(6895872.00, abs=0.01)
    assert res.swaraj_cloud_usd == pytest.approx(551669.76, abs=0.01)
    assert res.swaraj_bodhi_usd == pytest.approx(344793.60, abs=0.01)
    assert res.managed_security_usd == pytest.approx(275834.88, abs=0.01)
    assert res.fx_hedge_usd == pytest.approx(206876.16, abs=0.01)
    assert res.spread_usd == pytest.approx(413752.32, abs=0.01)
    assert res.total_uplift_usd == pytest.approx(1792926.72, abs=0.01)
    assert res.client_total_usd == pytest.approx(8688798.72, abs=0.01)
    assert res.effective_client_usd_hr == pytest.approx(5.1660, abs=0.0005)
    assert res.effective_client_inr_hr == pytest.approx(439.11, abs=0.05)
    assert res.total_markup_pct == pytest.approx(26.0, abs=0.01)
    assert res.gross_margin_pct == pytest.approx(20.63, abs=0.01)
    assert res.client_total_inr_cr == pytest.approx(73.85, abs=0.02)

    api_resp = client.post("/api/brokerage/simulate", json=req.model_dump())
    assert api_resp.status_code == 200
    assert api_resp.json()["gross_margin_pct"] == 20.63


def test_boq_export_3_vs_4_sheets() -> None:
    base_payload = {
        "facility_ids": ["ESDS_002", "IND_003"],
        "gpu_label": "B300",
        "gpu_count": 64,
        "contract_months": 36,
    }
    r3 = client.post("/api/export/boq", json=base_payload)
    assert r3.status_code == 200
    wb3 = openpyxl.load_workbook(io.BytesIO(r3.content))
    assert wb3.sheetnames == ["Executive Shortlist", "3-Year Rent vs Build TCO", "Blind RFQ Spec Sheet"]

    r4 = client.post(
        "/api/export/boq",
        json={
            **base_payload,
            "brokerage_scenario": {
                "gpu_label": "B300",
                "gpu_count": 64,
                "contract_months": 36,
                "wholesale_usd_hr": 4.10,
                "fx_usd_to_inr": 85.0,
                "wholesale_spread_pct": 6.0,
            },
        },
    )
    assert r4.status_code == 200
    wb4 = openpyxl.load_workbook(io.BytesIO(r4.content), data_only=False)
    assert "ESDS Brokerage Margin" in wb4.sheetnames
    assert len(wb4.sheetnames) == 4
    ws4 = wb4["ESDS Brokerage Margin"]
    assert "INTERNAL" in str(ws4["A1"].value)
    # Confirm live Excel formula cells exist
    formulas = [str(cell.value) for row in ws4.iter_rows() for cell in row if isinstance(cell.value, str) and cell.value.startswith("=")]
    assert any("SUM(" in f for f in formulas)


def test_rfq_quote_attaches_fair_price_eval() -> None:
    rfq_id = None
    try:
        cr = client.post(
            "/api/rfq/create",
            json={
                "facility_ids": ["IND_003"],
                "gpu_label": "B300",
                "gpu_count": 64,
                "contract_months": 36,
            },
        )
        assert cr.status_code == 200
        rfq_id = cr.json()["rfq_id"]
        token = cr.json()["dispatches"][0]["token"]

        qr = client.post(
            f"/api/rfq/token/{token}/quote",
            json={
                "quoted_usd_hr": 4.10,
                "commitment_offered": "3-Year Reserved",
                "handover_weeks": 6,
                "sla_uptime_pct": 99.95,
                "spare_node_pct": 5.0,
                "interconnect_confirmed": "InfiniBand NDR",
            },
        )
        assert qr.status_code == 200
        assert qr.json()["fair_price_eval"]["verdict"] == "Strong Deal"
        assert qr.json()["fair_price_eval"]["gpu_label"] == "B300"

        det = client.get(f"/api/rfq/{rfq_id}")
        assert det.status_code == 200
        eval_obj = det.json()["dispatches"][0]["fair_price_eval"]
        assert eval_obj["verdict"] == "Strong Deal"
        assert eval_obj["commitment_tier"] == "reserved_3yr_plus"
    finally:
        if rfq_id:
            _cleanup_rfq(rfq_id)


# ── Module 2B: Partner Claim, Safeguards #1-#3, Live Overlay & Graduation ──


def test_partner_validations_captive_and_bounds() -> None:
    # captive_intel rejected
    cap_resp = client.post(
        "/api/partners/submissions",
        json={
            "submission_type": "claim_existing_pin",
            "facility_id": "EPC_001",
            "available_gpu_model": "B300",
            "available_gpu_count": 64,
            "contact_name": "Test Ops",
            "contact_email": "ops@test.example",
        },
    )
    assert cap_resp.status_code == 400
    assert "captive" in cap_resp.json()["detail"].lower()

    # Out-of-range latitude -> 422
    oob_resp = client.post(
        "/api/partners/submissions",
        json={
            "submission_type": "new_facility",
            "provider_name": "BadGeo Corp",
            "site_name": "Nowhere DC",
            "country": "Finland",
            "city_or_region": "Helsinki",
            "lat": 120.0,
            "lng": 24.9,
            "available_gpu_model": "H200",
            "available_gpu_count": 32,
            "contact_name": "Test Ops",
            "contact_email": "ops@test.example",
        },
    )
    assert oob_resp.status_code == 422

    # Bad evidence_url scheme -> 422
    url_resp = client.post(
        "/api/partners/submissions",
        json={
            "submission_type": "claim_existing_pin",
            "facility_id": "IND_003",
            "available_gpu_model": "B300",
            "available_gpu_count": 64,
            "evidence_url": "ftp://evil.example/doc",
            "contact_name": "Test Ops",
            "contact_email": "ops@test.example",
        },
    )
    assert url_resp.status_code == 422


def test_claim_existing_pin_repeat_upsert_and_engine_boost() -> None:
    """Safeguard #3: Claim IND_003, approve, double-approve->409, repeat claim updates cleanly."""
    atlas_hash_before = _sha256(ATLAS_DB_PATH)
    sub_ids: list[str] = []
    ovl_ids: list[str] = []
    try:
        s1 = client.post(
            "/api/partners/submissions",
            json={
                "submission_type": "claim_existing_pin",
                "facility_id": "IND_003",
                "available_gpu_model": "B300",
                "available_gpu_count": 128,
                "wholesale_usd_hr": 5.20,
                "commitment_offered": "3-Year Reserved",
                "handover_weeks": 4,
                "interconnect_confirmed": "InfiniBand",
                "energized_mw_live": 12.0,
                "evidence_url": "https://www.e2enetworks.com/proof1",
                "contact_name": "E2E Ops",
                "contact_email": "ops@e2e.example",
            },
        )
        assert s1.status_code == 200
        sub1 = s1.json()["submission"]["submission_id"]
        sub_ids.append(sub1)

        a1 = client.post(f"/api/partners/submissions/{sub1}/approve", json={"reviewer_notes": "Verified v1"})
        assert a1.status_code == 200
        ovl_ids.append(a1.json()["overlay"]["overlay_id"])

        # Double approve -> 409 Conflict
        dup = client.post(f"/api/partners/submissions/{sub1}/approve")
        assert dup.status_code == 409

        # Check /api/map & /api/facilities/IND_003
        map_data = client.get("/api/map").json()
        ind3 = next(f["properties"] for f in map_data["features"] if f["properties"]["facility_id"] == "IND_003")
        assert ind3["has_live_overlay"] is True
        assert ind3["provenance_badge"] == "Partner-Verified Live"
        assert ind3["energized_mw"] == 12.0

        dos = client.get("/api/facilities/IND_003").json()
        assert dos["live_overlay"]["submission_id"] == sub1
        assert dos["live_overlay"]["available_gpu_count"] == 128

        # Check engine boost (trust + readiness + verified interconnect)
        mr = client.post(
            "/api/briefs/match",
            json={
                "client_name": "Overlay Boost Test",
                "workload_type": "pre_training",
                "model_params_b": 70,
                "requested_gpu": "B300",
                "requested_gpu_count": 64,
                "residency_country": "India",
                "timeline_weeks": 13,
            },
        ).json()
        # Clean up brief created by match
        with get_state_conn(STATE_DB_PATH) as conn:
            conn.execute("DELETE FROM client_briefs WHERE brief_id = ?", (mr["brief_id"],))
        ind3_match = next(m for m in mr["matches"] if m["facility_id"] == "IND_003")
        assert ind3_match["has_live_overlay"] is True
        assert ind3_match["sub_scores"]["readiness"] >= 92.0
        assert ind3_match["pricing"]["interconnect"] == "InfiniBand"
        assert any("Partner-Verified Live: 128× B300 ready in 4 wks" in r for r in ind3_match["reasons"])

        # Safeguard #3: Repeat claim on IND_003 replaces submission_id and all fields cleanly
        s2 = client.post(
            "/api/partners/submissions",
            json={
                "submission_type": "claim_existing_pin",
                "facility_id": "IND_003",
                "available_gpu_model": "B300",
                "available_gpu_count": 256,
                "wholesale_usd_hr": 4.50,
                "commitment_offered": "3-Year Reserved",
                "handover_weeks": 2,
                "interconnect_confirmed": "NVLink",
                "energized_mw_live": 18.0,
                "evidence_url": "https://www.e2enetworks.com/proof2",
                "contact_name": "E2E Ops",
                "contact_email": "ops@e2e.example",
            },
        )
        assert s2.status_code == 200
        sub2 = s2.json()["submission"]["submission_id"]
        sub_ids.append(sub2)

        a2 = client.post(f"/api/partners/submissions/{sub2}/approve", json={"reviewer_notes": "Updated v2"})
        assert a2.status_code == 200
        ovl_ids.append(a2.json()["overlay"]["overlay_id"])

        dos2 = client.get("/api/facilities/IND_003").json()
        assert dos2["live_overlay"]["submission_id"] == sub2
        assert dos2["live_overlay"]["available_gpu_count"] == 256
        assert dos2["live_overlay"]["wholesale_usd_hr"] == 4.50
        assert dos2["live_overlay"]["interconnect_confirmed"] == "NVLink"
        assert dos2["live_overlay"]["energized_mw_live"] == 18.0
        assert dos2["live_overlay"]["evidence_url"] == "https://www.e2enetworks.com/proof2"
    finally:
        _cleanup_submission_and_overlay(sub_ids, ovl_ids)
    assert _sha256(ATLAS_DB_PATH) == atlas_hash_before


def test_graduate_unmapped_verda_and_canonical_indosat_and_new_facility() -> None:
    """Safeguards #1 & #2: PRV_VERDA->LIVE_001 (91->90), PRV_INDOSAT keeps sovereign_ai_factory, new_facility gets PRV_LIVE_*."""
    sub_ids: list[str] = []
    ovl_ids: list[str] = []
    try:
        base_map_count = client.get("/api/map").json()["meta"]["kpis"]["matchable_sites"]
        base_unmapped = client.get("/api/providers?unmapped_only=true").json()["meta"]["total_unmapped"]
        assert base_unmapped == 91

        # 1) Graduate PRV_VERDA -> Helsinki
        sv = client.post(
            "/api/partners/submissions",
            json={
                "submission_type": "map_unmapped_provider",
                "provider_id": "PRV_VERDA",
                "supply_bucket": "neocloud",
                "country": "Finland",
                "city_or_region": "Helsinki",
                "lat": 60.1699,
                "lng": 24.9384,
                "available_gpu_model": "B300",
                "available_gpu_count": 64,
                "wholesale_usd_hr": 4.20,
                "handover_weeks": 3,
                "interconnect_confirmed": "InfiniBand",
                "contact_name": "Verda Ops",
                "contact_email": "ops@verda.example",
            },
        )
        assert sv.status_code == 200
        sv_id = sv.json()["submission"]["submission_id"]
        sub_ids.append(sv_id)
        av = client.post(f"/api/partners/submissions/{sv_id}/approve")
        assert av.status_code == 200
        verda_fid = av.json()["overlay"]["facility_id"]
        verda_oid = av.json()["overlay"]["overlay_id"]
        ovl_ids.append(verda_oid)
        assert verda_fid == "LIVE_001"

        assert client.get("/api/map").json()["meta"]["kpis"]["matchable_sites"] == base_map_count + 1
        unm_after = client.get("/api/providers?unmapped_only=true").json()
        assert unm_after["meta"]["total_unmapped"] == 90
        assert all(p["provider_id"] != "PRV_VERDA" for p in unm_after["providers"])

        # Dossier inherits all 45 clean offerings from atlas.db
        vd = client.get("/api/facilities/LIVE_001").json()
        assert len(vd["clean_offerings"]) == 45
        assert vd["facility"]["coord_precision"] == "partner_verified"

        # 2) Safeguard #1: PRV_INDOSAT keeps canonical sovereign_ai_factory even if payload sends 'neocloud'
        si = client.post(
            "/api/partners/submissions",
            json={
                "submission_type": "map_unmapped_provider",
                "provider_id": "PRV_INDOSAT",
                "supply_bucket": "neocloud",  # attempt wrong bucket
                "country": "Indonesia",
                "city_or_region": "Jakarta",
                "lat": -6.2088,
                "lng": 106.8456,
                "available_gpu_model": "H100 SXM",
                "available_gpu_count": 32,
                "contact_name": "Indosat Ops",
                "contact_email": "ops@indosat.example",
            },
        )
        assert si.status_code == 200
        assert si.json()["submission"]["supply_bucket"] == "sovereign_ai_factory"
        si_id = si.json()["submission"]["submission_id"]
        sub_ids.append(si_id)
        ai = client.post(f"/api/partners/submissions/{si_id}/approve")
        assert ai.status_code == 200
        assert ai.json()["overlay"]["supply_bucket"] == "sovereign_ai_factory"
        ovl_ids.append(ai.json()["overlay"]["overlay_id"])

        # 3) Safeguard #2: new_facility without provider_id gets PRV_LIVE_<SLUG>
        sn = client.post(
            "/api/partners/submissions",
            json={
                "submission_type": "new_facility",
                "provider_name": "Nordic Tensor Labs",
                "site_name": "Oslo Hydro Pod 1",
                "country": "Norway",
                "city_or_region": "Oslo",
                "lat": 59.9139,
                "lng": 10.7522,
                "available_gpu_model": "B200",
                "available_gpu_count": 64,
                "contact_name": "Nordic Ops",
                "contact_email": "ops@nordictensor.example",
            },
        )
        assert sn.status_code == 200
        sn_id = sn.json()["submission"]["submission_id"]
        sub_ids.append(sn_id)
        an = client.post(f"/api/partners/submissions/{sn_id}/approve")
        assert an.status_code == 200
        assert an.json()["overlay"]["provider_id"] == "PRV_LIVE_NORDIC_TENSOR_LABS"
        ovl_ids.append(an.json()["overlay"]["overlay_id"])

        # Rollback Verda overlay restores 91 unmapped
        del_r = client.delete(f"/api/partners/overlays/{verda_oid}")
        assert del_r.status_code == 200
        assert client.get("/api/providers?unmapped_only=true").json()["meta"]["total_unmapped"] == 90  # Indosat still live
    finally:
        _cleanup_submission_and_overlay(sub_ids, ovl_ids)
    assert client.get("/api/providers?unmapped_only=true").json()["meta"]["total_unmapped"] == 91
