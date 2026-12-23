"""Map, facility dossier, provider directory, and chip spec routes."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from backend.db import (
    apply_provider_display_override,
    get_atlas_conn,
    get_state_conn,
    load_merged_facilities,
    load_overlay_provider_summary,
)
from backend.engine import without_wholesale

router = APIRouter(prefix="/api", tags=["map"])

# Internal commercial data that must never reach the map (decision D1)
MAP_HIDDEN_FIELDS: frozenset[str] = frozenset(
    {"live_overlay", "live_wholesale_usd_hr", "live_submission_id"}
)


@router.get("/map")
def get_map_geojson(
    buckets: Optional[str] = Query(default=None, max_length=200, description="Comma-separated supply_bucket filter"),
    country: Optional[str] = Query(default=None, max_length=200),
    gpu: Optional[str] = Query(default=None, max_length=200),
    energized_only: bool = Query(default=False),
    show_captive: bool = Query(default=False),
    show_depin: bool = Query(default=False),
    show_consumer: bool = Query(default=False),
    search: Optional[str] = Query(default=None, max_length=200),
) -> dict[str, Any]:
    """Return filtered GeoJSON FeatureCollection merging atlas.db + live_facility_overlays."""
    requested_buckets = (
        {b.strip() for b in buckets.split(",") if b.strip()} if buckets else None
    )

    with get_atlas_conn() as conn, get_state_conn() as state_conn:
        fac_rows = load_merged_facilities(conn, state_conn)
        # Clean GPU coverage per provider from compute_offerings (strictly is_outlier_flagged = 0)
        gpu_rows = conn.execute(
            """
            SELECT provider_id, GROUP_CONCAT(DISTINCT gpu_label) AS clean_gpus
            FROM compute_offerings
            WHERE is_outlier_flagged = 0
            GROUP BY provider_id
            """
        ).fetchall()
        provider_clean_gpus = {
            str(r["provider_id"]): str(r["clean_gpus"] or "") for r in gpu_rows
        }

        all_gpus = [
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT gpu_label FROM compute_offerings WHERE is_outlier_flagged = 0 ORDER BY gpu_label"
            ).fetchall()
        ]
        clean_offerings_total = conn.execute(
            "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 0"
        ).fetchone()[0]
        outlier_offerings_total = conn.execute(
            "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 1"
        ).fetchone()[0]

    countries = sorted({str(r["country"]) for r in fac_rows if r.get("country")})
    matchable_sites = sum(1 for r in fac_rows if int(r.get("is_matchable") or 0) == 1)
    esds_native_sites = sum(1 for r in fac_rows if str(r.get("supply_bucket") or "") == "esds_native")
    disclosed_mw_rows = [
        float(r["energized_mw"])
        for r in fac_rows
        if int(r.get("is_matchable") or 0) == 1 and r.get("energized_mw") is not None
    ]
    live_overlays_active = sum(1 for r in fac_rows if r.get("has_live_overlay"))

    filtered: list[dict[str, Any]] = []
    gpu_q = gpu.strip().lower() if gpu and gpu.strip() else None
    country_q = country.strip().lower() if country and country.strip() else None
    search_q = search.strip().lower() if search and search.strip() else None

    for row in fac_rows:
        bucket = str(row.get("supply_bucket") or "")
        is_matchable = int(row.get("is_matchable") or 0)

        # Intel-layer visibility isolation
        if is_matchable == 0:
            if bucket == "captive_intel" and not show_captive:
                continue
            if bucket == "depin_marketplace" and not show_depin:
                continue
            if bucket == "consumer_only_cloud" and not show_consumer:
                continue

        if requested_buckets is not None and bucket not in requested_buckets:
            continue

        if country_q and str(row.get("country") or "").lower() != country_q:
            continue

        if energized_only:
            emw = row.get("energized_mw")
            if emw is None or float(emw) <= 0.0:
                continue

        clean_gpus_str = provider_clean_gpus.get(str(row["provider_id"]), "")
        if gpu_q:
            haystack_gpu = f"{row.get('gpu_models') or ''} {row.get('live_available_gpu_model') or ''} {clean_gpus_str}".lower()
            if gpu_q not in haystack_gpu:
                continue

        if search_q:
            haystack = " ".join(
                str(row.get(k) or "")
                for k in (
                    "facility_id",
                    "provider_name",
                    "site_name",
                    "country",
                    "city_or_region",
                    "gpu_models",
                    "live_available_gpu_model",
                    "compliance_tags",
                )
            ).lower()
            if search_q not in haystack:
                continue

        row["clean_gpus"] = clean_gpus_str
        filtered.append(row)

    # Compute dynamic overlap counts per exact (lat, lng) coordinate AFTER overlay merge
    coord_groups: dict[tuple[float, float], list[str]] = defaultdict(list)
    for row in filtered:
        key = (round(float(row["lat"]), 6), round(float(row["lng"]), 6))
        coord_groups[key].append(str(row["facility_id"]))

    features: list[dict[str, Any]] = []
    for row in filtered:
        key = (round(float(row["lat"]), 6), round(float(row["lng"]), 6))
        group_ids = coord_groups[key]
        props = {k: v for k, v in row.items() if k not in MAP_HIDDEN_FIELDS}
        props["overlap_count"] = len(group_ids)
        props["overlap_ids"] = ",".join(group_ids)
        props["is_primary_at_coord"] = 1 if group_ids[0] == str(row["facility_id"]) else 0
        # Coalesce null numeric counts to 0 for safe MapLibre expressions, preserving null prices/MW
        props["clean_offering_count"] = int(props.get("clean_offering_count") or 0)
        props["has_blackwell"] = int(props.get("has_blackwell") or 0)
        props["has_infiniband_listed"] = int(props.get("has_infiniband_listed") or 0)
        props["has_live_overlay"] = bool(props.get("has_live_overlay"))
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [float(row["lng"]), float(row["lat"])],
                },
                "properties": props,
            }
        )

    return {
        "type": "FeatureCollection",
        "features": features,
        "meta": {
            "returned_count": len(features),
            "overlapping_hubs": sum(1 for ids in coord_groups.values() if len(ids) > 1),
            "countries": countries,
            "gpus": all_gpus,
            "kpis": {
                "matchable_sites": matchable_sites,
                "esds_native_sites": esds_native_sites,
                "tracked_live_mw": round(sum(disclosed_mw_rows), 1),
                "disclosed_mw_count": len(disclosed_mw_rows),
                "total_sites": len(fac_rows),
                "live_overlays_active": live_overlays_active,
                "clean_offerings_total": int(clean_offerings_total),
                "outlier_offerings_total": int(outlier_offerings_total),
            },
        },
    }


@router.get("/facilities/{facility_id}")
def get_facility_dossier(
    facility_id: str,
    include_wholesale: bool = Query(
        default=False, description="Internal Brokerage Desk only: include the partner wholesale rate"
    ),
) -> dict[str, Any]:
    """Return full Facility Dossier for both base atlas.db pins and approved LIVE_* pins.

    Only ESDS staff can call this (see `access.POLICY`). The partner's wholesale rate is left
    out unless asked for, so a client-mode screen never shows it.
    """
    with get_atlas_conn() as conn, get_state_conn() as state_conn:
        all_merged = load_merged_facilities(conn, state_conn)
        facility = next((f for f in all_merged if str(f["facility_id"]) == facility_id), None)
        if not facility:
            raise HTTPException(status_code=404, detail=f"Facility '{facility_id}' not found.")

        live_overlay = facility.get("live_overlay")
        facility_out = {k: v for k, v in facility.items() if k != "live_overlay"}
        if not include_wholesale:
            live_overlay = without_wholesale(live_overlay)
            facility_out.pop("live_wholesale_usd_hr", None)

        prov_row = conn.execute(
            "SELECT * FROM providers WHERE provider_id = ?", (facility_out["provider_id"],)
        ).fetchone()
        provider = apply_provider_display_override(dict(prov_row)) if prov_row else None

        offerings = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM compute_offerings
                WHERE provider_id = ?
                ORDER BY is_outlier_flagged ASC, gpu_label ASC, usd_per_gpu_hour ASC
                """,
                (facility_out["provider_id"],),
            ).fetchall()
        ]
        clean_offerings = [o for o in offerings if int(o.get("is_outlier_flagged") or 0) == 0]
        flagged_offerings = [o for o in offerings if int(o.get("is_outlier_flagged") or 0) == 1]

        timelines = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM facility_timelines
                WHERE facility_id = ?
                ORDER BY date ASC
                """,
                (facility_id,),
            ).fetchall()
        ]

        chip_quantities = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM facility_chip_quantities
                WHERE facility_id = ?
                ORDER BY date ASC, number_of_units DESC
                """,
                (facility_id,),
            ).fetchall()
        ]

        # Sibling sites sharing the exact same (lat, lng) across merged pool
        co_located = [
            {
                "facility_id": f["facility_id"],
                "provider_name": f["provider_name"],
                "site_name": f["site_name"],
                "supply_bucket": f["supply_bucket"],
                "is_matchable": f["is_matchable"],
                "energized_mw": f.get("energized_mw"),
                "min_clean_usd_hr": f.get("min_clean_usd_hr"),
            }
            for f in all_merged
            if abs(float(f["lat"]) - float(facility_out["lat"])) < 1e-6
            and abs(float(f["lng"]) - float(facility_out["lng"])) < 1e-6
            and str(f["facility_id"]) != facility_id
        ]

    # Add friendly display metadata for ESDS native facility country context
    if facility_out.get("provider_id") == "PRV_ESDS":
        facility_out["provider_hq_display"] = "Nashik, India (7 India DCs + Sydney AI Factory)"

    return {
        "facility": facility_out,
        "provider": provider,
        "live_overlay": live_overlay,
        "clean_offerings": clean_offerings,
        "flagged_offerings": flagged_offerings,
        "timelines": timelines,
        "chip_quantities": chip_quantities,
        "co_located_facilities": co_located,
    }


@router.get("/providers")
def list_providers(
    unmapped_only: bool = Query(default=False),
    mapped_only: bool = Query(default=False),
    matchable_only: bool = Query(default=False),
    bucket: Optional[str] = Query(default=None, max_length=200),
    gpu: Optional[str] = Query(default=None, max_length=200),
    search: Optional[str] = Query(default=None, max_length=200),
) -> dict[str, Any]:
    """Return all 201 canonical providers dynamically enriched with live_facility_overlays."""
    with get_atlas_conn() as conn, get_state_conn() as state_conn:
        rows = [
            apply_provider_display_override(dict(r))
            for r in conn.execute(
                """
                SELECT * FROM providers
                ORDER BY
                    CASE WHEN provider_id = 'PRV_ESDS' THEN 0 ELSE 1 END ASC,
                    is_matchable DESC,
                    COALESCE(has_blackwell, 0) DESC,
                    COALESCE(clean_offering_count, 0) DESC,
                    provider_name ASC
                """
            ).fetchall()
        ]
        overlay_summary = load_overlay_provider_summary(state_conn)

        # Verify clean offering counts, Blackwell & spot transparency directly from compute_offerings
        stats_rows = conn.execute(
            """
            SELECT
                provider_id,
                SUM(CASE WHEN is_outlier_flagged = 0 THEN 1 ELSE 0 END) AS clean_count,
                SUM(CASE WHEN is_outlier_flagged = 1 THEN 1 ELSE 0 END) AS flagged_count,
                GROUP_CONCAT(DISTINCT CASE WHEN is_outlier_flagged = 0 THEN gpu_label END) AS clean_gpu_list
            FROM compute_offerings
            GROUP BY provider_id
            """
        ).fetchall()
        stats_map = {str(r["provider_id"]): dict(r) for r in stats_rows}

        clean_price_rows = conn.execute(
            """
            SELECT provider_id, gpu_label, commitment_tier, usd_per_gpu_hour
            FROM compute_offerings
            WHERE is_outlier_flagged = 0 AND usd_per_gpu_hour IS NOT NULL
            ORDER BY provider_id ASC, usd_per_gpu_hour ASC,
                     CASE WHEN commitment_tier = 'spot' THEN 1 ELSE 0 END ASC
            """
        ).fetchall()
        blackwell_skus = {"B200", "B300", "GB200", "GB300"}
        min_clean_spot_map: dict[str, bool] = {}
        min_blackwell_spot_map: dict[str, bool] = {}
        for cr in clean_price_rows:
            pid = str(cr["provider_id"])
            is_spot = str(cr["commitment_tier"] or "") == "spot"
            if pid not in min_clean_spot_map:
                min_clean_spot_map[pid] = is_spot
            if str(cr["gpu_label"] or "") in blackwell_skus and pid not in min_blackwell_spot_map:
                min_blackwell_spot_map[pid] = is_spot

    # Apply dynamic overlay graduation (e.g. PRV_VERDA LIVE_001 -> has_map_pin=1) before counting
    for p in rows:
        pid = str(p["provider_id"])
        ov = overlay_summary.get(pid)
        if ov:
            p["has_live_verified_capacity"] = True
            p["live_overlay_count"] = int(ov["live_overlay_count"])
            p["live_facility_ids"] = ov["live_facility_ids"]
            if int(ov["new_pin_count"]) > 0:
                p["has_map_pin"] = 1
        else:
            p["has_live_verified_capacity"] = False
            p["live_overlay_count"] = 0
            p["live_facility_ids"] = []

    total_all = len(rows)
    total_unmapped = sum(1 for r in rows if int(r.get("has_map_pin") or 0) == 0)
    total_mapped = total_all - total_unmapped

    search_q = search.strip().lower() if search and search.strip() else None
    gpu_q = gpu.strip().lower() if gpu and gpu.strip() else None

    result: list[dict[str, Any]] = []
    for p in rows:
        pid = str(p["provider_id"])
        st = stats_map.get(pid, {})
        p["verified_clean_count"] = int(st.get("clean_count") or 0)
        p["flagged_outlier_count"] = int(st.get("flagged_count") or 0)
        p["clean_gpu_list"] = str(st.get("clean_gpu_list") or "")
        p["clean_offering_count"] = int(p.get("clean_offering_count") or p["verified_clean_count"])
        p["min_clean_is_spot"] = bool(min_clean_spot_map.get(pid, False))
        p["min_blackwell_is_spot"] = bool(min_blackwell_spot_map.get(pid, False))

        if unmapped_only and int(p.get("has_map_pin") or 0) != 0:
            continue
        if mapped_only and int(p.get("has_map_pin") or 0) != 1:
            continue
        if matchable_only and int(p.get("is_matchable") or 0) != 1:
            continue
        if bucket and str(p.get("supply_bucket") or "") != bucket:
            continue
        if gpu_q:
            hay_gpu = f"{p.get('priced_gpus') or ''} {p['clean_gpu_list']}".lower()
            if gpu_q not in hay_gpu:
                continue
        if search_q:
            hay = " ".join(
                str(p.get(k) or "")
                for k in ("provider_name", "provider_id", "hq_display", "hq_country", "supply_bucket", "priced_gpus", "clean_gpu_list")
            ).lower()
            if search_q not in hay:
                continue
        result.append(p)

    return {
        "providers": result,
        "meta": {
            "returned_count": len(result),
            "total_providers": total_all,
            "total_unmapped": total_unmapped,
            "total_mapped": total_mapped,
        },
    }


@router.get("/chips")
def list_chips() -> dict[str, Any]:
    """Return all 33 Epoch AI chip_specs rows."""
    with get_atlas_conn() as conn:
        chips = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM chip_specs ORDER BY COALESCE(tdp_watts, 0) DESC, chip_name ASC"
            ).fetchall()
        ]
    return {"chips": chips, "count": len(chips)}
