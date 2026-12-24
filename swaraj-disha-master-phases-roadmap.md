# SWARAJ DISHA — Master Project Roadmap & Build Specification

**Project:** SWARAJ DISHA — Global AI Factory Intelligence & Brokerage OS\
**Organization:** ESDS Software Solution (ESDS)\
**Repository:** `Anthos-J/SWARAJ-DISHA` (`main`)\
**Last audited:** 2026-12-23, against commit `736d961`\
**Current status:** Phases 1 to 2E, 3A to 3E and the ESDS rate card are **built** (2026-12-25); 3D, 3E and the rate card use sample data. Open: two ESDS decisions, a demo rehearsal, and ESDS's login provider, real prices, GST details and contract wording.\
**Next step:** show the product to ESDS. 3B still needs ESDS for hosting, its login system and an outside security test.

**How to use this file:** work top to bottom. Every task has an ID, the files it touches, and a "Done when" test. Do not start a stage until the previous stage's exit gate passes. Tick the box when the task is merged.

---

## 1. What the product is

ESDS presales uses SWARAJ DISHA to take a client's AI compute requirement and turn it into a deal:

1. **Find supply** — a world map and price directory of AI data centres and GPU clouds.
2. **Match** — a client brief is sized into GPUs and MW, then every eligible site gets a Fit Score. ESDS sites are placed first when they score within 10 points of the leader.
3. **Compare** — rent vs. build cost over the contract term, exported to Excel.
4. **Broker** — anonymous RFQs go to suppliers by private link; quotes are checked against market price; ESDS margin is simulated.
5. **Refresh supply** — partners submit live capacity; ESDS Ops approves it onto the map.

| User | Uses | Must never see |
| :--- | :--- | :--- |
| ESDS presales | Everything | — |
| ESDS partner ops | Approval queue, overlays, freshness | — |
| Supplier | One RFQ link, partner claim form | Client identity, ESDS margin, ESDS price benchmark, other quotes |
| Client | Exported BoQ and proposal PDF | ESDS margin, partner wholesale rates |

There is no login today, so these limits are only enforced by what each response and export contains. Until Phase 3 the app must stay on a local or trusted network.

---

## 2. Progress tracker

| Stage | Scope | Status |
| :--- | :--- | :--- |
| **Phase 1** | Atlas, map, brief portal, match engine, TCO, BoQ, blind RFQ, directory, radar | ✅ Built — repaired in Stage 0 |
| **Phase 2A** | Brokerage margin simulator, fair-market quote ML | ✅ Built — repaired in Stage 0 |
| **Phase 2B** | Partner claim portal, live overlays, Partner Ops queue | ✅ Built — repaired in Stage 0 |
| **Stage 0** | Baseline repair (15 findings) | ✅ Done 2026-12-23 |
| **Phase 2C** | Sovereignty scorecard, executive proposal PDF | ✅ Done 2026-12-23 |
| **Phase 2D** | Latency rings, freshness watcher | ✅ Done 2026-12-23 |
| **Phase 2E** | Hardening, branding, docs, demo script | 🟡 Built 2026-12-23; sign-off open |
| **Phase 3A** | Sign-in, roles, audit log, two-person approval | 🟡 Built 2026-12-23; needs ESDS's login provider |
| **Rate card** | ESDS prices for 1, 3 and 5 years, Excel upload | 🟡 Built 2026-12-24 with sample prices |
| **Phase 3D** | Sales and billing: quote, contract, draft GST invoices | 🟡 Built 2026-12-24 with sample data |
| **Phase 3E** | GPU health and measured pilot results | 🟡 Built 2026-12-25 with sample readings |
| **Phase 3C** | Market data updates with approval and versions | ✅ Built 2026-12-25, with real public sources |
| **Phase 3B** | Production platform | ✅ Built 2026-12-25 and tried on one computer. Hosting, login and the outside security test need ESDS |

### Audit baseline (2026-12-23, before Stage 0)

| Check | Result |
| :--- | :--- |
| Backend tests, state DB already created | 30 of 30 pass |
| Backend tests, fresh clone, first run | **25 pass, 5 fail** (finding F-01) |
| Frontend production build | Passes; one 1,833 kB JS bundle (499 kB gzipped) |
| `npm audit` | 0 vulnerabilities |
| `atlas.db` SHA-256 | `ccccba419c0f85460b6c2560cd568d18e244cccff935eae329549c363353e839` |
| `map_pins.geojson` SHA-256 | `bfdcbaf6f12347a6bdb8b7d572e5ef9f8a2b60506f545309f59b5aadc6414c08` |
| Not checked in this audit | Live browser run, Docker Compose, Gemini/Groq parsing |

---

## 3. Decisions needed

Each has a default. If nobody decides, build the default.

| ID | Question | Default | Needed before |
| :--- | :--- | :--- | :--- |
| **D1** | May a client see a partner's wholesale rate? Today the client BoQ and map data can include it. | No. Client exports show the ESDS client rate when a brokerage scenario exists, otherwise "Enterprise Quote". | Stage 0 |
| **D2** | May a client export name the partner? Naming it lets the client go direct. | No. Show "Partner A — neocloud, Mumbai". ESDS sites are always named. An internal switch reveals names. | 2C |
| **D3** | May suppliers see ESDS's price benchmark after quoting? | No for RFQ quotes. The claim form keeps the verdict but not the dollar benchmark. | Stage 0 |
| **D4** | The engine proposes US training for the RBI bank preset. Keep it? | Keep, but label it "de-identified data only — needs client compliance approval" and score both legs in 2C. | 2C |
| **D5** | Who at ESDS approves the regulatory wording and ESDS's own compliance claims? | Text ships marked "Indicative — not legal advice" until a named person approves it. | Demo |
| **D7** | The earlier plan coloured latency rings emerald, cobalt and amber. Emerald conflicts with "ESDS is the only green". | One neutral colour with different dash patterns. | 2D |
| **D6** | Is ₹85 per USD still the right planning rate? | Keep ₹85, and print the rate and "planning assumption" on every export. | Demo |

---

## 4. Non-Negotiable Architecture & Guardrails (All Phases)

1. **Strict Read-Only Data Boundary (`data/`):**
   * `data/processed/atlas.db` and `data/processed/map_pins.geojson` are **strictly read-only**. Never write to, alter, or migrate `atlas.db`.
   * Always open `atlas.db` via `Path(db_path).resolve().as_uri() + "?mode=ro"` (`uri=True`). Verify `atlas.db` SHA-256 is unchanged before and after tests.
2. **Runtime State Isolation (`backend/app_state.db`):**
   * All mutable runtime data (client briefs, Blind RFQs, vendor quotes, partner submissions, approved live overlays, freshness audit logs) lives exclusively in `backend/app_state.db` and merges onto `atlas.db` purely at query time via `load_merged_facilities()`.
3. **Zero Data Fabrication & Pricing Integrity:**
   * Always filter `is_outlier_flagged = 0` on `compute_offerings` (`1,021` clean rows; `68` outliers excluded).
   * Never match or recommend `is_matchable = 0` rows (`captive_intel`, `depin_marketplace`, `consumer_only_cloud`) by default; `captive_intel` is **never** recommended.
   * Never treat `interconnect = 'unverified_confirm_rfq'` as disqualifying "No InfiniBand".
   * Never invent missing MW, pricing, coordinates, or compliance certifications (`NULL` renders as `"Undisclosed"` or `"Enterprise Quote"`).
4. **Visual, Branding & Cartographic Standards:**
   * **Unified Brand:** **SWARAJ DISHA** (`Global AI Factory Atlas · ESDS Software Solution`).
   * **Executive Light Theme (Default):** `#F8FAFC` canvas, `#FFFFFF` cards, `#E2E8F0` borders, `#0F172A` primary ink.
   * **1-Click Dark Mode Toggle:** Onyx & Champagne (`#0C0B0A` / `#161412` / `#D6B472`). Maintain full Light/Dark parity across every component.
   * **MapLibre GL JS + CARTO Basemaps:** Keep CARTO Positron (Light) and CARTO Dark Matter (Dark) native land-ocean contrast untouched; hide sub-national borders and city labels below zoom 6.
   * **Uniform Normal-Sized Pins:** Zero blurry halos, zero hollow bullseyes; **ESDS is the only green** (`#16A34A` Light / `#10B981` Dark).
   * **Mandatory Legal Attribution Footer (UI & PDF):** `Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS`.
5. **FastAPI Route Ordering & Honesty:**
   * Register all static routes BEFORE parameterized routes (`/{id}`).
   * Label internal admin approval actions honestly as `Internal Demo Mode (ESDS Ops Review)` (no fake login screens in Phase 2).
6. **Added by the 2026-12-23 audit:**
   * **One calculation path.** Ranking, price selection and TCO come from the backend engine. Excel, PDF and UI display that result; they never recompute it.
   * **SKU honesty.** A price or capacity claim applies only to the GPU model it was quoted for (or its listed family fallback).
   * **"Aligned" is not "certified".** `MeitY_Aligned` must never be shown or scored as MeitY empanelment.
   * **`providers.hq_country` is not evidence of ownership.** It is empty for 112 of 201 providers and appears to be derived from a facility's location (ESDS reads "Australia").
   * **Confidential text stays local.** Confidential briefs are never sent to an external LLM.

---

## 5. What is already built

### Phase 1 — Intelligence & Matching MVP

**Status:** ✅ Built (21 Phase 1 tests)

#### What Was Built

1. **Canonical Read-Only Atlas (`data/processed/atlas.db` & `map_pins.geojson`):**
   * 7 indexed tables: `201` canonical providers (explicitly exposing `91` unmapped American Compute clouds with zero fabricated pins), `202` facilities across `45` countries (`165` matchable commercial sites + intel-only layers), `1,089` pricing offerings (`1,021` clean + `68` outlier-flagged), `625` Epoch AI power timelines, `276` chip quantity records, `33` chip physics specs (`chip_specs`), and `5` attributions.
2. **War Room Geospatial Map (`WarRoomMap.jsx`):**
   * Interactive MapLibre GL JS map with supply-bucket, country, GPU, and energized-MW filters, plus intel-only toggles.
   * `queryRenderedFeatures` multi-site click popover covering all 8 overlapping metro hubs (Mumbai, Noida, Sydney, Frankfurt, Amsterdam, Vienna, New York, India centroid).
   * Facility Dossier Drawer (`FacilityDossier.jsx`) showing `coord_precision`, Power Reality Bar (Energized vs. Planned MW), and verified pricing/compliance metadata.
3. **Client Brief Portal & Deterministic Match Engine (`engine.py`, `BriefIntakeModal.jsx`):**
   * 3 executive demo presets, including `Indian BFSI Sovereign Bank` (elevating ESDS Native to `#1`) and `Global Hybrid Train + India Infer` (generating a 2-region split plan with a dashed MapLibre arc).
   * Deterministic Hardware BoM compilation (GPU count, total VRAM, TDP × `1.45` PUE power envelope) and 5-dimension Fit Score breakdown.
4. **Comparison Matrix, 3-Year Rent vs. Build TCO & Commercial BoQ (`ComparisonTCO.jsx`, `exporter.py`):**
   * Side-by-side comparison of 2–5 shortlisted facilities with live GPU, contract term, and uplift sliders.
   * Styled 3-sheet Commercial BoQ `.xlsx` export (`Executive Shortlist`, `3-Year Rent vs Build TCO`, `Blind RFQ Spec Sheet`).
5. **Blind RFQ Brokerage Loop (`BlindRFQDealRoom.jsx`, `VendorQuotePage.jsx`):**
   * Anonymized RFQ dispatch (`ESDS-BLIND-2026-...`), standalone tokenized `/vendor-quote/:token` supplier submission portal with dynamic confidential client masking, and live Deal Room tracking.
6. **Global Pricing Directory & ESDS Demand Radar (`PricingDirectory.jsx`, `DemandRadar.jsx`):**
   * Full 201-provider searchable directory exposing all 91 unmapped priced clouds.
   * Executive pipeline telemetry (USD & ₹ Cr at `1 USD = ₹85`), India Blackwell supply breakdown, and CapEx expansion recommendations.

### Phase 2A — ESDS Brokerage Margin Desk & Fair-Market Quote ML

**Status:** ✅ Built (9 tests across 2A and 2B)

* **Local Fair-Market Quote Evaluator (`backend/pricing_ml.py`):**
  * Deterministic `scikit-learn` pipeline (`OneHotEncoder` + `StandardScaler` + `Ridge(alpha=1.0)` on `log1p(usd_per_gpu_hour)`) trained in-memory on exact `1,021` clean rows joined strictly on `chip_specs.amcompute_gpu_label` (`327` imputed rows; 5-fold CV `R² ≈ 0.776`, `MAE ≈ $0.88/hr`).
  * Hybrid benchmark rule: empirical median + P25–P75 IQR when `n >= 5`, Ridge ML fallback for sparse SKUs (`GB200`, `MI355X`, etc.).
  * Verdict badges (`Strong Deal <= -10%`, `Fair Market`, `Above Market > +15%`) auto-attached to incoming RFQ quotes (`POST /api/pricing/evaluate-quote`, `GET /api/pricing/model-stats`).
* **ESDS Brokerage Margin & SWARAJ Attach Simulator (`engine.py`, `ComparisonTCO.jsx`, `exporter.py`):**
  * Segmented toggle in `TCO & Deal Room`: **Client View** vs. **ESDS Brokerage Desk (Internal)**.
  * Live wholesale-to-retail simulator (`POST /api/brokerage/simulate`) with toggles for **SWARAJ Portable Cloud (`+8%`)**, **SWARAJ Bodhi AIOps (`+5%`)**, **24×7 Managed Security (`+4%`)**, **INR FX Hedge Buffer (`+3%`)**, and **Wholesale Spread (`0–20%`, default `6%`)**.
  * Calculates Wholesale Cost, ESDS Margin (`USD` & `₹ Cr`), Client Contract Value (`USD` & `₹ Cr`), effective `$/GPU-hr` & `₹/GPU-hr`, and **Gross Margin %** (`uplift / client_revenue`).
  * Conditional 4th internal-only `.xlsx` tab (`ESDS Brokerage Margin`) when exported from Brokerage Desk mode; client-safe 3-sheet export preserved in Client View.

### Phase 2B — Partner "Claim Your Pin" Portal, Live Capacity Overlay & Admin Queue

**Status:** ✅ Built (9 tests across 2A and 2B)

* **Live Overlay Layer (`backend/app_state.db`):**
  * `partner_submissions` and `live_facility_overlays` tables merged at read time via `load_merged_facilities()` across all map, facility, provider, match, RFQ, BoQ, and Demand Radar endpoints.
* **Partner Self-Service Portal (`PartnerClaimPage.jsx` at `/partner-claim`):**
  * Supports `claim_existing_pin`, `map_unmapped_provider`, and `new_facility` with debounced live Fair-Market Quote preview.
  * Pre-fill triggers from `FacilityDossier.jsx` (`Claim / List Capacity`) and `PricingDirectory.jsx` (`Map / Claim`).
* **ESDS Admin Approval Queue (`PartnerAdminQueue.jsx` — `Partner Ops` Tab):**
  * 3 sub-tabs: **Pending Review** (side-by-side diff vs. `atlas.db` + Fair-Market badge + Approve/Reject), **Active Live Overlays** (Jump to Map + Rollback), and **Unmapped Cloud Queue** (graduating any of the 91 unmapped AmCompute clouds onto the live map as `LIVE_XXX` pins while preserving canonical `supply_bucket` and `is_matchable`).
  * Emerald `Partner-Verified Live` provenance banner in `FacilityDossier.jsx` and trust/readiness/pricing boosts in `engine.py`.

---

## 6. Stage 0 — Baseline repair

**Goal:** make the existing numbers and exports trustworthy, because 2C puts them in front of clients.

"Reproduced" means the audit ran it and saw the fault. "Code" means it is plain from reading the source.

### Findings

| ID | Sev. | Finding | Evidence |
| :--- | :--- | :--- | :--- |
| **F-01** | High | Fresh-clone `pytest` fails 5 tests: `no such table: live_facility_overlays`. The README tells people to run tests before the server creates the DB. | Reproduced |
| **F-02** | High | `test_phase2.py` runs against the real `backend/app_state.db`, not a temporary one. | Code |
| **F-03** | High | **Wrong-GPU pricing.** An approved overlay for A100 spot at $0.90/hr was applied to a 64× B300 brief. NeevCloud jumped from outside the top 12 to #4, with a $1.82M total. | Reproduced |
| **F-04** | High | **Excel ranks differently from the screen.** For the bank preset the app shows ESDS Nashik #1; the BoQ shows Yotta #1. The exporter re-sorts and drops the ESDS rule. | Reproduced |
| **F-05** | High | **Excel scores differ for live sites.** 79.8 on screen, 70.6 in the BoQ. The exporter has its own copy of the match logic without the readiness boost. | Reproduced |
| **F-06** | High | The comparison page ignores live overlay prices, so it can disagree with both the match rail and the BoQ. It has a third copy of the pricing logic. | Code |
| **F-07** | High | **Exports and RFQs always say RBI + MeitY + India residency and 13 weeks**, whatever the brief says. Both are hard-coded in `ComparisonTCO.jsx`. | Code |
| **F-08** | High | Partner wholesale rates are in `/api/map`, the dossier and the client BoQ. | Reproduced (map); code (rest) |
| **F-09** | High | The supplier's quote response includes ESDS's benchmark, IQR and verdict. | Reproduced |
| **F-10** | High | Confidential briefs are sent to Gemini or Groq when a key is set. | Code |
| **F-11** | Med | RFQ free-text notes reach the supplier even on a blind RFQ, so a client name typed there leaks. | Reproduced |
| **F-12** | Med | `LIVE_001` is reused after rollback. An old RFQ then shows the new site's name. | Reproduced |
| **F-13** | Med | Excel formula injection: a partner named `=1+1 Evil` is written as a live formula. The BoQ route also accepts captive-intel site IDs. | Reproduced |
| **F-14** | Med | `.env` is loaded after modules read it, so `USD_TO_INR_RATE` in `.env` is ignored by Demand Radar but used by the brokerage desk. | Code |
| **F-15** | Med | Forms default to confirmed facts: the claim form preselects "InfiniBand", the quote form prefills $4.75 and "InfiniBand NDR". An untouched form becomes a false confirmation. | Code |

### Tasks

- [x] **0.1 Isolate tests** (F-01, F-02) — `tests/conftest.py`, `tests/test_phase2.py`. One autouse session fixture gives every test a temporary, initialised state DB. `test_phase2.py` stops importing `STATE_DB_PATH` by value. Add a session check that both data hashes are unchanged.\
  *Done when:* all tests pass on a fresh clone, each file passes alone, and `backend/app_state.db` is neither created nor changed.
- [x] **0.2 One evaluation path** (F-04, F-05) — `backend/engine.py`, `backend/exporter.py`. Extract `evaluate_facility(fac, spec, sizing, ctx)` and `rank_candidates(list, spec)` from `run_match`. The exporter calls them and deletes its own copy.\
  *Done when:* for all 3 presets, with and without an overlay, rank order and scores in the BoQ equal `/api/briefs/match`.
- [x] **0.3 SKU-safe overlays** (F-03) — `backend/engine.py`. Use the live price and readiness boost only if the live GPU is in `_gpu_match_candidates(selected_gpu)`. `spot` and `indicative_quote` rates never drive committed TCO. The +10 trust boost stays, since it is about the operator.\
  *Done when:* the A100 overlay leaves a B300 brief's price, hardware and readiness scores unchanged, and a B300 overlay still applies.
- [x] **0.4 Comparison endpoint** (F-06) — new `POST /api/compare/evaluate` in `match_routes.py`; `ComparisonTCO.jsx` drops its local pricing and TCO maths. Takes facility IDs, the brief fields and slider values. Debounce the sliders.\
  *Done when:* screen, BoQ and match rail show the same rate and total for one overlay site. *Depends on 0.2, 0.3.*
- [x] **0.5 Carry the brief through** (F-07) — `AtlasContext.jsx`, `ComparisonTCO.jsx`, `BlindRFQDealRoom.jsx`, `schemas.py`. `/api/briefs/match` returns the submitted spec; exports and RFQs use its compliance, timeline, term, residency and ownership mode. With no active brief, send an empty compliance list. Raise the slider limits so a 1,024-GPU or 60-month brief is not silently cut to 512 or 36. The "Load into Brokerage Desk" button also carries GPU model, count and term.\
  *Done when:* the build-to-own preset exports ISO27001 and 24 weeks, with no RBI or MeitY text.
- [x] **0.6 Client-safe data** (F-08, D1) — `map_routes.py`, `exporter.py`, `FacilityDossier.jsx`. Remove `live_wholesale_usd_hr` and `live_submission_id` from map properties. The dossier shows the rate only in brokerage mode. The client BoQ follows D1.\
  *Done when:* a test finds no wholesale value in the map response or any client-mode cell. This is a display rule, not access control, until Phase 3.
- [x] **0.7 Supplier-safe data** (F-09, F-11, D3) — `deal_routes.py`, `PartnerClaimPage.jsx`. The quote response returns only the supplier's own submission. Add `internal_notes` (never sent) beside `supplier_notes`, and warn if supplier notes contain the client's name. Close the link when the RFQ is closed.\
  *Done when:* no benchmark field or internal note appears in any `/rfq/token/*` response.
- [x] **0.8 Keep confidential text local** (F-10) — `rfp_parser.py`, `match_routes.py`. Skip LLM parsing when `is_confidential`; show which parser ran. Limit PDFs to 10 MB and 100 pages, returning `413`.\
  *Done when:* a mocked LLM client is never called for a confidential brief.
- [x] **0.9 Permanent live IDs** (F-12) — `db.py`. Keep the last issued number in a small `id_counters` table. Store the site name and country on each RFQ dispatch at creation. Use `ALTER TABLE` only if the column is missing.\
  *Done when:* after rollback the next site is `LIVE_002`, and the old RFQ keeps its original name.
- [x] **0.10 Safe spreadsheets** (F-13) — `exporter.py`, `deal_routes.py`. Write external text through one helper that forces string type for values starting `= + - @`. Reject captive-intel and unknown IDs with `400`.\
  *Done when:* the injected name is stored as text, and Sheet 4's own formulas still calculate.
- [x] **0.11 Config order** (F-14) — `main.py`, `db.py`, `analytics_routes.py`. Load `.env` before other backend imports, and read FX from one `get_fx_rate()`.\
  *Done when:* changing the rate changes Demand Radar and the brokerage desk together.
- [x] **0.12 Honest form defaults** (F-15) — `PartnerClaimPage.jsx`, `VendorQuotePage.jsx`, `schemas.py`. Interconnect defaults to "Confirm via RFQ"; price, handover and SLA start blank and required. The supplier page loses its link back to the internal app.\
  *Done when:* submitting an untouched form is impossible.

**Exit gate:** all 15 findings closed with a regression test where testable; full suite and build pass; data hashes unchanged; the 3 presets walked through once in the browser.

### Result (2026-12-23)

| Check | Result |
| :--- | :--- |
| Backend tests | 84 of 84 pass (30 existing + 54 new in `tests/test_stage0.py`), also on a fresh copy and file by file |
| Do the new tests catch the faults? | Yes: 41 of the 54 fail against the pre-Stage 0 code |
| Frontend build | Passes |
| Data hashes | Unchanged |
| Browser | All 3 presets, client and brokerage views, RFQ, supplier quote, claim form, RFQ close |
| Not checked | Docker Compose; real Gemini/Groq calls (tests use a mock) |

Choices made while building:

- BoQ and comparison rank against the whole market, then show the shortlist, so the ESDS elevation rule gives the same order as the match rail.
- A shortlisted site outside the brief's filters is still shown, last, with a note.
- Client view shows the ESDS client rate once the Brokerage Desk has been opened; one click returns to "Enterprise Quote".
- An overlay with no handover date still gets the readiness boost, but now says "confirm handover via RFQ".
- The TCO sub-score still uses the partner's real rate in client view, so scores match everywhere.

---

## 7. Phase 2C — Sovereignty scorecard & executive proposal PDF

**Goal:** answer "can we legally and safely put our data here?" with evidence, then hand the client one document.

### 2C.1 Reference data

- [x] **2C.1a Regulatory register** — new `backend/reference/regulations.json`. Each entry: ID, jurisdiction, short claim, official source URL, date checked, approver (D5). The scorecard and PDF may only cite entries from this file.

| Claim to register | What the audit found |
| :--- | :--- |
| DPDP Rules 2025: notified Nov 2025, substantive duties from May 2027 | Supported. Sources disagree by a day (12 or 13 May 2027), so print "May 2027". |
| Up to ₹250 crore for failing to take reasonable security safeguards (s. 8(5)) | Supported by the Act's text, read through a search index because the site refused direct access. |
| DPDP s. 16(2) preserves stricter sector rules | Supported by the Act's text, read the same way. |
| RBI 2018: payment system data stored only in India; if processed abroad, deleted there within one business day or 24 hours, whichever is earlier | Supported by the RBI FAQ. Applies to payment data, not all bank data. |
| RBI IT Outsourcing Directions 2023 cover cloud and data-centre services | Appears superseded for commercial banks by the RBI outsourcing directions of 28 Nov 2025, read in summary only. The 2023 entry is kept but never cited. |

- [x] **2C.1b Operator jurisdiction register** — new `backend/reference/operator_jurisdictions.json`: legal entity, parent country, source URL, date checked. Start with operators of the 26 matchable India sites, then the split-plan training candidates. Anything missing shows "Undisclosed — confirm via RFQ".
- [x] **2C.1c Tag dictionary** — map each compliance tag to *certified/empanelled claim*, *aligned*, *residency*, *listing* or *geography*. `Country_United_States`, `NSE_BSE_Listed` and `Enterprise_OEM_Ecosystem` earn no regulatory points. Match whole tags, not substrings.

### 2C.2 Scorecard engine — new `backend/sovereignty.py`

- [x] **Endpoint** `POST /api/sovereignty/scorecard`: `facility_ids` (1–5), `target_residency` (default `India`), `sector` (`general` / `bfsi` / `government`), `include_esds_wrapper` (default `false`).
- [x] Read sites only through `load_merged_facilities()`. Reject captive-intel sites with `400`.
- [x] Bands: **Pass** ≥ 80, **Conditional** 55–79, **Gap** < 55. These scoring values are a proposal to tune once against real sites, then freeze in tests:

| Pillar | Weight | Scoring |
| :--- | :--- | :--- |
| 1. Data residency | 25% | Site in target country or bloc 100; otherwise 20. |
| 2. Control plane & jurisdiction | 20% | ESDS 95; parent in target country 85; undisclosed 60; foreign parent 40. Wrapper adds 12, capped at 90, and never lowers a score. |
| 3. Regulatory alignment | 20% | Share of the sector's required tags held. A certified claim counts 1, "aligned" 0.5, missing 0. Score = 40 + 60 × share. |
| 4. Auditability & provenance | 10% | Built from `owner_confidence`, `coord_precision`, and an official or evidence URL. |
| 5. INR billing & FX | 10% | ESDS 95; INR-listed prices 85; undisclosed 55; foreign-currency only 40. Wrapper lifts to 80. |
| 6. Operations, power & SLA | 15% | Operational 80; MW unknown caps at 80; under construction or 0 MW caps at 40; `esds_native` managed ops and approved overlay each add 5. |

- [x] **Overall cap:** if residency is a Gap, the overall verdict cannot be Pass, whatever the total. Weights alone would allow a foreign site to reach 80.
- [x] **Required tags by target** (case-insensitive whole tags):

| Target | General | BFSI | Government |
| :--- | :--- | :--- | :--- |
| India | `India_Data_Residency` | + `MeitY`/`MeitY_MeghRaj`, `RBI` | + `MeitY`/`MeitY_MeghRaj`, `STQC` |
| EU | `GDPR` | + `EU_AI_Act` | + `EU_AI_Act` |
| UAE / Saudi Arabia | `UAE_IAS` / `Saudi_NCA` | same | same |
| Other | No tag set defined: score 60 and list RFQ questions | same | same |

- [x] The wrapper never changes residency, tags or power. Show the score with and without it.
- [x] Each pillar returns score, band, evidence (with source field), gaps and RFQ questions. Partner-supplied `compliance_notes` are labelled "Partner-stated, not independently verified" and count as "aligned" at most.
- [x] If the match has a split plan, score both legs and show the D4 label.
- [x] *Expected results:* ESDS Nashik passes for BFSI India. ESDS Mohali and Noida show an RBI gap, because their data has no RBI tag. Ghaziabad and Kolkata show an operations Gap and "aligned" MeitY. ESDS Sydney is a residency Gap for India.

### 2C.3 Scorecard UI — new `SovereigntyScorecard.jsx`, used in `ComparisonTCO.jsx`

- [x] Residency and sector selectors, prefilled from the brief; wrapper toggle; one column per site; bars with text labels as well as colour; expandable evidence; combined RFQ checklist.
- [x] "Add to RFQ" puts the checklist into the next blind RFQ.
- [x] Loading, empty and error states, in Light and Dark.

### 2C.4 Proposal PDF — new `backend/pdf_exporter.py`

- [x] Add `reportlab>=4.2.0,<5.0.0` (resolves to 4.5.1 today). Do not use `weasyprint`.
- [x] **Bundle a font.** The built-in PDF fonts cannot print `₹`; the audit got a black box. Embed an open-licence TTF such as Noto Sans, with its licence file, in `backend/assets/fonts/`.
- [x] **Endpoint** `POST /api/export/proposal-pdf`, with `include_internal_margin` (default `false`) and `reveal_partner_names` (default `false`, D2).
- [x] **Page 1:** SWARAJ DISHA cover, client label or anonymous code, date, hardware BoM, headline recommendation, split-plan callout.
- [x] **Page 2:** shortlist comparison, sovereignty matrix, RFQ checklist.
- [x] **Page 3:** rent vs. build table and vector bar chart, with every assumption listed (730 hours/month, 1.45 power overhead, 1.60 build multiplier, $150/kW/month, FX rate).
- [x] **Page 4, only when requested:** margin page stamped `CONFIDENTIAL — ESDS INTERNAL PRESALES ONLY`, with an `INTERNAL` filename.
- [x] Running footer on every page: Page X of Y, attribution, "Indicative — not legal advice or a binding offer".
- [x] Long names wrap, five sites fit, missing prices read "Enterprise Quote", and unpriced sites are left out of the chart rather than drawn as $0.
- [x] Frontend: `Export Executive Proposal (.pdf)` beside the Excel button. The internal version appears only on the Brokerage Desk.

### 2C.5 Tests — `tests/test_phase2c.py`

- [x] Weights sum to 100; band edges at 54/55/79/80; residency cap; wrapper never lowers a score; expected results above; partner text never counts as certified; bad and captive IDs rejected.
- [x] Client PDF: 3 pages for each preset; no margin, spread, wholesale or partner-name text (read with `pypdf`, metadata included); `₹` extracts correctly; footer on each page. Internal PDF: one extra page with the stamp.

**Exit gate:** tests pass; PDFs for all 3 presets rendered and checked by eye; PDF, Excel and screen totals match.

### Result (2026-12-23)

| Check | Result |
| :--- | :--- |
| Backend tests | 120 of 120 pass (84 earlier + 36 new in `tests/test_phase2c.py`) |
| Frontend build | Passes |
| Data hashes | Unchanged |
| PDFs | 3 presets rendered and checked by eye: 3 client pages, or 4 with the margin page |
| Browser | All 3 presets; Light and Dark; scorecard, both exports, "Add to RFQ"; phone width |
| Still open | D5: no one at ESDS has approved the regulatory wording, so every entry shows "awaiting approval" |

Choices made while building:

- An operations Gap also blocks an overall Pass. Without this, Ghaziabad and Kolkata passed with no live power.
- Hardware makers score 60 for residency, because they are not a hosting site.
- ESDS's 95 for control, and the wrapper's lift, apply only when data must stay in India.
- A joint venture scores 60 for control, the same as an undisclosed owner.
- D2 now covers the client Excel too: partner names, sites and IDs are hidden unless the Brokerage Desk switch is on.
- DejaVu Sans is bundled instead of Noto Sans. It prints `₹` but not Devanagari; those letters print as "?".
- The cost chart is left out when only one option has a price.

---

## 8. Phase 2D — Latency rings & freshness watcher

### 2D.1 Latency rings — new `frontend/src/utils/geo.js`; `WarRoomMap.jsx`, `MapFilterBar.jsx`, `FacilityDossier.jsx`

- [x] Move the existing circle maths out of `WarRoomMap.jsx` into `geo.js`; add `haversineKm`, `estimateRttMs`, `buildLatencyRings`.
- [x] Hubs: Mumbai, Delhi NCR, Bengaluru, Singapore, Abu Dhabi, Frankfurt, Ashburn. Default Off.
- [x] Rings at 1,200 / 3,200 / 6,500 km. The formula `round(km × 1.35 / 100 + 3)` gives 19 / 46 / 91 ms there, so the <20 / <50 / <100 ms labels hold.
- [x] **Handle the pole.** The 6,500 km ring spans 58.5° of latitude, so it crosses the North Pole from Frankfurt (108.6°) and Ashburn (97.5°). A plain polygon will draw as a broken shape. Build those rings as a band closed along the map's top edge, and keep longitudes continuous across 180°.
- [x] **Colour conflict to avoid:** an emerald ring would break "ESDS is the only green". Use one neutral ink colour with different dash patterns (D7) and a "20 / 50 / 100 ms" label on each ring.
- [x] Draw rings below pins and never intercept clicks. Add the new layer IDs to `OUR_LAYER_IDS`, and re-add them after each theme switch.
- [x] Tooltip and dossier show "~46 ms est. from Mumbai". Legend: "Estimated fibre RTT, not measured". For `capital_country_level` and `amcompute_region_centroid` pins, add "approximate location".
- [x] Check the filter bar at 1280 px, where another control may wrap.
- [x] Add `vitest` for `geo.js`: known distances, ring closure, Frankfurt and Ashburn pole cases.

### 2D.2 Freshness watcher — new `backend/freshness.py`, new `backend/routers/ops_routes.py`

- [x] New `freshness_audit_logs` table in `app_state.db`: ID, URL, host, linked entity, result, HTTP code, latency, checked time, error class.
- [x] `GET /api/ops/freshness?stale_days=30` — read-only age report for offerings, facilities and overlays, grouped by source.
- [x] **Expect a cliff.** 996 clean prices are dated 2026-12-01 and 25 are dated 2026-10-17. At 30 days only the 25 are stale today; from 2027-01-01 all 1,021 will be. Show age bands (0–30, 31–60, 61–90, 90+) so the page stays useful.
- [x] `POST /api/ops/freshness/probe` — 1 to 15 URLs per run, least recently checked first. There are 258 distinct URLs, so full coverage takes 18 runs; show progress. Allow one run at a time.
- [x] **SSRF protection.** Partner `evidence_url` values are untrusted. Allow only `http`/`https` on ports 80/443; resolve DNS and reject any non-global IPv4 or IPv6 address; connect to the checked address; re-check every redirect (maximum 3); no proxy settings, cookies or credentials; 5-second timeout; read headers plus at most 64 KB.
- [x] Try `HEAD`, then `GET`. Results: *Reachable*, *Restricted* (401/403/429), *Broken* (404/410), *Server error*, *Unreachable*, *Blocked by policy*. "Restricted" is not dead.
- [x] State on screen that a reachable page does not prove the price is still right. The watcher never edits prices or dates.
- [x] Frontend: fourth `Partner Ops` tab, `Freshness Audit`, with threshold, age bands, probe button, status pills and `Request Partner Update`, which opens a prefilled claim form.

### 2D.3 Tests — `tests/test_phase2d.py`

- [x] Stale counts at fixed dates (inject the clock); limits 0 and 16 rejected; blocked: `localhost`, `127.0.0.1`, `10.x`, `169.254.169.254`, `[::1]`, IPv4-mapped IPv6, decimal IPs, a public host resolving to a private address, and a redirect to a private address. All network calls mocked.

**Exit gate:** tests pass; all 7 hubs viewed in both themes; one real probe run logged; data hashes unchanged.

### Result (2026-12-23)

| Check | Result |
| :--- | :--- |
| Backend tests | 247 of 247 pass (120 earlier + 127 new in `tests/test_phase2d.py`) |
| Frontend tests | 18 of 18 pass (`npm.cmd test`); build passes |
| Data hashes | Unchanged |
| Browser | All 7 hubs in Light and Dark at 1280 px; tooltip, dossier, clicking a pin through a ring; Freshness Audit in both themes; phone width |
| Real probe | 9 runs, 135 of 258 links: 128 reachable, 2 restricted, 3 broken, 1 server error, 1 timeout |
| Still open | The other 123 links; the probe has not been run on the real `app_state.db` |

Links that failed on 2026-12-23. Open each by hand before changing any data, since some sites refuse automated checks:

| Link | Result |
| :--- | :--- |
| `novita.ai/gpu-baremetal` (Novita prices, also 67 days old) | 404 |
| `eviden.com/solutions/digital-cloud/advanced-computing/` | 404 |
| `investor.galaxy.com` Q3 2025 results page (Coreweave Helios) | 404 |
| `it4lia-aifactory.eu` | 502 |
| `fluence.ai/gpu-cloud` | Timed out |

Choices made while building:

- The ring key and "Estimated fibre RTT, not measured" sit under the hub selector, because the shortlist tray covered the bottom legend.
- Choosing a hub moves the map to it, so its rings are in view.
- Link checks cover clean prices, sellable sites and approved overlays (258 links today). Intel-only sites count in the age table but are not checked.
- The caller can choose only how many links to check, never a URL.
- Only response headers are read, not the 64 KB of page text the plan allowed. Nothing uses the text.
- Python's own "is this public" test accepts multicast and some IPv6 forms of private addresses, so the checker uses a stricter rule.
- Other refusals, such as 405, count as Restricted. More than 3 redirects counts as Unreachable.
- "Today" is the date in India, as in the PDFs.
- The one-run-at-a-time lock works within one server process. Phase 3 needs a shared lock if the API runs several.

---

## 9. Phase 2E — Hardening & demo sign-off

- [x] **2E.1 Branding** — `SWARAJ DISHA` in the nav bar, page title, supplier and partner pages, Excel banners and API title. The UI still says "Global AI Factory Atlas" alone.
- [x] **2E.2 Attribution** — the footer is missing on `/vendor-quote` and `/partner-claim`, and in Excel appears only on Sheet 2.
- [x] **2E.3 API safety** — remove file paths from `/api/health`; add limits to free-text and list fields; review all SQL for parameters and all errors for leaked detail.
- [x] **2E.4 Reliability** — ignore out-of-date responses when users click quickly (dossier, directory); add an error state to Demand Radar, which currently loads forever on failure; add an error boundary around every view.
- [x] **2E.5 Load size** — load charts, map and secondary pages on demand. Target: supplier page without the map library.
- [x] **2E.6 Layout and access** — 1280 and 1440 px in both themes; keyboard focus and Escape on dialogs; text contrast.
- [ ] **2E.7 Repeatable setup** — lock Python versions; replace the deprecated test-client dependency when FastAPI supports it; run tests and build in GitHub Actions; run Docker Compose once from clean.
- [x] **2E.8 Demo reset** — a script that backs up `app_state.db`, then restores the 3 sample briefs. It must ask first and refuse any other path.
- [x] **2E.9 Docs** — update `README.md` (still says OpenFreeMap and three sheets) and `AGENTS.md`; create `CLAUDE.md` pointing to `AGENTS.md`. This file is the only roadmap; do not create `PHASES_ROADMAP.md`.
- [x] **2E.10 `DEMO_SCRIPT.md`** — a 3-minute click path with a fallback for each step:

| Time | Show | Point |
| :--- | :--- | :--- |
| 0:00 | War Room, Mumbai latency ring | We can see global supply |
| 0:25 | Bank preset → ranked list | ESDS first, with reasons |
| 0:55 | Comparison → sovereignty scorecard | Evidence, not claims |
| 1:25 | Blind RFQ → supplier quote → fair-market badge | We negotiate with data |
| 2:00 | Brokerage Desk margin | What ESDS earns |
| 2:25 | Client PDF, then approve a partner overlay | Client-ready, and supply grows |
| 2:50 | Demand Radar | Where to invest next |

### Result (2026-12-23)

| Check | Result |
| :--- | :--- |
| Backend tests | 291 of 291 pass (247 earlier + 44 new in `tests/test_phase2e.py`), using the locked versions |
| Frontend | 18 of 18 tests pass; build passes |
| Supplier page | About 57 KB of code gzipped, with no map or chart library |
| Browser | 1280 and 1440 px in both themes; dialogs hold focus and close with Escape; phone width |
| Demo path | Run twice from a clean reset by an automated click-through, once with the map servers blocked. No person has timed it yet |
| Data hashes | Unchanged |

Still open:

- [x] **Docker Compose from clean (2E.7).** Passed on 2026-12-23 on the second try: both services healthy, UI and API answer, `data/` is read-only, and 23 tests pass in the container. The first try failed because drive C: was full, which also damaged the downloaded Node image.
- [x] **GitHub Actions (2E.7).** Passed on `main` on 2026-12-24.
- [ ] **D5 and D6** need an answer from ESDS.
- [ ] **A person rehearses `DEMO_SCRIPT.md`** aloud, with a timer.

Choices made while building:

- The reset builds the new database beside the old one and swaps it in as one step. An early version could leave an empty database if it crashed halfway, which happened once in testing.
- The reset keeps the `LIVE_*` counter, so IDs are never reused.
- If CARTO fails or takes over 6 seconds, the map tries OpenFreeMap, then a plain background with a notice.
- The deal room loads new quotes when the user returns to its tab.
- Docker ports are open to this computer only, since there is no login.

**Demo sign-off gate:** every box above ticked; D5 and D6 answered; script rehearsed twice from a clean reset, including once with the internet slow or off, since the base map needs it.

---

## 10. Phase 3 — Production exchange & live AIOps

**Changed 2026-12-24:** the remaining phases are built before the pitch to ESDS, with sample data that is clearly marked and easy to replace. The order is 3D → 3E → 3C → 3B. The app stays off the internet until 3B is done.

| Stage | Scope | Done when |
| :--- | :--- | :--- |
| **3A Identity & roles** | OIDC or SAML single sign-on. Roles: Presales, Ops Admin, Partner, Client Viewer. Server-side checks on every route. Partners see only their own records. Expiring, revocable RFQ links. Audit log of approvals and exports. Two-person approval for overlays. | A role-by-route test matrix passes, and the "Internal Demo Mode" label is removed. |
| **3B Production platform** | PostgreSQL for runtime data with migrations; atlas releases stay read-only and versioned. Hosting in an ESDS India site, TLS, secrets store, backups with a tested restore, monitoring, rate limits, external security test. | A restore drill and the security test pass. |
| **3C Market data pipeline** | Scheduled collectors for prices, power timelines and news, each with licence and terms checked. Changes land in a staging queue; a person approves; a new atlas version is published with its own hash. Pricing model retrained per version, with an accuracy floor. | One full refresh is published and rolled back cleanly. |
| **3D Commercial workflow** | CRM and ERP links, quote-to-contract, INR/USD invoicing with GST and FX policy, e-sign, client portal. | One real deal runs end to end without re-keying. |
| **3E SWARAJ Bodhi telemetry** | GPU use, NVLink/InfiniBand health, power and pilot benchmarks from ESDS clusters first, then partners by consent. Signed agents, tenant isolation, retention rules. | Pilot results arrive automatically and replace typed-in numbers. |

**Open before Phase 3:** identity provider, hosting site, ERP/CRM in use, legal basis for data collection, and an owner for each stage.

### 3A tasks

- [x] **3A.1 Sign-in.** OpenID Connect, server-side sessions (8 hours at most, 60 minutes idle), sign-out. Off by default (`AUTH_MODE=demo`).
- [x] **3A.2 Roles on every route.** One policy table; a route that is not listed is refused.
- [x] **3A.3 Partner scope.** Partners submit and see only their own provider's records.
- [x] **3A.4 Supplier links** expire, and can be withdrawn or renewed.
- [x] **3A.5 Audit log** of sign-ins, approvals, exports, sharing and access changes. Append-only.
- [x] **3A.6 Two-person approval** for live overlays. An Ops Admin who enters a submission counts as the first person.
- [x] **3A.7 Screens by role**, including a client page with fixed copies of shared files.
- [ ] **3A.8 Connect ESDS's real identity provider.** Tested only against a local test provider so far.

| Check | Result |
| :--- | :--- |
| Backend tests | 395 pass, 104 of them new, including every route against every role |
| Browser, sign-in on | Presales, two Ops Admins, partner, client, a user with no role, and an ended session |
| "Internal Demo Mode" label | Gone when sign-in is on; still shown in demo mode, where it is true |

Choices made: roles come only from the identity provider, and changes apply at the next sign-in. SAML is not built; OpenID Connect covers the same need. The app and the API must share a site. Rate limits, TLS and PostgreSQL stay in 3B, so do not expose the app yet.

### Rate card tasks

- [x] **RC.1 Card and samples.** GPU and service prices in rupees for 1, 3 and 5 years. Made-up samples until ESDS uploads its own.
- [x] **RC.2 Excel template and upload.** All problems listed at once; nothing changes until an Ops Admin confirms. Earlier cards are kept, and each change is in the audit log.
- [x] **RC.3 ESDS price in comparison and files.** Marked SAMPLE on screen, in Excel and on every PDF page. Left out of files shared with a client.
- [x] **RC.4 Rate Card page.** Prices a need and shows other companies' public prices for the same GPU.
- [ ] **RC.5 Real prices from ESDS.** Also confirm: does the card cover the Sydney site, and are prices before GST?

Choices made: the card covers ESDS sites in India. A contract uses the longest term it fully covers, so 24 months uses the 1-year price; under 12 months shows "Enterprise Quote". The card never changes the fit score or ranking, so ESDS cannot rise in the list through its own price.

### 3D tasks

- [x] **3D.1 Quotes.** Filled in from a priced need on the Rate Card, or typed by hand. A second person approves; editing or reopening clears the approval.
- [x] **3D.2 Contracts.** An accepted quote becomes a contract with nothing typed again. It keeps its own copy of the prices and the exchange rate.
- [x] **3D.3 Draft GST invoices.** One per month. CGST and SGST in Maharashtra, IGST in other states, no GST for clients abroad (USD). Every invoice says "DRAFT. NOT A TAX INVOICE."
- [x] **3D.4 PDFs and client sharing.** Quote, contract summary and draft invoice. A client can receive only an approved quote without sample prices.
- [x] **3D.5 Software links, sample only.** The app records what it would send to sales (CRM) and accounts (ERP) software. Nothing is sent.
- [ ] **3D.6 From ESDS:** legal name, GSTIN and address; finance approval of the GST rules, service code (SAC 998315) and 30-day payment terms; contract wording; CRM and ERP names and access; an e-sign provider.

Choices made: the app records a signature made elsewhere and does not sign anything. Months count from the start date, billed in advance. The real invoice and its number come from ESDS's accounts software, which must also handle e-invoicing, credit notes and tax deducted by the client. The rate card can be removed later without breaking this phase: only `sales.rate_card_price` uses it. No real client details go in before 3B.

### 3E tasks

- [x] **3E.1 Signed readings.** Each cluster signs its reports with its own key, and ESDS stores only the public key. A report can only add readings to its own cluster, and repeating one changes nothing.
- [x] **3E.2 GPU agent.** `scripts/gpu_agent.py` reads `nvidia-smi` and InfiniBand link states, and sends numbers only.
- [x] **3E.3 GPU Health page.** GPU use, power, faults and silent servers. A value that a cluster does not send shows "Not reported".
- [x] **3E.4 Automatic pilot results.** A pilot runs for 24 hours, then its result appears by itself, with how much of the time it covers. A real measured result replaces a typed-in one.
- [x] **3E.5 Partner consent and retention.** A partner's cluster needs recorded consent. Disconnecting deletes its readings. Readings are kept for 30 days (`TELEMETRY_KEEP_DAYS`).
- [x] **3E.6 Sample clusters.** Made-up readings for two ESDS sites, until the first real cluster is connected.
- [ ] **3E.7 On real ESDS machines:** test the agent on a GPU server with InfiniBand, choose the pilot test program and its settings, and agree the 30 days with ESDS.

Choices made: health uses only what the machines report, with no invented temperature limits. GPU health never changes a fit score, ranking or price. The agent does not yet read GPU fault (XID) or NVLink error counts, so those show "Not reported". Partners and clients cannot see this page yet. Real clusters can connect only after 3B, because the app stays off the internet until then.

### 3C tasks

- [x] **3C.1 Sources.** American Compute prices (free with attribution), Epoch AI site timelines (CC BY 4.0) and European Commission digital news (CC BY 4.0). All are official downloads. Each stays off until an Ops Admin confirms its terms.
- [x] **3C.2 Scheduled collection.** Every day, week or 30 days, or on request. A broken or incomplete file changes nothing.
- [x] **3C.3 Waiting list.** One entry per company or site, with old and new values. Large price moves and missing companies carry a warning.
- [x] **3C.4 Versions.** Publishing makes a new data file with its own hash and switches to it. Going back takes one click, and `data/` is never written.
- [x] **3C.5 Accuracy floor.** The pricing model is retrained for each version. A score under 0.70 stops the publication (the original scores 0.776).
- [ ] **3C.6 From ESDS:** confirm the use of the three sources, decide who checks changes, and choose Indian news sources with permission to reuse them.
- [ ] **3C.7 New companies.** The 20 December price file has 43 companies (243 prices) that we do not know. A person must classify each one, and there is no screen for that yet.

Choices made: the sources allow reuse, so real public data is used instead of samples. A full refresh was published and rolled back with the real files on 2026-12-25; the model scored 0.773 with all changes. The news feed is general, so many collections find nothing about AI infrastructure. New chip counts per site are not collected.

### 3B tasks

- [x] **3B.1 PostgreSQL.** The same code runs on SQLite (demo) and PostgreSQL (production), and all tests pass on both. Schema changes are numbered files, applied at startup.
- [x] **3B.2 Install package.** `deploy/` starts the web server, app, database and backups with one command, on any server with Docker.
- [x] **3B.3 Backups.** One a day. Each is restored into a test database before it counts. A full drill with damaged data passed on 2026-12-25.
- [x] **3B.4 Protection.** Request limits, HTTPS, strict browser rules, secrets in files, and containers without administrator rights. Unsafe settings stop the app from starting.
- [x] **3B.5 Monitoring.** A System Status page, a health address for monitoring tools, and error references that lead to the log entry.
- [x] **3B.6 Speed.** The load test found that 40 people opening the map together waited up to 20 seconds. Now it is under 1 second.
- [ ] **3B.7 From ESDS:** the server and web address, backup storage on another machine, the login provider, and who receives alerts.
- [ ] **3B.8 Outside security test** on the real server, and a restore drill there. Real client data only after both pass.

Choices made: one server, with at most a day of data lost in a disaster. A second server or continuous archiving can be added if ESDS needs it. Demo data is not moved to production, which starts empty. Known open item: `pillow`, used by the PDF tools, has a reported problem (CVE-2026-137940) without a fix yet. The app never opens images from outside, so the risk looks low; update it when a fix appears.

---

## 11. Order, dependencies and risks

```text
0.1 → 0.2 → 0.3 → 0.4 → 0.5 ─┐
      0.6 – 0.12 (after 0.1) ─┴→ 2C.1 → 2C.2 → 2C.3 → 2C.4 → 2D.1 → 2E → 3A → Rate card → 3D → 3E → 3C → 3B
                                                          └→ 2D.2 ─┘
```

| Risk | Response |
| :--- | :--- |
| A wrong compliance claim reaches a bank | Register with sources, "aligned" kept separate, D5 approval |
| Margin or partner identity leaks to a client | Client-safe by default, tests that read the actual file |
| Price data looks out of date at the demo | Refresh or show age bands; the 30-day mark falls on 31 Dec 2026 |
| Two sessions edit `ComparisonTCO.jsx` at once | One owner at a time; it is touched by 0.4, 0.5, 2C.3 and 2C.4 |
| App is exposed before login exists | Local or trusted network only until 3A |

### Rules for every task

1. Work on a branch; one task per commit where practical.
2. Write the failing test first for each finding.
3. Run the full test suite and the frontend build.
4. Check the changed screen in Light and Dark.
5. Confirm both data hashes are unchanged.
6. Tick the box here and update `AGENTS.md` if a rule or route changed.

### What changed from the previous roadmap

| Before | Now | Why |
| :--- | :--- | :--- |
| Phases 1–2B "100% done and verified" | "Built", with Stage 0 repairs | The audit reproduced faults in ranking, pricing and exports |
| Emerald / cobalt / amber rings | Neutral rings (D7) | Green is reserved for ESDS |
| Scorecard inputs: facility, residency, wrapper | Adds `sector` | RBI tags matter to a bank, not to every client |
| Overall score only | A residency gap blocks an overall Pass | Weights alone could pass a foreign site |
| Freshness routes in `partner_routes.py` | New `ops_routes.py` | Internal ops kept apart from the partner-facing form |
| One `tests/test_phase3.py` | `test_phase2c.py` and `test_phase2d.py` | Each stage can be signed off alone |
| Update `PHASES_ROADMAP.md` | Not created | One roadmap file only |

### Sources for regulatory notes

- [PIB: DPDP Rules 2025](https://pib.gov.in/PressReleasePage.aspx?PRID=2190655) · [PIB explainer (PDF)](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf) · [DPDP Act Schedule (secondary copy)](https://dpdpa.com/theschedule.html)
- [RBI FAQ: Storage of Payment System Data](https://www.rbi.org.in/Scripts/FAQDisplay.aspx?Id=130) · [RBI Commercial Banks – Managing Risks in Outsourcing Directions, 2025](https://www.rbi.org.in/scripts/BS_ViewMasDirections.aspx?id=13139) · [RBI IT Outsourcing Directions 2023 (superseded for commercial banks)](https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12486)
