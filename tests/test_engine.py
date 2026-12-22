"""Deterministic sizing, ESDS elevation, hybrid split, commitment fallback & TCO tests."""

from __future__ import annotations

from backend.engine import (
    COMMITMENT_PRIORITY,
    _pick_best_clean_offering,
    load_chip_specs,
    run_match,
    size_workload,
)
from backend.schemas import ClientBriefInput


def test_workload_sizing_physics_and_power_envelope() -> None:
    chips = load_chip_specs()
    # 70B pre-training in bf16 -> 70 * 2 = 140 GB weights -> * 4.5 = 630 GB VRAM
    # B300 = 288 GB/GPU -> 630/288 = 2.1875 -> rounded up to 8 GPUs
    sizing = size_workload(
        ClientBriefInput(
            workload_type="pre_training",
            model_params_b=70.0,
            precision="bf16",
            requested_gpu="B300",
        ),
        chips,
    )
    assert sizing.weight_memory_gb == 140.0
    assert sizing.total_vram_required_gb == 630.0
    assert sizing.gpu_count == 8
    assert sizing.tdp_watts_per_gpu == 1400.0
    expected_mw = round((8 * 1400.0 * 1.45) / 1_000_000.0, 4)
    assert sizing.cluster_power_mw == expected_mw
    assert sizing.requires_high_speed_fabric is False  # 8 < 16

    # Explicit 64x B300 triggers high-speed fabric requirement
    sizing_64 = size_workload(
        ClientBriefInput(
            workload_type="pre_training",
            requested_gpu="B300",
            requested_gpu_count=64,
        ),
        chips,
    )
    assert sizing_64.gpu_count == 64
    assert sizing_64.requires_high_speed_fabric is True
    assert sizing_64.node_count_8gpu == 8


def test_superchip_gb200_alias_mapping() -> None:
    chips = load_chip_specs()
    sizing = size_workload(
        ClientBriefInput(
            workload_type="pre_training",
            requested_gpu="GB200",
            requested_gpu_count=128,
            ownership_mode="build_own",
        ),
        chips,
    )
    assert sizing.selected_gpu == "GB200"
    assert sizing.physics_chip_name == "B200"
    assert sizing.physics_alias_note is not None
    assert "B200" in sizing.physics_alias_note
    assert sizing.cluster_power_mw == round((128 * 1200.0 * 1.45) / 1_000_000.0, 4)


def test_esds_native_elevation_on_indian_bfsi_preset() -> None:
    spec = ClientBriefInput(
        client_name="Indian Tier-1 BFSI Bank",
        workload_type="pre_training",
        model_params_b=70.0,
        precision="bf16",
        requested_gpu="B300",
        requested_gpu_count=64,
        ownership_mode="rent_cloud",
        target_region="India",
        residency_country="India",
        compliance_required=["RBI", "MeitY", "India_Data_Residency"],
        timeline_weeks=13,
        contract_months=36,
    )
    res = run_match(spec)
    assert len(res.matches) > 0
    # Strict India residency gate
    assert all(m.country == "India" for m in res.matches)
    # Slot #1 MUST be elevated ESDS Native
    top = res.matches[0]
    assert top.is_esds_native is True
    assert top.supply_bucket == "esds_native"
    assert top.recommendation_badge == "PRIMARY RECOMMENDED (ESDS NATIVE)"
    # Null energized_mw on Tier III operational site must NOT score as 0
    assert top.sub_scores.readiness >= 75.0
    # Unmodified numeric score matches weighted formula
    expected_score = round(
        0.30 * top.sub_scores.hardware
        + 0.25 * top.sub_scores.readiness
        + 0.20 * top.sub_scores.tco
        + 0.15 * top.sub_scores.compliance
        + 0.10 * top.sub_scores.trust,
        1,
    )
    assert top.fit_score == expected_score


def test_hybrid_two_region_split_on_preset_two() -> None:
    spec = ClientBriefInput(
        client_name="IndicGenAI Research Lab",
        workload_type="hybrid_train_infer",
        model_params_b=70.0,
        concurrent_users=1_500_000,
        precision="fp8",
        requested_gpu="B300",
        ownership_mode="rent_cloud",
        target_region="India",
        residency_country="India",
        compliance_required=["India_Data_Residency", "MeitY"],
        timeline_weeks=16,
        contract_months=36,
    )
    res = run_match(spec)
    assert res.split_plan is not None
    assert res.split_plan.triggered is True
    assert res.split_plan.inference_leg.country == "India"
    assert res.split_plan.training_leg.country != "India"
    assert res.split_plan.training_leg.usd_per_gpu_hour is not None
    assert res.split_plan.arc_geojson["type"] == "Feature"
    assert res.split_plan.arc_geojson["geometry"]["type"] == "LineString"
    coords = res.split_plan.arc_geojson["geometry"]["coordinates"]
    assert len(coords) == 2
    assert len(coords[0]) == 2 and len(coords[1]) == 2
    assert res.split_plan.estimated_savings_pct is not None
    assert res.split_plan.estimated_savings_pct > 0


def test_build_own_routes_to_oem_and_colo() -> None:
    res = run_match(
        ClientBriefInput(
            workload_type="pre_training",
            requested_gpu="GB200",
            requested_gpu_count=128,
            ownership_mode="build_own",
            timeline_weeks=24,
        )
    )
    assert len(res.matches) > 0
    buckets = {m.supply_bucket for m in res.matches}
    assert buckets.issubset({"turnkey_oem", "colocation_shell", "esds_native"})
    assert "neocloud" not in buckets
    assert res.tco_summary.turnkey_capex_usd is not None
    assert res.tco_summary.turnkey_capex_usd == round(128 * 37000.0 * 1.60, 2)


def test_commitment_fallback_includes_reserved_unspecified() -> None:
    assert "reserved_unspecified" in COMMITMENT_PRIORITY
    idx_short = COMMITMENT_PRIORITY.index("reserved_short")
    idx_unspec = COMMITMENT_PRIORITY.index("reserved_unspecified")
    idx_od = COMMITMENT_PRIORITY.index("on_demand")
    assert idx_short < idx_unspec < idx_od

    mock_offerings = {
        "PRV_TEST": [
            {
                "offering_id": "O1",
                "gpu_label": "B300",
                "commitment_tier": "on_demand",
                "usd_per_gpu_hour": 8.0,
                "interconnect": "unverified_confirm_rfq",
            },
            {
                "offering_id": "O2",
                "gpu_label": "B300",
                "commitment_tier": "reserved_unspecified",
                "usd_per_gpu_hour": 4.09,
                "interconnect": "unverified_confirm_rfq",
            },
        ]
    }
    chosen, od = _pick_best_clean_offering("PRV_TEST", "B300", mock_offerings)
    assert chosen is not None
    assert chosen["offering_id"] == "O2"
    assert chosen["commitment_tier"] == "reserved_unspecified"
    assert od == 8.0


def test_unverified_interconnect_does_not_disqualify() -> None:
    res = run_match(
        ClientBriefInput(
            workload_type="pre_training",
            requested_gpu="B300",
            requested_gpu_count=64,
            ownership_mode="rent_cloud",
        ),
        top_k=50,
    )
    unverified_matches = [
        m for m in res.matches if m.pricing.interconnect == "unverified_confirm_rfq"
    ]
    assert len(unverified_matches) > 0
    assert any(
        "Confirm InfiniBand" in r or "confirm InfiniBand" in r
        for m in unverified_matches
        for r in m.risks
    )
