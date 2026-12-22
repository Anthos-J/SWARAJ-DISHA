"""Blind RFQ brokerage, tokenized vendor quotes, pilot benchmarks, and Excel BoQ export routes.

CRITICAL Safeguard #2 (FastAPI route ordering):
GET /api/rfq/list and GET /api/rfq/token/{token} MUST be registered BEFORE GET /api/rfq/{rfq_id}
so '/list' is never captured as an rfq_id path parameter.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from backend.db import (
    get_atlas_conn,
    get_state_conn,
    load_merged_facilities,
    new_id,
    next_rfq_code,
    utc_now_iso,
)
from backend.engine import (
    PUE_OVERHEAD_MULTIPLIER,
    compute_brokerage_margin,
    load_chip_specs,
    size_workload,
)
from backend.exporter import generate_boq_workbook
from backend.pricing_ml import get_pricing_evaluator, normalize_commitment_tier
from backend.schemas import (
    BOQExportRequest,
    BenchmarkCreate,
    BrokerageSimulationRequest,
    BrokerageSimulationResult,
    ClientBriefInput,
    PricingModelStats,
    QuoteEvaluation,
    QuoteEvaluationRequest,
    RFQCreateRequest,
    VendorQuoteSubmit,
)

router = APIRouter(prefix="/api", tags=["deals"])


def _safe_eval_dispatch(
    disp: dict[str, Any],
    spec_snapshot: dict[str, Any],
    fac_lookup: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Safeguard #4: Reliably pull target GPU from spec_snapshot & bucket from merged facility."""
    quoted = disp.get("quoted_usd_hr")
    if quoted is None:
        return None
    gpu_label = str(spec_snapshot.get("gpu_label") or "B300")
    fac_meta = fac_lookup.get(str(disp.get("facility_id") or ""), {})
    supply_bucket = str(fac_meta.get("supply_bucket") or "neocloud")
    tier = normalize_commitment_tier(disp.get("commitment_offered"))
    interconnect = str(disp.get("interconnect_confirmed") or "unverified_confirm_rfq")
    return get_pricing_evaluator().evaluate_quote(
        gpu_label=gpu_label,
        commitment_tier=tier,
        quoted_usd_hr=float(quoted),
        interconnect=interconnect,
        supply_bucket=supply_bucket,
    ).model_dump()


# ── Static & ML/Brokerage routes registered FIRST (Safeguard #2) ──


@router.post("/pricing/evaluate-quote", response_model=QuoteEvaluation)
def evaluate_vendor_quote_price(payload: QuoteEvaluationRequest) -> QuoteEvaluation:
    """Evaluate a quoted USD/GPU-hr rate against clean empirical IQR + Ridge ML model."""
    return get_pricing_evaluator().evaluate_quote(
        gpu_label=payload.gpu_label,
        commitment_tier=payload.commitment_tier,
        quoted_usd_hr=payload.quoted_usd_hr,
        interconnect=payload.interconnect,
        supply_bucket=payload.supply_bucket,
    )


@router.get("/pricing/model-stats", response_model=PricingModelStats)
def get_pricing_model_stats() -> PricingModelStats:
    """Return honest 5-fold CV diagnostics and dataset counts for the pricing ML model."""
    return get_pricing_evaluator().get_model_stats()


@router.post("/brokerage/simulate", response_model=BrokerageSimulationResult)
def simulate_brokerage_margin(req: BrokerageSimulationRequest) -> BrokerageSimulationResult:
    """Compute ESDS brokerage margin, SWARAJ attach uplift, client contract & true GM%."""
    return compute_brokerage_margin(req)


@router.get("/rfq/list")
def list_rfq_packs() -> dict[str, Any]:
    """List all Blind RFQ packs with dispatch quote progress counts."""
    with get_state_conn() as conn:
        packs = [
            dict(r)
            for r in conn.execute("SELECT * FROM rfq_packs ORDER BY created_at DESC").fetchall()
        ]
        result: list[dict[str, Any]] = []
        for p in packs:
            dispatches = [
                dict(d)
                for d in conn.execute(
                    "SELECT status, quoted_usd_hr FROM rfq_dispatches WHERE rfq_id = ?",
                    (p["rfq_id"],),
                ).fetchall()
            ]
            bench_count = conn.execute(
                "SELECT COUNT(*) FROM pilot_benchmarks WHERE rfq_id = ?",
                (p["rfq_id"],),
            ).fetchone()[0]
            result.append(
                {
                    "rfq_id": p["rfq_id"],
                    "brief_id": p["brief_id"],
                    "anonymized_code": p["anonymized_code"],
                    "status": p["status"],
                    "spec_snapshot": json.loads(p["spec_snapshot_json"]),
                    "dispatch_count": len(dispatches),
                    "quoted_count": sum(1 for d in dispatches if d["status"] in ("quoted", "shortlisted")),
                    "benchmark_count": int(bench_count),
                    "created_at": p["created_at"],
                }
            )
    return {"rfqs": result, "count": len(result)}


@router.get("/rfq/token/{token}")
def get_vendor_rfq_by_token(token: str) -> dict[str, Any]:
    """Tokenized anonymized RFQ view for external suppliers (hides client name if confidential)."""
    with get_state_conn() as conn:
        disp = conn.execute(
            "SELECT * FROM rfq_dispatches WHERE token = ?", (token,)
        ).fetchone()
        if not disp:
            raise HTTPException(status_code=404, detail="Invalid or expired RFQ vendor token.")
        pack = conn.execute(
            "SELECT * FROM rfq_packs WHERE rfq_id = ?", (disp["rfq_id"],)
        ).fetchone()

    spec_snap = json.loads(pack["spec_snapshot_json"])
    is_conf = bool(spec_snap.get("is_confidential", True))
    # Mask end-client identity strictly when confidential
    public_spec = dict(spec_snap)
    if is_conf:
        public_spec["client_label"] = f"CONFIDENTIAL — Managed via ESDS Gateway ({pack['anonymized_code']})"
    else:
        public_spec["client_label"] = spec_snap.get("client_label") or pack["anonymized_code"]

    return {
        "dispatch_id": disp["dispatch_id"],
        "rfq_id": disp["rfq_id"],
        "anonymized_code": pack["anonymized_code"],
        "provider_name": disp["provider_name"],
        "facility_id": disp["facility_id"],
        "status": disp["status"],
        "is_confidential": is_conf,
        "spec_snapshot": public_spec,
        "existing_quote": (
            {
                "quoted_usd_hr": disp["quoted_usd_hr"],
                "commitment_offered": disp["commitment_offered"],
                "handover_weeks": disp["handover_weeks"],
                "sla_uptime_pct": disp["sla_uptime_pct"],
                "spare_node_pct": disp["spare_node_pct"],
                "interconnect_confirmed": disp["interconnect_confirmed"],
                "vendor_notes": disp["vendor_notes"],
                "updated_at": disp["updated_at"],
            }
            if disp["quoted_usd_hr"] is not None
            else None
        ),
    }


@router.post("/rfq/token/{token}/quote")
def submit_vendor_quote(token: str, payload: VendorQuoteSubmit) -> dict[str, Any]:
    """Persist binding vendor quote submission immediately into app_state.db."""
    now = utc_now_iso()
    with get_state_conn() as conn:
        disp = conn.execute(
            "SELECT * FROM rfq_dispatches WHERE token = ?", (token,)
        ).fetchone()
        if not disp:
            raise HTTPException(status_code=404, detail="Invalid or expired RFQ vendor token.")

        conn.execute(
            """
            UPDATE rfq_dispatches
            SET quoted_usd_hr = ?,
                commitment_offered = ?,
                handover_weeks = ?,
                sla_uptime_pct = ?,
                spare_node_pct = ?,
                interconnect_confirmed = ?,
                vendor_notes = ?,
                status = 'quoted',
                updated_at = ?
            WHERE token = ?
            """,
            (
                payload.quoted_usd_hr,
                payload.commitment_offered,
                payload.handover_weeks,
                payload.sla_uptime_pct,
                payload.spare_node_pct,
                payload.interconnect_confirmed,
                payload.vendor_notes,
                now,
                token,
            ),
        )
        updated = dict(
            conn.execute("SELECT * FROM rfq_dispatches WHERE token = ?", (token,)).fetchone()
        )
        pack = conn.execute(
            "SELECT spec_snapshot_json FROM rfq_packs WHERE rfq_id = ?", (updated["rfq_id"],)
        ).fetchone()
        spec_snap = json.loads(pack["spec_snapshot_json"]) if pack else {}

    with get_atlas_conn() as aconn, get_state_conn() as sconn:
        fac_lookup = {
            str(f["facility_id"]): f for f in load_merged_facilities(aconn, sconn)
        }
    updated["fair_price_eval"] = _safe_eval_dispatch(updated, spec_snap, fac_lookup)

    return {
        "message": "Binding quote submitted to ESDS Blind RFQ Deal Room.",
        "dispatch": updated,
        "fair_price_eval": updated["fair_price_eval"],
    }


@router.post("/rfq/create")
def create_blind_rfq(req: RFQCreateRequest) -> dict[str, Any]:
    """Create an anonymized Blind RFQ pack and unique vendor quote links for 1–5 facilities."""
    with get_atlas_conn() as conn, get_state_conn() as state_conn:
        fac_map = {
            str(r["facility_id"]): r for r in load_merged_facilities(conn, state_conn)
        }
    ordered = [fac_map[fid] for fid in req.facility_ids if fid in fac_map]
    if not ordered:
        raise HTTPException(status_code=400, detail="No valid facility_ids supplied.")

    # Never allow captive_intel inside a Blind RFQ dispatch
    if any(f["supply_bucket"] == "captive_intel" for f in ordered):
        raise HTTPException(
            status_code=400,
            detail="captive_intel facilities cannot be included in a client Blind RFQ.",
        )

    # Derive power envelope if not passed explicitly
    gpu_label = req.gpu_label or "B300"
    gpu_count = req.gpu_count or 64
    cluster_mw = req.cluster_power_mw
    if cluster_mw is None:
        sizing = size_workload(
            ClientBriefInput(requested_gpu=gpu_label, requested_gpu_count=gpu_count),
            load_chip_specs(),
        )
        cluster_mw = sizing.cluster_power_mw

    now = utc_now_iso()
    rfq_id = new_id("RFQ")
    with get_state_conn() as conn:
        anon_code = next_rfq_code(conn)
        # Validate brief_id FK if supplied
        valid_brief_id = None
        if req.brief_id:
            hit = conn.execute(
                "SELECT brief_id FROM client_briefs WHERE brief_id = ?", (req.brief_id,)
            ).fetchone()
            if hit:
                valid_brief_id = req.brief_id

        spec_snapshot = {
            "anonymized_code": anon_code,
            "is_confidential": req.is_confidential,
            "client_label": (
                f"CONFIDENTIAL ({anon_code})"
                if req.is_confidential
                else (req.client_label or anon_code)
            ),
            "gpu_label": gpu_label,
            "gpu_count": gpu_count,
            "cluster_power_mw": round(float(cluster_mw), 4),
            "pue_overhead_multiplier": PUE_OVERHEAD_MULTIPLIER,
            "contract_months": req.contract_months,
            "timeline_weeks": req.timeline_weeks,
            "compliance_required": req.compliance_required,
            "requires_high_speed_fabric": req.requires_high_speed_fabric,
            "notes": req.notes,
            "mandatory_rfq_checklist": [
                "Confirm exact interconnect fabric (InfiniBand NDR/XDR, Spectrum-X RoCEv2, or NVLink domain).",
                "Confirm energized MW availability and binding handover SLA weeks.",
                "Specify contractual uptime SLA %, spare node ratio %, and liquid cooling readiness.",
                "Confirm support for 24-hr Proof-of-Goodput pilot (NCCL busbw, tokens/sec, storage read GB/s).",
            ],
        }

        conn.execute(
            """
            INSERT INTO rfq_packs (rfq_id, brief_id, anonymized_code, spec_snapshot_json, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (rfq_id, valid_brief_id, anon_code, json.dumps(spec_snapshot), now),
        )

        dispatches: list[dict[str, Any]] = []
        for fac in ordered:
            dispatch_id = new_id("DSP")
            token = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO rfq_dispatches (
                    dispatch_id, rfq_id, token, facility_id, provider_id, provider_name,
                    status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    dispatch_id,
                    rfq_id,
                    token,
                    fac["facility_id"],
                    fac["provider_id"],
                    fac["provider_name"],
                    now,
                ),
            )
            dispatches.append(
                {
                    "dispatch_id": dispatch_id,
                    "rfq_id": rfq_id,
                    "token": token,
                    "quote_path": f"/vendor-quote/{token}",
                    "facility_id": fac["facility_id"],
                    "site_name": fac["site_name"],
                    "provider_id": fac["provider_id"],
                    "provider_name": fac["provider_name"],
                    "supply_bucket": fac["supply_bucket"],
                    "country": fac["country"],
                    "status": "pending",
                    "updated_at": now,
                }
            )

    return {
        "rfq_id": rfq_id,
        "anonymized_code": anon_code,
        "status": "open",
        "spec_snapshot": spec_snapshot,
        "dispatches": dispatches,
        "benchmarks": [],
        "created_at": now,
    }


# ── Parameterized /{rfq_id} route registered AFTER /list and /token/{token} ──


@router.get("/rfq/{rfq_id}")
def get_rfq_detail(rfq_id: str) -> dict[str, Any]:
    """Return Blind RFQ pack, all vendor dispatches, and Proof-of-Goodput pilot benchmarks."""
    with get_state_conn() as conn:
        pack = conn.execute(
            "SELECT * FROM rfq_packs WHERE rfq_id = ?", (rfq_id,)
        ).fetchone()
        if not pack:
            raise HTTPException(status_code=404, detail=f"RFQ pack '{rfq_id}' not found.")

        dispatches = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM rfq_dispatches WHERE rfq_id = ? ORDER BY COALESCE(quoted_usd_hr, 999999) ASC, updated_at DESC",
                (rfq_id,),
            ).fetchall()
        ]
        benchmarks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM pilot_benchmarks WHERE rfq_id = ? ORDER BY created_at DESC",
                (rfq_id,),
            ).fetchall()
        ]

    # Enrich site_name / country / supply_bucket from merged atlas.db + live overlays
    with get_atlas_conn() as aconn, get_state_conn() as sconn:
        fac_lookup = {
            str(r["facility_id"]): r for r in load_merged_facilities(aconn, sconn)
        }

    spec_snap = json.loads(pack["spec_snapshot_json"])
    for d in dispatches:
        meta = fac_lookup.get(d["facility_id"], {})
        d["site_name"] = meta.get("site_name", d["facility_id"])
        d["supply_bucket"] = meta.get("supply_bucket", "neocloud")
        d["country"] = meta.get("country", "")
        d["quote_path"] = f"/vendor-quote/{d['token']}"
        d["fair_price_eval"] = _safe_eval_dispatch(d, spec_snap, fac_lookup)

    for b in benchmarks:
        b["thermal_throttle_detected"] = bool(b["thermal_throttle_detected"])

    return {
        "rfq_id": pack["rfq_id"],
        "brief_id": pack["brief_id"],
        "anonymized_code": pack["anonymized_code"],
        "status": pack["status"],
        "spec_snapshot": spec_snap,
        "dispatches": dispatches,
        "benchmarks": benchmarks,
        "created_at": pack["created_at"],
    }


@router.post("/benchmarks")
def record_pilot_benchmark(payload: BenchmarkCreate) -> dict[str, Any]:
    """Record Proof-of-Goodput pilot telemetry per shortlisted vendor."""
    now = utc_now_iso()
    bench_id = new_id("BNCH")
    with get_state_conn() as conn:
        pack = conn.execute(
            "SELECT rfq_id FROM rfq_packs WHERE rfq_id = ?", (payload.rfq_id,)
        ).fetchone()
        if not pack:
            raise HTTPException(status_code=404, detail=f"RFQ pack '{payload.rfq_id}' not found.")

        conn.execute(
            """
            INSERT INTO pilot_benchmarks (
                benchmark_id, rfq_id, provider_id, nccl_busbw_gbps,
                tokens_per_sec, storage_read_gbps, thermal_throttle_detected,
                verified_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bench_id,
                payload.rfq_id,
                payload.provider_id,
                payload.nccl_busbw_gbps,
                payload.tokens_per_sec,
                payload.storage_read_gbps,
                1 if payload.thermal_throttle_detected else 0,
                payload.verified_by,
                now,
            ),
        )
    return {
        "benchmark_id": bench_id,
        "rfq_id": payload.rfq_id,
        "provider_id": payload.provider_id,
        "nccl_busbw_gbps": payload.nccl_busbw_gbps,
        "tokens_per_sec": payload.tokens_per_sec,
        "storage_read_gbps": payload.storage_read_gbps,
        "thermal_throttle_detected": payload.thermal_throttle_detected,
        "verified_by": payload.verified_by,
        "created_at": now,
    }


@router.post("/export/boq")
def export_boq_xlsx(req: BOQExportRequest) -> StreamingResponse:
    """Stream styled 3-sheet .xlsx Commercial BoQ workbook."""
    xlsx_bytes = generate_boq_workbook(req)
    safe_code = (req.anonymized_code or "ESDS_AI_Factory_BoQ").replace(" ", "_")
    filename = f"{safe_code}.xlsx"
    return StreamingResponse(
        iter([xlsx_bytes]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
