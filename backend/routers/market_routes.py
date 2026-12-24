"""Market data routes. The rules live in `backend.market_data`."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend import market_data
from backend.auth import Principal, current_user
from backend.db import get_state_conn
from backend.schemas import IdText

router = APIRouter(prefix="/api/market", tags=["market data"])


class SourceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_on: bool
    every_days: Literal[1, 7, 30] = 7
    terms_confirmed: bool = False


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_ids: Annotated[list[IdText], Field(min_length=1, max_length=1000)]
    decision: Literal["approved", "rejected", "pending"]


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except market_data.NotFoundError as exc:
        raise HTTPException(status_code=404, detail="This record does not exist.") from exc
    except market_data.MarketError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@contextmanager
def _work() -> Iterator[sqlite3.Connection]:
    """One transaction for the change and its audit entry."""
    with _errors(), get_state_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


@router.get("/summary")
def get_summary() -> dict[str, Any]:
    return market_data.summary()


@router.get("/overview")
def get_overview() -> dict[str, Any]:
    with get_state_conn() as conn:
        return market_data.overview(conn)


@router.post("/sources/{source_id}")
def set_source(source_id: str, req: SourceSettings, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        market_data.set_source(conn, user, source_id, req.is_on, req.every_days, req.terms_confirmed)
    return {"source_id": source_id, "is_on": req.is_on}


@router.post("/sources/{source_id}/collect")
def collect(source_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    """Download the source now. The address is fixed in the app; callers cannot supply one."""
    with _errors():
        return market_data.collect(source_id, user.name)


@router.get("/changes/{change_id}")
def get_change(change_id: str) -> dict[str, Any]:
    with _errors(), get_state_conn() as conn:
        return market_data.change_detail(conn, change_id)


@router.post("/changes/decide")
def decide(req: Decision, user: Principal = Depends(current_user)) -> dict[str, int]:
    with _work() as conn:
        return {"changes": market_data.decide(conn, user, req.change_ids, req.decision)}


@router.post("/publish")
def publish(user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _errors():
        return market_data.publish(user)


@router.post("/versions/{version_id}/use")
def use_version(version_id: str, user: Principal = Depends(current_user)) -> dict[str, Any]:
    with _work() as conn:
        return {"version_id": version_id, "outdated": market_data.use_version(conn, user, version_id)}
