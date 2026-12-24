"""Request log, error references, and what the System Status page shows.

The log names a route by its pattern, never its real path, because paths can hold a
supplier's private link. It holds no names, addresses, search text or request bodies.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend import auth, config, db

log = logging.getLogger("swaraj")
STARTED_AT = datetime.now(timezone.utc)
SLOW_MS = 5_000
BACKUP_LATE_HOURS = 26  # one a day, and two hours to spare
LOW_DISK_BYTES = 5 * 1024**3


def set_up_logging() -> None:
    """One JSON line per event on standard output, which every hosting platform can collect."""
    if not config.is_production():
        return

    class Json(logging.Formatter):
        def format(self, record: logging.LogRecord) -> str:
            entry: dict[str, Any] = {
                "at": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
                "level": record.levelname.lower(),
                "message": record.getMessage(),
                **getattr(record, "fields", {}),
            }
            if record.exc_info:
                entry["error"] = self.formatException(record.exc_info)
            return json.dumps(entry, ensure_ascii=False)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(Json())
    # Other libraries log only problems: at INFO, some write full web addresses
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    log.setLevel(logging.INFO)


class LastHour:
    """Requests, errors and slow answers, counted per minute."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._minutes: dict[int, list[int]] = {}

    def add(self, status: int, ms: float) -> None:
        minute = int(time.time() // 60)
        with self._lock:
            if minute not in self._minutes:
                self._minutes = {m: v for m, v in self._minutes.items() if m > minute - 60}
                self._minutes[minute] = [0, 0, 0]
            counts = self._minutes[minute]
            counts[0] += 1
            counts[1] += status >= 500
            counts[2] += ms >= SLOW_MS

    def totals(self) -> dict[str, int]:
        oldest = int(time.time() // 60) - 60
        with self._lock:
            rows = [v for m, v in self._minutes.items() if m > oldest]
        return {name: sum(r[i] for r in rows) for i, name in enumerate(("requests", "errors", "slow"))}


last_hour = LastHour()


class RequestLog:
    """Times every request. An unexpected error becomes a short answer with a reference to look up."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        reference = uuid.uuid4().hex[:12]
        started = time.perf_counter()
        status = 0

        async def send_with_reference(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message["headers"], (b"x-request-id", reference.encode())]}
            await send(message)

        def record(level: int, message: str, **extra: Any) -> None:
            ms = (time.perf_counter() - started) * 1000
            route = getattr(scope.get("route"), "path", "(no such route)")
            if route != "/api/health":  # asked for every few seconds
                last_hour.add(status, ms)
                fields = {"reference": reference, "method": scope["method"], "route": route, "status": status, "ms": round(ms)}
                log.log(level, message, extra={"fields": fields}, **extra)

        try:
            await self.app(scope, receive, send_with_reference)
        except Exception as exc:  # noqa: BLE001 - the last stop before the caller
            answered = status != 0
            busy = isinstance(exc, sqlite3.OperationalError)
            if not answered:
                detail = (
                    "The database is busy or not answering. Try again in a minute."
                    if busy
                    else f"Something went wrong on our side. Reference: {reference}"
                )
                body = json.dumps({"detail": detail}).encode()
                headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
                await send_with_reference(
                    {"type": "http.response.start", "status": 503 if busy else 500, "headers": headers}
                )
                await send({"type": "http.response.body", "body": body})
            status = status if answered and status >= 500 else 503 if busy else 500
            record(logging.ERROR, "request failed", exc_info=exc)
        else:
            record(logging.INFO, "request")


def backup_status() -> dict[str, Any] | None:
    """What the backup job last wrote, or None when no backup job is set up."""
    path = os.getenv("BACKUP_STATUS_FILE", "").strip()
    if not path:
        return None
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
        finished = datetime.fromisoformat(found["finished_at"])
        return {
            "finished_at": found["finished_at"],
            "restore_tested": bool(found["ok"]),
            "problem": found.get("problem") or None,
            "size_bytes": int(found.get("size_bytes") or 0),
            "is_late": (datetime.now(timezone.utc) - finished).total_seconds() > BACKUP_LATE_HOURS * 3600,
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {"finished_at": None, "restore_tested": False, "problem": None, "size_bytes": 0, "is_late": True}


def _disk() -> dict[str, Any] | None:
    folder = db.atlas_versions_dir()
    while not folder.exists():
        folder = folder.parent
    try:
        usage = shutil.disk_usage(folder)
    except OSError:
        return None
    return {"free_bytes": usage.free, "is_low": usage.free < LOW_DISK_BYTES}


def _alerts(backup: dict[str, Any] | None, disk: dict[str, Any] | None, version_problem: str | None) -> list[str]:
    alerts = []
    if backup and backup["finished_at"] is None:
        alerts.append("No backup has been made yet.")
    elif backup and backup["problem"]:
        alerts.append(f"The last backup failed: {backup['problem']}")
    elif backup and backup["is_late"]:
        alerts.append("The last backup is more than a day old.")
    if disk and disk["is_low"]:
        alerts.append("The disk is almost full.")
    if version_problem:
        alerts.append(version_problem)
    return alerts


def needs_attention(conn: Any) -> list[str]:
    problem = conn.execute("SELECT problem FROM atlas_active").fetchone()[0]
    return _alerts(backup_status(), _disk(), problem)


def system_status() -> dict[str, Any]:
    started = time.perf_counter()
    with db.get_state_conn() as conn:
        schema = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        answered_ms = round((time.perf_counter() - started) * 1000)
        if db.DATABASE_URL:
            size = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        else:
            size = db.STATE_DB_PATH.stat().st_size
        signed_in = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM auth_sessions WHERE expires_at > ?", (db.utc_now_iso(),)
        ).fetchone()[0]
        alerts = needs_attention(conn)
    return {
        "alerts": alerts,
        "started_at": STARTED_AT.replace(microsecond=0).isoformat(),
        "is_production": config.is_production(),
        "database": {
            "kind": "PostgreSQL" if db.DATABASE_URL else "SQLite file",
            "size_bytes": int(size),
            "schema": int(schema),
            "answered_ms": answered_ms,
        },
        "signed_in_people": None if auth.settings.is_demo else int(signed_in),
        "last_hour": last_hour.totals(),
        "backup": backup_status(),
        "disk": _disk(),
    }
