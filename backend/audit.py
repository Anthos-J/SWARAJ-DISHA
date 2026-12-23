"""Append-only record of approvals, exports, sharing and access changes.

Database triggers refuse edits and deletes. Never put prices, client names or tokens in `detail`.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from backend.auth import Principal
from backend.db import get_state_conn, utc_now_iso


def record(
    conn: sqlite3.Connection,
    who: Principal,
    action: str,
    target_type: str,
    target_id: str | None,
    **detail: Any,
) -> None:
    """Write one entry in the caller's transaction, so the action and its record succeed together."""
    conn.execute(
        "INSERT INTO audit_log (at, actor_id, actor_name, action, target_type, target_id, detail_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (utc_now_iso(), who.user_id, who.name, action, target_type, target_id, json.dumps(detail)),
    )


def record_now(who: Principal, action: str, target_type: str, target_id: str | None, **detail: Any) -> None:
    """Write one entry on its own, for actions that change nothing else in the database."""
    with get_state_conn() as conn:
        record(conn, who, action, target_type, target_id, **detail)


def list_entries(before_id: int | None, limit: int) -> list[dict[str, Any]]:
    with get_state_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE audit_id < ? ORDER BY audit_id DESC LIMIT ?",
            (before_id or 2**62, limit),
        ).fetchall()
    return [{**{k: r[k] for k in r.keys() if k != "detail_json"}, "detail": json.loads(r["detail_json"])} for r in rows]
