"""Partner Claim Your Pin submissions, ESDS Ops approval queue, and live overlay management.

All static routes (/submissions, /overlays) are registered BEFORE parameterized routes.

Safeguards enforced:
- #1: Canonical supply_bucket & is_matchable always read from atlas.db providers table
      for map_unmapped_provider (captive_intel rejected with 400).
- #2: Brand-new facilities without provider_id receive deterministic PRV_LIVE_<SLUG>.
- #3: Repeat claim approvals perform a complete ON CONFLICT(facility_id) DO UPDATE replacing
      submission_id, approved_at, and all capacity/pricing/interconnect/MW/evidence fields.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import audit
from backend.auth import Principal, current_user
from backend.db import (
    get_atlas_conn,
    get_state_conn,
    load_merged_facilities,
    make_live_provider_id,
    new_id,
    next_live_facility_id,
    utc_now_iso,
)
from backend.pricing_ml import get_pricing_evaluator, normalize_commitment_tier
from backend.schemas import (
    PartnerPriceCheckResult,
    PartnerReviewRequest,
    PartnerSubmissionCreate,
    QuoteEvaluationRequest,
)

router = APIRouter(prefix="/api/partners", tags=["partners"])

# What a partner may see of their own submission. Reviewer notes stay inside ESDS.
PARTNER_SUBMISSION_FIELDS: tuple[str, ...] = (
    "submission_id",
    "submission_type",
    "facility_id",
    "provider_name",
    "site_name",
    "country",
    "city_or_region",
    "available_gpu_model",
    "available_gpu_count",
    "wholesale_usd_hr",
    "commitment_offered",
    "handover_weeks",
    "status",
    "created_at",
)


def approvals_required(user: Principal, submission: dict[str, Any]) -> int:
    """Two different ESDS people must agree before capacity goes live.

    An Ops Admin who enters a submission counts as the first, so one other approval is enough.
    The demo has no accounts, so one click is enough there.
    """
    return 1 if user.is_demo or submission["submitted_by_staff"] else 2


def _check_partner_scope(
    user: Principal, payload: PartnerSubmissionCreate, facilities: dict[str, dict[str, Any]]
) -> None:
    """A partner may submit capacity only for the provider an Ops Admin linked them to."""
    if user.is_staff:
        return
    if payload.submission_type == "claim_existing_pin":
        target = facilities.get(payload.facility_id or "", {}).get("provider_id")
    else:
        target = payload.provider_id
    if payload.submission_type == "new_facility" and target is None:
        return
    if target is None or target != user.provider_id:
        raise HTTPException(
            status_code=403, detail="Your account is not linked to this provider. Contact ESDS."
        )


def _safe_eval_quote(
    gpu_model: str,
    commitment_offered: str,
    wholesale_usd_hr: Optional[float],
    interconnect: str,
    supply_bucket: str,
) -> Optional[dict[str, Any]]:
    if wholesale_usd_hr is None or wholesale_usd_hr <= 0:
        return None
    try:
        ev = get_pricing_evaluator().evaluate_quote(
            gpu_label=gpu_model,
            commitment_tier=normalize_commitment_tier(commitment_offered),
            quoted_usd_hr=float(wholesale_usd_hr),
            interconnect=interconnect or "unverified_confirm_rfq",
            supply_bucket=supply_bucket or "neocloud",
        )
        return ev.model_dump()
    except Exception:
        return None


def _build_existing_snapshot(
    sub: dict[str, Any],
    atlas_fac_map: dict[str, dict[str, Any]],
    atlas_prov_map: dict[str, dict[str, Any]],
) -> Optional[dict[str, Any]]:
    fid = sub.get("facility_id")
    if fid and fid in atlas_fac_map:
        f = atlas_fac_map[fid]
        return {
            "source": "atlas_facility",
            "facility_id": f["facility_id"],
            "provider_id": f["provider_id"],
            "site_name": f["site_name"],
            "supply_bucket": f["supply_bucket"],
            "country": f["country"],
            "city_or_region": f.get("city_or_region"),
            "energized_mw": f.get("energized_mw"),
            "peak_planned_mw": f.get("peak_planned_mw"),
            "gpu_models": f.get("gpu_models"),
            "fabric_and_storage": f.get("fabric_and_storage"),
            "min_clean_usd_hr": f.get("min_clean_usd_hr"),
            "status": f.get("status"),
        }
    pid = sub.get("provider_id")
    if pid and pid in atlas_prov_map:
        p = atlas_prov_map[pid]
        return {
            "source": "atlas_provider",
            "provider_id": p["provider_id"],
            "provider_name": p["provider_name"],
            "supply_bucket": p["supply_bucket"],
            "has_map_pin": int(p.get("has_map_pin") or 0),
            "clean_offering_count": int(p.get("clean_offering_count") or 0),
            "min_clean_usd_hr": p.get("min_clean_usd_hr"),
            "min_blackwell_usd_hr": p.get("min_blackwell_usd_hr"),
            "priced_gpus": p.get("priced_gpus"),
        }
    return None


def _supplier_safe_eval(ev: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Keep the verdict only. A delta would let a supplier work out ESDS's benchmark (D3)."""
    if ev is None:
        return None
    return PartnerPriceCheckResult(
        gpu_label=ev["gpu_label"], commitment_tier=ev["commitment_tier"], verdict=ev["verdict"]
    ).model_dump()


# ── Static routes registered FIRST ──


@router.post("/price-check", response_model=PartnerPriceCheckResult)
def check_partner_price(payload: QuoteEvaluationRequest) -> PartnerPriceCheckResult:
    """Give the public claim form a price verdict without ESDS's benchmark figures."""
    ev = get_pricing_evaluator().evaluate_quote(
        gpu_label=payload.gpu_label,
        commitment_tier=payload.commitment_tier,
        quoted_usd_hr=payload.quoted_usd_hr,
        interconnect=payload.interconnect,
        supply_bucket=payload.supply_bucket,
    )
    return PartnerPriceCheckResult(
        gpu_label=ev.gpu_label, commitment_tier=ev.commitment_tier, verdict=ev.verdict
    )


@router.post("/submissions")
def create_partner_submission(
    payload: PartnerSubmissionCreate, user: Principal = Depends(current_user)
) -> dict[str, Any]:
    """Queue a partner Claim / Map / New Facility submission for ESDS Ops review."""
    sub_type = payload.submission_type
    facility_id = payload.facility_id
    provider_id = payload.provider_id
    provider_name = payload.provider_name
    site_name = payload.site_name
    supply_bucket = payload.supply_bucket or "neocloud"
    country = payload.country
    city_or_region = payload.city_or_region
    lat = payload.lat
    lng = payload.lng

    with get_atlas_conn() as atlas_conn, get_state_conn() as state_conn:
        merged_facs = {
            str(f["facility_id"]): f for f in load_merged_facilities(atlas_conn, state_conn)
        }
        prov_rows = {
            str(r["provider_id"]): dict(r)
            for r in atlas_conn.execute("SELECT * FROM providers").fetchall()
        }

    _check_partner_scope(user, payload, merged_facs)
    if sub_type == "new_facility" and not user.is_staff:
        provider_id = user.provider_id  # the server decides whose site this is, not the form

    if sub_type == "claim_existing_pin":
        if not facility_id or facility_id not in merged_facs:
            raise HTTPException(
                status_code=400,
                detail="claim_existing_pin requires a valid existing facility_id.",
            )
        base_fac = merged_facs[facility_id]
        if str(base_fac["supply_bucket"]) == "captive_intel":
            raise HTTPException(
                status_code=400,
                detail="Captive intel sites cannot be claimed for commercial brokerage",
            )
        provider_id = str(base_fac["provider_id"])
        provider_name = provider_name or str(base_fac["provider_name"])
        site_name = site_name or str(base_fac["site_name"])
        # Safeguard #1: Always preserve canonical supply_bucket
        supply_bucket = str(base_fac["supply_bucket"])
        country = country or str(base_fac["country"])
        city_or_region = city_or_region or str(base_fac.get("city_or_region") or base_fac["country"])
        lat = float(base_fac["lat"]) if lat is None else float(lat)
        lng = float(base_fac["lng"]) if lng is None else float(lng)

    elif sub_type == "map_unmapped_provider":
        if not provider_id or provider_id not in prov_rows:
            raise HTTPException(
                status_code=400,
                detail="map_unmapped_provider requires a valid provider_id in atlas.db.",
            )
        prov = prov_rows[provider_id]
        # Safeguard #1: Canonical bucket lookup & captive_intel rejection
        canon_bucket = str(prov["supply_bucket"])
        if canon_bucket == "captive_intel":
            raise HTTPException(
                status_code=400,
                detail="Captive intel sites cannot be claimed for commercial brokerage",
            )
        if lat is None or lng is None:
            raise HTTPException(
                status_code=422,
                detail="map_unmapped_provider requires explicit lat and lng coordinates.",
            )
        if not country or not city_or_region:
            raise HTTPException(
                status_code=422,
                detail="map_unmapped_provider requires country and city_or_region.",
            )
        supply_bucket = canon_bucket
        provider_name = provider_name or str(prov["provider_name"])
        site_name = site_name or f"{provider_name} — {city_or_region}"

    else:  # new_facility
        if supply_bucket == "captive_intel":
            raise HTTPException(
                status_code=400,
                detail="Captive intel sites cannot be submitted for commercial brokerage",
            )
        missing = [
            name
            for name, val in (
                ("provider_name", provider_name),
                ("site_name", site_name),
                ("country", country),
                ("city_or_region", city_or_region),
                ("lat", lat),
                ("lng", lng),
            )
            if val is None or (isinstance(val, str) and not val.strip())
        ]
        if missing:
            raise HTTPException(
                status_code=422,
                detail=f"new_facility requires fields: {', '.join(missing)}",
            )

    submission_id = new_id("SUB")
    now = utc_now_iso()
    norm_commit = normalize_commitment_tier(payload.commitment_offered)

    with get_state_conn() as state_conn:
        state_conn.execute(
            """
            INSERT INTO partner_submissions (
                submission_id, submission_type, facility_id, provider_id, provider_name,
                site_name, supply_bucket, country, city_or_region, lat, lng,
                available_gpu_model, available_gpu_count, wholesale_usd_hr,
                commitment_offered, handover_weeks, interconnect_confirmed,
                energized_mw_live, cooling_type, compliance_notes,
                contact_name, contact_email, evidence_url, status, created_at, submitted_by,
                submitted_by_staff
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?, ?, ?)
            """,
            (
                submission_id,
                sub_type,
                facility_id,
                provider_id,
                provider_name,
                site_name,
                supply_bucket,
                country,
                city_or_region,
                lat,
                lng,
                payload.available_gpu_model,
                payload.available_gpu_count,
                payload.wholesale_usd_hr,
                norm_commit,
                payload.handover_weeks,
                payload.interconnect_confirmed,
                payload.energized_mw_live,
                payload.cooling_type,
                payload.compliance_notes,
                payload.contact_name,
                payload.contact_email,
                payload.evidence_url,
                now,
                user.user_id,
                int(user.is_staff),
            ),
        )
        saved = dict(
            state_conn.execute(
                "SELECT * FROM partner_submissions WHERE submission_id = ?", (submission_id,)
            ).fetchone()
        )
        audit.record(state_conn, user, "submit_capacity", "submission", submission_id)

    saved["fair_price_eval"] = _supplier_safe_eval(
        _safe_eval_quote(
            payload.available_gpu_model,
            norm_commit,
            payload.wholesale_usd_hr,
            payload.interconnect_confirmed,
            supply_bucket,
        )
    )
    return {
        "message": "Queued for ESDS Ops verification — will go live on the atlas upon approval.",
        "submission": saved,
        "fair_price_eval": saved["fair_price_eval"],
    }


@router.get("/me")
def my_provider(user: Principal = Depends(current_user)) -> dict[str, Any]:
    """The signed-in partner's own provider and sites, to fill in the claim form."""
    if not user.provider_id:
        return {"provider_id": None, "provider_name": None, "has_map_pin": False, "sites": []}
    with get_atlas_conn() as atlas_conn, get_state_conn() as state_conn:
        sites = [
            f for f in load_merged_facilities(atlas_conn, state_conn) if f["provider_id"] == user.provider_id
        ]
        row = atlas_conn.execute(
            "SELECT provider_name FROM providers WHERE provider_id = ?", (user.provider_id,)
        ).fetchone()
    return {
        "provider_id": user.provider_id,
        "provider_name": row["provider_name"] if row else (sites[0]["provider_name"] if sites else None),
        "has_map_pin": bool(sites),
        "sites": [
            {
                k: f.get(k)
                for k in ("facility_id", "site_name", "country", "city_or_region", "supply_bucket", "lat", "lng")
            }
            for f in sites
        ],
    }


@router.get("/my-submissions")
def my_submissions(user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Only what this person submitted."""
    with get_state_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM partner_submissions WHERE submitted_by = ? ORDER BY created_at DESC",
            (user.user_id,),
        ).fetchall()
    return {"submissions": [{k: r[k] for k in PARTNER_SUBMISSION_FIELDS} for r in rows]}


@router.get("/submissions")
def list_partner_submissions(
    status: Optional[str] = Query(default=None, max_length=40),
    user: Principal = Depends(current_user),
) -> dict[str, Any]:
    """List partner submissions newest-first with fair_price_eval & atlas.db snapshot diff."""
    with get_state_conn() as state_conn:
        if status:
            rows = [
                dict(r)
                for r in state_conn.execute(
                    "SELECT * FROM partner_submissions WHERE status = ? ORDER BY created_at DESC",
                    (status,),
                ).fetchall()
            ]
        else:
            rows = [
                dict(r)
                for r in state_conn.execute(
                    "SELECT * FROM partner_submissions ORDER BY created_at DESC"
                ).fetchall()
            ]
        pending_count = int(
            state_conn.execute(
                "SELECT COUNT(*) FROM partner_submissions WHERE status = 'pending_review'"
            ).fetchone()[0]
        )
        approvals: dict[str, list[dict[str, Any]]] = {}
        for a in state_conn.execute("SELECT * FROM submission_approvals ORDER BY approved_at").fetchall():
            approvals.setdefault(a["submission_id"], []).append(
                {k: a[k] for k in ("approver_id", "approver_name", "approved_at")}
            )

    with get_atlas_conn() as atlas_conn:
        atlas_fac_map = {
            str(r["facility_id"]): dict(r)
            for r in atlas_conn.execute("SELECT * FROM facilities").fetchall()
        }
        atlas_prov_map = {
            str(r["provider_id"]): dict(r)
            for r in atlas_conn.execute("SELECT * FROM providers").fetchall()
        }

    for r in rows:
        r["approvals"] = approvals.get(r["submission_id"], [])
        r["approvals_required"] = approvals_required(user, r)
        r["fair_price_eval"] = _safe_eval_quote(
            str(r["available_gpu_model"]),
            str(r["commitment_offered"]),
            r.get("wholesale_usd_hr"),
            str(r.get("interconnect_confirmed") or "unverified_confirm_rfq"),
            str(r.get("supply_bucket") or "neocloud"),
        )
        r["existing_snapshot"] = _build_existing_snapshot(r, atlas_fac_map, atlas_prov_map)

    return {
        "submissions": rows,
        "count": len(rows),
        "pending_count": pending_count,
    }


@router.get("/overlays")
def list_live_overlays() -> dict[str, Any]:
    """List all active approved live_facility_overlays."""
    with get_state_conn() as state_conn:
        rows = [
            dict(r)
            for r in state_conn.execute(
                """
                SELECT o.*, s.submission_type, s.contact_name, s.contact_email
                FROM live_facility_overlays o
                LEFT JOIN partner_submissions s ON o.submission_id = s.submission_id
                ORDER BY o.approved_at DESC
                """
            ).fetchall()
        ]
    return {"overlays": rows, "count": len(rows)}


# ── Parameterized routes registered AFTER static routes ──


@router.post("/submissions/{submission_id}/approve")
def approve_partner_submission(
    submission_id: str,
    review: Optional[PartnerReviewRequest] = None,
    user: Principal = Depends(current_user),
) -> dict[str, Any]:
    """Record one approval. The last one needed also publishes the live overlay, in one step."""
    reviewer_notes = review.reviewer_notes if review else None
    now = utc_now_iso()

    with get_atlas_conn() as atlas_conn:
        atlas_prov_map = {
            str(r["provider_id"]): dict(r)
            for r in atlas_conn.execute("SELECT * FROM providers").fetchall()
        }
        atlas_fac_map = {
            str(r["facility_id"]): dict(r)
            for r in atlas_conn.execute("SELECT * FROM facilities").fetchall()
        }

    with get_state_conn() as state_conn:
        state_conn.execute("BEGIN IMMEDIATE")  # two people may click at the same moment
        sub_row = state_conn.execute(
            "SELECT * FROM partner_submissions WHERE submission_id = ?", (submission_id,)
        ).fetchone()
        if not sub_row:
            raise HTTPException(status_code=404, detail=f"Submission '{submission_id}' not found.")
        sub = dict(sub_row)

        if sub["status"] != "pending_review":
            raise HTTPException(
                status_code=409,
                detail=f"Submission '{submission_id}' is already '{sub['status']}' and cannot be re-approved.",
            )

        sub_type = str(sub["submission_type"])
        raw_pid = sub.get("provider_id")
        canon_bucket = str(sub.get("supply_bucket") or "neocloud")

        # Safeguard #1: Defensive captive_intel rejection + canonical bucket lookup
        if raw_pid and raw_pid in atlas_prov_map:
            canon_bucket = str(atlas_prov_map[raw_pid]["supply_bucket"])
        if canon_bucket == "captive_intel":
            raise HTTPException(
                status_code=400,
                detail="Captive intel sites cannot be claimed for commercial brokerage",
            )

        required = approvals_required(user, sub)
        if not user.is_demo and sub["submitted_by"] == user.user_id:
            raise HTTPException(status_code=403, detail="You cannot approve your own submission.")
        added = state_conn.execute(
            "INSERT INTO submission_approvals (submission_id, approver_id, approver_name, approved_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (submission_id, user.user_id, user.name, now),
        )
        if added.rowcount == 0:
            raise HTTPException(
                status_code=409, detail="You already approved this. A second person must approve it."
            )
        given = int(
            state_conn.execute(
                "SELECT COUNT(*) FROM submission_approvals WHERE submission_id = ?", (submission_id,)
            ).fetchone()[0]
        )
        audit.record(
            state_conn, user, "approve_submission", "submission", submission_id, given=given, required=required
        )
        if given < required:
            return {
                "message": f"Approval {given} of {required} recorded. A second person must approve it.",
                "published": False,
                "submission": sub,
                "overlay": None,
            }

        if sub_type == "claim_existing_pin":
            target_fid = str(sub["facility_id"])
            base_fac = atlas_fac_map.get(target_fid)
            if base_fac:
                if str(base_fac["supply_bucket"]) == "captive_intel":
                    raise HTTPException(
                        status_code=400,
                        detail="Captive intel sites cannot be claimed for commercial brokerage",
                    )
                canon_bucket = str(base_fac["supply_bucket"])
                target_pid = str(base_fac["provider_id"])
                lat = float(base_fac["lat"])
                lng = float(base_fac["lng"])
            else:
                # Claiming an already-promoted LIVE_* facility
                target_pid = str(raw_pid or make_live_provider_id(str(sub["provider_name"]), submission_id))
                lat = float(sub["lat"])
                lng = float(sub["lng"])
        else:
            target_fid = next_live_facility_id(state_conn)
            # Safeguard #2: Ensure new_facility has a non-null deterministic provider_id
            if raw_pid:
                target_pid = str(raw_pid)
            else:
                target_pid = make_live_provider_id(str(sub["provider_name"]), submission_id)
            lat = float(sub["lat"])
            lng = float(sub["lng"])

        overlay_id = new_id("OVL")

        # Safeguard #3: Complete upsert updating submission_id, approved_at, and every field
        state_conn.execute(
            """
            INSERT INTO live_facility_overlays (
                overlay_id, submission_id, facility_id, provider_id, provider_name,
                site_name, supply_bucket, country, city_or_region, lat, lng,
                coord_precision, available_gpu_model, available_gpu_count,
                wholesale_usd_hr, commitment_offered, handover_weeks,
                interconnect_confirmed, energized_mw_live, cooling_type,
                compliance_notes, evidence_url, provenance_badge, approved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'partner_verified', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Partner-Verified Live', ?)
            ON CONFLICT(facility_id) DO UPDATE SET
                submission_id = excluded.submission_id,
                provider_id = excluded.provider_id,
                provider_name = excluded.provider_name,
                site_name = excluded.site_name,
                supply_bucket = excluded.supply_bucket,
                country = excluded.country,
                city_or_region = excluded.city_or_region,
                lat = excluded.lat,
                lng = excluded.lng,
                coord_precision = excluded.coord_precision,
                available_gpu_model = excluded.available_gpu_model,
                available_gpu_count = excluded.available_gpu_count,
                wholesale_usd_hr = excluded.wholesale_usd_hr,
                commitment_offered = excluded.commitment_offered,
                handover_weeks = excluded.handover_weeks,
                interconnect_confirmed = excluded.interconnect_confirmed,
                energized_mw_live = excluded.energized_mw_live,
                cooling_type = excluded.cooling_type,
                compliance_notes = excluded.compliance_notes,
                evidence_url = excluded.evidence_url,
                provenance_badge = excluded.provenance_badge,
                approved_at = excluded.approved_at
            """,
            (
                overlay_id,
                submission_id,
                target_fid,
                target_pid,
                sub["provider_name"],
                sub["site_name"],
                canon_bucket,
                sub["country"],
                sub["city_or_region"],
                lat,
                lng,
                sub["available_gpu_model"],
                int(sub["available_gpu_count"]),
                sub["wholesale_usd_hr"],
                sub["commitment_offered"],
                sub["handover_weeks"],
                sub["interconnect_confirmed"],
                sub["energized_mw_live"],
                sub["cooling_type"],
                sub["compliance_notes"],
                sub["evidence_url"],
                now,
            ),
        )

        state_conn.execute(
            """
            UPDATE partner_submissions
            SET status = 'approved',
                reviewer_notes = ?,
                reviewed_at = ?
            WHERE submission_id = ?
            """,
            (reviewer_notes, now, submission_id),
        )

        overlay = dict(
            state_conn.execute(
                "SELECT * FROM live_facility_overlays WHERE facility_id = ?", (target_fid,)
            ).fetchone()
        )
        updated_sub = dict(
            state_conn.execute(
                "SELECT * FROM partner_submissions WHERE submission_id = ?", (submission_id,)
            ).fetchone()
        )
        audit.record(state_conn, user, "publish_overlay", "facility", target_fid, submission_id=submission_id)

    return {
        "message": f"Approved and published live overlay for {target_fid}.",
        "published": True,
        "submission": updated_sub,
        "overlay": overlay,
    }


@router.post("/submissions/{submission_id}/reject")
def reject_partner_submission(
    submission_id: str,
    review: Optional[PartnerReviewRequest] = None,
    user: Principal = Depends(current_user),
) -> dict[str, Any]:
    """Reject a pending partner submission with optional reviewer notes."""
    reviewer_notes = review.reviewer_notes if review else None
    now = utc_now_iso()
    with get_state_conn() as state_conn:
        state_conn.execute("BEGIN IMMEDIATE")
        sub_row = state_conn.execute(
            "SELECT * FROM partner_submissions WHERE submission_id = ?", (submission_id,)
        ).fetchone()
        if not sub_row:
            raise HTTPException(status_code=404, detail=f"Submission '{submission_id}' not found.")
        if sub_row["status"] != "pending_review":
            raise HTTPException(
                status_code=409,
                detail=f"Submission '{submission_id}' is already '{sub_row['status']}'.",
            )
        state_conn.execute(
            """
            UPDATE partner_submissions
            SET status = 'rejected',
                reviewer_notes = ?,
                reviewed_at = ?
            WHERE submission_id = ?
            """,
            (reviewer_notes, now, submission_id),
        )
        updated = dict(
            state_conn.execute(
                "SELECT * FROM partner_submissions WHERE submission_id = ?", (submission_id,)
            ).fetchone()
        )
        audit.record(state_conn, user, "reject_submission", "submission", submission_id)
    return {"message": f"Rejected submission '{submission_id}'.", "submission": updated}


@router.delete("/overlays/{overlay_id}")
def delete_live_overlay(overlay_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Clean admin rollback: remove an approved live overlay without touching atlas.db."""
    with get_state_conn() as state_conn:
        row = state_conn.execute(
            "SELECT * FROM live_facility_overlays WHERE overlay_id = ?", (overlay_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Overlay '{overlay_id}' not found.")
        state_conn.execute(
            "DELETE FROM live_facility_overlays WHERE overlay_id = ?", (overlay_id,)
        )
        audit.record(state_conn, user, "remove_overlay", "facility", row["facility_id"], overlay_id=overlay_id)
    return {
        "message": f"Removed live overlay '{overlay_id}' ({row['facility_id']}).",
        "deleted_facility_id": row["facility_id"],
        "deleted_provider_id": row["provider_id"],
    }
