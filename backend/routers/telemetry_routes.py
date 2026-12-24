"""GPU health routes. The rules live in `backend.telemetry`."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from backend import audit, telemetry
from backend.auth import Principal, current_user
from backend.db import get_state_conn

router = APIRouter(prefix="/api/telemetry", tags=["telemetry"])


@contextmanager
def _work() -> Iterator[sqlite3.Connection]:
    """One transaction for the change and its audit entry."""
    try:
        with get_state_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    except telemetry.NotFoundError as exc:
        raise HTTPException(status_code=404, detail="This record does not exist.") from exc
    except telemetry.TelemetryError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except telemetry.ReportRefused as exc:
        raise HTTPException(status_code=403, detail="This report was not accepted.") from exc


async def _limited_body(request: Request) -> bytes:
    """Stop reading as soon as a report is too large. Anyone can call this address."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > telemetry.MAX_REPORT_BYTES:
            raise HTTPException(status_code=413, detail="This report is too large.")
    return bytes(body)


@router.get("/overview")
def get_overview() -> dict[str, Any]:
    with _work() as conn:
        return telemetry.overview(conn)


@router.post("/reports")
def receive_report(
    body: bytes = Depends(_limited_body),
    x_cluster_id: str = Header(default="", max_length=80),
    x_signature: str = Header(default="", max_length=120),
) -> dict[str, int]:
    """For the GPU agent. It has no account: its signature is checked instead."""
    with _work() as conn:
        return telemetry.receive_report(conn, body, x_cluster_id, x_signature)


@router.post("/clusters")
def connect_cluster(req: telemetry.ClusterCreate, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        cluster_id = telemetry.connect_cluster(conn, req)
        audit.record(conn, user, "connect_cluster", "cluster", cluster_id, facility_id=req.facility_id)
        return {"cluster_id": cluster_id}


@router.post("/clusters/{cluster_id}/disconnect")
def disconnect_cluster(cluster_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        telemetry.disconnect_cluster(conn, cluster_id)
        audit.record(conn, user, "disconnect_cluster", "cluster", cluster_id)
        return {"cluster_id": cluster_id}


@router.get("/pilots")
def list_pilots(rfq_id: str = Query(max_length=80)) -> dict[str, Any]:
    with _work() as conn:
        return telemetry.pilots_for(conn, rfq_id)


@router.post("/pilots")
def start_pilot(req: telemetry.PilotCreate, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        pilot_id = telemetry.start_pilot(conn, req, user)
        audit.record(conn, user, "start_pilot", "pilot", pilot_id, cluster_id=req.cluster_id)
        return {"pilot_id": pilot_id}


@router.post("/pilots/{pilot_id}/finish")
def finish_pilot(pilot_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        telemetry.finish_pilot(conn, pilot_id)
        audit.record(conn, user, "finish_pilot", "pilot", pilot_id)
        return {"pilot_id": pilot_id}


@router.post("/pilots/{pilot_id}/cancel")
def cancel_pilot(pilot_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        telemetry.cancel_pilot(conn, pilot_id)
        audit.record(conn, user, "cancel_pilot", "pilot", pilot_id)
        return {"pilot_id": pilot_id}
