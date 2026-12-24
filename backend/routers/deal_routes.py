"""Blind RFQ brokerage, tokenized vendor quotes, pilot benchmarks, and Excel BoQ export routes.

CRITICAL Safeguard #2 (FastAPI route ordering):
GET /api/rfq/list and GET /api/rfq/token/{token} MUST be registered BEFORE GET /api/rfq/{rfq_id}
so '/list' is never captured as an rfq_id path parameter.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse

from backend import audit
from backend.auth import Principal, current_user
from backend.config import get_fx_rate, get_rfq_link_days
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
from backend.exporter import InvalidShortlistError, generate_boq_workbook
from backend.pdf_exporter import generate_proposal_pdf
from backend.pricing_ml import get_pricing_evaluator, normalize_commitment_tier
from backend.schemas import (
    BOQExportRequest,
    BenchmarkCreate,
    BrokerageDefaults,
    BrokerageSimulationRequest,
    BrokerageSimulationResult,
    ClientBriefInput,
    PricingModelStats,
    ProposalPDFRequest,
    QuoteEvaluation,
    QuoteEvaluationRequest,
    RFQCreateRequest,
    VendorQuoteSubmit,
)

router = APIRouter(prefix="/api", tags=["deals"])

# The only parts of an RFQ spec a supplier may see. Anything not listed stays internal,
# including `internal_notes` and the unsafe `notes` field stored by older RFQs.
SUPPLIER_SPEC_FIELDS: tuple[str, ...] = (
    "anonymized_code",
    "is_confidential",
    "gpu_label",
    "gpu_count",
    "cluster_power_mw",
    "pue_overhead_multiplier",
    "contract_months",
    "timeline_weeks",
    "compliance_required",
    "residency_country",
    "ownership_mode",
    "requires_high_speed_fabric",
    "supplier_notes",
    "mandatory_rfq_checklist",
)

# Words that appear in client names but do not identify a client
GENERIC_NAME_WORDS: frozenset[str] = frozenset(
    """
    advanced agency bank bfsi capital cloud company confidential conglomerate corp corporation
    data digital enterprise enterprises finance financial global government group holdings india
    indian industrial industries insurance international labs limited ministry multilingual
    national private prospect public research sector services software solutions state
    systems technologies technology tier tier-1 university client customer
    """.split()
)


def _client_words_in_notes(notes: str | None, client_names: list[str | None]) -> list[str]:
    """Return client names, or identifying words from them, that appear in supplier notes."""
    if not notes or not notes.strip():
        return []
    found: list[str] = []
    for name in client_names:
        if not name or not name.strip():
            continue
        words = [
            w
            for w in re.findall(r"[^\W_][\w&.-]*", name)
            if len(w) >= 3 and w.lower().strip(".-") not in GENERIC_NAME_WORDS
        ]
        for term in [name.strip(), *words]:
            pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
            if term not in found and re.search(pattern, notes, re.IGNORECASE):
                found.append(term)
    return found


def _supplier_quote_view(disp: dict[str, Any]) -> dict[str, Any]:
    """The supplier's own submission, with no benchmark or internal reference."""
    return {
        k: disp[k]
        for k in (
            "quoted_usd_hr",
            "commitment_offered",
            "handover_weeks",
            "sla_uptime_pct",
            "spare_node_pct",
            "interconnect_confirmed",
            "vendor_notes",
            "updated_at",
        )
    }


def _link_expiry(created_at: str) -> str:
    return (datetime.fromisoformat(created_at) + timedelta(days=get_rfq_link_days())).isoformat()


def _link_state(disp: dict[str, Any], pack: dict[str, Any]) -> tuple[str, str]:
    """Return (open, closed, revoked or expired) and the expiry time of a supplier link."""
    expires_at = disp["expires_at"] or _link_expiry(pack["created_at"])  # RFQs from before Phase 3A
    if pack["status"] == "closed":
        return "closed", expires_at
    if disp["revoked_at"]:
        return "revoked", expires_at
    return ("expired" if expires_at <= utc_now_iso() else "open"), expires_at


LINK_MESSAGES = {
    "closed": "This RFQ is closed and no longer accepts quotes.",
    "revoked": "This link was withdrawn. Ask your ESDS contact for a new one.",
    "expired": "This link has expired. Ask your ESDS contact for a new one.",
}


def _load_open_dispatch(conn: Any, token: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the dispatch and its RFQ pack, or raise 404 (bad token) / 410 (link no longer works)."""
    disp = conn.execute("SELECT * FROM rfq_dispatches WHERE token = ?", (token,)).fetchone()
    if not disp:
        raise HTTPException(status_code=404, detail="Invalid or expired RFQ vendor token.")
    pack = conn.execute("SELECT * FROM rfq_packs WHERE rfq_id = ?", (disp["rfq_id"],)).fetchone()
    link_state, _ = _link_state(dict(disp), dict(pack))
    if link_state != "open":
        raise HTTPException(status_code=410, detail=LINK_MESSAGES[link_state])
    return dict(disp), dict(pack)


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
    supply_bucket = str(disp.get("supply_bucket") or fac_meta.get("supply_bucket") or "neocloud")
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


@router.get("/brokerage/defaults", response_model=BrokerageDefaults)
def get_brokerage_defaults() -> BrokerageDefaults:
    """Return the configured planning FX rate, so the desk opens with the same rate as Demand Radar."""
    return BrokerageDefaults(fx_usd_to_inr=get_fx_rate())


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
        disp, pack = _load_open_dispatch(conn, token)

    spec_snap = json.loads(pack["spec_snapshot_json"])
    is_conf = bool(spec_snap.get("is_confidential", True))
    # Mask end-client identity strictly when confidential
    public_spec = {k: spec_snap[k] for k in SUPPLIER_SPEC_FIELDS if k in spec_snap}
    if is_conf:
        public_spec["client_label"] = f"CONFIDENTIAL — Managed via ESDS Gateway ({pack['anonymized_code']})"
    else:
        public_spec["client_label"] = spec_snap.get("client_label") or pack["anonymized_code"]

    return {
        "dispatch_id": disp["dispatch_id"],
        "anonymized_code": pack["anonymized_code"],
        "provider_name": disp["provider_name"],
        "facility_id": disp["facility_id"],
        "status": disp["status"],
        "is_confidential": is_conf,
        "spec_snapshot": public_spec,
        "existing_quote": (
            _supplier_quote_view(disp) if disp["quoted_usd_hr"] is not None else None
        ),
    }


@router.post("/rfq/token/{token}/quote")
def submit_vendor_quote(token: str, payload: VendorQuoteSubmit) -> dict[str, Any]:
    """Persist binding vendor quote submission immediately into app_state.db.

    The response repeats only what the supplier sent. ESDS's fair-market verdict and
    benchmark stay on the internal RFQ detail route (decision D3).
    """
    now = utc_now_iso()
    with get_state_conn() as conn:
        _load_open_dispatch(conn, token)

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

    return {
        "message": "Binding quote submitted to ESDS Blind RFQ Deal Room.",
        "dispatch": {
            "dispatch_id": updated["dispatch_id"],
            "facility_id": updated["facility_id"],
            "provider_name": updated["provider_name"],
            "status": updated["status"],
            **_supplier_quote_view(updated),
        },
    }


@router.post("/rfq/create")
def create_blind_rfq(req: RFQCreateRequest, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Create an anonymized Blind RFQ pack and unique vendor quote links for 1–5 facilities."""
    with get_atlas_conn() as conn, get_state_conn() as state_conn:
        fac_map = {
            str(r["facility_id"]): r for r in load_merged_facilities(conn, state_conn)
        }
    requested_ids = list(dict.fromkeys(req.facility_ids))
    unknown = [fid for fid in requested_ids if fid not in fac_map]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown facility_ids: {', '.join(unknown)}")
    ordered = [fac_map[fid] for fid in requested_ids]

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
        # Validate brief_id FK if supplied
        valid_brief_id = None
        brief_client_name = None
        if req.brief_id:
            hit = conn.execute(
                "SELECT brief_id, client_name FROM client_briefs WHERE brief_id = ?", (req.brief_id,)
            ).fetchone()
            if hit:
                valid_brief_id = req.brief_id
                brief_client_name = str(hit["client_name"])

        # Warn before a blind RFQ carries the client's name in the text suppliers read
        if req.is_confidential and not req.acknowledge_name_warning:
            supplier_text = "\n".join([req.supplier_notes or "", *req.sovereignty_questions])
            named = _client_words_in_notes(supplier_text, [req.client_label, brief_client_name])
            if named:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Supplier notes mention the client ({', '.join(named)}). Every invited "
                        "supplier would see this. Edit the notes, or confirm to send anyway."
                    ),
                )

        anon_code = next_rfq_code(conn)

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
            "residency_country": req.residency_country,
            "ownership_mode": req.ownership_mode,
            "supplier_notes": (req.supplier_notes or "").strip() or None,
            "internal_notes": (req.internal_notes or "").strip() or None,
            "mandatory_rfq_checklist": [
                "Confirm exact interconnect fabric (InfiniBand NDR/XDR, Spectrum-X RoCEv2, or NVLink domain).",
                "Confirm energized MW availability and binding handover SLA weeks.",
                "Specify contractual uptime SLA %, spare node ratio %, and liquid cooling readiness.",
                "Confirm support for 24-hr Proof-of-Goodput pilot (NCCL busbw, tokens/sec, storage read GB/s).",
                *dict.fromkeys(q.strip() for q in req.sovereignty_questions if q.strip()),
            ],
        }

        conn.execute(
            """
            INSERT INTO rfq_packs (rfq_id, brief_id, anonymized_code, spec_snapshot_json, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (rfq_id, valid_brief_id, anon_code, json.dumps(spec_snapshot), now),
        )

        expires_at = _link_expiry(now)
        dispatches: list[dict[str, Any]] = []
        for fac in ordered:
            dispatch_id = new_id("DSP")
            token = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO rfq_dispatches (
                    dispatch_id, rfq_id, token, facility_id, provider_id, provider_name,
                    status, updated_at, site_name, country, supply_bucket, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                """,
                (
                    dispatch_id,
                    rfq_id,
                    token,
                    fac["facility_id"],
                    fac["provider_id"],
                    fac["provider_name"],
                    now,
                    fac["site_name"],
                    fac["country"],
                    fac["supply_bucket"],
                    expires_at,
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
                    "expires_at": expires_at,
                    "link_state": "open",
                }
            )
        audit.record(conn, user, "create_rfq", "rfq", rfq_id, suppliers=len(dispatches))

    return {
        "rfq_id": rfq_id,
        "anonymized_code": anon_code,
        "status": "open",
        "spec_snapshot": spec_snapshot,
        "dispatches": dispatches,
        "benchmarks": [],
        "created_at": now,
    }


# ── Parameterized /{rfq_id} routes registered AFTER /list and /token/{token} ──


@router.post("/rfq/dispatch/{dispatch_id}/revoke")
def revoke_supplier_link(dispatch_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Stop one supplier's link working. A quote already received is kept."""
    with get_state_conn() as conn:
        hit = conn.execute(
            "UPDATE rfq_dispatches SET revoked_at = ? WHERE dispatch_id = ? AND revoked_at IS NULL",
            (utc_now_iso(), dispatch_id),
        )
        if hit.rowcount == 0:
            raise HTTPException(status_code=404, detail="No working supplier link has this ID.")
        audit.record(conn, user, "revoke_supplier_link", "rfq_dispatch", dispatch_id)
    return {"dispatch_id": dispatch_id, "link_state": "revoked"}


@router.post("/rfq/dispatch/{dispatch_id}/renew")
def renew_supplier_link(dispatch_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Give one supplier a new link with a fresh expiry date. The old link stops working."""
    token = uuid.uuid4().hex
    expires_at = _link_expiry(utc_now_iso())
    with get_state_conn() as conn:
        pack = conn.execute(
            "SELECT p.status FROM rfq_dispatches d JOIN rfq_packs p ON p.rfq_id = d.rfq_id "
            "WHERE d.dispatch_id = ?",
            (dispatch_id,),
        ).fetchone()
        if pack is None:
            raise HTTPException(status_code=404, detail="No supplier link has this ID.")
        if pack["status"] == "closed":
            raise HTTPException(status_code=409, detail="This RFQ is closed.")
        conn.execute(
            "UPDATE rfq_dispatches SET token = ?, expires_at = ?, revoked_at = NULL WHERE dispatch_id = ?",
            (token, expires_at, dispatch_id),
        )
        audit.record(conn, user, "renew_supplier_link", "rfq_dispatch", dispatch_id)
    return {
        "dispatch_id": dispatch_id,
        "quote_path": f"/vendor-quote/{token}",
        "expires_at": expires_at,
        "link_state": "open",
    }


@router.post("/rfq/{rfq_id}/close")
def close_rfq(rfq_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Close an RFQ. Every supplier link stops working; quotes already received are kept."""
    with get_state_conn() as conn:
        hit = conn.execute("SELECT rfq_id FROM rfq_packs WHERE rfq_id = ?", (rfq_id,)).fetchone()
        if not hit:
            raise HTTPException(status_code=404, detail=f"RFQ pack '{rfq_id}' not found.")
        conn.execute("UPDATE rfq_packs SET status = 'closed' WHERE rfq_id = ?", (rfq_id,))
        audit.record(conn, user, "close_rfq", "rfq", rfq_id)
    return {"rfq_id": rfq_id, "status": "closed"}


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

    # Site details were saved when the RFQ was sent. Only RFQs from before that change fall
    # back to the current facility data.
    with get_atlas_conn() as aconn, get_state_conn() as sconn:
        fac_lookup = {
            str(r["facility_id"]): r for r in load_merged_facilities(aconn, sconn)
        }

    spec_snap = json.loads(pack["spec_snapshot_json"])
    for d in dispatches:
        meta = fac_lookup.get(d["facility_id"], {})
        d["site_name"] = d["site_name"] or meta.get("site_name", d["facility_id"])
        d["supply_bucket"] = d["supply_bucket"] or meta.get("supply_bucket", "neocloud")
        d["country"] = d["country"] or meta.get("country", "")
        d["quote_path"] = f"/vendor-quote/{d['token']}"
        d["link_state"], d["expires_at"] = _link_state(d, dict(pack))
        d["fair_price_eval"] = _safe_eval_dispatch(d, spec_snap, fac_lookup)

    measured = {b["provider_id"] for b in benchmarks if b["source"] == "measured" and not b["is_sample"]}
    for b in benchmarks:
        b["thermal_throttle_detected"] = bool(b["thermal_throttle_detected"])
        b["is_sample"] = bool(b["is_sample"])
        # A real measured result replaces what somebody typed in. A sample never does.
        b["is_replaced"] = b["source"] == "typed" and b["provider_id"] in measured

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
    """Record a pilot result typed in by hand, for a supplier without a connected cluster."""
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
def export_boq_xlsx(req: BOQExportRequest, user: Principal = Depends(current_user)) -> StreamingResponse:
    """Stream styled 3-sheet .xlsx Commercial BoQ workbook."""
    try:
        xlsx_bytes = generate_boq_workbook(req)
    except InvalidShortlistError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record_now(
        user, "export_boq", "file", None,
        sites=len(req.facility_ids),
        internal=bool(req.brokerage_scenario and req.include_internal_sheet),
        partner_names_shown=req.reveal_partner_names,
    )
    # The code goes into an HTTP header, so keep only filename-safe ASCII characters
    safe_code = re.sub(r"[^A-Za-z0-9._-]+", "_", req.anonymized_code or "") or "ESDS_AI_Factory_BoQ"
    filename = f"{safe_code}.xlsx"
    return StreamingResponse(
        iter([xlsx_bytes]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/export/proposal-pdf")
def export_proposal_pdf(req: ProposalPDFRequest, user: Principal = Depends(current_user)) -> Response:
    """Return the executive proposal. The margin page and partner names are opt-in."""
    try:
        pdf_bytes = generate_proposal_pdf(req)
    except InvalidShortlistError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record_now(
        user, "export_proposal", "file", None,
        sites=len(req.facility_ids),
        internal=req.include_internal_margin,
        partner_names_shown=req.reveal_partner_names,
    )
    code = re.sub(r"[^A-Za-z0-9._-]+", "_", req.anonymized_code or "") or "ESDS_AI_Factory_Proposal"
    prefix = "INTERNAL_" if req.include_internal_margin and "INTERNAL" not in code.upper() else ""
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{prefix}{code}.pdf"'},
    )
