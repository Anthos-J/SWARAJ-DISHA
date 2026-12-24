-- Written for SQLite. backend/migrate.py changes the column types for PostgreSQL.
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
    expires_at TEXT,
    revoked_at TEXT,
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
    source TEXT NOT NULL DEFAULT 'typed',
    is_sample INTEGER NOT NULL DEFAULT 0,
    pilot_id TEXT,
    hours INTEGER,
    coverage_pct INTEGER,
    test_runs INTEGER,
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
    reviewed_at TEXT,
    submitted_by TEXT,
    submitted_by_staff INTEGER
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
INSERT INTO atlas_active (id) VALUES (1) ON CONFLICT DO NOTHING;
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
