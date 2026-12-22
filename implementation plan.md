# Phase 2 Implementation Plan — ESDS Brokerage Deal Desk, Fair-Market Quote ML & Live Partner Overlay

Grounded in full inspection of `AGENTS.md`, `ANTIGRAVITY_START_HERE.md`, `data/processed/atlas.db` (read-only), all `backend/` modules, and the existing `frontend/src/` components.

> [!IMPORTANT]
> **Read-only boundary preserved:** Nothing inside `data/` (`atlas.db`, `map_pins.geojson`) will be mutated. All Phase 2 tables (`partner_submissions`, `live_facility_overlays`) live exclusively in `backend/app_state.db` and merge onto `atlas.db` at query time via a single shared helper. `atlas.db` continues opening with `Path(db_path).resolve().as_uri() + "?mode=ro"` (`uri=True`).

---

## 1. Grounded Codebase & Data Audit

| Item | Verified Current State | Impact on Phase 2 |
|---|---|---|
| Clean offerings (`is_outlier_flagged = 0`) | **1,021** rows (68 flagged excluded) | Exact ML training set; matches spec |
| Rows lacking direct `chip_specs` after alias map | **327** rows | Imputed via dynamic DataFrame medians stored on evaluator |
| Exact benchmark sample counts / medians | `B300 reserved_3yr_plus`: n=14, med=`$5.05`; `GB200 reserved_3yr_plus`: n=1; `MI355X reserved_1yr`: n=1; `H100 SXM reserved_1yr`: n=10, med=`$2.465` | Matches test vectors verbatim |
| Unmapped providers (`has_map_pin = 0`) | **91** total (**72** matchable), e.g., `PRV_VERDA` (45 clean rows) | Decrements dynamically when `LIVE_*` overlays are approved |
| ML Python deps in `.venv` | `scikit-learn`, `numpy`, `pandas` **not installed** | Add to `backend/requirements.txt` and install via `uv pip install` |
| Shared physics alias map | `CHIP_PHYSICS_ALIASES` already exists in [engine.py](file:///d:/AI_Factories/backend/engine.py#L96-L138) | Reuse cleanly (exact `amcompute_gpu_label` map for ML join) |
| Direct `atlas.db` facility reads | Used in `engine.py`, `map_routes.py`, `deal_routes.py`, `exporter.py`, `analytics_routes.py` | Switch all 5 to `load_merged_facilities()` so `LIVE_*` pins work end-to-end (incl. Blind RFQs & BoQ exports) |
| Active servers | Backend `127.0.0.1:8010` (`task-185`, no `--reload`); Frontend `127.0.0.1:5173` (`task-396`); Docker owns port `8000` | Restart `task-185` after backend edits |
| `VendorQuotePage.jsx` commitment labels | Submits `'3-Year Reserved'`, `'2-Year Reserved'`, `'1-Year Reserved'`, `'On-Demand / Flexible'` | Map cleanly to the 8 normalized `commitment_tier` keys (default `'reserved_3yr_plus'`) |
| Auth scope | No enterprise OAuth/OIDC in repo | Label `Partner Ops` approvals `Internal Demo Mode (ESDS Ops Review)` honestly — no fake login screen |
| `AGENTS.md` §4 | Still mentions Phase 1 Dark/OpenFreeMap wording | Update to reflect Light default + Dark toggle + CARTO + Phase 2 modules/routes |

---

## 2. Exact File Plan

### Files to Create (5)
1. [pricing_ml.py](file:///d:/AI_Factories/backend/pricing_ml.py) — Local deterministic in-memory Ridge evaluator (`scikit-learn` pipeline):
   - Queries exact **1,021** clean rows (`o.is_outlier_flagged = 0`) joined with `providers.supply_bucket` and `chip_specs` via explicit superchip alias map (`GB300->B300`, `GB200->B200`, `GH200->H200`, `H100 PCIe / NVL->H100 SXM`, `A100 40GB->A100 80GB`).
   - Computes and stores dynamic numeric medians for missing physics (`327` rows).
   - Pipeline: `OneHotEncoder(handle_unknown="ignore")` on `["gpu_label", "commitment_tier", "interconnect", "supply_bucket"]`, `StandardScaler()` on `["tdp_watts", "memory_gb", "h100_equivalent", "approx_chip_cost_usd", "is_from_price"]`, `Ridge(alpha=1.0)`, target `np.log1p(usd_per_gpu_hour)`, inverse `np.maximum(0.05, np.expm1(pred_log))`.
   - 5-Fold `KFold(n_splits=5, shuffle=True, random_state=42)` via `cross_val_predict` computed once at fit time (`cv_r2`, `cv_mae_usd_hr`, `cv_mape_pct`, `training_rows=1021`).
   - `normalize_commitment_tier(raw)` mapping free-text RFQ commitments into the 8 canonical tiers.
   - `evaluate_quote(...)` implementing exact hybrid rule: `sample_count >= 5` → `emp_median` (`"empirical_plus_ml"`), else `ml_predicted_usd_hr` (`"ml_ridge_estimate"`). Unrounded `raw_delta_pct` thresholds: `<= -10.0` (`"Strong Deal"`), `-10.0 < d <= 15.0` (`"Fair Market"`), `> 15.0` (`"Above Market"`). Lazy singleton cache warmed on FastAPI startup (<1s).
2. [partner_routes.py](file:///d:/AI_Factories/backend/routers/partner_routes.py) — Module 2B endpoints (all static routes registered **before** `/{id}`):
   - `POST /api/partners/submissions` — Validates `claim_existing_pin` (valid `facility_id`, auto-fills base geo/provider fields if omitted), `map_unmapped_provider` (valid `provider_id` + required `lat`/`lng`), and `new_facility` (required name/site/country/city/`lat`/`lng`). Rejects `captive_intel` with `400 Bad Request`; enforces `http://` or `https://` on `evidence_url`; attaches `fair_price_eval` when priced.
   - `GET /api/partners/submissions` — Filter by `?status=`, newest-first, enriched with `fair_price_eval` and `existing_snapshot` (from `atlas.db` for side-by-side admin diff).
   - `GET /api/partners/overlays` — Lists active `live_facility_overlays`.
   - `POST /api/partners/submissions/{submission_id}/approve` — Atomic SQLite txn; `409 Conflict` on non-pending rows; defensive `captive_intel` reject; reuses `facility_id` for `claim_existing_pin`, else allocates next unused `LIVE_{seq:03d}`; upserts `live_facility_overlays` (`provenance_badge='Partner-Verified Live'`).
   - `POST /api/partners/submissions/{submission_id}/reject` — Marks pending row `rejected` with optional `reviewer_notes`.
   - `DELETE /api/partners/overlays/{overlay_id}` — Clean rollback removing overlay without mutating `atlas.db`.
3. [PartnerClaimPage.jsx](file:///d:/AI_Factories/frontend/src/components/PartnerClaimPage.jsx) — Standalone `/partner-claim` onboarding portal (supports `?facility_id=` and `?provider_id=` pre-fill):
   - All 3 submission types (`Claim Existing Facility`, `Attach Coords to Unmapped Cloud`, `Register New AI Factory`).
   - `300ms` debounced live `POST /api/pricing/evaluate-quote` benchmark card as `wholesale_usd_hr` changes.
   - Confirmation receipt showing `submission_id` and ESDS Ops review message.
4. [PartnerAdminQueue.jsx](file:///d:/AI_Factories/frontend/src/components/PartnerAdminQueue.jsx) — **`Partner Ops`** tab UI:
   - Subtitle: `Internal Demo Mode (ESDS Ops Review) · Live capacity overlays never mutate base atlas.db`.
   - 3 sub-tabs:
     1. **Pending Review** — Diff card vs. `atlas.db` snapshot, Fair-Market verdict badge, evidence link, reviewer note input, **Approve & Go Live** / **Reject** (refreshes map + pending pill + directory counts).
     2. **Active Live Overlays** — Table with **Jump to Map** (`flyTo` pin on War Room) and **Remove Overlay**.
     3. **Unmapped Cloud Queue** — Searchable remaining unmapped matchable clouds (72 initial / 91 total, live-updated) with **Attach City & Promote** modal (explicit user-selectable city presets only — never auto-populating fake coordinates).
5. [test_phase2.py](file:///d:/AI_Factories/tests/test_phase2.py) — Dedicated automated tests covering ML training/CV/ground-truth vectors, Brokerage Margin worked vector, 3-vs-4 sheet `.xlsx` export, partner submission validation (`400`/`422`/`409`), `IND_003` claim+approve+double-approve, `PRV_VERDA` graduation (`91 -> 90` unmapped, `LIVE_001` inheriting 45 offerings, rollback), engine boosts, and `atlas.db` SHA-256 immutability check.

### Files to Modify (19)

**Backend:**
- [requirements.txt](file:///d:/AI_Factories/backend/requirements.txt) — Add `scikit-learn>=1.5.0,<2.0.0`, `numpy>=1.26.0,<3.0.0`, `pandas>=2.2.0,<3.0.0`.
- [db.py](file:///d:/AI_Factories/backend/db.py) — Add idempotent `partner_submissions` + `live_facility_overlays` tables & indexes (`idx_ps_status`, `idx_ps_provider`, `idx_lfo_provider`); add `next_live_facility_id(state_conn)` and central read-time helper `load_merged_facilities(atlas_conn, state_conn)` + `load_overlay_provider_summary(state_conn)`.
- [schemas.py](file:///d:/AI_Factories/backend/schemas.py) — Add `QuoteEvaluationRequest`, `QuoteEvaluation`, `PricingModelStats`, `BrokerageSimulationRequest`, `BrokerageLineItem`, `BrokerageSimulationResult`, `PartnerSubmissionCreate`, `PartnerReviewRequest`; extend `BOQExportRequest` (`brokerage_scenario`, `brokerage_items`), `PricingOption` (`price_source`), and `FacilityMatch` (`has_live_overlay`, `provenance_badge`, `live_overlay`).
- [engine.py](file:///d:/AI_Factories/backend/engine.py) —
  - Switch `load_match_facilities()` to `load_merged_facilities()`.
  - For `has_live_overlay=True`: `+10` trust (cap `100`), readiness boost (`>=90` if operational/live and GPU count + handover fit) with `"Partner-Verified Live: {count}× {gpu} ready in {weeks} wks"`, live wholesale rate override when lower or base unpriced (`price_source="partner_verified_live"`), and replace `"Confirm via RFQ"` risk when `live_interconnect_confirmed` is `'InfiniBand'`, `'NVLink'`, or `'RoCE / Ethernet'`.
  - Add `compute_brokerage_margin(req)` implementing exact margin-over-revenue formula (`gross_margin_pct = uplift / client_total * 100`), INR Crores conversion, and default FX from `USD_TO_INR_RATE` env or `85.0`.
- [exporter.py](file:///d:/AI_Factories/backend/exporter.py) — Switch facility lookup to `load_merged_facilities()`; keep exact **3 client-safe sheets** when `brokerage_scenario is None`; append styled 4th tab **`ESDS Brokerage Margin`** (`"INTERNAL — ESDS PRESALES ONLY · DO NOT SHARE WITH CLIENT"`) with live Excel formulas (`=SUM(...)`, `=margin/revenue`, INR Cr conversions) when provided.
- [map_routes.py](file:///d:/AI_Factories/backend/routers/map_routes.py) — Use `load_merged_facilities()` in `/api/map` (recompute `overlap_count` **after** merge; include `live_available_gpu_model` in GPU search; expose `has_live_overlay`/`provenance_badge`/live fields); update `/api/facilities/{id}` for both base sites (returning `live_overlay`) and `LIVE_*` sites (inheriting parent provider offerings from `atlas.db`); update `/api/providers` to override `has_map_pin=1` for `LIVE_*` overlays, decrement `total_unmapped`, and attach `has_live_verified_capacity` + `live_overlay_count`.
- [deal_routes.py](file:///d:/AI_Factories/backend/routers/deal_routes.py) — Register static routes **first**: `POST /api/pricing/evaluate-quote`, `GET /api/pricing/model-stats`, `POST /api/brokerage/simulate` before existing `/rfq/list`, `/rfq/token/{token}`, `/rfq/{rfq_id}`. Switch `create_blind_rfq` and `get_rfq_detail` facility lookups to `load_merged_facilities()`. Auto-attach `fair_price_eval` on quoted dispatches in `GET /api/rfq/{rfq_id}` and `POST /api/rfq/token/{token}/quote`.
- [analytics_routes.py](file:///d:/AI_Factories/backend/routers/analytics_routes.py) — Compute Demand Radar supply metrics from `load_merged_facilities()` so approved overlays appear seamlessly (baseline stays `6` declared, `3` priced, `1` OEM when no overlays exist).
- [main.py](file:///d:/AI_Factories/backend/main.py) — Mount `partner_routes.router`, warm up `pricing_ml` evaluator in `lifespan`, and extend `/api/health` with `partner_submissions`/`live_facility_overlays` counts + `pricing_ml` stats summary.

**Frontend (full Light `#F8FAFC`/`#FFFFFF`/`#E2E8F0`/`#0F172A` + Dark `#0C0B0A`/`#161412`/`#D6B472` parity):**
- [client.js](file:///d:/AI_Factories/frontend/src/api/client.js) — Add Phase 2 API wrappers (`evaluateQuote`, `getPricingModelStats`, `simulateBrokerage`, `createPartnerSubmission`, `listPartnerSubmissions`, `approvePartnerSubmission`, `rejectPartnerSubmission`, `listLiveOverlays`, `deleteLiveOverlay`).
- [AtlasContext.jsx](file:///d:/AI_Factories/frontend/src/state/AtlasContext.jsx) — Add `pendingSubmissionsCount`, `refreshPendingSubmissions`, `refreshMap`, and `brokerageSeedRate` (for 1-click transfer from Deal Room quote → Brokerage Desk).
- [App.jsx](file:///d:/AI_Factories/frontend/src/App.jsx) — Route `/partner-claim` (direct load/refresh safe) to `PartnerClaimPage.jsx`; render `PartnerAdminQueue.jsx` when `activeView === 'partners'`.
- [TopNavBar.jsx](file:///d:/AI_Factories/frontend/src/components/TopNavBar.jsx) — Add 5th tab **`Partner Ops`** with amber pending count pill (hidden when `0`), preserving single-row layout without wrapping.
- [ComparisonTCO.jsx](file:///d:/AI_Factories/frontend/src/components/ComparisonTCO.jsx) — Add **`Client View`** vs **`ESDS Brokerage Desk (Internal)`** toggle; wholesale rate input (auto-filled from shortlisted clean rate / `brokerageSeedRate`), 4 SWARAJ checkboxes (`+8%`, `+5%`, `+4%`, `+3%`), spread slider (`0–20%`, default `6%`), FX rate (`₹85`), backed by `POST /api/brokerage/simulate`; 4 KPI cards (`Wholesale Cost`, `ESDS Margin $ & ₹ Cr`, `Client Contract Value $ & ₹ Cr`, `Gross Margin %`), effective `$/hr` & `₹/hr`, Recharts stacked bar chart, and conditional `Export Internal BoQ + Margin (.xlsx)`.
- [BlindRFQDealRoom.jsx](file:///d:/AI_Factories/frontend/src/components/BlindRFQDealRoom.jsx) — Add Fair-Market verdict micro-badge + delta + hover popover (`P25–P75 IQR`, `ML Ridge`, `sample_count`, `method`, `CV R²`/`MAE`, `caveat`) on quoted rows, plus **`Load into Brokerage Desk`** action button.
- [FacilityDossier.jsx](file:///d:/AI_Factories/frontend/src/components/FacilityDossier.jsx) — Emerald **`Partner-Verified Live`** banner when `live_overlay` exists + **`Claim / List Capacity`** button linking to `/partner-claim?facility_id=...`.
- [PricingDirectory.jsx](file:///d:/AI_Factories/frontend/src/components/PricingDirectory.jsx) — **`Verified Live`** micro-pill on providers with active overlays, dynamic `Unmapped Priced Clouds (N)` pill count, and **`Map / Claim`** action button on unmapped rows linking to `/partner-claim?provider_id=...`.
- [WarRoomMap.jsx](file:///d:/AI_Factories/frontend/src/components/WarRoomMap.jsx) — Show `"Partner-Verified Live"` micro-tag in hover tooltip when `has_live_overlay` is true; keep uniform normal-sized pins and ESDS-only green rule intact.
- [AGENTS.md](file:///d:/AI_Factories/AGENTS.md) — Document Phase 2 modules, endpoints, `Internal Demo Mode (ESDS Ops Review)`, `pytest` command, Light default + Dark toggle, CARTO basemap, and backend port `8010`.

---

## 3. Subtle Edge Cases Handled Upfront

1. **Same `provider_id`, multiple pins:** `claim_existing_pin` updates only the claimed `facility_id`; `map_unmapped_provider` creates `LIVE_001` and marks `has_map_pin = 1` on `PRV_VERDA` in `/api/providers`. Removing `LIVE_001` restores `has_map_pin = 0` automatically.
2. **Duplicate coordinates after promotion:** Recomputing `overlap_count` **after** merging overlays ensures the multi-pin click popover & `"other sites at this hub"` hover tooltip update accurately if a `LIVE_*` pin shares coordinates with an existing hub.
3. **Internal vs. client-safe `.xlsx`:** Only attach the 4th `ESDS Brokerage Margin` tab when `brokerage_scenario` is explicitly sent, so Client View exports never leak internal SWARAJ/spread margins.
4. **Live single source of truth:** `ComparisonTCO.jsx` fetches Brokerage Desk totals from `POST /api/brokerage/simulate` so UI numbers match `openpyxl` Excel sheet formulas to the penny (`0` formula drift).
5. **No auto-fake coordinates:** Unmapped Cloud Queue modal city quick-fill buttons require explicit user click; submit stays disabled until valid `lat`/`lng` are provided.
6. **Backend restart:** `task-185` uvicorn runs without `--reload` — it will be restarted cleanly after backend changes and before live QA.

---

## 4. Verification Plan

1. **Install ML deps:** `uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt`.
2. **Backend tests:** Run `.\.venv\Scripts\python.exe -m pytest -v` (all **21** Phase 1 tests + all new `tests/test_phase2.py` tests passing 100%, incl. `atlas.db` SHA-256 unchanged).
3. **Frontend build:** Run `npm.cmd run build` in `frontend/` with zero errors (with fnm Node v24 on `PATH`).
4. **Live end-to-end browser QA (Light + Dark modes):**
   - Note: In this workspace the `chrome-devtools` plugin does not expose MCP tool declarations inside the `browser` subagent; live QA will run via headless Google Chrome (`chrome.exe`) over CDP (`websockets` + `httpx`), capturing full-page screenshots, console logs, uncaught JS exceptions, and network status codes (same verified approach as Phase 1).
   - **Flow A (Brokerage Desk + Fair-Price ML):** Load Top 4 → `ESDS Brokerage Desk (Internal)` → verify `$6.90M` wholesale / `20.6%` GM% at `$4.10/hr` + chart → Dispatch Blind RFQ → submit `$4.10/hr` B300 quote in new tab → verify `Strong Deal` badge + hover IQR popover live → verify 4-sheet `.xlsx` response via `openpyxl`.
   - **Flow B (Partner Claim → Approve → Live Map & Rollback):** `IND_003` Dossier → `Claim / List Capacity` → submit (`128× B300`, `$5.20/hr`, `InfiniBand`, `4` wks) → `Partner Ops` pending badge = `1` + Fair-Market badge → `Approve & Go Live` → verify emerald banner in `IND_003` Dossier → promote `PRV_VERDA` (`60.1699, 24.9384`, Helsinki) → verify `unmapped_only=true` drops `91 -> 90` and new pin appears on War Room map.
   - Verify `0` console errors, `0` uncaught JS exceptions, `0` unexpected `4xx`/`5xx` responses across Light and Dark modes.
5. **Post-QA cleanup:** Revert temporary QA rows in `backend/app_state.db` back to clean baseline (`3` seeded briefs, `0` RFQs, `0` submissions, `0` overlays, `91` unmapped), confirm `atlas.db` & `map_pins.geojson` untouched, and deliver a concise Pass/Fail verification table + screenshots.

---

**Ready to execute upon approval.** Let me know if you want any adjustment to thresholds, SWARAJ attach labels/defaults, or route paths before I start editing.
