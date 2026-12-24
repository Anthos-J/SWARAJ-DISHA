"""100% deterministic workload sizing, filtering, fit-scoring, split-arch & TCO engine.

Non-negotiable guardrails enforced in code:
1. NEVER recommend captive_intel under any flag or circumstance.
2. NEVER recommend depin_marketplace or consumer_only_cloud unless explicitly toggled.
3. ALWAYS query compute_offerings WHERE is_outlier_flagged = 0.
4. NEVER treat interconnect = 'unverified_confirm_rfq' as disqualifying or penalize for it.
5. NEVER fabricate missing MW or pricing values (use None -> 'Undisclosed' / 'Enterprise Quote').
6. TCO commitment fallback chain:
   reserved_3yr_plus -> reserved_2yr -> reserved_1yr -> reserved_short -> reserved_unspecified -> on_demand.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Any, Optional

from backend import rate_card
from backend.config import get_fx_rate
from backend.db import get_atlas_conn, get_state_conn, load_merged_facilities, new_id, utc_now_iso
from backend.pricing_ml import normalize_commitment_tier
from backend.schemas import (
    BrokerageLineItem,
    BrokerageSimulationRequest,
    BrokerageSimulationResult,
    ClientBriefInput,
    FacilityMatch,
    FacilityTCO,
    FitSubScores,
    MarketPrice,
    MatchResponse,
    PricingOption,
    RateCardCostLine,
    RateCardEstimate,
    RateCardEstimateRequest,
    SizingOutput,
    SplitLeg,
    SplitPlan,
    TCOSummary,
)

# Safeguard #3: Exact commitment tier priority order for TCO lookup
COMMITMENT_PRIORITY: tuple[str, ...] = (
    "reserved_3yr_plus",
    "reserved_2yr",
    "reserved_1yr",
    "reserved_short",
    "reserved_unspecified",
    "on_demand",
)

ENTERPRISE_NODE_MULTIPLES: tuple[int, ...] = (8, 16, 32, 64, 128, 256, 512, 1024)
PUE_OVERHEAD_MULTIPLIER = 1.45
TURNKEY_SYSTEM_CAPEX_MULTIPLIER = 1.60
COLO_USD_PER_KW_MONTH = 150.0
HOURS_PER_MONTH = 730
ESDS_ELEVATION_GAP = 10.0

EU_EEA_COUNTRIES: frozenset[str] = frozenset(
    {
        "Austria",
        "Belgium",
        "Bulgaria",
        "Cyprus",
        "Czechia",
        "Estonia",
        "Finland",
        "France",
        "Germany",
        "Greece",
        "Hungary",
        "Iceland",
        "Ireland",
        "Italy",
        "Latvia",
        "Lithuania",
        "Luxembourg",
        "Malta",
        "Netherlands",
        "Norway",
        "Poland",
        "Portugal",
        "Romania",
        "Slovakia",
        "Slovenia",
        "Spain",
        "Sweden",
    }
)
EU_EEA_EXTENDED: frozenset[str] = EU_EEA_COUNTRIES | {"Switzerland", "United Kingdom"}
GCC_COUNTRIES: frozenset[str] = frozenset({"Saudi Arabia", "United Arab Emirates"})
APAC_COUNTRIES: frozenset[str] = frozenset(
    {
        "Australia",
        "India",
        "Indonesia",
        "Japan",
        "Malaysia",
        "Singapore",
        "South Korea",
        "Taiwan",
        "Vietnam",
    }
)

INDIA_COMPLIANCE_MARKERS: frozenset[str] = frozenset(
    {"rbi", "meity", "india_data_residency", "stqc", "sebi", "irdai", "bfsi_community_cloud"}
)

# Explicit superchip / variant physics mapping because chip_specs.amcompute_gpu_label
# populates 9 base accelerator SKUs directly.
CHIP_PHYSICS_ALIASES: dict[str, dict[str, Any]] = {
    "GB200": {
        "chip_name": "B200",
        "note": "Mapped to B200 accelerator physics (GB200 NVL72 Grace+Blackwell rack architecture).",
    },
    "GB300": {
        "chip_name": "B300",
        "note": "Mapped to B300 accelerator physics (GB300 NVL72 Grace+Blackwell Ultra rack architecture).",
    },
    "GH200": {
        "chip_name": "H200",
        "note": "Mapped to H200 accelerator physics (GH200 Grace Hopper superchip).",
    },
    "H100 PCIe / NVL": {
        "chip_name": "H100",
        "note": "Mapped to H100 SXM accelerator physics (PCIe/NVL TDP may be slightly lower).",
    },
    "H100": {
        "chip_name": "H100",
        "note": "Normalized H100 alias to H100 SXM physics.",
    },
    "A100 40GB": {
        "chip_name": "A100",
        "memory_gb_override": 40.0,
        "note": "Mapped to A100 physics with 40 GB HBM override.",
    },
    "A100": {
        "chip_name": "A100",
        "note": "Normalized A100 alias to A100 80GB physics.",
    },
    "RTX PRO 6000": {
        "chip_name": "H100",
        "tdp_watts_override": 600.0,
        "memory_gb_override": 96.0,
        "approx_chip_cost_override": 10000.0,
        "note": "Workstation Blackwell Pro class (96 GB GDDR7 / 600W TDP estimate).",
    },
    "L40S": {
        "chip_name": "A100",
        "tdp_watts_override": 350.0,
        "memory_gb_override": 48.0,
        "approx_chip_cost_override": 8500.0,
        "note": "L40S reference spec (48 GB / 350W TDP estimate).",
    },
}

BLACKWELL_FAMILY: tuple[str, ...] = ("GB300", "B300", "GB200", "B200")
HOPPER_FAMILY: tuple[str, ...] = ("GH200", "H200", "H100 SXM", "H100 PCIe / NVL")
AMD_INSTINCT_FAMILY: tuple[str, ...] = ("MI355X", "MI350X", "MI325X", "MI300X")


def load_chip_specs() -> list[dict[str, Any]]:
    with get_atlas_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM chip_specs").fetchall()]


def load_match_facilities() -> list[dict[str, Any]]:
    """Load base atlas.db facilities merged read-time with approved app_state.db overlays."""
    with get_atlas_conn() as atlas_conn, get_state_conn() as state_conn:
        return load_merged_facilities(atlas_conn, state_conn)


def load_clean_offerings() -> list[dict[str, Any]]:
    """STRICT pricing hygiene: always filter is_outlier_flagged = 0."""
    with get_atlas_conn() as conn:
        return [
            dict(r)
            for r in conn.execute(
                """
                SELECT o.*, p.supply_bucket, p.is_matchable, p.has_map_pin
                FROM compute_offerings o
                LEFT JOIN providers p ON o.provider_id = p.provider_id
                WHERE o.is_outlier_flagged = 0
                """
            ).fetchall()
        ]


def count_flagged_offerings() -> int:
    with get_atlas_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 1").fetchone()[0]


def load_unmapped_matchable_offerings() -> list[dict[str, Any]]:
    with get_atlas_conn() as conn:
        return [
            dict(r)
            for r in conn.execute(
                """
                SELECT o.*, p.supply_bucket, p.has_map_pin
                FROM compute_offerings o
                JOIN providers p ON o.provider_id = p.provider_id
                WHERE o.is_outlier_flagged = 0
                  AND p.is_matchable = 1
                  AND p.has_map_pin = 0
                """
            ).fetchall()
        ]


def round_to_enterprise_nodes(raw_count: float) -> int:
    """Round raw GPU requirement up to standard enterprise node multiples."""
    needed = max(1, math.ceil(raw_count))
    for tier in ENTERPRISE_NODE_MULTIPLES:
        if needed <= tier:
            return tier
    return math.ceil(needed / 128) * 128


GPU_LABEL_ALIASES: dict[str, str] = {
    "H100": "H100 SXM",
    "H100 SXM": "H100 SXM",
    "H100 SXM5": "H100 SXM",
    "H100 PCIE": "H100 PCIe / NVL",
    "H100 NVL": "H100 PCIe / NVL",
    "H100 PCIE / NVL": "H100 PCIe / NVL",
    "H200": "H200",
    "B200": "B200",
    "B300": "B300",
    "GB200": "GB200",
    "GB200 NVL72": "GB200",
    "GB300": "GB300",
    "GB300 NVL72": "GB300",
    "GH200": "GH200",
    "A100": "A100 80GB",
    "A100 80GB": "A100 80GB",
    "A100 40GB": "A100 40GB",
    "MI300X": "MI300X",
    "MI325X": "MI325X",
    "MI350X": "MI350X",
    "MI355X": "MI355X",
    "L40S": "L40S",
    "RTX PRO 6000": "RTX PRO 6000",
}


def normalize_gpu_label(raw: str) -> str:
    """Map common GPU spellings to the label used in atlas.db pricing."""
    s = raw.strip()
    return GPU_LABEL_ALIASES.get(s.upper(), s)


def _resolve_gpu_sku(spec: ClientBriefInput) -> str:
    """Normalize explicit GPU ask or choose sensible default from workload."""
    if spec.requested_gpu:
        return normalize_gpu_label(spec.requested_gpu)

    # Default GPU SKU when client leaves it open
    if spec.workload_type in ("pre_training", "hybrid_train_infer") and spec.model_params_b >= 40:
        return "B300"
    if spec.workload_type == "pre_training":
        return "B200"
    return "H200"


def _lookup_chip_physics(
    gpu_label: str, chip_specs: list[dict[str, Any]]
) -> tuple[dict[str, Any], Optional[str]]:
    """Find physics row in chip_specs directly or via explicit alias mapping."""
    by_amc = {
        str(c["amcompute_gpu_label"]).upper(): c
        for c in chip_specs
        if c.get("amcompute_gpu_label")
    }
    by_name = {str(c["chip_name"]).upper(): c for c in chip_specs if c.get("chip_name")}

    upper = gpu_label.upper()
    if upper in by_amc:
        return dict(by_amc[upper]), None

    if gpu_label in CHIP_PHYSICS_ALIASES or upper in {k.upper(): k for k in CHIP_PHYSICS_ALIASES}:
        alias_key = next(k for k in CHIP_PHYSICS_ALIASES if k.upper() == upper)
        meta = CHIP_PHYSICS_ALIASES[alias_key]
        base = by_name.get(meta["chip_name"].upper())
        if base:
            resolved = dict(base)
            if "memory_gb_override" in meta:
                resolved["memory_gb"] = meta["memory_gb_override"]
            if "tdp_watts_override" in meta:
                resolved["tdp_watts"] = meta["tdp_watts_override"]
            if "approx_chip_cost_override" in meta:
                resolved["approx_chip_cost_usd"] = meta["approx_chip_cost_override"]
            return resolved, meta["note"]

    if upper in by_name:
        return dict(by_name[upper]), None

    # Last-resort transparent fallback to H200 physics
    fallback = by_name.get("H200") or chip_specs[0]
    return dict(fallback), (
        f"'{gpu_label}' not found in chip_specs; fell back to {fallback['chip_name']} physics."
    )


def size_workload(spec: ClientBriefInput, chip_specs: list[dict[str, Any]]) -> SizingOutput:
    """Deterministic physics-based Workload-to-Factory compiler."""
    selected_gpu = _resolve_gpu_sku(spec)
    physics, alias_note = _lookup_chip_physics(selected_gpu, chip_specs)

    bytes_per_param = 2.0 if spec.precision in ("fp16", "bf16") else 1.0
    weight_memory_gb = spec.model_params_b * bytes_per_param

    if spec.workload_type == "pre_training":
        total_vram_required_gb = weight_memory_gb * 4.5
        mem_formula = f"{weight_memory_gb:.1f} GB weights × 4.5× (grads + optimizer + activations)"
    elif spec.workload_type == "fine_tuning":
        total_vram_required_gb = weight_memory_gb * 2.5
        mem_formula = f"{weight_memory_gb:.1f} GB weights × 2.5× (fine-tuning states)"
    elif spec.workload_type == "inference":
        kv_cache = spec.concurrent_users * 0.015
        total_vram_required_gb = weight_memory_gb * 1.35 + kv_cache
        mem_formula = (
            f"{weight_memory_gb:.1f} GB weights × 1.35× + {kv_cache:.1f} GB KV-cache "
            f"({spec.concurrent_users:,} users)"
        )
    else:  # hybrid_train_infer
        train_vram = weight_memory_gb * 4.5
        infer_vram = weight_memory_gb * 1.35 + spec.concurrent_users * 0.015
        total_vram_required_gb = max(train_vram, infer_vram)
        mem_formula = (
            f"max(training {train_vram:.1f} GB, inference {infer_vram:.1f} GB "
            f"for {spec.concurrent_users:,} users)"
        )

    vram_per_gpu = float(physics.get("memory_gb") or 80.0)
    tdp_watts = float(physics.get("tdp_watts") or 700.0)
    approx_cost = float(physics["approx_chip_cost_usd"]) if physics.get("approx_chip_cost_usd") else None

    if spec.requested_gpu_count is not None:
        gpu_count = spec.requested_gpu_count
        rationale = (
            f"Client-specified {gpu_count:,}× {selected_gpu} (minimum VRAM footprint: "
            f"{total_vram_required_gb:,.1f} GB via {mem_formula})."
        )
    else:
        raw_needed = total_vram_required_gb / vram_per_gpu
        gpu_count = round_to_enterprise_nodes(raw_needed)
        rationale = (
            f"{total_vram_required_gb:,.1f} GB VRAM required ({mem_formula}) ÷ "
            f"{vram_per_gpu:.0f} GB/GPU ({selected_gpu}) = {raw_needed:.2f} GPUs → "
            f"rounded up to {gpu_count:,} GPUs ({max(1, math.ceil(gpu_count / 8))} × 8-GPU nodes)."
        )

    cluster_power_mw = (gpu_count * tdp_watts * PUE_OVERHEAD_MULTIPLIER) / 1_000_000.0
    requires_high_speed_fabric = bool(
        gpu_count >= 16 and spec.workload_type in ("pre_training", "fine_tuning", "hybrid_train_infer")
    )

    return SizingOutput(
        selected_gpu=selected_gpu,
        physics_chip_name=str(physics.get("chip_name") or selected_gpu),
        physics_alias_note=alias_note,
        gpu_count=gpu_count,
        weight_memory_gb=round(weight_memory_gb, 2),
        total_vram_required_gb=round(total_vram_required_gb, 2),
        vram_per_gpu_gb=vram_per_gpu,
        tdp_watts_per_gpu=tdp_watts,
        approx_chip_cost_usd=approx_cost,
        cluster_power_mw=round(cluster_power_mw, 4),
        pue_and_overhead_multiplier=PUE_OVERHEAD_MULTIPLIER,
        requires_high_speed_fabric=requires_high_speed_fabric,
        node_count_8gpu=max(1, math.ceil(gpu_count / 8)),
        sizing_rationale=rationale,
    )


def _gpu_match_candidates(target_gpu: str) -> list[str]:
    """Return ordered acceptable SKU labels for exact or close-family pricing match."""
    if target_gpu == "GB200":
        return ["GB200", "B200"]
    if target_gpu == "GB300":
        return ["GB300", "B300"]
    if target_gpu == "GH200":
        return ["GH200", "H200"]
    return [target_gpu]


def _pick_best_clean_offering(
    provider_id: str,
    target_gpu: str,
    offerings_by_provider: dict[str, list[dict[str, Any]]],
    allow_family_fallback: bool = True,
) -> tuple[Optional[dict[str, Any]], Optional[float]]:
    """Select the single best clean offering using COMMITMENT_PRIORITY and on-demand ref."""
    rows = offerings_by_provider.get(provider_id, [])
    if not rows:
        return None, None

    sku_order = _gpu_match_candidates(target_gpu) if allow_family_fallback else [target_gpu]

    def best_in_pool(pool: list[dict[str, Any]]) -> tuple[Optional[dict[str, Any]], Optional[float]]:
        if not pool:
            return None, None
        on_demand_rows = [
            r for r in pool if r.get("commitment_tier") == "on_demand" and r.get("usd_per_gpu_hour")
        ]
        on_demand_min = (
            min(float(r["usd_per_gpu_hour"]) for r in on_demand_rows) if on_demand_rows else None
        )
        for tier in COMMITMENT_PRIORITY:
            tier_rows = [
                r for r in pool if r.get("commitment_tier") == tier and r.get("usd_per_gpu_hour")
            ]
            if tier_rows:
                chosen = min(tier_rows, key=lambda r: float(r["usd_per_gpu_hour"]))
                return chosen, on_demand_min
        # If only indicative_quote exists, don't use it as committed TCO rate; return None
        return None, on_demand_min

    for sku in sku_order:
        sku_rows = [r for r in rows if r.get("gpu_label") == sku]
        chosen, od = best_in_pool(sku_rows)
        if chosen is not None:
            return chosen, od

    return None, None


def _compute_clean_market_benchmarks(
    clean_offerings: list[dict[str, Any]], target_gpu: str
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Compute clean median, min, and on-demand median USD/GPU-hr across matchable clouds."""
    sku_candidates = _gpu_match_candidates(target_gpu)
    for sku in sku_candidates:
        pool = [
            float(o["usd_per_gpu_hour"])
            for o in clean_offerings
            if o.get("gpu_label") == sku
            and o.get("is_matchable") == 1
            and o.get("commitment_tier") in COMMITMENT_PRIORITY
            and o.get("usd_per_gpu_hour") is not None
        ]
        if pool:
            od_pool = [
                float(o["usd_per_gpu_hour"])
                for o in clean_offerings
                if o.get("gpu_label") == sku
                and o.get("is_matchable") == 1
                and o.get("commitment_tier") == "on_demand"
                and o.get("usd_per_gpu_hour") is not None
            ]
            return (
                round(statistics.median(pool), 4),
                round(min(pool), 4),
                round(statistics.median(od_pool), 4) if od_pool else None,
            )
    return None, None, None


def _strict_residency_scope(spec: ClientBriefInput) -> Optional[str]:
    """Determine hard geographic residency scope if required."""
    comp_lower = {c.strip().lower() for c in spec.compliance_required}
    res = (spec.residency_country or "").strip().lower()

    if res in ("india", "in") or (comp_lower & INDIA_COMPLIANCE_MARKERS):
        return "INDIA"
    if res in ("eu", "eea", "europe", "european union") or "gdpr" in comp_lower or "eu" in comp_lower:
        return "EU"
    if res in ("uae", "united arab emirates"):
        return "UAE"
    if res in ("saudi arabia", "ksa"):
        return "SAUDI ARABIA"
    if res in ("gcc", "middle east") or "gcc" in comp_lower:
        return "GCC"
    if res and res not in ("global", "any", "none"):
        return f"COUNTRY:{spec.residency_country.strip()}"
    return None


def _passes_residency(country: str, scope: Optional[str]) -> bool:
    if scope is None:
        return True
    if scope == "INDIA":
        return country == "India"
    if scope == "EU":
        return country in EU_EEA_EXTENDED
    if scope == "UAE":
        return country == "United Arab Emirates"
    if scope == "SAUDI ARABIA":
        return country == "Saudi Arabia"
    if scope == "GCC":
        return country in GCC_COUNTRIES
    if scope.startswith("COUNTRY:"):
        target = scope.split(":", 1)[1].lower()
        return country.lower() == target
    return True


def _passes_hard_filter(
    facility: dict[str, Any], spec: ClientBriefInput, residency_scope: Optional[str]
) -> bool:
    bucket = str(facility.get("supply_bucket") or "")

    # NON-NEGOTIABLE: NEVER recommend captive_intel under any circumstances.
    if bucket == "captive_intel":
        return False

    is_matchable = int(facility.get("is_matchable") or 0)
    if is_matchable == 0:
        if bucket == "depin_marketplace" and spec.include_depin:
            pass
        elif bucket == "consumer_only_cloud" and spec.include_consumer:
            pass
        else:
            return False

    # Ownership routing gate
    if spec.ownership_mode == "rent_cloud":
        allowed = {"esds_native", "neocloud", "sovereign_ai_factory", "hyperscaler"}
        if spec.include_depin:
            allowed.add("depin_marketplace")
        if spec.include_consumer:
            allowed.add("consumer_only_cloud")
        if bucket not in allowed:
            return False
    elif spec.ownership_mode == "build_own":
        allowed = {"turnkey_oem", "colocation_shell", "esds_native"}
        if bucket not in allowed:
            return False
    # 'either' permits all eligible buckets (never captive_intel)

    if not _passes_residency(str(facility.get("country") or ""), residency_scope):
        return False

    return True


def is_operational_or_active(facility: dict[str, Any]) -> bool:
    """True if facility is energized (>0 MW) OR operational/active without 0 MW flag."""
    emw = facility.get("energized_mw")
    status = str(facility.get("status") or "").lower()
    if emw is not None:
        return float(emw) > 0.0
    if "under construction" in status or "0 mw" in status or "upcoming" in status or "announced" in status:
        return False
    return any(tok in status for tok in ("operational", "active", "live", "final testing", "handover"))


def _score_hardware(
    facility: dict[str, Any],
    spec: ClientBriefInput,
    target_gpu: str,
    best_offering: Optional[dict[str, Any]],
) -> tuple[float, list[str], list[str]]:
    reasons: list[str] = []
    risks: list[str] = []
    gpu_text = str(facility.get("gpu_models") or "").upper()
    fabric_text = str(facility.get("fabric_and_storage") or "").upper()
    bucket = str(facility.get("supply_bucket") or "")
    target_upper = target_gpu.upper()

    # Check exact GPU in clean offering first
    if best_offering and str(best_offering.get("gpu_label")).upper() == target_upper:
        reasons.append(
            f"Partner-verified live {target_gpu} capacity."
            if best_offering.get("price_source") == "partner_verified_live"
            else f"Verified clean {target_gpu} cloud pricing available."
        )
        score = 98.0
    elif target_upper in gpu_text:
        reasons.append(f"{target_gpu} listed in site accelerator portfolio.")
        score = 94.0
    elif target_gpu == "GB200" and ("B200" in gpu_text or (best_offering and best_offering.get("gpu_label") == "B200")):
        reasons.append("Blackwell B200 architecture available (verify GB200 NVL72 rack SKU via RFQ).")
        score = 86.0
    elif target_gpu == "GB300" and ("B300" in gpu_text or (best_offering and best_offering.get("gpu_label") == "B300")):
        reasons.append("Blackwell Ultra B300 available (verify GB300 NVL72 rack SKU via RFQ).")
        score = 86.0
    elif spec.ownership_mode == "build_own" and bucket == "turnkey_oem":
        if target_upper in gpu_text or "BLACKWELL" in gpu_text or "AI FACTORY" in gpu_text or "HGX" in gpu_text or "MGX" in gpu_text:
            reasons.append("Turnkey OEM AI Factory architecture matches build-to-own spec.")
            score = 93.0
        else:
            reasons.append("Global AI infrastructure OEM vendor (confirm exact rack BOM via RFQ).")
            score = 80.0
    elif spec.ownership_mode == "build_own" and bucket == "colocation_shell":
        if "LIQUID" in str(facility.get("cooling_info") or "").upper() or "AI" in gpu_text or "BYO" in gpu_text:
            reasons.append("AI-ready high-density colocation shell suitable for private cluster deployment.")
            score = 88.0
        else:
            score = 78.0
    elif spec.ownership_mode == "build_own" and bucket == "esds_native":
        reasons.append("ESDS Native managed sovereign colocation/build-to-own delivery eligible.")
        score = 86.0
    elif any(fam.upper() in gpu_text for fam in BLACKWELL_FAMILY) or "BLACKWELL" in gpu_text:
        reasons.append("Next-gen Blackwell family hardware listed at site.")
        score = 82.0
    elif any(fam.upper() in gpu_text for fam in HOPPER_FAMILY) or "H100" in gpu_text or "H200" in gpu_text:
        score = 68.0
        if target_gpu in BLACKWELL_FAMILY:
            risks.append(f"Hopper-class GPUs listed; confirm {target_gpu} availability via RFQ.")
    elif any(fam.upper() in gpu_text for fam in AMD_INSTINCT_FAMILY):
        score = 88.0 if target_gpu in AMD_INSTINCT_FAMILY else 64.0
        if target_gpu not in AMD_INSTINCT_FAMILY:
            risks.append("Site highlights AMD Instinct accelerators; verify ROCm compatibility or NVIDIA SKU.")
    elif "GPUAAS" in gpu_text or "GPU" in gpu_text or "HPC" in gpu_text:
        score = 62.0
        risks.append(f"Exact {target_gpu} allocation undisclosed in public listing — confirm via RFQ.")
    else:
        score = 45.0
        risks.append(f"No confirmed {target_gpu} inventory listed publicly — confirm via RFQ.")

    if "INFINIBAND" in fabric_text or "NVLINK" in fabric_text:
        score = min(100.0, score + 2.0)

    return round(score, 1), reasons, risks


def _score_readiness(
    facility: dict[str, Any], sizing: SizingOutput, spec: ClientBriefInput
) -> tuple[float, list[str], list[str], bool, Optional[str]]:
    reasons: list[str] = []
    risks: list[str] = []
    emw = facility.get("energized_mw")
    pmw = facility.get("peak_planned_mw")
    status = str(facility.get("status") or "")
    sl = status.lower()
    next_exp = facility.get("next_expansion_date")
    delay_risk = False
    delay_reason: Optional[str] = None

    if emw is not None:
        emw_val = float(emw)
        if emw_val == 0.0:
            if spec.timeline_weeks <= 26:
                score = 15.0
                delay_risk = True
                exp_note = f" — expansion targeted {next_exp}" if next_exp else ""
                delay_reason = f"0 MW currently energized{exp_note}"
                risks.append(f"0 MW currently energized{exp_note} (high risk for {spec.timeline_weeks}-week target).")
            else:
                score = 40.0
                delay_risk = True
                exp_note = f" — targeted {next_exp}" if next_exp else ""
                delay_reason = f"0 MW energized today{exp_note}"
                risks.append(f"Site is pre-energization (0 MW live{exp_note}).")
        elif emw_val >= sizing.cluster_power_mw:
            score = 96.0 if ("operational" in sl or "live" in sl or "active" in sl) else 85.0
            reasons.append(
                f"{emw_val:.1f} MW energized covers required {sizing.cluster_power_mw:.3f} MW envelope."
            )
        else:
            score = 72.0
            risks.append(
                f"Disclosed {emw_val:.1f} MW energized is below full {sizing.cluster_power_mw:.3f} MW envelope."
            )
    else:
        # Honest null handling: score from operational status text, never treat NULL as 0 MW
        if "final testing" in sl or "handover" in sl:
            score = 75.0
            reasons.append(f"Status: {status} (live MW undisclosed).")
        elif "partly operational" in sl or "partly live" in sl:
            score = 70.0
            reasons.append("Partly live operational campus (disclosed live MW pending).")
        elif "operational" in sl or "active gpu cloud" in sl or "active global vendor" in sl or "partner-verified live" in sl:
            score = 80.0
            if pmw is not None and float(pmw) >= sizing.cluster_power_mw:
                score = 84.0
            reasons.append("Operational facility (energized MW undisclosed — confirm capacity via RFQ).")
        elif any(tok in sl for tok in ("selected", "deploying", "contracted", "scaling", "pre-reservation")):
            score = 55.0
            risks.append(f"Status '{status}' — confirm binding handover date via RFQ.")
        elif any(tok in sl for tok in ("under construction", "upcoming", "announced")):
            if spec.timeline_weeks <= 26:
                score = 22.0
                delay_risk = True
                delay_reason = f"Under construction / upcoming vs. {spec.timeline_weeks}-week deadline"
                risks.append(f"Site under construction/upcoming — schedule risk for {spec.timeline_weeks}-week target.")
            else:
                score = 35.0
                delay_risk = True
                delay_reason = "Site under construction / planned capacity"
                risks.append("Site under construction — validate milestone SLA.")
        else:
            score = 50.0
            risks.append("Power readiness undisclosed — verify live MW via RFQ.")

    return round(score, 1), reasons, risks, delay_risk, delay_reason


def _score_tco(
    facility: dict[str, Any],
    spec: ClientBriefInput,
    best_offering: Optional[dict[str, Any]],
    global_median: Optional[float],
) -> tuple[float, list[str], list[str]]:
    reasons: list[str] = []
    risks: list[str] = []
    bucket = str(facility.get("supply_bucket") or "")

    if best_offering and best_offering.get("usd_per_gpu_hour") is not None:
        rate = float(best_offering["usd_per_gpu_hour"])
        tier = str(best_offering.get("commitment_tier") or "verified")
        # Reasons can reach a client, so a partner's live rate is never quoted in them.
        is_live = best_offering.get("price_source") == "partner_verified_live"
        if global_median and global_median > 0:
            ratio = rate / global_median
            if ratio <= 0.75:
                score = 98.0
            elif ratio <= 0.90:
                score = 88.0
            elif ratio <= 1.05:
                score = 78.0
            elif ratio <= 1.25:
                score = 65.0
            elif ratio <= 1.50:
                score = 50.0
            else:
                score = 34.0
            if is_live:
                position = "below" if ratio <= 0.90 else ("near" if ratio <= 1.05 else "above")
                reasons.append(f"Partner-Verified Live {tier} rate is {position} the clean global median.")
            else:
                reasons.append(f"Clean {tier} rate ${rate:.2f}/GPU-hr vs ${global_median:.2f} global median.")
        else:
            score = 78.0
            reasons.append(
                f"Partner-Verified Live {tier} rate available."
                if is_live
                else f"Clean {tier} rate ${rate:.2f}/GPU-hr."
            )
        return round(score, 1), reasons, risks

    if bucket == "esds_native":
        reasons.append("Enterprise Quote — internal ESDS commercial pricing & sovereign SLA bundling.")
        return 76.0, reasons, risks

    if spec.ownership_mode == "build_own" and bucket in ("turnkey_oem", "colocation_shell"):
        reasons.append("CapEx / colocation quote model — request turnkey BoM quote.")
        return 75.0, reasons, risks

    risks.append("No public clean pricing for requested GPU — labeled 'Enterprise Quote' (confirm via RFQ).")
    return 58.0, reasons, risks


def _score_compliance(
    facility: dict[str, Any], spec: ClientBriefInput, residency_scope: Optional[str]
) -> tuple[float, list[str], list[str]]:
    reasons: list[str] = []
    risks: list[str] = []
    tags_raw = str(facility.get("compliance_tags") or "")
    tags_lower = tags_raw.lower()
    country = str(facility.get("country") or "")

    required = [r.strip() for r in spec.compliance_required if r.strip()]
    if not required:
        if residency_scope and _passes_residency(country, residency_scope):
            reasons.append(f"Meets {country} jurisdiction alignment.")
            return 85.0, reasons, risks
        if spec.target_region and spec.target_region.lower() in country.lower():
            return 85.0, reasons, risks
        return 75.0, reasons, risks

    matched: list[str] = []
    missing: list[str] = []
    for req in required:
        rl = req.lower()
        if rl == "india_data_residency":
            hit = country == "India" or "india_data_residency" in tags_lower
        elif rl == "meity":
            hit = "meity" in tags_lower or "meghraj" in tags_lower
        elif rl == "rbi":
            hit = "rbi" in tags_lower or "bfsi" in tags_lower
        elif rl == "gdpr":
            hit = country in EU_EEA_EXTENDED or "gdpr" in tags_lower
        else:
            hit = rl in tags_lower
        if hit:
            matched.append(req)
        else:
            missing.append(req)

    frac = len(matched) / len(required)
    base = 50.0 + 50.0 * frac
    if matched:
        reasons.append(f"Compliance tags matched: {', '.join(matched)}.")
    if missing:
        risks.append(f"Compliance attestation not listed publicly ({', '.join(missing)}) — verify in RFQ.")
    return round(base, 1), reasons, risks


def _score_trust(facility: dict[str, Any], clean_offering_count: int) -> tuple[float, list[str]]:
    reasons: list[str] = []
    bucket = str(facility.get("supply_bucket") or "")
    precision = str(facility.get("coord_precision") or "")

    bucket_trust = {
        "esds_native": 100.0,
        "sovereign_ai_factory": 90.0,
        "hyperscaler": 88.0,
        "turnkey_oem": 85.0,
        "colocation_shell": 82.0,
        "neocloud": 82.0 if clean_offering_count >= 5 else 76.0,
        "depin_marketplace": 48.0,
        "consumer_only_cloud": 52.0,
    }
    score = bucket_trust.get(bucket, 65.0)
    if precision in ("capital_country_level", "amcompute_region_centroid"):
        score = max(30.0, score - 5.0)
    if bucket == "esds_native":
        reasons.append("ESDS Native Tier-1 trusted sovereign operator (7 India DCs + Sydney B300).")
    return round(score, 1), reasons


def compute_facility_tco(
    sizing: SizingOutput,
    contract_months: int,
    pricing: PricingOption,
    delay_risk: bool,
    delay_reason: Optional[str],
    storage_network_uplift_pct: float = 12.0,
    managed_aiops_pct: float = 8.0,
) -> FacilityTCO:
    """Compute 3-year Rent vs Turnkey Build TCO and monthly Cost-of-Delay."""
    total_hours = contract_months * HOURS_PER_MONTH
    overhead_mult = 1.0 + (storage_network_uplift_pct + managed_aiops_pct) / 100.0

    # Turnkey build CapEx + Colocation OpEx from chip_specs.approx_chip_cost_usd
    turnkey_capex: Optional[float] = None
    turnkey_opex: Optional[float] = None
    turnkey_total: Optional[float] = None
    if sizing.approx_chip_cost_usd is not None:
        turnkey_capex = round(
            sizing.gpu_count * sizing.approx_chip_cost_usd * TURNKEY_SYSTEM_CAPEX_MULTIPLIER, 2
        )
        turnkey_opex = round(
            sizing.cluster_power_mw * 1000.0 * COLO_USD_PER_KW_MONTH * contract_months, 2
        )
        turnkey_total = round(turnkey_capex + turnkey_opex, 2)

    hourly = pricing.usd_per_gpu_hour
    on_demand = pricing.on_demand_usd_hr
    base_rental: Optional[float] = None
    storage_net: Optional[float] = None
    aiops: Optional[float] = None
    total_rental: Optional[float] = None
    total_od: Optional[float] = None
    r12 = r24 = r36 = None
    payback_month: Optional[int] = None

    if hourly is not None:
        base_rental = round(sizing.gpu_count * hourly * total_hours, 2)
        storage_net = round(base_rental * (storage_network_uplift_pct / 100.0), 2)
        aiops = round(base_rental * (managed_aiops_pct / 100.0), 2)
        total_rental = round(base_rental + storage_net + aiops, 2)
        monthly_rental = total_rental / max(1, contract_months)
        r12 = round(sizing.gpu_count * hourly * 12 * HOURS_PER_MONTH * overhead_mult, 2)
        r24 = round(sizing.gpu_count * hourly * 24 * HOURS_PER_MONTH * overhead_mult, 2)
        r36 = round(sizing.gpu_count * hourly * 36 * HOURS_PER_MONTH * overhead_mult, 2)

        if turnkey_capex is not None:
            monthly_colo = sizing.cluster_power_mw * 1000.0 * COLO_USD_PER_KW_MONTH
            net_monthly_saving = monthly_rental - monthly_colo
            if net_monthly_saving > 0:
                payback_month = int(math.ceil(turnkey_capex / net_monthly_saving))

    if on_demand is not None:
        total_od = round(sizing.gpu_count * on_demand * total_hours * overhead_mult, 2)

    # Monthly Cost-of-Delay heuristic (transparently exposed in UI):
    # Represents lost compute productivity / revenue delay priced at conservative cluster run-rate.
    cod_monthly = 0.0
    if delay_risk:
        ref_hourly = hourly if hourly is not None else 4.0
        cod_monthly = round(sizing.gpu_count * ref_hourly * HOURS_PER_MONTH * 0.35, 2)

    return FacilityTCO(
        contract_months=contract_months,
        total_hours=total_hours,
        hourly_rate_usd=hourly,
        commitment_tier_used=pricing.commitment_tier,
        on_demand_hourly_usd=on_demand,
        base_rental_usd=base_rental,
        storage_network_usd=storage_net,
        managed_aiops_usd=aiops,
        total_rental_usd=total_rental,
        total_on_demand_usd=total_od,
        rental_12m_usd=r12,
        rental_24m_usd=r24,
        rental_36m_usd=r36,
        turnkey_capex_usd=turnkey_capex,
        turnkey_colocation_opex_usd=turnkey_opex,
        turnkey_total_usd=turnkey_total,
        payback_month=payback_month,
        cost_of_delay_monthly_usd=cod_monthly,
        delay_risk_active=delay_risk,
        delay_reason=delay_reason,
    )


def _detect_split_plan(
    spec: ClientBriefInput,
    sizing: SizingOutput,
    residency_scope: Optional[str],
    facilities: list[dict[str, Any]],
    ranked_matches: list[FacilityMatch],
    offerings_by_provider: dict[str, list[dict[str, Any]]],
    unmapped_offerings: list[dict[str, Any]],
) -> Optional[SplitPlan]:
    """Detect when a Hybrid 2-Region Split Architecture delivers savings or compliance fit."""
    if spec.ownership_mode == "build_own":
        return None

    # Find cheapest mapped, operational/active global clean offering outside local residency country
    target_sku = sizing.selected_gpu
    local_country = "India" if residency_scope == "INDIA" else (spec.residency_country or None)

    def find_local_min_blackwell() -> Optional[float]:
        if not local_country:
            return None
        prices: list[float] = []
        for f in facilities:
            if (
                int(f.get("is_matchable") or 0) == 1
                and str(f.get("supply_bucket") or "") != "captive_intel"
                and str(f.get("country") or "") == local_country
            ):
                off, _ = _pick_best_clean_offering(
                    str(f["provider_id"]), target_sku, offerings_by_provider
                )
                if off and off.get("usd_per_gpu_hour"):
                    prices.append(float(off["usd_per_gpu_hour"]))
        return min(prices) if prices else None

    # Global mapped operational training candidates
    global_candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for f in facilities:
        if int(f.get("is_matchable") or 0) != 1:
            continue
        bucket = str(f.get("supply_bucket") or "")
        if bucket not in ("neocloud", "sovereign_ai_factory", "hyperscaler", "esds_native"):
            continue
        if local_country and str(f.get("country") or "") == local_country:
            continue
        if not is_operational_or_active(f):
            continue
        off, _ = _pick_best_clean_offering(
            str(f["provider_id"]), target_sku, offerings_by_provider
        )
        if off and off.get("usd_per_gpu_hour") is not None:
            global_candidates.append((float(off["usd_per_gpu_hour"]), f, off))

    if not global_candidates:
        return None

    global_candidates.sort(key=lambda item: item[0])
    train_rate, train_fac, train_off = global_candidates[0]
    local_min = find_local_min_blackwell()

    triggered = False
    trigger_reason = ""
    if spec.workload_type == "hybrid_train_infer":
        triggered = True
        trigger_reason = (
            "Hybrid Train + Infer workload separates heavy non-PII pre-training compute from "
            "resident low-latency inference."
        )
    elif spec.workload_type == "pre_training" and residency_scope is not None:
        if local_min is None:
            triggered = True
            trigger_reason = (
                f"No clean public {target_sku} pricing found inside {local_country or residency_scope}; "
                "split architecture enables immediate global training + local inference."
            )
        elif local_min > train_rate * 1.25:
            spread_pct = ((local_min - train_rate) / local_min) * 100.0
            triggered = True
            trigger_reason = (
                f"Lowest local clean {target_sku} (${local_min:.2f}/hr) is "
                f"{spread_pct:.0f}% above lowest energized global mapped cluster (${train_rate:.2f}/hr)."
            )

    if not triggered:
        return None

    # Inference leg: prefer highest-scoring ESDS Native in local residency, else #1 match
    esds_local = next(
        (m for m in ranked_matches if m.is_esds_native and _passes_residency(m.country, residency_scope)),
        None,
    )
    infer_match = esds_local or (ranked_matches[0] if ranked_matches else None)
    if infer_match is None:
        return None

    # Mention unmapped cheaper alternative transparently without inventing map pins
    unmapped_ref: Optional[str] = None
    unmapped_prices = [
        (float(o["usd_per_gpu_hour"]), o["provider_name"], o["gpu_label"], o["commitment_tier"])
        for o in unmapped_offerings
        if o.get("gpu_label") in _gpu_match_candidates(target_sku)
        and o.get("commitment_tier") in COMMITMENT_PRIORITY
        and o.get("usd_per_gpu_hour") is not None
    ]
    if unmapped_prices:
        unmapped_prices.sort(key=lambda x: x[0])
        u_rate, u_name, u_gpu, u_tier = unmapped_prices[0]
        if u_rate < train_rate:
            unmapped_ref = (
                f"Unmapped priced cloud reference: {u_name} lists {u_gpu} at "
                f"${u_rate:.2f}/GPU-hr ({u_tier}, no verified map pin — see Pricing Directory)."
            )

    # Savings estimate assuming 65% training compute shifted to lower-cost global leg
    estimated_savings_pct: Optional[float] = None
    if local_min and local_min > 0 and local_min > train_rate:
        blended = 0.65 * train_rate + 0.35 * local_min
        estimated_savings_pct = round(((local_min - blended) / local_min) * 100.0, 1)

    train_leg = SplitLeg(
        facility_id=str(train_fac["facility_id"]),
        provider_id=str(train_fac["provider_id"]),
        provider_name=str(train_fac["provider_name"]),
        site_name=str(train_fac["site_name"]),
        supply_bucket=str(train_fac["supply_bucket"]),
        country=str(train_fac["country"]),
        city_or_region=train_fac.get("city_or_region"),
        lat=float(train_fac["lat"]),
        lng=float(train_fac["lng"]),
        gpu_label=str(train_off["gpu_label"]),
        usd_per_gpu_hour=round(train_rate, 4),
        commitment_tier=str(train_off.get("commitment_tier") or "verified"),
        energized_mw=float(train_fac["energized_mw"]) if train_fac.get("energized_mw") is not None else None,
        status=str(train_fac.get("status") or ""),
        interconnect=str(train_off.get("interconnect") or "unverified_confirm_rfq"),
        role_rationale=(
            f"Lowest clean mapped {train_off['gpu_label']} rate (${train_rate:.2f}/GPU-hr) "
            "for anonymized/de-identified pre-training runs."
        ),
    )
    # The split plan is client-facing, so a partner's live wholesale rate is left out of it.
    infer_is_live = infer_match.pricing.price_source == "partner_verified_live"
    infer_leg = SplitLeg(
        facility_id=infer_match.facility_id,
        provider_id=infer_match.provider_id,
        provider_name=infer_match.provider_name,
        site_name=infer_match.site_name,
        supply_bucket=infer_match.supply_bucket,
        country=infer_match.country,
        city_or_region=infer_match.city_or_region,
        lat=infer_match.lat,
        lng=infer_match.lng,
        gpu_label=target_sku,
        usd_per_gpu_hour=None if infer_is_live else infer_match.pricing.usd_per_gpu_hour,
        commitment_tier=None if infer_is_live else infer_match.pricing.commitment_tier,
        energized_mw=infer_match.energized_mw,
        status=infer_match.status,
        interconnect=infer_match.pricing.interconnect,
        role_rationale=(
            f"Enforces {infer_match.country} data residency for production PII, weights hosting, "
            "and low-latency customer inference."
        ),
    )

    arc_geojson = {
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [train_leg.lng, train_leg.lat],
                [infer_leg.lng, infer_leg.lat],
            ],
        },
        "properties": {
            "training_facility_id": train_leg.facility_id,
            "inference_facility_id": infer_leg.facility_id,
            "estimated_savings_pct": estimated_savings_pct,
        },
    }

    rationale = (
        f"Train base model weights on {train_leg.provider_name} ({train_leg.country}, "
        f"${train_rate:.2f}/GPU-hr {train_leg.gpu_label}) using de-identified corpora, then deploy "
        f"sovereign inference on {infer_leg.site_name} ({infer_leg.country}) to keep 100% of "
        "regulated user data resident locally."
    )
    if estimated_savings_pct is not None:
        rationale += f" Estimated blended savings: ~{estimated_savings_pct:.1f}% vs. all-local {target_sku} rental."

    return SplitPlan(
        triggered=True,
        trigger_reason=trigger_reason,
        training_leg=train_leg,
        inference_leg=infer_leg,
        estimated_savings_pct=estimated_savings_pct,
        local_baseline_usd_hr=round(local_min, 4) if local_min is not None else None,
        unmapped_cheaper_reference=unmapped_ref,
        rationale=rationale,
        arc_geojson=arc_geojson,
    )


VERIFIED_INTERCONNECTS: frozenset[str] = frozenset(
    {"InfiniBand", "NVLink", "RoCE / Ethernet"}
)


def compute_brokerage_margin(req: BrokerageSimulationRequest) -> BrokerageSimulationResult:
    """Deterministic ESDS Brokerage Margin & SWARAJ Attach Simulator.

    Single source of truth shared between /api/brokerage/simulate and openpyxl Sheet 4.
    NOTE: gross_margin_pct is margin over client revenue (uplift / client_total),
    NOT markup over wholesale cost (uplift / wholesale_total).
    """
    total_gpu_hours = int(req.gpu_count * req.contract_months * HOURS_PER_MONTH)
    wholesale_total_usd = float(total_gpu_hours) * float(req.wholesale_usd_hr)
    fx = float(req.fx_usd_to_inr)

    def _inr_cr(usd: float) -> float:
        return round((usd * fx) / 10_000_000.0, 2)

    items_spec = [
        (
            "swaraj_portable_cloud",
            "SWARAJ Portable Cloud",
            req.include_swaraj_portable_cloud,
            float(req.swaraj_portable_cloud_pct),
        ),
        (
            "swaraj_bodhi_aiops",
            "SWARAJ Bodhi AIOps",
            req.include_swaraj_bodhi_aiops,
            float(req.swaraj_bodhi_aiops_pct),
        ),
        (
            "managed_security",
            "24×7 Managed Security (Hansa / Nandi / Garuda)",
            req.include_managed_security,
            float(req.managed_security_pct),
        ),
        (
            "fx_hedge_buffer",
            "INR FX Hedge Buffer",
            req.include_fx_hedge_buffer,
            float(req.fx_hedge_buffer_pct),
        ),
        (
            "wholesale_spread",
            "Wholesale Brokerage Spread",
            True,
            float(req.wholesale_spread_pct),
        ),
    ]

    line_items: list[BrokerageLineItem] = []
    amounts: dict[str, float] = {}
    for key, label, enabled, pct in items_spec:
        amt = wholesale_total_usd * (pct / 100.0) if enabled else 0.0
        amounts[key] = amt
        line_items.append(
            BrokerageLineItem(
                key=key,
                label=label,
                enabled=enabled,
                pct_of_wholesale=round(pct, 2),
                amount_usd=round(amt, 2),
                amount_inr_cr=_inr_cr(amt),
            )
        )

    total_uplift_usd = sum(amounts.values())
    client_total_usd = wholesale_total_usd + total_uplift_usd
    effective_client_usd_hr = client_total_usd / max(1, total_gpu_hours)
    effective_client_inr_hr = effective_client_usd_hr * fx
    total_markup_pct = (
        (total_uplift_usd / wholesale_total_usd) * 100.0 if wholesale_total_usd > 0 else 0.0
    )
    gross_margin_pct = (
        (total_uplift_usd / client_total_usd) * 100.0 if client_total_usd > 0 else 0.0
    )

    return BrokerageSimulationResult(
        gpu_label=req.gpu_label,
        gpu_count=req.gpu_count,
        contract_months=req.contract_months,
        total_gpu_hours=total_gpu_hours,
        wholesale_usd_hr=round(float(req.wholesale_usd_hr), 4),
        fx_usd_to_inr=round(fx, 4),
        wholesale_total_usd=round(wholesale_total_usd, 2),
        wholesale_total_inr_cr=_inr_cr(wholesale_total_usd),
        line_items=line_items,
        swaraj_cloud_usd=round(amounts["swaraj_portable_cloud"], 2),
        swaraj_bodhi_usd=round(amounts["swaraj_bodhi_aiops"], 2),
        managed_security_usd=round(amounts["managed_security"], 2),
        fx_hedge_usd=round(amounts["fx_hedge_buffer"], 2),
        spread_usd=round(amounts["wholesale_spread"], 2),
        total_uplift_usd=round(total_uplift_usd, 2),
        total_uplift_inr_cr=_inr_cr(total_uplift_usd),
        client_total_usd=round(client_total_usd, 2),
        client_total_inr_cr=_inr_cr(client_total_usd),
        effective_client_usd_hr=round(effective_client_usd_hr, 4),
        effective_client_inr_hr=round(effective_client_inr_hr, 2),
        total_markup_pct=round(total_markup_pct, 2),
        gross_margin_pct=round(gross_margin_pct, 2),
    )


@dataclass(frozen=True)
class MatchContext:
    """Read-only market data shared by every facility evaluated for one brief."""

    facilities: list[dict[str, Any]]
    offerings_by_provider: dict[str, list[dict[str, Any]]]
    residency_scope: Optional[str]
    global_median: Optional[float]
    global_min: Optional[float]
    global_od_median: Optional[float]
    esds_card: Optional[rate_card.RateCard]
    fx_usd_to_inr: float


def build_match_context(spec: ClientBriefInput) -> tuple[SizingOutput, MatchContext]:
    """Size the workload and load the clean market data needed to evaluate facilities."""
    sizing = size_workload(spec, load_chip_specs())
    clean_offerings = load_clean_offerings()
    offerings_by_provider: dict[str, list[dict[str, Any]]] = {}
    for off in clean_offerings:
        offerings_by_provider.setdefault(str(off["provider_id"]), []).append(off)
    global_median, global_min, global_od_median = _compute_clean_market_benchmarks(
        clean_offerings, sizing.selected_gpu
    )
    card = rate_card.load_active()
    return sizing, MatchContext(
        facilities=load_match_facilities(),
        offerings_by_provider=offerings_by_provider,
        residency_scope=_strict_residency_scope(spec),
        global_median=global_median,
        global_min=global_min,
        global_od_median=global_od_median,
        esds_card=None if card.is_sample and spec.hide_sample_prices else card,
        fx_usd_to_inr=get_fx_rate(),
    )


def _live_offering(
    fac: dict[str, Any], live_gpu: str, base_off: Optional[dict[str, Any]], target_gpu: str
) -> Optional[dict[str, Any]]:
    """Return the partner's live rate as an offering when it should replace the public price.

    The caller has already checked that `live_gpu` fits the brief. Spot and indicative
    rates are not commitments, so they never drive a committed TCO.
    """
    rate = fac.get("live_wholesale_usd_hr")
    tier = normalize_commitment_tier(fac.get("live_commitment_offered"))
    if rate is None or tier not in COMMITMENT_PRIORITY:
        return None
    if base_off is not None and base_off.get("usd_per_gpu_hour") is not None:
        order = _gpu_match_candidates(target_gpu)
        live_pos = order.index(live_gpu)
        base_pos = order.index(str(base_off["gpu_label"]))
        # An exact-GPU price beats a family fallback; for the same GPU the lower rate wins.
        if live_pos > base_pos:
            return None
        if live_pos == base_pos and float(rate) >= float(base_off["usd_per_gpu_hour"]):
            return None
    return {
        "offering_id": fac.get("live_overlay_id"),
        "gpu_label": live_gpu,
        "commitment_tier": tier,
        "usd_per_gpu_hour": float(rate),
        "interconnect": "unverified_confirm_rfq",
        "is_from_price": False,
        "source_url": fac.get("live_evidence_url"),
        "checked_date": str(fac.get("live_approved_at") or "")[:10] or None,
        "price_source": "partner_verified_live",
    }


def _rate_card_pricing(
    fac: dict[str, Any], target_gpu: str, months: int, interconnect: str, ctx: MatchContext
) -> Optional[PricingOption]:
    """ESDS's own price for this exact GPU. The card is for ESDS sites in India only."""
    if ctx.esds_card is None or fac["supply_bucket"] != "esds_native" or fac["country"] != "India":
        return None
    years = rate_card.term_for_months(months)
    inr = ctx.esds_card.gpu_rate(target_gpu, years) if years else None
    if inr is None:
        return None
    return PricingOption(
        gpu_label=target_gpu,
        commitment_tier=f"rate_card_{years}yr",
        usd_per_gpu_hour=round(inr / ctx.fx_usd_to_inr, 4),
        inr_per_gpu_hour=inr,
        interconnect=interconnect,
        checked_date=(ctx.esds_card.uploaded_at or "")[:10] or None,
        pricing_status="esds_rate_card",
        price_source="esds_rate_card",
        is_sample=ctx.esds_card.is_sample,
    )


def evaluate_facility(
    fac: dict[str, Any], spec: ClientBriefInput, sizing: SizingOutput, ctx: MatchContext
) -> FacilityMatch:
    """Score and price one facility. The only evaluation path for match, compare and BoQ."""
    pid = str(fac["provider_id"])
    target_gpu = sizing.selected_gpu
    best_off, od_rate = _pick_best_clean_offering(pid, target_gpu, ctx.offerings_by_provider)

    # A live overlay describes one GPU model. Its price, stock and fabric apply to this
    # brief only when that model is the one requested, or its listed family fallback.
    has_live = bool(fac.get("has_live_overlay"))
    live_gpu = normalize_gpu_label(str(fac.get("live_available_gpu_model") or "")) if has_live else ""
    live_fits = has_live and live_gpu in _gpu_match_candidates(target_gpu)
    live_ic = str(fac.get("live_interconnect_confirmed") or "") if live_fits else ""
    live_ic_verified = live_ic if live_ic in VERIFIED_INTERCONNECTS else None

    live_off = _live_offering(fac, live_gpu, best_off, target_gpu) if live_fits else None
    effective_off = live_off or best_off
    base_ic = str((best_off or {}).get("interconnect") or "unverified_confirm_rfq")
    interconnect = live_ic_verified or base_ic

    hw_s, hw_r, hw_k = _score_hardware(fac, spec, target_gpu, effective_off)
    rd_s, rd_r, rd_k, delay_risk, delay_reason = _score_readiness(fac, sizing, spec)
    tco_s, tco_r, tco_k = _score_tco(fac, spec, effective_off, ctx.global_median)
    cp_s, cp_r, cp_k = _score_compliance(fac, spec, ctx.residency_scope)
    tr_s, tr_r = _score_trust(fac, int(fac.get("clean_offering_count") or 0))

    if has_live:
        # The trust boost is about the operator, so it applies whatever GPU they listed.
        tr_s = min(100.0, round(tr_s + 10.0, 1))
        tr_r.append("Partner-Verified Live overlay (+10 trust boost).")
        live_count = int(fac.get("live_available_gpu_count") or 0)
        weeks = fac.get("live_handover_weeks")
        if not live_fits:
            tr_r.append(
                f"Live block is {live_count}× {live_gpu or 'unspecified GPU'}, so it is not used "
                f"for {target_gpu} price or readiness."
            )
        elif live_count >= sizing.gpu_count and (weeks is None or int(weeks) <= spec.timeline_weeks):
            rd_s = max(rd_s, 92.0)
            delay_risk = False
            delay_reason = None
            rd_r.append(
                f"Partner-Verified Live: {live_count}× {live_gpu} "
                + (f"ready in {int(weeks)} wks" if weeks is not None else "listed; confirm handover via RFQ")
            )

    fit_score = round(0.30 * hw_s + 0.25 * rd_s + 0.20 * tco_s + 0.15 * cp_s + 0.10 * tr_s, 1)

    risks = hw_k + rd_k + tco_k + cp_k
    reasons = hw_r + rd_r + tco_r + cp_r + tr_r
    if live_ic_verified is not None:
        reasons.append(f"Partner-verified interconnect confirmed: {live_ic_verified}.")
    elif sizing.requires_high_speed_fabric and interconnect == "unverified_confirm_rfq":
        # Guardrail #4: flag unverified_confirm_rfq cleanly without any score penalty
        risks.append("Interconnect unverified in public pricing — confirm InfiniBand/NVLink via RFQ.")

    card_pricing = (
        _rate_card_pricing(fac, target_gpu, spec.contract_months, interconnect, ctx)
        if live_off is None
        else None
    )
    if card_pricing is not None:
        # The price is shown and costed, but the score above never sees it
        pricing = card_pricing
        kind = "Sample ESDS" if pricing.is_sample else "ESDS"
        reasons = hw_r + rd_r + [f"{kind} rate-card price. It does not change the fit score."] + cp_r + tr_r
        if live_ic_verified is not None:
            reasons.append(f"Partner-verified interconnect confirmed: {live_ic_verified}.")
    elif effective_off and effective_off.get("usd_per_gpu_hour") is not None:
        pricing = PricingOption(
            offering_id=str(effective_off.get("offering_id")),
            gpu_label=str(effective_off.get("gpu_label")),
            commitment_tier=str(effective_off.get("commitment_tier")),
            usd_per_gpu_hour=round(float(effective_off["usd_per_gpu_hour"]), 4),
            on_demand_usd_hr=round(od_rate, 4) if od_rate is not None else None,
            interconnect=interconnect,
            is_from_price=bool(effective_off.get("is_from_price")),
            source_url=effective_off.get("source_url"),
            checked_date=effective_off.get("checked_date"),
            pricing_status="verified_clean",
            price_source="partner_verified_live" if live_off is not None else "atlas_clean",
        )
    else:
        pricing = PricingOption(
            gpu_label=target_gpu,
            interconnect=interconnect,
            pricing_status="enterprise_quote",
            price_source="atlas_clean",
        )

    tco = compute_facility_tco(
        sizing=sizing,
        contract_months=spec.contract_months,
        pricing=pricing,
        delay_risk=delay_risk,
        delay_reason=delay_reason,
        storage_network_uplift_pct=spec.storage_network_uplift_pct,
        managed_aiops_pct=spec.managed_aiops_pct,
    )

    return FacilityMatch(
        rank=0,
        facility_id=str(fac["facility_id"]),
        provider_id=pid,
        provider_name=str(fac["provider_name"]),
        site_name=str(fac["site_name"]),
        supply_bucket=str(fac["supply_bucket"]),
        country=str(fac["country"]),
        city_or_region=fac.get("city_or_region"),
        lat=float(fac["lat"]),
        lng=float(fac["lng"]),
        coord_precision=str(fac.get("coord_precision") or "unknown"),
        status=str(fac.get("status") or "Undisclosed"),
        energized_mw=float(fac["energized_mw"]) if fac.get("energized_mw") is not None else None,
        peak_planned_mw=float(fac["peak_planned_mw"]) if fac.get("peak_planned_mw") is not None else None,
        gpu_models=fac.get("gpu_models"),
        compliance_tags=fac.get("compliance_tags"),
        official_url=fac.get("official_url"),
        fit_score=fit_score,
        sub_scores=FitSubScores(
            hardware=hw_s,
            readiness=rd_s,
            tco=tco_s,
            compliance=cp_s,
            trust=tr_s,
        ),
        pricing=pricing,
        tco=tco,
        reasons=reasons,
        risks=risks,
        is_esds_native=str(fac["supply_bucket"]) == "esds_native",
        has_live_overlay=has_live,
        provenance_badge=fac.get("provenance_badge"),
        live_overlay=fac.get("live_overlay"),
    )


def rank_candidates(candidates: list[FacilityMatch], spec: ClientBriefInput) -> list[FacilityMatch]:
    """Order evaluated facilities, apply the ESDS elevation rule, and set ranks and badges."""
    # Sort primarily by unmodified fit_score
    candidates = sorted(
        candidates,
        key=lambda m: (
            m.fit_score,
            1 if m.is_esds_native else 0,
            m.energized_mw or 0.0,
        ),
        reverse=True,
    )

    # ESDS Native Priority Elevation rule (within 10.0 pts of #1 -> slot #1, unmodified score)
    if candidates:
        top_score = candidates[0].fit_score
        best_esds_idx = next(
            (i for i, m in enumerate(candidates) if m.is_esds_native), None
        )
        if best_esds_idx is not None and (top_score - candidates[best_esds_idx].fit_score) <= ESDS_ELEVATION_GAP:
            esds_top = candidates.pop(best_esds_idx)
            esds_top.recommendation_badge = "PRIMARY RECOMMENDED (ESDS NATIVE)"
            candidates.insert(0, esds_top)

    # Assign ranks and contextual badges for partner slots. "Clean" means a public price.
    clean_partner_rates = [
        m.pricing.usd_per_gpu_hour
        for m in candidates
        if not m.is_esds_native
        and m.pricing.price_source == "atlas_clean"
        and m.pricing.usd_per_gpu_hour is not None
    ]
    best_partner_rate = min(clean_partner_rates) if clean_partner_rates else None
    max_mw = max((m.energized_mw or 0.0 for m in candidates), default=0.0)

    for idx, m in enumerate(candidates):
        m.rank = idx + 1
        if m.recommendation_badge is None:
            if m.is_esds_native:
                m.recommendation_badge = "ESDS NATIVE OPTION"
            elif m.supply_bucket == "turnkey_oem" and spec.ownership_mode == "build_own":
                m.recommendation_badge = "TURNKEY OEM BUILD"
            elif (
                best_partner_rate is not None
                and m.pricing.price_source == "atlas_clean"
                and m.pricing.usd_per_gpu_hour == best_partner_rate
            ):
                m.recommendation_badge = "LOWEST CLEAN $/HR"
            elif max_mw > 0 and m.energized_mw == max_mw:
                m.recommendation_badge = "HIGHEST LIVE MW"
    return candidates


def _rank_eligible(
    spec: ClientBriefInput, sizing: SizingOutput, ctx: MatchContext
) -> list[FacilityMatch]:
    return rank_candidates(
        [
            evaluate_facility(fac, spec, sizing, ctx)
            for fac in ctx.facilities
            if _passes_hard_filter(fac, spec, ctx.residency_scope)
        ],
        spec,
    )


@dataclass(frozen=True)
class ShortlistEvaluation:
    sizing: SizingOutput
    matches: list[FacilityMatch]  # shortlist only, in the brief's own rank order
    in_scope_ids: frozenset[str]
    unavailable_ids: list[str]  # unknown or captive-intel IDs


def evaluate_shortlist(spec: ClientBriefInput, facility_ids: list[str]) -> ShortlistEvaluation:
    """Evaluate chosen facilities in exactly the order the match results give them.

    The whole market is ranked first, because the ESDS elevation rule depends on the best
    score in the full list, not the best score in the shortlist. Sites outside the brief's
    filter keep their score, go last, and carry a risk note.
    """
    sizing, ctx = build_match_context(spec)
    fac_map = {str(f["facility_id"]): f for f in ctx.facilities}
    wanted = list(dict.fromkeys(facility_ids))
    unavailable = [
        fid
        for fid in wanted
        if fid not in fac_map or str(fac_map[fid]["supply_bucket"]) == "captive_intel"
    ]
    selected = [fid for fid in wanted if fid not in unavailable]

    in_scope = [m for m in _rank_eligible(spec, sizing, ctx) if m.facility_id in selected]
    in_scope_ids = frozenset(m.facility_id for m in in_scope)
    outside = [
        evaluate_facility(fac_map[fid], spec, sizing, ctx)
        for fid in selected
        if fid not in in_scope_ids
    ]
    outside.sort(key=lambda m: (m.fit_score, m.energized_mw or 0.0), reverse=True)
    for m in outside:
        m.risks.insert(0, "Outside this brief's residency, ownership or supply filter.")

    matches = in_scope + outside
    for idx, m in enumerate(matches, start=1):
        m.rank = idx
    return ShortlistEvaluation(
        sizing=sizing,
        matches=matches,
        in_scope_ids=in_scope_ids,
        unavailable_ids=unavailable,
    )


def without_wholesale(overlay: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Copy a live overlay without the partner's wholesale rate."""
    if overlay is None:
        return None
    return {k: v for k, v in overlay.items() if k != "wholesale_usd_hr"}


def to_client_view(
    match: FacilityMatch,
    sizing: SizingOutput,
    spec: ClientBriefInput,
    scenario: Optional[BrokerageSimulationRequest] = None,
) -> FacilityMatch:
    """Return a copy that is safe to show a client (decision D1).

    A partner's wholesale rate becomes the ESDS client rate when a brokerage scenario
    exists, otherwise "Enterprise Quote". TCO is recomputed from that price, because
    totals, payback and cost of delay would each reveal the wholesale rate.
    Public list prices are unchanged.
    """
    safe = match.model_copy(deep=True)
    safe.live_overlay = without_wholesale(safe.live_overlay)
    if safe.pricing.price_source != "partner_verified_live":
        return safe

    wholesale = safe.pricing.usd_per_gpu_hour
    client_rate = client_rate_for(wholesale, scenario)
    if client_rate is not None:
        safe.pricing.usd_per_gpu_hour = client_rate
        safe.pricing.pricing_status = "esds_client_rate"
        safe.pricing.price_source = "esds_client_rate"
    else:
        safe.pricing.usd_per_gpu_hour = None
        safe.pricing.commitment_tier = None
        safe.pricing.pricing_status = "enterprise_quote"
        safe.pricing.price_source = "partner_rate_withheld"
    safe.pricing.offering_id = None
    safe.tco = compute_facility_tco(
        sizing=sizing,
        contract_months=spec.contract_months,
        pricing=safe.pricing,
        delay_risk=match.tco.delay_risk_active,
        delay_reason=match.tco.delay_reason,
        storage_network_uplift_pct=spec.storage_network_uplift_pct,
        managed_aiops_pct=spec.managed_aiops_pct,
    )
    return safe


def client_rate_for(
    wholesale_usd_hr: Optional[float], scenario: Optional[BrokerageSimulationRequest]
) -> Optional[float]:
    """Apply a brokerage scenario's markup to one wholesale rate."""
    if wholesale_usd_hr is None or scenario is None:
        return None
    priced = scenario.model_copy(update={"wholesale_usd_hr": wholesale_usd_hr})
    return compute_brokerage_margin(priced).effective_client_usd_hr


def run_match(spec: ClientBriefInput, top_k: int = 12) -> MatchResponse:
    """Execute full deterministic matchmaking pipeline without persisting."""
    sizing, ctx = build_match_context(spec)
    global_median = ctx.global_median
    candidates = _rank_eligible(spec, sizing, ctx)

    top_matches = candidates[:top_k]

    split_plan = _detect_split_plan(
        spec=spec,
        sizing=sizing,
        residency_scope=ctx.residency_scope,
        facilities=ctx.facilities,
        ranked_matches=candidates,
        offerings_by_provider=ctx.offerings_by_provider,
        unmapped_offerings=load_unmapped_matchable_offerings(),
    )

    # Deal value estimate for pipeline radar (uses clean median rate or turnkey total)
    overhead_mult = 1.0 + (spec.storage_network_uplift_pct + spec.managed_aiops_pct) / 100.0
    turnkey_capex = (
        round(sizing.gpu_count * sizing.approx_chip_cost_usd * TURNKEY_SYSTEM_CAPEX_MULTIPLIER, 2)
        if sizing.approx_chip_cost_usd is not None
        else None
    )
    turnkey_opex = round(
        sizing.cluster_power_mw * 1000.0 * COLO_USD_PER_KW_MONTH * spec.contract_months, 2
    )
    turnkey_total = round(turnkey_capex + turnkey_opex, 2) if turnkey_capex is not None else None

    if spec.ownership_mode == "build_own" and turnkey_total is not None:
        deal_val = turnkey_total
    elif global_median is not None:
        deal_val = round(sizing.gpu_count * global_median * spec.contract_months * HOURS_PER_MONTH * overhead_mult, 2)
    elif turnkey_total is not None:
        deal_val = turnkey_total
    else:
        deal_val = round(sizing.gpu_count * 4.0 * spec.contract_months * HOURS_PER_MONTH, 2)

    tco_summary = TCOSummary(
        gpu_label=sizing.selected_gpu,
        gpu_count=sizing.gpu_count,
        contract_months=spec.contract_months,
        cluster_power_mw=sizing.cluster_power_mw,
        global_clean_median_usd_hr=global_median,
        global_clean_min_usd_hr=ctx.global_min,
        global_on_demand_median_usd_hr=ctx.global_od_median,
        turnkey_capex_usd=turnkey_capex,
        turnkey_colocation_opex_usd=turnkey_opex,
        turnkey_total_usd=turnkey_total,
        estimated_3yr_deal_value_usd=deal_val,
        storage_network_uplift_pct=spec.storage_network_uplift_pct,
        managed_aiops_pct=spec.managed_aiops_pct,
        assumptions=[
            f"All hourly rates strictly exclude {count_flagged_offerings()} outlier-flagged offerings (is_outlier_flagged = 0).",
            "Commitment priority: reserved_3yr_plus → reserved_2yr → reserved_1yr → reserved_short → reserved_unspecified → on_demand.",
            f"Monthly hours: {HOURS_PER_MONTH} hrs/mo ({spec.contract_months * HOURS_PER_MONTH:,} hrs total).",
            f"Power envelope: GPU × TDP × {PUE_OVERHEAD_MULTIPLIER} (host CPU, fabric, storage & PUE).",
            f"Turnkey Build CapEx: chip_cost × {TURNKEY_SYSTEM_CAPEX_MULTIPLIER} + ${COLO_USD_PER_KW_MONTH:.0f}/kW/mo colocation.",
        ],
    )

    return MatchResponse(
        brief_id=new_id("BRF"),
        client_name=spec.client_name,
        is_confidential=spec.is_confidential,
        sizing=sizing,
        matches=top_matches,
        total_candidates_evaluated=len(candidates),
        split_plan=split_plan,
        tco_summary=tco_summary,
        created_at=utc_now_iso(),
        spec=spec,
    )


class RateCardLineError(ValueError):
    """The estimate asks for something the active card does not price. Safe to show."""


def estimate_from_rate_card(req: RateCardEstimateRequest) -> RateCardEstimate:
    """Price a need from the ESDS card, next to other companies' public price for the same GPU.

    The comparison is GPU price only, because other companies' service prices are not public.
    Partner live rates are confidential wholesale prices, so they are left out.
    """
    spec = ClientBriefInput(
        requested_gpu=req.gpu_label,
        requested_gpu_count=req.gpu_count,
        contract_months=req.term_years * 12,
        residency_country="India" if req.india_only else None,
    )
    sizing, ctx = build_match_context(spec)
    card, fx = ctx.esds_card, ctx.fx_usd_to_inr
    assert card is not None  # only hide_sample_prices removes it
    if card.is_expired:
        raise RateCardLineError("The rate card has expired. Upload a new one to price this.")
    gpu = sizing.selected_gpu
    inr = card.gpu_rate(gpu, req.term_years)
    months = req.term_years * 12

    lines: list[RateCardCostLine] = []
    if inr is not None:
        lines.append(
            RateCardCostLine(
                label=f"{gpu} GPUs",
                detail=f"{req.gpu_count:,} × {rate_card.format_inr(inr)} × {months * HOURS_PER_MONTH:,} hours",
                total_inr=round(req.gpu_count * inr * months * HOURS_PER_MONTH, 2),
            )
        )
    by_name = {s.name: s for s in card.services}
    for item in req.services:
        service = by_name.pop(item.name, None)
        price = service.price(req.term_years) if service else None
        if service is None or price is None:
            raise RateCardLineError("A chosen service has no price for this term on the current rate card.")
        periods = months if service.billing == "monthly" else 1
        lines.append(
            RateCardCostLine(
                label=service.name,
                detail=f"{item.quantity:,g} × {rate_card.format_inr(price)} per {service.unit}"
                + (f" × {months} months" if service.billing == "monthly" else ", one-time"),
                total_inr=round(item.quantity * price * periods, 2),
            )
        )
    total = round(sum(line.total_inr for line in lines), 2) if inr is not None else None

    cheapest: dict[str, FacilityMatch] = {}
    for m in _rank_eligible(spec, sizing, ctx):
        rate = m.pricing.usd_per_gpu_hour
        if rate is None or m.pricing.price_source != "atlas_clean" or m.pricing.gpu_label != gpu:
            continue
        cheapest.setdefault(m.provider_id, m)
    rows = sorted(
        (
            MarketPrice(
                provider_name=m.provider_name,
                country=m.country,
                commitment_tier=m.pricing.commitment_tier or "",
                usd_per_gpu_hour=m.pricing.usd_per_gpu_hour,
                inr_per_gpu_hour=round(m.pricing.usd_per_gpu_hour * fx, 2),
                vs_esds_pct=round((m.pricing.usd_per_gpu_hour * fx / inr - 1) * 100, 1) if inr else None,
            )
            for m in cheapest.values()
            if m.pricing.usd_per_gpu_hour is not None
        ),
        key=lambda r: r.usd_per_gpu_hour,
    )
    return RateCardEstimate(
        gpu_label=gpu,
        gpu_count=req.gpu_count,
        term_years=req.term_years,
        is_sample=card.is_sample,
        fx_usd_to_inr=fx,
        esds_inr_per_gpu_hour=inr,
        esds_usd_per_gpu_hour=round(inr / fx, 4) if inr is not None else None,
        lines=lines,
        total_inr=total,
        total_usd=round(total / fx, 2) if total is not None else None,
        market=rows[:10],
        market_companies=len(rows),
        market_median_usd=round(statistics.median(r.usd_per_gpu_hour for r in rows), 4) if rows else None,
    )
