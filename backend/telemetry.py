"""GPU health: signed readings from connected clusters, health rules and automatic pilot results.

Rules that hold everywhere:
- A cluster signs every report with its own Ed25519 key. ESDS stores only the public key.
- A report can only add readings to the cluster whose key signed it. It never names a site.
- Repeating a report changes nothing, so a copied or resent report is harmless.
- Health uses only what the machines report themselves. A missing value is "not reported", never zero.
- Readings never change a fit score, a ranking or a price.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import random
import sqlite3
import statistics
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from backend import audit
from backend.auth import Principal
from backend.config import IST, get_telemetry_days
from backend.db import get_atlas_conn, load_merged_facilities, new_id
from backend.engine import normalize_gpu_label
from backend.schemas import IdText

SIGNATURE_PREFIX = b"swaraj-disha-telemetry-v1\n"  # a signature made for anything else is useless here
MAX_REPORT_BYTES = 512 * 1024
CLOCK_TOLERANCE = timedelta(minutes=5)
MAX_READING_AGE = timedelta(hours=24)  # a cluster may catch up after a network failure
SILENT_AFTER = timedelta(minutes=15)
RECENT = timedelta(hours=1)
SLOT_MINUTES = 5  # pilot coverage counts one reading per server in every 5 minutes
ESDS = "PRV_ESDS"

SIGNALS = {  # field -> how the page names it when a cluster does not send it
    "gpu_util_pct": "GPU use",
    "gpu_temp_c_max": "temperature",
    "power_kw": "power",
    "throttled_gpus": "heat slowdown",
    "gpu_faults": "GPU faults",
    "nvlink_errors": "NVLink",
    "ib_links_up": "InfiniBand",
}


class TelemetryError(ValueError):
    """A step that is not allowed now. The message is safe to show."""


class NotFoundError(LookupError):
    pass


class ReportRefused(PermissionError):
    """An unknown cluster, a wrong signature or a wrong clock. The sender is never told which."""


# ── What a cluster sends ──


class Reading(BaseModel):
    """One server at one moment. Counts of faults and errors are new ones since its last reading."""

    model_config = ConfigDict(extra="forbid")

    node: str = Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")
    at: AwareDatetime
    gpu_count: int = Field(ge=1, le=128)
    gpu_util_pct: Optional[float] = Field(default=None, ge=0, le=100)
    gpu_temp_c_max: Optional[float] = Field(default=None, ge=0, le=150)
    power_kw: Optional[float] = Field(default=None, ge=0, le=500)
    throttled_gpus: Optional[int] = Field(default=None, ge=0, le=128)
    gpu_faults: Optional[int] = Field(default=None, ge=0, le=1_000_000)
    nvlink_errors: Optional[int] = Field(default=None, ge=0, le=1_000_000_000)
    ib_links_up: Optional[int] = Field(default=None, ge=0, le=256)
    ib_links_total: Optional[int] = Field(default=None, ge=0, le=256)

    @model_validator(mode="after")
    def counts_agree(self) -> Reading:
        if (self.ib_links_up is None) != (self.ib_links_total is None):
            raise ValueError("Send both InfiniBand counts, or neither.")
        if self.ib_links_up is not None and self.ib_links_total is not None and self.ib_links_up > self.ib_links_total:
            raise ValueError("More InfiniBand links are up than exist.")
        if self.throttled_gpus is not None and self.throttled_gpus > self.gpu_count:
            raise ValueError("More GPUs are slowed down than exist.")
        return self


class TestResult(BaseModel):
    """One run of the pilot test, written by the test program on the cluster."""

    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid")

    at: AwareDatetime
    nccl_busbw_gbps: float = Field(gt=0, le=5000)
    tokens_per_sec: float = Field(gt=0, le=1_000_000)
    storage_read_gbps: float = Field(gt=0, le=5000)


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cluster_id: IdText
    sent_at: AwareDatetime
    readings: list[Reading] = Field(default_factory=list, max_length=500)
    results: list[TestResult] = Field(default_factory=list, max_length=100)


# ── What staff send ──


class Consent(BaseModel):
    """Who at the partner agreed to share readings, when, and where that is written down."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    given_by: str = Field(min_length=1, max_length=120)
    given_on: date
    reference: str = Field(min_length=1, max_length=120)


class ClusterCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    facility_id: IdText
    name: str = Field(min_length=1, max_length=80)
    gpu_label: str = Field(min_length=1, max_length=60)
    gpu_count: int = Field(ge=1, le=1_000_000)
    public_key: str = Field(min_length=1, max_length=100)
    consent: Optional[Consent] = None

    @field_validator("public_key")
    @classmethod
    def is_a_key(cls, v: str) -> str:
        try:
            raw = base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError):
            raw = b""
        if len(raw) != 32:
            raise ValueError("This is not a public key from the GPU agent. Copy the whole line it printed.")
        return base64.b64encode(raw).decode()


class PilotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dispatch_id: IdText
    cluster_id: IdText
    hours: int = Field(default=24, ge=1, le=72)


# ── Time ──


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(at: datetime) -> str:
    """Whole minutes in UTC. Every stored time has this shape, so text order is time order."""
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:00Z")


def _time(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


# ── Clusters ──


def _facility(conn: sqlite3.Connection, facility_id: str) -> Optional[dict[str, Any]]:
    with get_atlas_conn() as atlas:
        return next((f for f in load_merged_facilities(atlas, conn) if f["facility_id"] == facility_id), None)


def _cluster(conn: sqlite3.Connection, cluster_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM telemetry_clusters WHERE cluster_id = ?", (cluster_id,)).fetchone()
    if row is None:
        raise NotFoundError
    return dict(row)


def connect_cluster(conn: sqlite3.Connection, req: ClusterCreate) -> str:
    site = _facility(conn, req.facility_id)
    if site is None or not site.get("is_matchable"):
        raise TelemetryError("Choose a site that ESDS can sell from.")
    if site["provider_id"] != ESDS and req.consent is None:
        raise TelemetryError("Record the partner's consent before connecting its machines.")
    if req.consent and req.consent.given_on > utc_now().astimezone(IST).date():
        raise TelemetryError("The consent date cannot be in the future.")
    if conn.execute("SELECT 1 FROM telemetry_clusters WHERE public_key = ?", (req.public_key,)).fetchone():
        raise TelemetryError("This key is already in use. Create a new key for each cluster.")
    cluster_id = new_id("CLU")
    conn.execute(
        "INSERT INTO telemetry_clusters (cluster_id, facility_id, provider_id, site_name, name, gpu_label, gpu_count, "
        "public_key, consent_json, is_sample, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
        (
            cluster_id, req.facility_id, site["provider_id"], site["site_name"], req.name,
            normalize_gpu_label(req.gpu_label), req.gpu_count, req.public_key,
            req.consent.model_dump_json() if req.consent else None, _stamp(utc_now()),
        ),
    )  # fmt: skip
    return cluster_id


def disconnect_cluster(conn: sqlite3.Connection, cluster_id: str) -> None:
    """Refuse its key from now on and delete its readings. Finished pilot results stay with their RFQ."""
    cluster = _cluster(conn, cluster_id)
    if cluster["is_sample"]:
        raise TelemetryError("Sample clusters disappear when the first real cluster is connected.")
    if cluster["disconnected_at"]:
        raise TelemetryError("This cluster is already disconnected.")
    now = _stamp(utc_now())
    conn.execute("UPDATE telemetry_clusters SET disconnected_at = ? WHERE cluster_id = ?", (now, cluster_id))
    conn.execute(
        "UPDATE telemetry_pilots SET status = 'cancelled' WHERE cluster_id = ? AND status = 'running'", (cluster_id,)
    )
    for table in ("telemetry_readings", "telemetry_results"):
        conn.execute(f"DELETE FROM {table} WHERE cluster_id = ?", (cluster_id,))


# ── Reports ──


def _signature_ok(public_key: str, body: bytes, signature: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key))
        key.verify(base64.b64decode(signature, validate=True), SIGNATURE_PREFIX + body)
    except (InvalidSignature, binascii.Error, ValueError):
        return False
    return True


def receive_report(conn: sqlite3.Connection, body: bytes, cluster_id: str, signature: str) -> dict[str, int]:
    """Check the signature on the exact bytes received, before reading anything inside them."""
    row = conn.execute(
        "SELECT * FROM telemetry_clusters WHERE cluster_id = ? AND is_sample = 0 AND disconnected_at IS NULL",
        (cluster_id,),
    ).fetchone()
    if row is None or not _signature_ok(row["public_key"], body, signature):
        raise ReportRefused
    try:
        report = Report.model_validate_json(body)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_input=False, include_context=False)[0]
        where = ".".join(str(part) for part in first["loc"])
        raise TelemetryError(f"The report is not valid. {where}: {first['msg']}") from exc
    now = utc_now()
    if report.cluster_id != cluster_id or abs(now - report.sent_at) > CLOCK_TOLERANCE:
        raise ReportRefused
    for item in [*report.readings, *report.results]:
        if not now - MAX_READING_AGE <= item.at <= now + CLOCK_TOLERANCE:
            raise TelemetryError("Every reading must be from the last 24 hours.")
    nodes = {r["node"] for r in conn.execute(
        "SELECT DISTINCT node FROM telemetry_readings WHERE cluster_id = ?", (cluster_id,))}  # fmt: skip
    if len(nodes | {r.node for r in report.readings}) > row["gpu_count"]:
        raise TelemetryError("The cluster reports more servers than it has GPUs.")
    stored = _store(conn, cluster_id, report.readings, report.results)
    delete_old_readings(conn)
    _finish_due_pilots(conn, dict(row), report.sent_at)
    return stored


def _store(
    conn: sqlite3.Connection, cluster_id: str, readings: Iterable[Reading], results: Iterable[TestResult]
) -> dict[str, int]:
    """The first value for a minute is kept, so repeating a report cannot change history."""
    before = conn.total_changes
    fields = [f for f in Reading.model_fields if f not in ("node", "at")]
    conn.executemany(
        f"INSERT OR IGNORE INTO telemetry_readings (cluster_id, node, at, {', '.join(fields)}) "
        f"VALUES (?, ?, ?, {', '.join('?' * len(fields))})",
        [(cluster_id, r.node, _stamp(r.at), *(getattr(r, f) for f in fields)) for r in readings],
    )
    new_readings = conn.total_changes - before
    conn.executemany(
        "INSERT OR IGNORE INTO telemetry_results (cluster_id, at, nccl_busbw_gbps, tokens_per_sec, storage_read_gbps) "
        "VALUES (?, ?, ?, ?, ?)",
        [(cluster_id, _stamp(r.at), r.nccl_busbw_gbps, r.tokens_per_sec, r.storage_read_gbps) for r in results],
    )
    return {"new_readings": new_readings, "new_results": conn.total_changes - before - new_readings}


def delete_old_readings(conn: sqlite3.Connection) -> None:
    """Keep readings only as long as TELEMETRY_KEEP_DAYS says. Runs with every report and at startup."""
    cutoff = _stamp(utc_now() - timedelta(days=get_telemetry_days()))
    for table in ("telemetry_readings", "telemetry_results"):
        conn.execute(f"DELETE FROM {table} WHERE at < ?", (cutoff,))


# ── Sample clusters ──
# Made-up readings for ESDS sites only, never for another company. They go through the same storage
# and rules as real ones, and are used only until the first real cluster is connected.

SAMPLES: dict[str, dict[str, Any]] = {
    "CLU_SAMPLE_1": {"facility_id": "ESDS_002", "name": "Sample cluster A", "gpu_label": "B300", "nodes": 8, "kw": 1.4},
    "CLU_SAMPLE_2": {"facility_id": "ESDS_003", "name": "Sample cluster B", "gpu_label": "H200", "nodes": 4, "kw": 0.7},
}


def samples_in_use(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM telemetry_clusters WHERE is_sample = 0 LIMIT 1").fetchone() is None


def refresh_samples(conn: sqlite3.Connection, hours: int = 24) -> None:
    """Fill in sample readings up to now. The same minute always gets the same values."""
    end = utc_now()
    for cluster_id, sample in SAMPLES.items():
        if not conn.execute("SELECT 1 FROM telemetry_clusters WHERE cluster_id = ?", (cluster_id,)).fetchone():
            site = _facility(conn, sample["facility_id"])
            assert site is not None  # the atlas always has the ESDS sites
            conn.execute(
                "INSERT INTO telemetry_clusters (cluster_id, facility_id, provider_id, site_name, name, gpu_label, "
                "gpu_count, public_key, is_sample, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    cluster_id, sample["facility_id"], site["provider_id"], site["site_name"], sample["name"],
                    sample["gpu_label"], sample["nodes"] * 8, cluster_id, _stamp(end),
                ),
            )  # fmt: skip
        start = end - timedelta(hours=hours)
        if hours == 24:
            last = conn.execute(
                "SELECT MAX(at) FROM telemetry_readings WHERE cluster_id = ?", (cluster_id,)
            ).fetchone()[0]
            start = max(start, _time(last)) if last else start
        slot = math.ceil(start.timestamp() / 60 / SLOT_MINUTES)
        slots = range(slot, int(end.timestamp() / 60 / SLOT_MINUTES) + 1)
        times = [datetime.fromtimestamp(s * SLOT_MINUTES * 60, timezone.utc) for s in slots]
        _store(
            conn,
            cluster_id,
            [_sample_reading(cluster_id, n, at) for at in times for n in range(1, sample["nodes"] + 1)],
            [_sample_result(cluster_id, at) for at in times if at.minute == 0],
        )


def _sample_reading(cluster_id: str, number: int, at: datetime) -> Reading:
    rng = random.Random(f"{cluster_id}/{number}/{at.timestamp()}")
    daily = math.sin((at.hour + at.minute / 60) / 24 * 2 * math.pi)
    use = min(max(80 + 10 * daily + rng.uniform(-6, 6), 0), 100)
    troubled = cluster_id == "CLU_SAMPLE_2"
    hot, unplugged = troubled and number == 2, troubled and number == 3
    return Reading(
        node=f"node-{number:02d}",
        at=at,
        gpu_count=8,
        gpu_util_pct=round(use, 1),
        gpu_temp_c_max=round(50 + use / 5 + (18 if hot else 0) + rng.uniform(-1, 1), 1),
        power_kw=round(8 * SAMPLES[cluster_id]["kw"] * (0.2 + 0.75 * use / 100), 2),
        throttled_gpus=2 if hot else 0,
        gpu_faults=0,
        nvlink_errors=0,
        ib_links_up=7 if unplugged else 8,
        ib_links_total=8,
    )


def _sample_result(cluster_id: str, at: datetime) -> TestResult:
    rng = random.Random(f"{cluster_id}/result/{at.timestamp()}")
    return TestResult(
        at=at,
        nccl_busbw_gbps=round(rng.uniform(360, 384), 1),
        tokens_per_sec=round(rng.uniform(1900, 2050)),
        storage_read_gbps=round(rng.uniform(78, 86), 1),
    )


# ── Health ──


def _node_health(rows: list[sqlite3.Row], now: datetime) -> dict[str, Any]:
    """Judge one server by its newest reading and its last hour. `rows` are newest first."""
    latest = rows[0]
    recent = [r for r in rows if _time(r["at"]) >= now - RECENT]
    problems: list[dict[str, str]] = []

    def total(field: str) -> int:
        return sum(r[field] or 0 for r in recent)

    if now - _time(latest["at"]) > SILENT_AFTER:
        problems.append({"level": "silent", "text": "No signal"})
    else:
        up, links = latest["ib_links_up"], latest["ib_links_total"]
        if links is not None and up < links:
            problems.append({"level": "fault", "text": f"{links - up} of {links} InfiniBand links down"})
        if total("gpu_faults"):
            problems.append({"level": "fault", "text": f"{total('gpu_faults')} GPU faults in the last hour"})
        if latest["throttled_gpus"]:
            problems.append({"level": "warning", "text": f"{latest['throttled_gpus']} GPUs slowed down by heat"})
        if total("nvlink_errors"):
            problems.append({"level": "warning", "text": f"{total('nvlink_errors')} NVLink errors in the last hour"})
    return {
        **{k: latest[k] for k in latest.keys() if k != "cluster_id"},
        "status": problems[0]["level"] if problems else "ok",
        "problems": problems,
        "not_reported": [name for field, name in SIGNALS.items() if latest[field] is None],
    }


def _history(conn: sqlite3.Connection, cluster_id: str, since: str) -> list[dict[str, Any]]:
    """Hourly averages. Power is added up across servers; GPU use is weighted by GPUs."""
    rows = conn.execute(
        "SELECT substr(at, 1, 13) AS hour, SUM(use_w) / SUM(CASE WHEN use_w IS NOT NULL THEN gpus END) AS use_pct, "
        "SUM(kw) AS kw FROM (SELECT at, node, substr(at, 1, 13) AS h, AVG(gpu_util_pct * gpu_count) AS use_w, "
        "AVG(gpu_count) AS gpus, AVG(power_kw) AS kw FROM telemetry_readings WHERE cluster_id = ? AND at >= ? "
        "GROUP BY h, node) GROUP BY hour ORDER BY hour",
        (cluster_id, since),
    ).fetchall()
    return [
        {
            "at": f"{r['hour']}:00:00Z",
            "gpu_util_pct": None if r["use_pct"] is None else round(r["use_pct"], 1),
            "power_kw": None if r["kw"] is None else round(r["kw"], 2),
        }
        for r in rows
    ]


def cluster_health(conn: sqlite3.Connection, cluster: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    newest = conn.execute(
        "SELECT node, MAX(at) AS at FROM telemetry_readings WHERE cluster_id = ? GROUP BY node ORDER BY node",
        (cluster["cluster_id"],),
    ).fetchall()
    nodes = []
    for n in newest:
        since = min(n["at"], _stamp(now - RECENT))
        rows = conn.execute(
            "SELECT * FROM telemetry_readings WHERE cluster_id = ? AND node = ? AND at >= ? ORDER BY at DESC",
            (cluster["cluster_id"], n["node"], since),
        ).fetchall()
        nodes.append(_node_health(rows, now))
    live = [n for n in nodes if n["status"] != "silent"]
    used = [n for n in live if n["gpu_util_pct"] is not None]
    powered = [n["power_kw"] for n in live if n["power_kw"] is not None]
    reporting = sum(n["gpu_count"] for n in live)
    levels = {n["status"] for n in nodes}
    status = next((s for s in ("fault", "silent", "warning") if s in levels), "ok")
    if not nodes:
        status = "waiting"
    elif not live:
        status = "silent"
    elif reporting < cluster["gpu_count"] and status in ("ok", "warning"):
        status = "silent"  # some servers have never sent anything
    consent = cluster["consent_json"]
    return {
        **{k: cluster[k] for k in ("cluster_id", "facility_id", "provider_id", "site_name", "name", "gpu_label", "gpu_count")},
        "is_sample": bool(cluster["is_sample"]),
        "consent": json.loads(consent) if consent else None,
        "status": status,
        "last_seen": max((n["at"] for n in nodes), default=None),
        "gpus_reporting": reporting,
        "gpu_util_pct": (
            round(sum(n["gpu_util_pct"] * n["gpu_count"] for n in used) / sum(n["gpu_count"] for n in used), 1)
            if used
            else None
        ),
        "power_kw": round(sum(powered), 2) if powered else None,
        "nodes": nodes,
        "history": _history(conn, cluster["cluster_id"], _stamp(now - timedelta(hours=24))),
    }  # fmt: skip


def _visible_clusters(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM telemetry_clusters WHERE disconnected_at IS NULL AND is_sample = ? ORDER BY created_at, cluster_id",
        (int(samples_in_use(conn)),),
    )
    return [dict(r) for r in rows]


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    if samples_in_use(conn):
        refresh_samples(conn)
    return {
        "is_sample": samples_in_use(conn),
        "keep_days": get_telemetry_days(),
        "clusters": [cluster_health(conn, c) for c in _visible_clusters(conn)],
    }


# ── Pilots ──


def pilots_for(conn: sqlite3.Connection, rfq_id: str) -> dict[str, Any]:
    """Pilots of one RFQ, and the connected clusters at its suppliers' sites."""
    pack = conn.execute("SELECT * FROM rfq_packs WHERE rfq_id = ?", (rfq_id,)).fetchone()
    if pack is None:
        raise NotFoundError
    if samples_in_use(conn):
        refresh_samples(conn)
    wanted = _rfq_gpu(pack)
    dispatches = conn.execute("SELECT * FROM rfq_dispatches WHERE rfq_id = ?", (rfq_id,)).fetchall()
    clusters = _visible_clusters(conn)
    pilots = conn.execute(
        "SELECT p.*, c.name AS cluster_name, c.site_name, c.is_sample FROM telemetry_pilots p "
        "JOIN telemetry_clusters c USING (cluster_id) WHERE p.rfq_id = ? ORDER BY p.starts_at DESC, p.rowid DESC",
        (rfq_id,),
    ).fetchall()
    return {
        "gpu_label": wanted,
        "clusters": [
            {
                **{k: c[k] for k in ("cluster_id", "name", "site_name", "gpu_label")},
                "dispatch_id": d["dispatch_id"],
                "is_sample": bool(c["is_sample"]),
            }
            for d in dispatches
            for c in clusters
            if c["facility_id"] == d["facility_id"] and c["gpu_label"] == wanted
        ],
        "pilots": [{**dict(p), "is_sample": bool(p["is_sample"])} for p in pilots],
    }


def _rfq_gpu(pack: sqlite3.Row) -> str:
    return normalize_gpu_label(str(json.loads(pack["spec_snapshot_json"]).get("gpu_label") or ""))


def start_pilot(conn: sqlite3.Connection, req: PilotCreate, user: Principal) -> str:
    """Measure one supplier's cluster for an RFQ. The cluster is never told which RFQ or client it is for."""
    if samples_in_use(conn):
        refresh_samples(conn, req.hours)
    dispatch = conn.execute("SELECT * FROM rfq_dispatches WHERE dispatch_id = ?", (req.dispatch_id,)).fetchone()
    cluster = _cluster(conn, req.cluster_id)
    if dispatch is None:
        raise NotFoundError
    if cluster["disconnected_at"] or bool(cluster["is_sample"]) != samples_in_use(conn):
        raise TelemetryError("This cluster is no longer connected.")
    if cluster["facility_id"] != dispatch["facility_id"]:
        raise TelemetryError("This cluster is at a different site from the supplier's offer.")
    pack = conn.execute("SELECT * FROM rfq_packs WHERE rfq_id = ?", (dispatch["rfq_id"],)).fetchone()
    if cluster["gpu_label"] != _rfq_gpu(pack):
        raise TelemetryError(f"This cluster has {cluster['gpu_label']} GPUs, but the RFQ is for {_rfq_gpu(pack)}.")
    if conn.execute(
        "SELECT 1 FROM telemetry_pilots WHERE cluster_id = ? AND status = 'running'", (req.cluster_id,)
    ).fetchone():
        raise TelemetryError("A pilot is already running on this cluster.")
    now = utc_now()
    # A sample pilot uses the past hours, so a demo does not have to wait a day
    start = now - timedelta(hours=req.hours) if cluster["is_sample"] else now
    pilot_id = new_id("PIL")
    conn.execute(
        "INSERT INTO telemetry_pilots (pilot_id, rfq_id, dispatch_id, cluster_id, hours, starts_at, ends_at, status, "
        "started_by) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?)",
        (
            pilot_id, dispatch["rfq_id"], req.dispatch_id, req.cluster_id, req.hours, _stamp(start),
            _stamp(start + timedelta(hours=req.hours)), user.name,
        ),
    )  # fmt: skip
    if cluster["is_sample"]:
        _finish(conn, _pilot(conn, pilot_id), cluster)
    return pilot_id


def _pilot(conn: sqlite3.Connection, pilot_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM telemetry_pilots WHERE pilot_id = ?", (pilot_id,)).fetchone()
    if row is None:
        raise NotFoundError
    return dict(row)


def finish_pilot(conn: sqlite3.Connection, pilot_id: str) -> None:
    """Stop now and use what arrived. The result says how much of the planned time it covers."""
    pilot = _pilot(conn, pilot_id)
    if pilot["status"] != "running":
        raise TelemetryError("This pilot is not running.")
    problem = _finish(conn, pilot, _cluster(conn, pilot["cluster_id"]))
    if problem:
        raise TelemetryError(problem)


def cancel_pilot(conn: sqlite3.Connection, pilot_id: str) -> None:
    _pilot(conn, pilot_id)
    hit = conn.execute(
        "UPDATE telemetry_pilots SET status = 'cancelled' WHERE pilot_id = ? AND status = 'running'", (pilot_id,)
    )
    if hit.rowcount == 0:
        raise TelemetryError("This pilot is not running.")


def _finish_due_pilots(conn: sqlite3.Connection, cluster: dict[str, Any], sent_at: datetime) -> None:
    """The first report after the end closes the pilot, so nobody has to type its result in."""
    due = conn.execute(
        "SELECT * FROM telemetry_pilots WHERE cluster_id = ? AND status = 'running' AND ends_at <= ?",
        (cluster["cluster_id"], _stamp(sent_at)),
    ).fetchall()
    for row in due:
        pilot = dict(row)
        problem = _finish(conn, pilot, cluster)
        if problem:
            conn.execute(
                "UPDATE telemetry_pilots SET status = 'failed', problem = ? WHERE pilot_id = ?",
                (problem, pilot["pilot_id"]),
            )
        machine = Principal(cluster["cluster_id"], "Connected cluster", None, frozenset())
        audit.record(conn, machine, "pilot_failed" if problem else "finish_pilot", "pilot", pilot["pilot_id"])


def _finish(conn: sqlite3.Connection, pilot: dict[str, Any], cluster: dict[str, Any]) -> Optional[str]:
    """Write the measured result, or return why there is none."""
    window = (cluster["cluster_id"], pilot["starts_at"], pilot["ends_at"])
    results = conn.execute(
        "SELECT * FROM telemetry_results WHERE cluster_id = ? AND at >= ? AND at < ?", window
    ).fetchall()
    readings = conn.execute(
        "SELECT node, at, gpu_count, throttled_gpus FROM telemetry_readings WHERE cluster_id = ? AND at >= ? AND at < ?",
        window,
    ).fetchall()
    if not results:
        return "No test results arrived from the cluster."
    if not any(r["throttled_gpus"] is not None for r in readings):
        return "The cluster did not report whether heat slowed it down."
    covered = {(r["node"], int(_time(r["at"]).timestamp()) // (SLOT_MINUTES * 60)): r["gpu_count"] for r in readings}
    planned = pilot["hours"] * 60 / SLOT_MINUTES * cluster["gpu_count"]

    def middle(field: str) -> float:
        return round(statistics.median(r[field] for r in results), 1)

    conn.execute(
        "INSERT INTO pilot_benchmarks (benchmark_id, rfq_id, provider_id, nccl_busbw_gbps, tokens_per_sec, "
        "storage_read_gbps, thermal_throttle_detected, verified_by, created_at, source, is_sample, pilot_id, hours, "
        "coverage_pct, test_runs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured', ?, ?, ?, ?, ?)",
        (
            new_id("BNCH"), pilot["rfq_id"], cluster["provider_id"], middle("nccl_busbw_gbps"),
            middle("tokens_per_sec"), middle("storage_read_gbps"), int(any(r["throttled_gpus"] for r in readings)),
            f"{'Sample' if cluster['is_sample'] else 'Signed'} readings from {cluster['name']}", _stamp(utc_now()), cluster["is_sample"], pilot["pilot_id"],
            pilot["hours"], math.floor(min(sum(covered.values()) / planned, 1) * 100), len(results),
        ),
    )  # fmt: skip
    conn.execute("UPDATE telemetry_pilots SET status = 'finished' WHERE pilot_id = ?", (pilot["pilot_id"],))
    return None
