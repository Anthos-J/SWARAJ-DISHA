"""Internal operations routes: data freshness, source link checks, people and the audit log."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import audit, freshness, monitoring
from backend.auth import PARTNER, Principal, current_user
from backend.db import get_atlas_conn, get_state_conn
from backend.schemas import FreshnessProbeRequest, PersonUpdate

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/freshness")
def get_freshness(stale_days: int = Query(default=30, ge=1, le=3650)) -> dict[str, Any]:
    """Ages of clean prices, sites and overlays, with the last check of each source link."""
    return freshness.freshness_report(stale_days)


@router.post("/freshness/probe")
def probe_freshness(req: FreshnessProbeRequest) -> dict[str, Any]:
    """Check up to 15 source links. The server picks them; callers cannot supply a URL."""
    try:
        return freshness.run_probe(req.limit)
    except freshness.ProbeBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/status")
def get_status() -> dict[str, Any]:
    """Database, backups, errors and disk space, with anything that needs attention first."""
    return monitoring.system_status()


@router.get("/audit")
def get_audit_log(
    before_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    """Newest entries first. Pass the last `audit_id` as `before_id` for the next page."""
    return {"entries": audit.list_entries(before_id, limit)}


@router.get("/people")
def list_people() -> dict[str, Any]:
    """Everyone who has signed in, with their roles from the identity provider."""
    with get_state_conn() as conn:
        rows = conn.execute("SELECT * FROM app_users ORDER BY name").fetchall()
    return {
        "people": [
            {**dict(r), "roles": r["roles"].split(","), "is_disabled": bool(r["is_disabled"])} for r in rows
        ]
    }


@router.post("/people/{user_id}")
def update_person(
    user_id: str, req: PersonUpdate, user: Principal = Depends(current_user)
) -> dict[str, Any]:
    """Link a partner to one provider, or turn an account off. Roles change only at the provider."""
    if user_id == user.user_id:
        raise HTTPException(status_code=400, detail="Ask another Ops Admin to change your own account.")
    if req.provider_id:
        with get_atlas_conn() as atlas, get_state_conn() as conn:
            row = atlas.execute(
                "SELECT supply_bucket FROM providers WHERE provider_id = ?", (req.provider_id,)
            ).fetchone() or conn.execute(
                "SELECT supply_bucket FROM live_facility_overlays WHERE provider_id = ?", (req.provider_id,)
            ).fetchone()
        if row is None or row["supply_bucket"] == "captive_intel":
            raise HTTPException(status_code=400, detail="This provider cannot be linked to a partner.")
    with get_state_conn() as conn:
        person = conn.execute("SELECT roles FROM app_users WHERE user_id = ?", (user_id,)).fetchone()
        if person is None:
            raise HTTPException(status_code=404, detail="This person has not signed in yet.")
        if req.provider_id and PARTNER not in person["roles"].split(","):
            raise HTTPException(status_code=400, detail="Only a partner can be linked to a provider.")
        conn.execute(
            "UPDATE app_users SET provider_id = ?, is_disabled = ? WHERE user_id = ?",
            (req.provider_id, int(req.is_disabled), user_id),
        )
        if req.is_disabled:
            conn.execute("DELETE FROM auth_sessions WHERE user_id = ?", (user_id,))
        audit.record(
            conn, user, "update_person", "user", user_id,
            provider_id=req.provider_id, is_disabled=req.is_disabled,
        )
    return {"user_id": user_id, "provider_id": req.provider_id, "is_disabled": req.is_disabled}
