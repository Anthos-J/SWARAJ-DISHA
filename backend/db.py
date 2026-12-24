"""Database access layer for Global AI Factory Atlas.

Storage boundaries:
- data/processed/atlas.db: STRICTLY READ-ONLY master intelligence database
  opened using Path.resolve().as_uri() + "?mode=ro" for Windows safety.
- backend/app_state.db: READ-WRITE runtime database storing client briefs,
  blind RFQ packs, vendor dispatches/quotes, and pilot benchmarks.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from backend import config as _config  # noqa: F401  (loads .env before the paths below)

REPO_ROOT = Path(__file__).resolve().parent.parent
ATLAS_DB_PATH = Path(os.getenv("ATLAS_DB_PATH", str(REPO_ROOT / "data" / "processed" / "atlas.db")))
STATE_DB_PATH = Path(os.getenv("STATE_DB_PATH", str(REPO_ROOT / "backend" / "app_state.db")))
MAP_GEOJSON_PATH = REPO_ROOT / "data" / "processed" / "map_pins.geojson"

# Safeguard #4: Display-layer HQ override for PRV_ESDS without mutating atlas.db
ESDS_HQ_CITY_OVERRIDE = "Nashik"
ESDS_HQ_COUNTRY_OVERRIDE = "India (7 India DCs + Sydney AI Factory)"
ESDS_HQ_DISPLAY_OVERRIDE = "Nashik, India (7 India DCs + Sydney AI Factory)"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def atlas_versions_dir() -> Path:
    """Published data versions sit beside the runtime database, never in data/."""
    return Path(STATE_DB_PATH).parent / "atlas_versions"


def active_atlas_path() -> Path:
    """The data version in use: a published one, or the original file in data/."""
    state = Path(STATE_DB_PATH)
    if not state.exists():
        return ATLAS_DB_PATH
    conn = sqlite3.connect(f"{state.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        row = conn.execute(
            "SELECT v.file_name FROM atlas_active a JOIN atlas_versions v ON v.version_id = a.version_id"
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        row = None  # the runtime database has not been set up yet
    finally:
        conn.close()
    return atlas_versions_dir() / row[0] if row else ATLAS_DB_PATH


def get_atlas_ro_uri(db_path: Path | None = None) -> str:
    """Build a Windows-safe SQLite read-only URI."""
    target = Path(db_path or ATLAS_DB_PATH).resolve()
    return f"{target.as_uri()}?mode=ro"


@contextmanager
def get_atlas_conn(db_path: Path | None = None) -> Generator[sqlite3.Connection, None, None]:
    """Open the data version in use strictly read-only at the SQLite driver level."""
    uri = get_atlas_ro_uri(db_path or active_atlas_path())
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def get_state_conn(db_path: Path | None = None) -> Generator[sqlite3.Connection, None, None]:
    """Open backend/app_state.db in read-write mode with WAL and FK enforcement."""
    target = Path(db_path or STATE_DB_PATH).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def apply_provider_display_override(provider: dict[str, Any]) -> dict[str, Any]:
    """Apply non-mutating display override for ESDS HQ metadata."""
    data = dict(provider)
    if data.get("provider_id") == "PRV_ESDS":
        data["hq_city"] = ESDS_HQ_CITY_OVERRIDE
        data["hq_country"] = ESDS_HQ_COUNTRY_OVERRIDE
        data["hq_display"] = ESDS_HQ_DISPLAY_OVERRIDE
    else:
        parts = [p for p in [data.get("hq_city"), data.get("hq_country")] if p]
        data["hq_display"] = ", ".join(parts) if parts else "Undisclosed"
    return data


def _add_missing_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    """Add columns only when absent, so existing runtime data is always kept."""
    present = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, sql_type in columns.items():
        if name not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


def init_state_db(db_path: Path | None = None, seed: bool = True) -> None:
    """Create app_state.db tables idempotently and optionally seed sample briefs."""
    with get_state_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS client_briefs (
                brief_id TEXT PRIMARY KEY,
                client_name TEXT NOT NULL,
                is_confidential INTEGER NOT NULL DEFAULT 0,
                raw_input_text TEXT NOT NULL,
                parsed_spec_json TEXT NOT NULL,
                sizing_output_json TEXT NOT NULL,
                top_matches_json TEXT NOT NULL,
                split_plan_json TEXT,
                estimated_3yr_value_usd REAL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS rfq_packs (
                rfq_id TEXT PRIMARY KEY,
                brief_id TEXT,
                anonymized_code TEXT NOT NULL UNIQUE,
                spec_snapshot_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                FOREIGN KEY (brief_id) REFERENCES client_briefs(brief_id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS rfq_dispatches (
                dispatch_id TEXT PRIMARY KEY,
                rfq_id TEXT NOT NULL,
                token TEXT NOT NULL UNIQUE,
                facility_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                provider_name TEXT NOT NULL,
                quoted_usd_hr REAL,
                commitment_offered TEXT,
                handover_weeks INTEGER,
                sla_uptime_pct REAL,
                spare_node_pct REAL,
                interconnect_confirmed TEXT,
                vendor_notes TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                updated_at TEXT NOT NULL,
                site_name TEXT,
                country TEXT,
                supply_bucket TEXT,
                FOREIGN KEY (rfq_id) REFERENCES rfq_packs(rfq_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS pilot_benchmarks (
                benchmark_id TEXT PRIMARY KEY,
                rfq_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                nccl_busbw_gbps REAL NOT NULL,
                tokens_per_sec REAL NOT NULL,
                storage_read_gbps REAL NOT NULL,
                thermal_throttle_detected INTEGER NOT NULL DEFAULT 0,
                verified_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (rfq_id) REFERENCES rfq_packs(rfq_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_rfq_disp_rfq ON rfq_dispatches(rfq_id);
            CREATE INDEX IF NOT EXISTS idx_rfq_disp_tok ON rfq_dispatches(token);
            CREATE INDEX IF NOT EXISTS idx_bench_rfq ON pilot_benchmarks(rfq_id);

            CREATE TABLE IF NOT EXISTS partner_submissions (
                submission_id TEXT PRIMARY KEY,
                submission_type TEXT NOT NULL CHECK (submission_type IN ('claim_existing_pin', 'map_unmapped_provider', 'new_facility')),
                facility_id TEXT,
                provider_id TEXT,
                provider_name TEXT NOT NULL,
                site_name TEXT NOT NULL,
                supply_bucket TEXT NOT NULL DEFAULT 'neocloud',
                country TEXT NOT NULL,
                city_or_region TEXT NOT NULL,
                lat REAL,
                lng REAL,
                available_gpu_model TEXT NOT NULL,
                available_gpu_count INTEGER NOT NULL CHECK (available_gpu_count > 0),
                wholesale_usd_hr REAL CHECK (wholesale_usd_hr IS NULL OR wholesale_usd_hr > 0),
                commitment_offered TEXT NOT NULL DEFAULT 'reserved_3yr_plus',
                handover_weeks INTEGER CHECK (handover_weeks IS NULL OR handover_weeks >= 0),
                interconnect_confirmed TEXT NOT NULL DEFAULT 'unverified_confirm_rfq',
                energized_mw_live REAL CHECK (energized_mw_live IS NULL OR energized_mw_live >= 0),
                cooling_type TEXT,
                compliance_notes TEXT,
                contact_name TEXT NOT NULL,
                contact_email TEXT NOT NULL,
                evidence_url TEXT,
                status TEXT NOT NULL DEFAULT 'pending_review' CHECK (status IN ('pending_review', 'approved', 'rejected')),
                reviewer_notes TEXT,
                created_at TEXT NOT NULL,
                reviewed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_ps_status ON partner_submissions(status, created_at);
            CREATE INDEX IF NOT EXISTS idx_ps_provider ON partner_submissions(provider_id);

            CREATE TABLE IF NOT EXISTS live_facility_overlays (
                overlay_id TEXT PRIMARY KEY,
                submission_id TEXT NOT NULL UNIQUE,
                facility_id TEXT NOT NULL UNIQUE,
                provider_id TEXT NOT NULL,
                provider_name TEXT NOT NULL,
                site_name TEXT NOT NULL,
                supply_bucket TEXT NOT NULL,
                country TEXT NOT NULL,
                city_or_region TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                coord_precision TEXT NOT NULL DEFAULT 'partner_verified',
                available_gpu_model TEXT NOT NULL,
                available_gpu_count INTEGER NOT NULL,
                wholesale_usd_hr REAL,
                commitment_offered TEXT NOT NULL,
                handover_weeks INTEGER,
                interconnect_confirmed TEXT NOT NULL,
                energized_mw_live REAL,
                cooling_type TEXT,
                compliance_notes TEXT,
                evidence_url TEXT,
                provenance_badge TEXT NOT NULL DEFAULT 'Partner-Verified Live',
                approved_at TEXT NOT NULL,
                FOREIGN KEY (submission_id) REFERENCES partner_submissions(submission_id)
            );
            CREATE INDEX IF NOT EXISTS idx_lfo_provider ON live_facility_overlays(provider_id);

            CREATE TABLE IF NOT EXISTS freshness_audit_logs (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL,
                host TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                result TEXT NOT NULL,
                http_code INTEGER,
                latency_ms INTEGER NOT NULL,
                checked_at TEXT NOT NULL,
                error_class TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_fal_url ON freshness_audit_logs(url);

            CREATE TABLE IF NOT EXISTS id_counters (
                name TEXT PRIMARY KEY,
                last_value INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_users (
                user_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT,
                roles TEXT NOT NULL,
                provider_id TEXT,
                is_disabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                last_login_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS auth_sessions (
                session_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES app_users(user_id) ON DELETE CASCADE,
                roles TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_user ON auth_sessions(user_id);

            CREATE TABLE IF NOT EXISTS auth_logins (
                state_hash TEXT PRIMARY KEY,
                binding_hash TEXT NOT NULL,
                nonce TEXT NOT NULL,
                code_verifier TEXT NOT NULL,
                return_to TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS submission_approvals (
                submission_id TEXT NOT NULL REFERENCES partner_submissions(submission_id) ON DELETE CASCADE,
                approver_id TEXT NOT NULL,
                approver_name TEXT NOT NULL,
                approved_at TEXT NOT NULL,
                PRIMARY KEY (submission_id, approver_id)
            );

            CREATE TABLE IF NOT EXISTS client_documents (
                document_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES app_users(user_id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                filename TEXT NOT NULL,
                media_type TEXT NOT NULL,
                content BLOB NOT NULL,
                shared_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                revoked_at TEXT
            );

            CREATE TABLE IF NOT EXISTS rate_cards (
                card_id TEXT PRIMARY KEY,
                is_sample INTEGER NOT NULL,
                content_json TEXT NOT NULL,
                uploaded_by TEXT NOT NULL,
                uploaded_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sales_quotes (
                quote_id TEXT PRIMARY KEY,
                number TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'accepted', 'declined')),
                content_json TEXT NOT NULL,
                edited_by_id TEXT NOT NULL,
                edited_by TEXT NOT NULL,
                approved_by TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_contracts (
                contract_id TEXT PRIMARY KEY,
                number TEXT NOT NULL UNIQUE,
                quote_id TEXT NOT NULL UNIQUE REFERENCES sales_quotes(quote_id),
                status TEXT NOT NULL CHECK (status IN ('awaiting_signature', 'active', 'cancelled')),
                content_json TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                signer_name TEXT,
                signed_on TEXT,
                signature_reference TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_invoices (
                invoice_id TEXT PRIMARY KEY,
                number TEXT NOT NULL UNIQUE,
                contract_id TEXT NOT NULL REFERENCES sales_contracts(contract_id),
                period_no INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'paid', 'void')),
                content_json TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                due_date TEXT NOT NULL,
                approved_by TEXT,
                paid_on TEXT,
                payment_reference TEXT,
                created_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_invoice_period
                ON sales_invoices(contract_id, period_no) WHERE status != 'void';
            CREATE TABLE IF NOT EXISTS sales_outbox (
                outbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
                system TEXT NOT NULL,
                event TEXT NOT NULL,
                target_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS telemetry_clusters (
                cluster_id TEXT PRIMARY KEY,
                facility_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                site_name TEXT NOT NULL,
                name TEXT NOT NULL,
                gpu_label TEXT NOT NULL,
                gpu_count INTEGER NOT NULL,
                public_key TEXT NOT NULL UNIQUE,
                consent_json TEXT,
                is_sample INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                disconnected_at TEXT
            );
            CREATE TABLE IF NOT EXISTS telemetry_readings (
                cluster_id TEXT NOT NULL REFERENCES telemetry_clusters(cluster_id),
                node TEXT NOT NULL,
                at TEXT NOT NULL,
                gpu_count INTEGER NOT NULL,
                gpu_util_pct REAL,
                gpu_temp_c_max REAL,
                power_kw REAL,
                throttled_gpus INTEGER,
                gpu_faults INTEGER,
                nvlink_errors INTEGER,
                ib_links_up INTEGER,
                ib_links_total INTEGER,
                PRIMARY KEY (cluster_id, node, at)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS idx_reading_time ON telemetry_readings(at);
            CREATE TABLE IF NOT EXISTS telemetry_results (
                cluster_id TEXT NOT NULL REFERENCES telemetry_clusters(cluster_id),
                at TEXT NOT NULL,
                nccl_busbw_gbps REAL NOT NULL,
                tokens_per_sec REAL NOT NULL,
                storage_read_gbps REAL NOT NULL,
                PRIMARY KEY (cluster_id, at)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS telemetry_pilots (
                pilot_id TEXT PRIMARY KEY,
                rfq_id TEXT NOT NULL REFERENCES rfq_packs(rfq_id) ON DELETE CASCADE,
                dispatch_id TEXT NOT NULL,
                cluster_id TEXT NOT NULL REFERENCES telemetry_clusters(cluster_id),
                hours INTEGER NOT NULL,
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('running', 'finished', 'failed', 'cancelled')),
                problem TEXT,
                started_by TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_running_pilot
                ON telemetry_pilots(cluster_id) WHERE status = 'running';

            CREATE TABLE IF NOT EXISTS market_sources (
                source_id TEXT PRIMARY KEY,
                is_on INTEGER NOT NULL,
                every_days INTEGER NOT NULL,
                terms_confirmed_by TEXT NOT NULL,
                terms_confirmed_at TEXT NOT NULL,
                next_run_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS market_runs (
                run_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                started_by TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
                problem TEXT,
                source_date TEXT,
                sha256 TEXT,
                report_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_market_runs ON market_runs(source_id, finished_at);
            CREATE TABLE IF NOT EXISTS atlas_versions (
                version_id TEXT PRIMARY KEY,
                number INTEGER NOT NULL UNIQUE,
                based_on TEXT REFERENCES atlas_versions(version_id),
                file_name TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                created_by TEXT NOT NULL,
                report_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS atlas_active (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                version_id TEXT REFERENCES atlas_versions(version_id),
                problem TEXT
            );
            INSERT OR IGNORE INTO atlas_active (id) VALUES (1);
            CREATE TABLE IF NOT EXISTS market_changes (
                change_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES market_runs(run_id),
                source_id TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('prices', 'timeline', 'recheck', 'news')),
                target_id TEXT NOT NULL,
                target_name TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                warnings_json TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('pending', 'approved', 'rejected', 'replaced', 'outdated', 'published')),
                decided_by TEXT,
                version_id TEXT REFERENCES atlas_versions(version_id)
            );
            CREATE INDEX IF NOT EXISTS idx_market_changes ON market_changes(status, source_id);

            CREATE TABLE IF NOT EXISTS audit_log (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                at TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                actor_name TEXT NOT NULL,
                action TEXT NOT NULL,
                target_type TEXT NOT NULL,
                target_id TEXT,
                detail_json TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
                BEGIN SELECT RAISE(ABORT, 'The audit log cannot be changed'); END;
            CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
                BEGIN SELECT RAISE(ABORT, 'The audit log cannot be changed'); END;
            """
        )
        # Databases created before Stage 0 lack the site details captured at dispatch time.
        _add_missing_columns(
            conn,
            "rfq_dispatches",
            {
                "site_name": "TEXT",
                "country": "TEXT",
                "supply_bucket": "TEXT",
                "expires_at": "TEXT",
                "revoked_at": "TEXT",
            },
        )
        _add_missing_columns(
            conn,
            "pilot_benchmarks",
            {
                "source": "TEXT NOT NULL DEFAULT 'typed'",
                "is_sample": "INTEGER NOT NULL DEFAULT 0",
                "pilot_id": "TEXT",
                "hours": "INTEGER",
                "coverage_pct": "INTEGER",
                "test_runs": "INTEGER",
            },
        )
        _add_missing_columns(conn, "partner_submissions", {"submitted_by": "TEXT", "submitted_by_staff": "INTEGER"})

    if seed:
        seed_sample_briefs_if_empty(db_path)


SAMPLE_BRIEFS: list[dict[str, Any]] = [
    {
        "client_name": "Confidential Indian Tier-1 BFSI Bank",
        "is_confidential": True,
        "raw_input_text": (
            "Need 64 NVIDIA B300 GPUs for regulated financial LLM training and low-latency "
            "inference under RBI & MeitY data residency in India within 90 days."
        ),
        "spec": {
            "client_name": "Confidential Indian Tier-1 BFSI Bank",
            "is_confidential": True,
            "workload_type": "pre_training",
            "model_params_b": 70.0,
            "concurrent_users": 25000,
            "precision": "bf16",
            "requested_gpu": "B300",
            "requested_gpu_count": 64,
            "ownership_mode": "rent_cloud",
            "target_region": "India",
            "residency_country": "India",
            "compliance_required": ["RBI", "MeitY", "India_Data_Residency"],
            "timeline_weeks": 13,
            "contract_months": 36,
            "max_budget_usd": None,
            "include_depin": False,
            "include_consumer": False,
        },
    },
    {
        "client_name": "IndicGenAI Multilingual Research Lab",
        "is_confidential": False,
        "raw_input_text": (
            "Pre-train a 70B multilingual model cost-effectively and deploy strict India-resident "
            "real-time inference for 1.5M users over a 36-month contract."
        ),
        "spec": {
            "client_name": "IndicGenAI Multilingual Research Lab",
            "is_confidential": False,
            "workload_type": "hybrid_train_infer",
            "model_params_b": 70.0,
            "concurrent_users": 1500000,
            "precision": "fp8",
            "requested_gpu": "B300",
            "requested_gpu_count": None,
            "ownership_mode": "rent_cloud",
            "target_region": "India",
            "residency_country": "India",
            "compliance_required": ["India_Data_Residency", "MeitY"],
            "timeline_weeks": 16,
            "contract_months": 36,
            "max_budget_usd": None,
            "include_depin": False,
            "include_consumer": False,
        },
    },
    {
        "client_name": "Confidential Industrial Conglomerate",
        "is_confidential": True,
        "raw_input_text": (
            "We want to purchase and own a turnkey 128-GPU GB200 NVL72 liquid-cooled private AI "
            "factory deployed in an energized colocation facility."
        ),
        "spec": {
            "client_name": "Confidential Industrial Conglomerate",
            "is_confidential": True,
            "workload_type": "pre_training",
            "model_params_b": 120.0,
            "concurrent_users": 10000,
            "precision": "bf16",
            "requested_gpu": "GB200",
            "requested_gpu_count": 128,
            "ownership_mode": "build_own",
            "target_region": "Global",
            "residency_country": None,
            "compliance_required": ["ISO27001"],
            "timeline_weeks": 24,
            "contract_months": 36,
            "max_budget_usd": None,
            "include_depin": False,
            "include_consumer": False,
        },
    },
]


def seed_sample_briefs_if_empty(db_path: Path | None = None) -> int:
    """Seed 3 realistic anonymized briefs on first launch only."""
    with get_state_conn(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM client_briefs").fetchone()[0]
        if count > 0:
            return 0

    # Lazy import to avoid circular dependency with engine.py
    from backend.engine import run_match
    from backend.schemas import ClientBriefInput

    inserted = 0
    for idx, sample in enumerate(SAMPLE_BRIEFS):
        spec = ClientBriefInput(**sample["spec"])
        result = run_match(spec)
        brief_id = f"BRF_SEED_{idx + 1:03d}"
        with get_state_conn(db_path) as conn:
            conn.execute(
                """
                INSERT INTO client_briefs (
                    brief_id, client_name, is_confidential, raw_input_text,
                    parsed_spec_json, sizing_output_json, top_matches_json,
                    split_plan_json, estimated_3yr_value_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    brief_id,
                    spec.client_name,
                    1 if spec.is_confidential else 0,
                    sample["raw_input_text"],
                    json.dumps(spec.model_dump()),
                    json.dumps(result.sizing.model_dump()),
                    json.dumps([m.model_dump() for m in result.matches]),
                    json.dumps(result.split_plan.model_dump()) if result.split_plan else None,
                    result.tco_summary.estimated_3yr_deal_value_usd,
                    utc_now_iso(),
                ),
            )
            inserted += 1
    return inserted


def next_rfq_code(conn: sqlite3.Connection) -> str:
    """Generate sequential ESDS-BLIND-2026-NNN anonymized RFQ code."""
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM rfq_packs"
    ).fetchone()
    seq = int(row["c"]) + 1
    year = datetime.now(timezone.utc).year
    candidate = f"ESDS-BLIND-{year}-{seq:03d}"
    while conn.execute(
        "SELECT 1 FROM rfq_packs WHERE anonymized_code = ?", (candidate,)
    ).fetchone():
        seq += 1
        candidate = f"ESDS-BLIND-{year}-{seq:03d}"
    return candidate


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10].upper()}"


NON_MATCHABLE_BUCKETS: frozenset[str] = frozenset(
    {"captive_intel", "depin_marketplace", "consumer_only_cloud"}
)


def _save_live_counter(conn: sqlite3.Connection, value: int) -> None:
    conn.execute(
        """
        INSERT INTO id_counters (name, last_value) VALUES ('live_facility', ?)
        ON CONFLICT(name) DO UPDATE SET last_value = excluded.last_value
        """,
        (value,),
    )


def last_live_sequence(conn: sqlite3.Connection) -> int:
    """Return the highest LIVE_* number ever issued.

    The last issued number lives in `id_counters`, so rolling back an overlay does not
    free its ID. Older databases have no counter row, so every table that can still
    mention a LIVE_* ID is checked as well.
    """
    row = conn.execute(
        "SELECT last_value FROM id_counters WHERE name = 'live_facility'"
    ).fetchone()
    last_seq = int(row["last_value"]) if row else 0
    for table in ("live_facility_overlays", "rfq_dispatches", "partner_submissions"):
        for r in conn.execute(
            f"SELECT DISTINCT facility_id FROM {table} WHERE facility_id LIKE 'LIVE_%'"
        ).fetchall():
            m = re.match(r"^LIVE_(\d+)$", str(r["facility_id"]))
            if m:
                last_seq = max(last_seq, int(m.group(1)))
    return last_seq


def next_live_facility_id(conn: sqlite3.Connection) -> str:
    """Allocate the next LIVE_{seq:03d} facility ID. A number is never issued twice."""
    seq = last_live_sequence(conn) + 1
    _save_live_counter(conn, seq)
    return f"LIVE_{seq:03d}"


def clear_runtime_data(conn: sqlite3.Connection) -> None:
    """Empty every runtime table for a demo reset. The LIVE_* counter and audit log are kept."""
    _save_live_counter(conn, last_live_sequence(conn))
    conn.execute("PRAGMA defer_foreign_keys=ON")  # checked at commit, so table order is free
    for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall():
        if row["name"] not in ("id_counters", "audit_log"):
            conn.execute(f'DELETE FROM "{row["name"]}"')


def make_live_provider_id(provider_name: str, fallback_suffix: str = "") -> str:
    """Generate clean deterministic PRV_LIVE_<SLUG> for brand-new facilities without provider_id."""
    slug = re.sub(r"[^A-Z0-9]+", "_", provider_name.upper()).strip("_")
    slug = slug[:24].strip("_")
    if not slug:
        slug = re.sub(r"[^A-Z0-9]+", "", fallback_suffix.upper())[:10] or "PARTNER"
    return f"PRV_LIVE_{slug}"


def load_overlay_provider_summary(state_conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Summarize active live_facility_overlays per provider_id for /api/providers."""
    rows = state_conn.execute(
        "SELECT provider_id, facility_id, overlay_id, available_gpu_model, available_gpu_count, wholesale_usd_hr FROM live_facility_overlays"
    ).fetchall()
    summary: dict[str, dict[str, Any]] = {}
    for r in rows:
        pid = str(r["provider_id"])
        entry = summary.setdefault(
            pid,
            {
                "live_overlay_count": 0,
                "new_pin_count": 0,
                "live_facility_ids": [],
            },
        )
        entry["live_overlay_count"] += 1
        fid = str(r["facility_id"])
        entry["live_facility_ids"].append(fid)
        if fid.startswith("LIVE_"):
            entry["new_pin_count"] += 1
    return summary


def load_merged_facilities(
    atlas_conn: sqlite3.Connection, state_conn: sqlite3.Connection
) -> list[dict[str, Any]]:
    """Merge approved app_state.db live_facility_overlays onto read-only atlas.db facilities.

    Safeguard #1: For any provider_id present in atlas.db, always preserve canonical
    supply_bucket and is_matchable from atlas.db's providers table.
    """
    base_rows = [
        dict(r)
        for r in atlas_conn.execute(
            """
            SELECT f.*, p.priority_tier, p.has_map_pin
            FROM facilities f
            LEFT JOIN providers p ON f.provider_id = p.provider_id
            ORDER BY f.facility_id
            """
        ).fetchall()
    ]
    prov_map = {
        str(r["provider_id"]): dict(r)
        for r in atlas_conn.execute("SELECT * FROM providers").fetchall()
    }
    overlay_rows = [
        dict(r)
        for r in state_conn.execute(
            """
            SELECT o.*, s.submission_type
            FROM live_facility_overlays o
            LEFT JOIN partner_submissions s ON o.submission_id = s.submission_id
            ORDER BY o.facility_id
            """
        ).fetchall()
    ]
    overlay_by_fid = {str(o["facility_id"]): o for o in overlay_rows}
    seen_fids: set[str] = set()
    merged: list[dict[str, Any]] = []

    def _attach_overlay_fields(target: dict[str, Any], ov: dict[str, Any]) -> None:
        target["has_live_overlay"] = True
        target["provenance_badge"] = ov.get("provenance_badge") or "Partner-Verified Live"
        target["live_overlay_id"] = ov.get("overlay_id")
        target["live_submission_id"] = ov.get("submission_id")
        target["live_available_gpu_model"] = ov.get("available_gpu_model")
        target["live_available_gpu_count"] = ov.get("available_gpu_count")
        target["live_wholesale_usd_hr"] = ov.get("wholesale_usd_hr")
        target["live_commitment_offered"] = ov.get("commitment_offered")
        target["live_handover_weeks"] = ov.get("handover_weeks")
        target["live_interconnect_confirmed"] = ov.get("interconnect_confirmed")
        target["live_energized_mw_live"] = ov.get("energized_mw_live")
        target["live_cooling_type"] = ov.get("cooling_type")
        target["live_compliance_notes"] = ov.get("compliance_notes")
        target["live_evidence_url"] = ov.get("evidence_url")
        target["live_approved_at"] = ov.get("approved_at")
        target["live_overlay"] = ov

    for row in base_rows:
        fid = str(row["facility_id"])
        seen_fids.add(fid)
        ov = overlay_by_fid.get(fid)
        if ov is not None:
            _attach_overlay_fields(row, ov)
            # Override energized_mw ONLY when overlay provides explicit live MW
            if ov.get("energized_mw_live") is not None:
                row["energized_mw"] = float(ov["energized_mw_live"])
            # Preserve base lat/lng for claim_existing_pin
            if ov.get("submission_type") and ov.get("submission_type") != "claim_existing_pin":
                row["lat"] = float(ov["lat"])
                row["lng"] = float(ov["lng"])
        else:
            row["has_live_overlay"] = False
            row["provenance_badge"] = None
            row["live_overlay"] = None
        merged.append(row)

    # Append new LIVE_* pins (graduated unmapped providers or brand-new facilities)
    for ov in overlay_rows:
        fid = str(ov["facility_id"])
        if fid in seen_fids:
            continue
        pid = str(ov["provider_id"])
        prov = prov_map.get(pid)
        if prov is not None:
            # Safeguard #1: Always preserve canonical bucket & matchability from atlas.db
            canon_bucket = str(prov["supply_bucket"])
            canon_matchable = int(prov["is_matchable"] or 0)
            priority_tier = prov.get("priority_tier")
            clean_cnt = int(prov.get("clean_offering_count") or 0)
            min_clean = prov.get("min_clean_usd_hr")
            min_h100 = prov.get("min_h100_usd_hr")
            min_bw = prov.get("min_blackwell_usd_hr")
            has_bw = int(prov.get("has_blackwell") or 0)
            has_ib = int(prov.get("has_infiniband_listed") or 0)
            prov_name = str(prov.get("provider_name") or ov["provider_name"])
        else:
            canon_bucket = str(ov.get("supply_bucket") or "neocloud")
            canon_matchable = 0 if canon_bucket in NON_MATCHABLE_BUCKETS else 1
            priority_tier = 2 if canon_matchable == 1 else 3
            # A partner's wholesale rate is not a clean public price, so it never fills these.
            clean_cnt = 0
            min_clean = None
            min_h100 = None
            min_bw = None
            has_bw = (
                1
                if any(
                    tok in str(ov.get("available_gpu_model") or "").upper()
                    for tok in ("B200", "B300", "GB200", "GB300", "BLACKWELL")
                )
                else 0
            )
            has_ib = (
                1
                if "infiniband" in str(ov.get("interconnect_confirmed") or "").lower()
                else 0
            )
            prov_name = str(ov["provider_name"])

        new_fac: dict[str, Any] = {
            "facility_id": fid,
            "provider_id": pid,
            "provider_name": prov_name,
            "site_name": ov["site_name"],
            "supply_bucket": canon_bucket,
            "is_matchable": canon_matchable,
            "owner_confidence": "partner_verified",
            "tenant_users": None,
            "country": ov["country"],
            "city_or_region": ov["city_or_region"],
            "address": None,
            "lat": float(ov["lat"]),
            "lng": float(ov["lng"]),
            "coord_precision": ov.get("coord_precision") or "partner_verified",
            "energized_mw": float(ov["energized_mw_live"]) if ov.get("energized_mw_live") is not None else None,
            "peak_planned_mw": float(ov["energized_mw_live"]) if ov.get("energized_mw_live") is not None else None,
            "current_h100e": None,
            "projected_h100e": None,
            "current_capex_usd_b": None,
            "next_expansion_date": None,
            "cooling_info": ov.get("cooling_type"),
            "gpu_models": ov.get("available_gpu_model"),
            "fabric_and_storage": ov.get("interconnect_confirmed"),
            "status": "Partner-Verified Live",
            "pricing_model": "Partner-Verified Wholesale / RFQ",
            "compliance_tags": ov.get("compliance_notes"),
            "official_url": ov.get("evidence_url") or (prov.get("primary_url") if prov else None),
            "data_source": "Partner-Verified Live Overlay (app_state.db)",
            "verified_date": str(ov.get("approved_at") or "")[:10] or None,
            "clean_offering_count": clean_cnt,
            "min_clean_usd_hr": min_clean,
            "min_h100_usd_hr": min_h100,
            "min_blackwell_usd_hr": min_bw,
            "has_blackwell": has_bw,
            "has_infiniband_listed": has_ib,
            "priority_tier": priority_tier,
            "has_map_pin": 1,
        }
        _attach_overlay_fields(new_fac, ov)
        merged.append(new_fac)

    merged.sort(key=lambda r: str(r.get("facility_id") or ""))
    return merged
