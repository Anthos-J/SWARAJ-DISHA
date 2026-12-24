"""FastAPI entrypoint for SWARAJ DISHA, the Global AI Factory Atlas (ESDS Software Solution)."""

from __future__ import annotations

import logging
import os
import threading
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from backend.db import get_atlas_conn, get_state_conn, init_state_db  # first: loads .env
from backend import access, auth, config, market_data, monitoring, telemetry
from backend.pricing_ml import get_pricing_evaluator
from backend.routers import (
    analytics_routes,
    auth_routes,
    client_routes,
    deal_routes,
    map_routes,
    market_routes,
    match_routes,
    ops_routes,
    partner_routes,
    rate_card_routes,
    sales_routes,
    sovereignty_routes,
    telemetry_routes,
)


config.check_production()
monitoring.set_up_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize read-write app_state.db, seed sample briefs, and warm pricing ML model."""
    if auth.settings.is_demo and not config.is_production():
        logging.getLogger("uvicorn.error").warning(
            "AUTH_MODE=demo: there is no sign-in. Run this only on this computer or a trusted network."
        )
    # Sample briefs are for the demo only
    init_state_db(seed=auth.settings.is_demo)
    with get_state_conn() as conn:
        telemetry.delete_old_readings(conn)
    market_data.check_active_version()
    get_pricing_evaluator()
    stop = threading.Event()
    threading.Thread(target=market_data.run_schedule, args=(stop,), name="market-schedule", daemon=True).start()
    yield
    stop.set()


app = FastAPI(
    title="SWARAJ DISHA API",
    description=(
        "Global AI Factory Atlas · ESDS Software Solution — Matchmaking, "
        "TCO Simulator, Brokerage Deal Desk, Fair-Market Quote ML, and Live Partner Overlay."
    ),
    version="3.0.0",
    lifespan=lifespan,
    dependencies=[Depends(access.enforce)],
    # The API description lists every route, so it is not published once people sign in
    openapi_url="/openapi.json" if auth.settings.is_demo else None,
)

# Safeguard #5: Allow both localhost:5173 and 127.0.0.1:5173
default_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
env_origins = [
    o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()
]
allow_origins = sorted(
    set(env_origins + (default_origins if auth.settings.is_demo else [auth.settings.app_url]))
)
app.state.allow_origins = allow_origins

app.add_middleware(monitoring.RequestLog)  # inside CORS, so a browser can read its answers
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_routes.router)
app.include_router(client_routes.router)
app.include_router(map_routes.router)
app.include_router(match_routes.router)
app.include_router(match_routes.compare_router)
app.include_router(sovereignty_routes.router)
app.include_router(deal_routes.router)
app.include_router(rate_card_routes.router)
app.include_router(sales_routes.router)
app.include_router(telemetry_routes.router)
app.include_router(market_routes.router)
app.include_router(partner_routes.router)
app.include_router(ops_routes.router)
app.include_router(analytics_routes.router)


@app.get("/api/health", tags=["system"])
def health_check(request: Request) -> dict[str, Any]:
    """Check both databases. Answers 503 when one is down. Only ESDS staff see the row counts."""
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
        # "attention" still answers 200: the app works, but someone should look at System Status
        status = "attention" if monitoring.needs_attention(conn) else "ok"

    principal = request.state.principal
    if principal is None or not principal.is_staff:
        return {"status": status}

    ml_stats = get_pricing_evaluator().get_model_stats().model_dump()
    return {
        "status": status,
        "atlas_db": {"mode": "read_only", "counts": atlas_counts},
        "state_db": {"mode": "read_write", "counts": state_counts},
        "pricing_ml": {
            "training_rows": ml_stats["training_rows"],
            "imputed_row_count": ml_stats["imputed_row_count"],
            "cv_r2": ml_stats["cv_r2"],
            "cv_mae_usd_hr": ml_stats["cv_mae_usd_hr"],
        },
    }
