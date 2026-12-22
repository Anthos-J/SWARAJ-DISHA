"""End-to-end FastAPI TestClient verification across all routers, RFQ loop & Excel export."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook


def test_health_endpoint(test_client: TestClient) -> None:
    resp = test_client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["atlas_db"]["mode"] == "read_only"
    assert body["atlas_db"]["counts"]["providers"] == 201
    assert body["atlas_db"]["counts"]["facilities"] == 202
    assert body["state_db"]["counts"]["client_briefs"] >= 3  # 3 seeded briefs


def test_map_default_isolation_and_overlaps(test_client: TestClient) -> None:
    resp = test_client.get("/api/map")
    assert resp.status_code == 200
    gj = resp.json()
    assert gj["type"] == "FeatureCollection"
    assert len(gj["features"]) == 165
    assert gj["meta"]["kpis"]["matchable_sites"] == 165
    assert gj["meta"]["kpis"]["esds_native_sites"] == 8
    assert gj["meta"]["kpis"]["clean_offerings_total"] == 1021
    assert all(f["properties"]["is_matchable"] == 1 for f in gj["features"])

    # Flipping captive toggle includes captive_intel pins
    resp_cap = test_client.get("/api/map?show_captive=true")
    assert resp_cap.status_code == 200
    assert len(resp_cap.json()["features"]) == 165 + 30


def test_facility_dossier_esds_hq_override_and_clean_split(test_client: TestClient) -> None:
    # ESDS dossier displays Nashik, India HQ override without mutating atlas.db
    resp = test_client.get("/api/facilities/ESDS_002")
    assert resp.status_code == 200
    body = resp.json()
    assert body["facility"]["facility_id"] == "ESDS_002"
    assert body["provider"]["hq_city"] == "Nashik"
    assert "India (7 India DCs + Sydney AI Factory)" in body["provider"]["hq_country"]
    assert body["provider"]["hq_display"] == "Nashik, India (7 India DCs + Sydney AI Factory)"

    # Epoch facility includes chronological timeline rows
    epc = test_client.get("/api/facilities/EPC_019")
    assert epc.status_code == 200
    tl = epc.json()["timelines"]
    assert len(tl) > 0
    dates = [r["date"] for r in tl]
    assert dates == sorted(dates)


def test_providers_directory_unmapped_91_and_esds_override(test_client: TestClient) -> None:
    all_resp = test_client.get("/api/providers")
    assert all_resp.status_code == 200
    body = all_resp.json()
    assert body["meta"]["total_providers"] == 201

    providers = body["providers"]
    # Executive default sort pins ESDS Software Solution at index 0
    assert providers[0]["provider_id"] == "PRV_ESDS"
    assert providers[0]["hq_display"] == "Nashik, India (7 India DCs + Sydney AI Factory)"

    # Spot transparency flags verified strictly from clean offerings
    huddle = next(p for p in providers if p["provider_id"] == "PRV_HUDDLE")
    assert huddle["min_clean_is_spot"] is True
    assert huddle["min_blackwell_is_spot"] is True

    unmapped_resp = test_client.get("/api/providers?unmapped_only=true")
    assert unmapped_resp.status_code == 200
    assert unmapped_resp.json()["meta"]["returned_count"] == 91
    assert all(int(p["has_map_pin"]) == 0 for p in unmapped_resp.json()["providers"])


def test_brief_parse_fallback_and_match_persistence(test_client: TestClient) -> None:
    parse_resp = test_client.post(
        "/api/briefs/parse",
        json={
            "raw_text": "Need 64 NVIDIA B300 GPUs for regulated financial LLM training under RBI & MeitY data residency in India within 90 days.",
            "is_confidential": True,
        },
    )
    assert parse_resp.status_code == 200
    parsed = parse_resp.json()
    assert parsed["spec"]["requested_gpu"] == "B300"
    assert parsed["spec"]["requested_gpu_count"] == 64
    assert parsed["spec"]["residency_country"] == "India"
    assert "RBI" in parsed["spec"]["compliance_required"]
    assert "MeitY" in parsed["spec"]["compliance_required"]

    match_resp = test_client.post("/api/briefs/match", json=parsed["spec"])
    assert match_resp.status_code == 200
    m = match_resp.json()
    assert m["matches"][0]["is_esds_native"] is True
    assert m["matches"][0]["recommendation_badge"] == "PRIMARY RECOMMENDED (ESDS NATIVE)"
    assert all(item["supply_bucket"] != "captive_intel" for item in m["matches"])

    briefs_list = test_client.get("/api/briefs").json()
    assert any(b["brief_id"] == m["brief_id"] for b in briefs_list["briefs"])


def test_rfq_route_order_create_quote_benchmark_loop(test_client: TestClient) -> None:
    # Safeguard #2: /api/rfq/list must NOT be captured by /api/rfq/{rfq_id}
    list_before = test_client.get("/api/rfq/list")
    assert list_before.status_code == 200
    assert "rfqs" in list_before.json()

    create_resp = test_client.post(
        "/api/rfq/create",
        json={
            "facility_ids": ["ESDS_002", "IND_001", "IND_003"],
            "client_label": "Secret Bank Alpha",
            "is_confidential": True,
            "gpu_label": "B300",
            "gpu_count": 64,
            "contract_months": 36,
            "timeline_weeks": 13,
            "compliance_required": ["RBI", "MeitY"],
        },
    )
    assert create_resp.status_code == 200
    rfq = create_resp.json()
    rfq_id = rfq["rfq_id"]
    assert rfq["anonymized_code"].startswith("ESDS-BLIND-")
    assert len(rfq["dispatches"]) == 3

    token = rfq["dispatches"][1]["token"]
    provider_id = rfq["dispatches"][1]["provider_id"]

    # Vendor views anonymized pack (client identity MUST be hidden)
    tok_get = test_client.get(f"/api/rfq/token/{token}")
    assert tok_get.status_code == 200
    assert "Secret Bank Alpha" not in str(tok_get.json())
    assert "CONFIDENTIAL" in tok_get.json()["spec_snapshot"]["client_label"]

    # Vendor submits binding quote
    quote_resp = test_client.post(
        f"/api/rfq/token/{token}/quote",
        json={
            "quoted_usd_hr": 5.45,
            "commitment_offered": "3-Year Reserved",
            "handover_weeks": 6,
            "sla_uptime_pct": 99.95,
            "spare_node_pct": 6.25,
            "interconnect_confirmed": "InfiniBand NDR 400Gbps",
            "vendor_notes": "Dedicated liquid-cooled pod available Q1 2027.",
        },
    )
    assert quote_resp.status_code == 200
    assert quote_resp.json()["dispatch"]["status"] == "quoted"

    # Benchmark record
    bench_resp = test_client.post(
        "/api/benchmarks",
        json={
            "rfq_id": rfq_id,
            "provider_id": provider_id,
            "nccl_busbw_gbps": 348.5,
            "tokens_per_sec": 1920.0,
            "storage_read_gbps": 82.4,
            "thermal_throttle_detected": False,
            "verified_by": "ESDS AI Systems Team",
        },
    )
    assert bench_resp.status_code == 200

    # Deal room reflects both the live quote and benchmark
    detail = test_client.get(f"/api/rfq/{rfq_id}").json()
    quoted_disp = next(d for d in detail["dispatches"] if d["token"] == token)
    assert quoted_disp["status"] == "quoted"
    assert quoted_disp["quoted_usd_hr"] == 5.45
    assert quoted_disp["interconnect_confirmed"] == "InfiniBand NDR 400Gbps"
    assert len(detail["benchmarks"]) == 1
    assert detail["benchmarks"][0]["nccl_busbw_gbps"] == 348.5

    # /list includes the new RFQ
    list_after = test_client.get("/api/rfq/list").json()
    assert any(r["rfq_id"] == rfq_id and r["quoted_count"] == 1 for r in list_after["rfqs"])


def test_export_boq_returns_valid_3_sheet_xlsx(test_client: TestClient) -> None:
    resp = test_client.post(
        "/api/export/boq",
        json={
            "facility_ids": ["ESDS_002", "IND_001", "IND_003"],
            "gpu_label": "B300",
            "gpu_count": 64,
            "contract_months": 36,
            "timeline_weeks": 13,
            "is_confidential": True,
            "compliance_required": ["RBI", "MeitY"],
            "anonymized_code": "ESDS-BLIND-TEST-001",
        },
    )
    assert resp.status_code == 200
    assert (
        resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = load_workbook(io.BytesIO(resp.content))
    assert wb.sheetnames == [
        "Executive Shortlist",
        "3-Year Rent vs Build TCO",
        "Blind RFQ Spec Sheet",
    ]
    assert wb["Executive Shortlist"].max_row >= 7
    assert wb["3-Year Rent vs Build TCO"].max_row >= 7
    assert wb["Blind RFQ Spec Sheet"].max_row >= 15


def test_demand_radar_attribution_and_chips(test_client: TestClient) -> None:
    radar = test_client.get("/api/analytics/demand-radar")
    assert radar.status_code == 200
    rb = radar.json()
    assert rb["kpis"]["total_briefs"] >= 3
    assert rb["kpis"]["total_pipeline_usd"] > 0
    assert rb["kpis"]["total_pipeline_inr_cr"] > 0
    assert rb["kpis"]["india_blackwell_declared_operators"] == 6
    assert rb["kpis"]["india_blackwell_priced_operators"] == 3
    assert rb["kpis"]["india_blackwell_oem_count"] == 1
    assert len(rb["demand_by_gpu"]) >= 1
    assert len(rb["capex_recommendations"]) >= 1

    attr = test_client.get("/api/attribution")
    assert attr.status_code == 200
    assert attr.json()["count"] == 5
    assert "Epoch AI" in attr.json()["short_footer"]

    chips = test_client.get("/api/chips")
    assert chips.status_code == 200
    assert chips.json()["count"] == 33
