"""Executive Demand Radar analytics and mandatory legal attribution routes."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from typing import Any

from fastapi import APIRouter

from backend.db import get_atlas_conn, get_state_conn, load_merged_facilities

router = APIRouter(prefix="/api", tags=["analytics"])

USD_TO_INR_RATE = float(os.getenv("USD_TO_INR_RATE", "85.0"))


@router.get("/analytics/demand-radar")
def get_demand_radar() -> dict[str, Any]:
    """Aggregate client briefs in app_state.db against merged atlas + live overlay supply."""
    with get_state_conn() as conn:
        briefs = [
            dict(r)
            for r in conn.execute("SELECT * FROM client_briefs ORDER BY created_at DESC").fetchall()
        ]
        rfq_count = conn.execute("SELECT COUNT(*) FROM rfq_packs").fetchone()[0]
        quoted_count = conn.execute(
            "SELECT COUNT(*) FROM rfq_dispatches WHERE status IN ('quoted', 'shortlisted')"
        ).fetchone()[0]

    with get_atlas_conn() as aconn, get_state_conn() as sconn:
        supply_by_gpu_rows = aconn.execute(
            """
            SELECT o.gpu_label, COUNT(DISTINCT o.provider_id) AS providers, COUNT(*) AS clean_rows,
                   MIN(o.usd_per_gpu_hour) AS min_usd_hr
            FROM compute_offerings o
            JOIN providers p ON o.provider_id = p.provider_id
            WHERE o.is_outlier_flagged = 0 AND p.is_matchable = 1
            GROUP BY o.gpu_label
            """
        ).fetchall()
        supply_by_gpu = {str(r["gpu_label"]): dict(r) for r in supply_by_gpu_rows}

        merged_facs = load_merged_facilities(aconn, sconn)

    def _mentions_blackwell(f: dict[str, Any]) -> bool:
        if int(f.get("has_blackwell") or 0) == 1:
            return True
        txt = f"{f.get('gpu_models') or ''} {f.get('live_available_gpu_model') or ''}".lower()
        return any(tok in txt for tok in ("b200", "b300", "gb200", "gb300", "blackwell"))

    india_blackwell_declared_operators = len(
        {
            str(f["provider_id"])
            for f in merged_facs
            if str(f.get("country") or "") == "India"
            and int(f.get("is_matchable") or 0) == 1
            and str(f.get("supply_bucket") or "") != "turnkey_oem"
            and _mentions_blackwell(f)
        }
    )
    india_blackwell_priced_operators = len(
        {
            str(f["provider_id"])
            for f in merged_facs
            if str(f.get("country") or "") == "India"
            and int(f.get("is_matchable") or 0) == 1
            and int(f.get("has_blackwell") or 0) == 1
        }
    )
    india_blackwell_oem_count = len(
        {
            str(f["provider_id"])
            for f in merged_facs
            if str(f.get("country") or "") == "India"
            and int(f.get("is_matchable") or 0) == 1
            and str(f.get("supply_bucket") or "") == "turnkey_oem"
            and _mentions_blackwell(f)
        }
    )

    country_supply: dict[str, dict[str, Any]] = {}
    for f in merged_facs:
        if int(f.get("is_matchable") or 0) != 1:
            continue
        c = str(f.get("country") or "")
        entry = country_supply.setdefault(c, {"matchable_sites": 0, "live_mw": 0.0})
        entry["matchable_sites"] += 1
        if f.get("energized_mw") is not None:
            entry["live_mw"] += float(f["energized_mw"])

    gpu_demand_count: dict[str, int] = defaultdict(int)
    gpu_demand_units: dict[str, int] = defaultdict(int)
    gpu_pipeline_usd: dict[str, float] = defaultdict(float)

    region_demand_briefs: dict[str, int] = defaultdict(int)
    region_pipeline_usd: dict[str, float] = defaultdict(float)

    total_pipeline_usd = 0.0
    total_gpus_demanded = 0
    total_mw_demanded = 0.0
    split_triggered_count = 0
    recent_briefs: list[dict[str, Any]] = []

    for b in briefs:
        spec = json.loads(b["parsed_spec_json"])
        sizing = json.loads(b["sizing_output_json"])
        val_usd = float(b["estimated_3yr_value_usd"] or 0.0)
        sku = str(sizing.get("selected_gpu") or "B300")
        gpus = int(sizing.get("gpu_count") or 0)
        mw = float(sizing.get("cluster_power_mw") or 0.0)
        region = str(spec.get("residency_country") or spec.get("target_region") or "Global")

        gpu_demand_count[sku] += 1
        gpu_demand_units[sku] += gpus
        gpu_pipeline_usd[sku] += val_usd

        region_demand_briefs[region] += 1
        region_pipeline_usd[region] += val_usd

        total_pipeline_usd += val_usd
        total_gpus_demanded += gpus
        total_mw_demanded += mw
        if b.get("split_plan_json"):
            split_triggered_count += 1

        recent_briefs.append(
            {
                "brief_id": b["brief_id"],
                "client_name": b["client_name"],
                "is_confidential": bool(b["is_confidential"]),
                "workload_type": spec.get("workload_type"),
                "ownership_mode": spec.get("ownership_mode"),
                "gpu_label": sku,
                "gpu_count": gpus,
                "cluster_power_mw": round(mw, 3),
                "region": region,
                "estimated_3yr_value_usd": round(val_usd, 2),
                "has_split_plan": bool(b.get("split_plan_json")),
                "created_at": b["created_at"],
            }
        )

    demand_by_gpu = []
    for sku, count in sorted(gpu_demand_count.items(), key=lambda x: gpu_pipeline_usd[x[0]], reverse=True):
        sup = supply_by_gpu.get(sku, {})
        demand_by_gpu.append(
            {
                "gpu_label": sku,
                "brief_count": count,
                "total_gpus_requested": gpu_demand_units[sku],
                "pipeline_usd": round(gpu_pipeline_usd[sku], 2),
                "global_matchable_providers": int(sup.get("providers") or 0),
                "min_clean_usd_hr": round(float(sup["min_usd_hr"]), 2) if sup.get("min_usd_hr") is not None else None,
            }
        )

    demand_by_region = []
    for reg, count in sorted(region_demand_briefs.items(), key=lambda x: region_pipeline_usd[x[0]], reverse=True):
        if reg == "Global":
            sup_sites = sum(int(v["matchable_sites"]) for v in country_supply.values())
            sup_mw = round(sum(float(v["live_mw"]) for v in country_supply.values()), 1)
        else:
            cs = country_supply.get(reg, {})
            sup_sites = int(cs.get("matchable_sites") or 0)
            sup_mw = round(float(cs.get("live_mw") or 0.0), 1)
        demand_by_region.append(
            {
                "region": reg,
                "brief_count": count,
                "pipeline_usd": round(region_pipeline_usd[reg], 2),
                "matchable_supply_sites": sup_sites,
                "disclosed_live_mw": sup_mw,
            }
        )

    # Deterministic strategic CapEx recommendations driven by real DB gaps
    capex_recommendations: list[dict[str, Any]] = []
    if india_blackwell_priced_operators <= 3:
        capex_recommendations.append(
            {
                "priority": "HIGH",
                "title": "Accelerate Domestic Blackwell (B300 / GB200) Sovereign Pod",
                "rationale": (
                    f"{india_blackwell_declared_operators} India operators declare Blackwell/B300 roadmaps "
                    f"({india_blackwell_priced_operators} publicly priced, "
                    f"{india_blackwell_declared_operators - india_blackwell_priced_operators} enterprise quote incl. ESDS; "
                    f"plus {india_blackwell_oem_count} Turnkey OEM). Bringing phased B300 capacity online inside "
                    "ESDS Nashik / Airoli / Ghaziabad Green DC directly captures RBI & MeitY demand."
                ),
                "target_action": "Dedicate 128–256 liquid-cooled B300 GPUs from the Sharon AI / OEM pipeline for BFSI.",
            }
        )
    if split_triggered_count > 0:
        capex_recommendations.append(
            {
                "priority": "HIGH",
                "title": "Productize ESDS Hybrid Train-Global / Infer-India SKU",
                "rationale": (
                    f"{split_triggered_count} of {len(briefs)} active briefs trigger a Hybrid 2-Region Split "
                    "due to global-vs-India Blackwell pricing spreads (>25%)."
                ),
                "target_action": "Package pre-negotiated partner training bursts + ESDS India resident inference SLA.",
            }
        )
    capex_recommendations.append(
        {
            "priority": "MEDIUM",
            "title": "Publish Verified Clean Rate Cards for ESDS Native Sites",
            "rationale": (
                "All 8 ESDS facilities currently show 'Enterprise Quote' in public data. Publishing indicative "
                "3-year reserved reference bands speeds up automated TCO shortlisting."
            ),
            "target_action": "Establish internal reserved H200 / B300 / MI300X rate cards in Deal Room templates.",
        }
    )

    total_pipeline_inr_cr = (total_pipeline_usd * USD_TO_INR_RATE) / 10_000_000.0

    return {
        "kpis": {
            "total_briefs": len(briefs),
            "total_gpus_demanded": total_gpus_demanded,
            "total_mw_demanded": round(total_mw_demanded, 3),
            "total_pipeline_usd": round(total_pipeline_usd, 2),
            "total_pipeline_inr_cr": round(total_pipeline_inr_cr, 2),
            "usd_to_inr_rate": USD_TO_INR_RATE,
            "active_rfqs": int(rfq_count),
            "quotes_received": int(quoted_count),
            "split_triggered_briefs": split_triggered_count,
            "india_blackwell_declared_operators": int(india_blackwell_declared_operators),
            "india_blackwell_priced_operators": int(india_blackwell_priced_operators),
            "india_blackwell_oem_count": int(india_blackwell_oem_count),
            "india_blackwell_priced_providers": int(india_blackwell_priced_operators),
        },
        "demand_by_gpu": demand_by_gpu,
        "demand_by_region": demand_by_region,
        "capex_recommendations": capex_recommendations,
        "recent_briefs": recent_briefs,
    }


@router.get("/attribution")
def get_attribution() -> dict[str, Any]:
    """Return mandatory legal licensing & citation metadata from atlas.db."""
    with get_atlas_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM data_sources_attribution").fetchall()
        ]
    return {
        "short_footer": "Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS",
        "sources": rows,
        "count": len(rows),
    }
