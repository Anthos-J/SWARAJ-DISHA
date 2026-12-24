# AGENTS.md — SWARAJ DISHA · Global AI Factory Atlas (ESDS Software Solution)

Persistent workspace rules, commands, and architecture boundaries for coding agents (Antigravity, Claude Opus 5.5, etc.).

## 1. Mission & Storage Boundary (STRICT)
- Workspace root: `d:\AI_Factories\` (repo root: `AI_Factories/`).
- **STRICTLY READ-ONLY (`data/`):** Never overwrite, delete, migrate, or write runtime state into `data/processed/atlas.db` or `data/processed/map_pins.geojson`.
  - Published data versions are new files in `backend/atlas_versions/`. Read data only through `get_atlas_conn()`, which opens the version in use.
  - Always open `atlas.db` in SQLite read-only URI mode using:
    `Path(db_path).resolve().as_uri() + "?mode=ro"` (`uri=True`).
- **Read-Write Runtime Database (`backend/app_state.db`, or PostgreSQL when `DATABASE_URL` is set):** All user-created client briefs, blind RFQs, vendor quotes, and pilot benchmarks live here. Auto-initialized on FastAPI startup with WAL mode and foreign keys enabled.

## 2. Exact Verified Commands (Windows PowerShell 5.1)
Python `3.12.10` + `uv` are on `PATH`. Node `v24.24.0` / `npm 11.21.3` are installed via `fnm` (add to session `PATH` if `node` is not found):

```powershell
# Add fnm Node v24 to PATH (when not already loaded by shell)
$env:PATH = "$env:APPDATA\fnm\node-versions\v24.24.0\installation;$env:PATH"

# Backend virtual environment & dependencies
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.lock

# Run automated backend tests (must stay 100% passing)
.\.venv\Scripts\python.exe -m pytest -v

# Start Backend API (port 8000; fallback to 8010 if Docker Desktop occupies 8000)
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
# Fallback when port 8000 is occupied:
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8010

# Install & build Frontend
cd frontend
npm.cmd ci
npm.cmd run build
npm.cmd test

# Start Frontend dev server (port 5173; pass VITE_API_URL when using backend port 8010)
npm.cmd run dev -- --port 5173
# Example wired to fallback backend port 8010:
$env:VITE_API_URL = "http://127.0.0.1:8010"; npm.cmd run dev -- --port 5173 --host 127.0.0.1
```

## 3. Non-Negotiable Data & Business Guardrails
1. **Matchability isolation:** Never recommend `is_matchable = 0` (`captive_intel`, `depin_marketplace`, `consumer_only_cloud`) in default matchmaking. **NEVER** recommend `captive_intel` under any flag or toggle.
2. **Pricing hygiene:** Always query `compute_offerings WHERE is_outlier_flagged = 0` for TCO, min/median prices, rankings, and exports. Flagged rows (68 total) appear ONLY in the Market Data review and the Facility Dossier collapsible warning table with `flag_reason`.
3. **Interconnect rule:** `interconnect = 'unverified_confirm_rfq'` (1,012 rows) must NEVER be treated as "No InfiniBand" or disqualify a provider. Always display `"Confirm via RFQ"` and include it in generated Blind RFQ checklists.
4. **Coordinate honesty:** Always display `coord_precision` in the Facility Dossier (`city_county_verified`, `exact_city`, `amcompute_region_centroid`, `metro_hub`, `capital_country_level`, `hq_verified`). Do NOT fabricate coordinates for the 91 unmapped providers (`has_map_pin = 0`).
5. **Overlapping metro coordinates:** 8 exact `(lat, lng)` coordinates host 2–3 distinct facilities each (`Mumbai`, `Noida`, `Sydney`, `India centroid`, `New York`, `Vienna`, `Frankfurt`, `Amsterdam`). Map click handlers must use `map.queryRenderedFeatures` multi-pin popovers so every site is reachable.
6. **No fabricated nulls:** When `energized_mw`, `peak_planned_mw`, or pricing is `NULL`, display `"Undisclosed"` / `"Undisclosed / Tier III Operational"` or `"Enterprise Quote"` cleanly — never `0 MW` or `$0.00`.
7. **ESDS Display HQ Override (read-only safe):** In `atlas.db`, `PRV_ESDS.hq_country` is derived from `ESDS_001` (`Australia`). Without mutating `atlas.db`, the API display layer presents `PRV_ESDS` HQ as `Nashik, India (7 India DCs + Sydney AI Factory)`.
8. **Superchip Physics Aliasing:** `GB200`, `GB300`, `GH200`, `H100 PCIe / NVL`, and `A100 40GB` lack direct rows in `chip_specs.amcompute_gpu_label`. `engine.py` explicitly maps them via `CHIP_PHYSICS_ALIASES` and reports the alias note in `sizing_output`.
9. **TCO Commitment Priority Chain:** `reserved_3yr_plus → reserved_2yr → reserved_1yr → reserved_short → reserved_unspecified → on_demand`.
10. **FastAPI Route Ordering:** In `backend/routers/deal_routes.py`, register `/api/rfq/list` and `/api/rfq/token/{token}` **before** `/api/rfq/{rfq_id}`.
11. **Mandatory Footer Attribution:** Always display `Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS` sourced from `/api/attribution`.
12. **One evaluation path:** Score and price a site only through `engine.evaluate_facility` / `rank_candidates` / `evaluate_shortlist`. Never re-implement scoring, pricing or TCO in the exporter or the frontend.
13. **Partner wholesale is internal:** Never put it in `/api/map`, provider prices, client-mode screens, or BoQ sheets 1–3. Use `engine.to_client_view`. The dossier returns it only with `?include_wholesale=true` (Brokerage Desk). This is a display rule, not access control, for staff: Presales and Ops Admin may both see it. Partners and clients cannot reach those routes at all.
14. **Supplier responses:** `/api/rfq/token/*` returns only `SUPPLIER_SPEC_FIELDS` and the supplier's own quote. Never a benchmark, verdict or `internal_notes`. The claim form gets a verdict only (`/api/partners/price-check`).
15. **Confidential briefs never go to an external LLM.**
16. **Excel text:** Write external text with `exporter._put`; only this module's own formulas use `_put_formula`.
17. **Live overlays are per GPU model:** price, stock and fabric apply only when the live GPU fits the brief; spot and indicative rates never drive committed TCO. `LIVE_*` IDs are never reused.
18. **Partner names in client files:** Name partners only through `client_labels.PartnerLabels`. Client Excel and PDF show "Partner A — neocloud, Mumbai" unless `reveal_partner_names` is set or the internal margin is included. ESDS is always named.
19. **Sovereignty claims:** Cite only `backend/reference/regulations.json`, and never an entry marked superseded. Leave `approver` as `null` until a named person at ESDS approves it. Tags are listed claims, not verified certificates; partner notes earn half credit at most. An unknown owner shows "Undisclosed".
20. **Latency is an estimate:** always label it "est." or "Estimated fibre RTT, not measured". Rings use one neutral ink colour with dash patterns; green stays reserved for ESDS. Rings are drawn below pins, and their layer IDs belong in `OUR_LAYER_IDS`.
21. **Outbound link checks:** fetch external links only through `freshness.probe_url`. Never accept a URL from the caller, relax the address rules, or connect to a hostname instead of the checked address. The watcher never edits prices or dates.
22. **Dependencies:** install from `backend/requirements.lock`. After editing `requirements.txt`, rebuild the lock with the command in `README.md` and commit both.
23. **Input limits and errors:** new request fields need a length or range limit (`IdText`, `ShortText`, `ComplianceList` in `schemas.py`). Never return exception text or file paths to the caller.
24. **Attribution text** comes from `config.ATTRIBUTION` (backend) and `ATTRIBUTION` in `formatters.js` (frontend). Every Excel sheet ends with `_write_footer`.
25. **Frontend patterns:** dialogs use `components/Dialog.jsx`. Each view is lazy-loaded inside an `ErrorBoundary`. Requests that a user can repeat quickly must ignore older answers. Failed loads show `LoadError` with Try again. Never import the map or chart library into `VendorQuotePage` or `PartnerClaimPage`.
26. **Demo reset:** `scripts/demo_reset.py` works only on `backend/app_state.db`, asks first and backs up. It keeps the `LIVE_*` counter. Never add a path option or a skip-confirmation flag.
27. **Every route has roles:** add each new route to `POLICY` in `backend/access.py`; a route that is not listed is refused. The role matrix in `test_phase3a.py` must cover it. Hiding a button is not access control.
28. **Audit log:** record approvals, exports, sharing and access changes with `audit.record` in the same transaction. The log is append-only. Never put prices, client names or tokens in it.
29. **Partner scope:** partners act only for the `provider_id` an Ops Admin linked to them. Take it from the signed-in user, never from the request.
30. **Client files:** clients get only stored copies from `/api/client-documents`, always without margin or partner names.
31. **Supplier links** expire, can be withdrawn, and are checked on every request. Never extend an old token; renewing makes a new one.
32. **ESDS rate card:** prices come only from `rate_card.load_active()`: the newest upload, or the made-up samples. Every surface and file that shows a price with `is_sample` must say SAMPLE; files shared with a client leave samples out (`hide_sample_prices`). The card covers ESDS sites in India and exact GPU matches only, and never changes fit scores, ranking, market medians or the pricing model. It is not a partner wholesale rate. A card marked REAL may not contain any sample row.
33. **Sales and billing:** all sums and steps live in `backend/sales.py`, in whole paise or cents. Never recalculate them in a route, a PDF or the frontend. `sales.rate_card_price` is the only link to the rate card, and typed prices must keep working without it. The server sets rate-card prices, never the caller. Contracts and invoices use the copy saved with the quote.
34. **Invoices are drafts:** every one says "DRAFT. NOT A TAX INVOICE." Never create a tax invoice number, a GSTIN for ESDS or an electronic signature. Seller details come only from `reference/seller_profile.json`. `sales_outbox` records what would be sent; nothing is sent until ESDS names its software. Share a quote with a client only when it is approved and has no sample prices.
35. **GPU readings are signed:** `/api/telemetry/reports` is public, so `telemetry.receive_report` must check the signature on the exact bytes before reading them. The site always comes from the cluster's record, never from the report. Every refusal gives the same answer. Store public keys only. `SIGNATURE_PREFIX` must match in `telemetry.py` and `scripts/gpu_agent.py`.
36. **Honest health:** a missing value is "Not reported", never zero or a pass. Judge only by what machines report; never invent limits. Sample clusters are ESDS sites only, always marked SAMPLE, and hidden for good once a real cluster connects. A sample result never replaces a typed one. Readings never affect scores, ranking or prices. Partner clusters need recorded consent, and disconnecting deletes their readings.
37. **Market data goes through `market_data.py`:** collect → a person approves → publish. Nothing collected reaches users before that. Never write to a published file or to `data/`; publishing makes a new file, checks it with `check_version`, retrains the pricing model and refuses a score under `MIN_CV_R2`. Collected data never changes `supply_bucket`, `is_matchable`, coordinates or any site detail except power figures and check dates. Unknown companies and sites are reported, never added.
38. **Market sources are fixed** in `reference/market_sources.json`: official downloads or feeds with a known licence. Never scrape a page, never accept an address from a caller, and download only through `freshness.download`. A source stays off until an Ops Admin confirms its terms. Keep the credit line's date true.
39. **No fixed counts:** row counts (1,021 prices, 68 flagged) belong to the original data only. Screens, files and code must count the version in use.
40. **Two databases, one code:** open runtime data only with `get_state_conn()`. Write SQL that both SQLite and PostgreSQL accept: `?` placeholders, `ON CONFLICT` instead of `INSERT OR ...`, and no `PRAGMA`, `json_*` or `total_changes`. Catch `sqlite3` errors; `pg.py` raises the same ones. Never open a second connection to write while one is writing. Run the tests on both.
41. **Schema changes** are new numbered files in `backend/migrations/`. Never edit a released one, and never create or change tables anywhere else.
42. **Saved atlas answers:** `AtlasConnection` keeps query results per file, because published files never change. Without it, many simultaneous readers block each other for seconds. Read atlas data only through `get_atlas_conn()`.
43. **Production settings:** `config.check_production()` must keep refusing demo sign-in on a public address, SQLite and plain HTTP. Secrets come from files (`NAME_FILE`), never from `.env`, the images or the log.
44. **Request limits** are in `limits.py`. Add a new route that is slow or calls another service to `SLOW`, and one that takes a private link to `LINKS`. Trust the caller's address only as the web server passes it on.
45. **Logs and errors:** log route patterns, never real paths, names or request bodies. An unexpected error returns only a reference.
46. **Strict page rules:** the Content Security Policy in `deploy/Caddyfile` allows no inline scripts. Put scripts in files, and add a new outside address there only when a feature needs it.
47. **Backups:** a backup counts only after its restore test passed. A restore never deletes the replaced database.

## 4. Module Boundaries (Phase 1 + Phase 2A–2E + Phase 3A + Rate card + Phase 3D + Phase 3E + Phase 3C + Phase 3B)
- `backend/auth.py`: sign-in settings, OpenID Connect, server-side sessions and `Principal`. `backend/access.py`: role policy for every route. `backend/audit.py`: audit log. Routes: `auth_routes.py`, `client_routes.py`.
- `frontend/src/state/AuthContext.jsx`: `RequireSignIn` and `useAuth`. `HomePage.jsx` opens the atlas for staff and a small portal for partners and clients, who must never download the atlas code.
- `backend/config.py`: loads `.env` and provides `get_fx_rate()`. `backend/db.py` imports it first; keep it that way.
- `backend/db.py`: RO `atlas.db` URI helper + connections to the runtime database, idempotent 3-brief seed, `next_live_facility_id`, `make_live_provider_id`, and centralized read-time merge `load_merged_facilities(atlas_conn, state_conn)` (always preserving canonical `supply_bucket` and `is_matchable` from `atlas.db`).
- `backend/schemas.py`: Strict Pydantic v2 request/response models incl. `QuoteEvaluation`, `PricingModelStats`, `BrokerageSimulationRequest`/`Result`, `PartnerSubmissionCreate`, `PartnerReviewRequest`.
- `backend/pricing_ml.py`: Deterministic in-memory Ridge-on-`log1p` Fair-Market Quote ML evaluator trained from exact **1,021** clean `atlas.db` rows (`is_outlier_flagged = 0`), strict `amcompute_gpu_label` physics join (**327** median-imputed rows), 5-fold CV stats (`R² ≈ 0.776`), and `normalize_commitment_tier`.
- `backend/engine.py`: 100% deterministic workload compiler, hard filter gate, 5-dim Fit Score, ESDS Native elevation (<= 10.0 pt gap), Partner-Verified Live overlay boosts (`+10` trust, readiness/interconnect/live rate), Hybrid 2-region split detector + GeoJSON arc, 3-year Rent vs Turnkey Build TCO, and `compute_brokerage_margin(req)` (single source of truth for margin-over-revenue GM% & SWARAJ attach stack).
- `backend/rfp_parser.py`: `pypdf` extraction + optional Gemini/Groq LLM extraction + guaranteed deterministic regex/keyword fallback.
- `backend/exporter.py`: `openpyxl` styled Commercial BoQ generator (`3` client-safe sheets by default; optional `4th` internal tab `ESDS Brokerage Margin` with live Excel formulas when `brokerage_scenario` is supplied).
- `backend/sovereignty.py`: six-pillar scorecard (`build_scorecard`), reading sites through `load_merged_facilities`. Overall cannot be Pass unless residency is Pass, nor when operations is a Gap.
- `backend/rate_card.py`: the active ESDS card (table `rate_cards`), terms of 1, 3 and 5 years, samples in `reference/sample_rate_card.json`. `backend/rate_card_excel.py`: the Excel template and its checked upload. `engine.estimate_from_rate_card` prices a need. Routes: `rate_card_routes.py`. Screens: `RateCard.jsx`, `RateCardUpload.jsx`, `SampleTag.jsx`.
- `backend/sales.py`: quotes, contracts, GST, draft invoices and the outbox (tables `sales_*`). `backend/sales_pdf.py`: their PDFs. Routes: `sales_routes.py`. Screens: `SalesBilling.jsx`, `QuoteEditor.jsx`.
- `backend/telemetry.py`: signed readings, health rules, sample clusters and pilots (tables `telemetry_*`; results go to `pilot_benchmarks`). Routes: `telemetry_routes.py`. Agent: `scripts/gpu_agent.py`, one file that must not import `backend`. Screens: `GpuHealth.jsx`, `PilotResults.jsx`.
- `backend/market_data.py`: collectors, waiting list, versions, schedule (tables `market_*`, `atlas_versions`, `atlas_active`). Routes: `market_routes.py`. Screen: `MarketData.jsx`, a tab in Partner Ops. `pricing_ml.get_pricing_evaluator()` keeps one model per version.
- `backend/pg.py`: PostgreSQL behind the `sqlite3` interface, with one writer at a time. `backend/migrate.py` and `backend/migrations/`: numbered schema changes. `backend/limits.py`: request limits. `backend/monitoring.py`: request log, error references and System Status (`GET /api/ops/status`, `SystemStatus.jsx`).
- `deploy/`: the install package (web server, app, PostgreSQL, backup). Start with `deploy/README.md`. Files there must keep LF line endings.
- `backend/reference/`: `market_sources.json`, `regulations.json`, `operator_jurisdictions.json`, `compliance_tags.json`. Every new matchable tag needs a dictionary entry.
- `backend/freshness.py`: age report and source link checker. Results are logged in `freshness_audit_logs`.
- `frontend/src/utils/geo.js`: hubs, distance, latency estimate and all map circle geometry, tested by `geo.test.js`.
- `backend/pdf_exporter.py`: `reportlab` proposal PDF, 3 client pages plus an optional stamped margin page. Fonts are in `backend/assets/fonts/`.
- `backend/routers/`: `ops_routes.py` (`GET /api/ops/freshness`, `POST /api/ops/freshness/probe`), `sovereignty_routes.py` (`POST /api/sovereignty/scorecard`), `map_routes.py`, `match_routes.py` (incl. `POST /api/compare/evaluate`), `deal_routes.py` (`/api/brokerage/defaults`, `/api/rfq/{id}/close`, `/api/pricing/evaluate-quote`, `/api/pricing/model-stats`, `/api/brokerage/simulate`, `/api/rfq/*`, `/api/benchmarks`, `/api/export/boq`, `/api/export/proposal-pdf`), `partner_routes.py` (`/api/partners/submissions`, `/api/partners/overlays`, approve/reject/delete with `400`/`409`/`422` guards & complete upsert on repeat claims), `analytics_routes.py`.
- `frontend/src/`: React 18 + Vite + Tailwind CSS v3 + MapLibre GL JS (**CARTO Positron Light** default + **CARTO Dark Matter** toggle, uniform normal-sized solid pins with ESDS sole green) + Recharts + Lucide icons. Default **Crisp Light** (`#F8FAFC`/`#FFFFFF`/`#E2E8F0`/`#0F172A`) + 1-click **Dark** Onyx & Champagne (`#0C0B0A`/`#161412`/`#D6B472`).
- **Sign-in honesty:** `AUTH_MODE=demo` has no sign-in and shows the `Internal Demo Mode (ESDS Ops Review)` label; `AUTH_MODE=oidc` uses a real provider and never shows it. No fake login screens and no password fields. `tests/fake_idp.py` is for tests only; never import it from `backend/`.
- `tests/`: `test_data_guardrails.py`, `test_engine.py`, `test_api.py`, `test_phase2.py`, `test_stage0.py`, `test_phase2c.py`, `test_phase2d.py`, `test_phase2e.py`, `test_phase3a.py`, `test_rate_card.py`, `test_phase3d.py`, `test_phase3e.py`, `test_phase3c.py`, `test_phase3b.py`. `conftest.py` gives every test its own temporary state DB, on PostgreSQL when `TEST_DATABASE_URL` is set.
- `scripts/demo_reset.py`, `DEMO_SCRIPT.md`: demo reset and click path. `.github/workflows/ci.yml`: backend tests on both databases, frontend tests and build, and a trial of the install package with a restore.
- **Active Local Ports:** Backend runs on `http://127.0.0.1:8010` (fallback because Docker Desktop occupies `8000`). Frontend runs on `http://127.0.0.1:5173` with `VITE_API_URL=http://127.0.0.1:8010`.

## 5. CORS & SPA Routing
- Backend CORS allows `http://localhost:5173` and `http://127.0.0.1:5173` (plus `CORS_ORIGINS` env override).
- `frontend/vite.config.js` configures `worker: { format: 'es' }` for MapLibre GL JS and SPA fallback for direct refreshes on `/vendor-quote/:token` and `/partner-claim`.
