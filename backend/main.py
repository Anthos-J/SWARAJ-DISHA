"""FastAPI entrypoint for Global AI Factory Atlas (ESDS Software Solution)."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend import db  # first: loads .env before any other backend module
from backend.db import ATLAS_DB_PATH, get_atlas_conn, get_state_conn, init_state_db
from backend.pricing_ml import get_pricing_evaluator
from backend.routers import (
    analytics_routes,
    deal_routes,
    map_routes,
    match_routes,
    ops_routes,
    partner_routes,
    sovereignty_routes,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize read-write app_state.db, seed sample briefs, and warm pricing ML model."""
    init_state_db(seed=True)
    get_pricing_evaluator()
    yield


app = FastAPI(
    title="Global AI Factory Atlas API",
    description=(
        "ESDS Software Solution — Global AI Factory Intelligence, Matchmaking, "
        "TCO Simulator, Brokerage Deal Desk, Fair-Market Quote ML, and Live Partner Overlay."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

# Safeguard #5: Allow both localhost:5173 and 127.0.0.1:5173
default_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
env_origins = [
    o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()
]
allow_origins = sorted(set(default_origins + env_origins))

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(map_routes.router)
app.include_router(match_routes.router)
app.include_router(match_routes.compare_router)
app.include_router(sovereignty_routes.router)
app.include_router(deal_routes.router)
app.include_router(partner_routes.router)
app.include_router(ops_routes.router)
app.include_router(analytics_routes.router)


@app.get("/api/health", tags=["system"])
def health_check() -> dict[str, Any]:
    """Verify read-only atlas.db, read-write app_state.db health, and pricing ML stats."""
    atlas_counts: dict[str, int] = {}
    with get_atlas_conn() as conn:
        for table in (
            "providers",
            "facilities",
            "compute_offerings",
            "facility_timelines",
            "facility_chip_quantities",
            "chip_specs",
            "data_sources_attribution",
        ):
            atlas_counts[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])

    state_counts: dict[str, int] = {}
    with get_state_conn() as conn:
        for table in (
            "client_briefs",
            "rfq_packs",
            "rfq_dispatches",
            "pilot_benchmarks",
            "partner_submissions",
            "live_facility_overlays",
            "freshness_audit_logs",
        ):
            state_counts[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])

    ml_stats = get_pricing_evaluator().get_model_stats().model_dump()
    return {
        "status": "ok",
        "atlas_db": {"path": str(ATLAS_DB_PATH), "mode": "read_only", "counts": atlas_counts},
        "state_db": {"path": str(db.STATE_DB_PATH), "mode": "read_write", "counts": state_counts},
        "pricing_ml": {
            "training_rows": ml_stats["training_rows"],
            "imputed_row_count": ml_stats["imputed_row_count"],
            "cv_r2": ml_stats["cv_r2"],
            "cv_mae_usd_hr": ml_stats["cv_mae_usd_hr"],
        },
    }
