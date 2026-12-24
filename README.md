# SWARAJ DISHA — Global AI Factory Atlas (ESDS Software Solution)

An end-to-end **Global AI Factory Intelligence, Matchmaking, TCO, and Blind RFQ Brokerage Operating System** for **ESDS Software Solution** (7 India sovereign cloud/data center facilities + 8,208-GPU NVIDIA B300 Sydney AI Factory).

## Architecture
- **Frontend (`frontend/`):** React 18, Vite, Tailwind CSS v3, MapLibre GL JS, Recharts, Lucide icons. Light theme by default, with a one-click Onyx & Champagne dark theme. The base map comes from CARTO; if it fails, the app tries OpenFreeMap, then a plain background, so pins and rings still work offline.
- **Backend (`backend/`):** FastAPI, Pydantic v2, deterministic sizing/scoring/TCO engine (`engine.py`), optional Gemini/Groq RFP PDF parser with regex fallback (`rfp_parser.py`), `openpyxl` Commercial BoQ exporter (`exporter.py`: 3 client-safe sheets, plus an internal margin sheet only when asked for), and a `reportlab` client proposal PDF (`pdf_exporter.py`).
- **Databases:**
  - `data/processed/atlas.db` — **Strictly Read-Only** master intelligence DB (`?mode=ro`), 7 indexed tables (201 providers, 202 mapped facilities, 1,089 GPU cloud pricing rows, 625 Epoch AI ramp milestones, 276 chip quantity rows, 33 chip physics specs, 5 legal citations).
  - `backend/app_state.db` — **Read-Write** runtime DB (client briefs, Blind RFQ packs, vendor dispatches & quotes, Proof-of-Goodput pilot benchmarks). Seeded with 3 realistic sample briefs on first launch.

On your own computer the app starts in demo mode, which has no sign-in. Use it only on a local or trusted network. For real use, see [Sign-in and roles](#sign-in-and-roles) and [deploy/README.md](deploy/README.md).

## Quickstart (Local Dev)

```powershell
# 1. Create Python venv & install the exact locked backend versions
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.lock

# 2. Run automated test suite
.\.venv\Scripts\python.exe -m pytest -v

# 3. Start backend API (http://localhost:8000)
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000

# 4. Install & start frontend (http://localhost:5173)
$env:PATH = "$env:APPDATA\fnm\node-versions\v24.24.0\installation;$env:PATH"
cd frontend
npm.cmd ci
npm.cmd run dev -- --port 5173
```

If port 8000 is taken (Docker Desktop often holds it), run the API on 8010 and point the frontend at it:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8010
$env:VITE_API_URL = "http://127.0.0.1:8010"; npm.cmd run dev -- --port 5173 --host 127.0.0.1
```

Frontend checks, run in `frontend/`: `npm.cmd test` and `npm.cmd run build`. GitHub Actions runs the backend tests, frontend tests and build on every push to `main` and every pull request.

### Changing a Python dependency

Edit `backend/requirements.txt`, then rebuild the lock file and commit both:

```powershell
uv pip compile backend/requirements.txt -o backend/requirements.lock --universal --python-version 3.12 --generate-hashes
```

## Demo

`DEMO_SCRIPT.md` has the 3-minute click path and a fallback for each step. Reset the demo data first:

```powershell
.\.venv\Scripts\python.exe scripts\demo_reset.py
```

It asks you to type `RESET`, saves a backup in `backend/backups/`, and works only on `backend/app_state.db`.

## Sign-in and roles

`AUTH_MODE=demo` (the default) has no sign-in and gives everyone every role. Use it only on your own computer.

`AUTH_MODE=oidc` turns on single sign-on with any OpenID Connect provider (for example Entra ID, Okta or Keycloak):

1. At the provider, register a confidential web app. Its redirect address is `<API address>/api/auth/callback`.
2. Create one group or role for each SWARAJ DISHA role and send them in the ID token.
3. Fill in the sign-in settings listed in `.env.example`, then start the backend. It refuses to start if a value is missing or unsafe.

| Role | Can do |
| :--- | :--- |
| Presales | Atlas, matching, comparison, RFQs, exports and sharing files with clients |
| Ops Admin | Everything Presales can, plus partner approvals, people, freshness checks and the audit log |
| Partner | Submit capacity for their own provider and see their own submissions |
| Client Viewer | Download files shared with them |

- Suppliers never sign in. Each one has a private quote link that expires after `RFQ_LINK_DAYS` (14 by default) and can be withdrawn or renewed.
- An Ops Admin links a partner to their provider in Partner Ops → People, after the partner's first sign-in.
- Two different ESDS people must agree before partner capacity goes live. In demo mode one click is enough.
- Role changes at the provider apply at the next sign-in. To cut access at once, use Partner Ops → People → Turn off.
- The app and the API must share a site (for example `disha.example.com` and `api.example.com`), or the browser drops the session cookie.

This does not make the app ready for the internet. TLS, rate limits, PostgreSQL and a security test come in Phase 3B.

## ESDS rate card

The **Rate Card** page shows ESDS prices for 1, 3 and 5 years. It starts with made-up prices, marked SAMPLE on screen and in every file. To use real prices:

1. Select **Download as Excel**.
2. Fill in the GPU and service prices in rupees, before GST. Leave a price empty for "Enterprise Quote". Delete rows ESDS does not sell.
3. On the first sheet, change Status to `REAL`.
4. An Ops Admin selects **Upload filled-in Excel**. The app lists anything to fix, then asks before it replaces the prices.

To undo, upload the earlier Excel file again. A demo reset brings the samples back.

## Sales and billing

The **Sales & Billing** page takes one deal from start to finish:

1. On the Rate Card, price a need and select **Make a quote from this**. Or select **New quote** and type the prices in.
2. An Ops Admin approves the quote. With sign-in on, this must be someone other than the last person who edited it.
3. When the client agrees, select **Client accepted**. The quote becomes a contract.
4. An Ops Admin records the signature, then prepares and approves a draft invoice for each month.

Use sample clients only until Phase 3B. Invoices are drafts, not tax invoices. **Software links** shows what would go to ESDS's sales and accounts software; nothing is sent. ESDS's company and tax details are in `backend/reference/seller_profile.json`, and ESDS finance must confirm them.

## GPU health

The **GPU Health** page shows how busy the connected GPUs are, their power use and any faults. It shows made-up readings, marked SAMPLE, until a real cluster is connected. To connect one (after Phase 3B, when the app has an `https://` address):

1. On a GPU server, install Python 3.10+ and `cryptography`, and copy `scripts/gpu_agent.py` there.
2. Create the cluster's key: `python gpu_agent.py key --key-file cluster.key`
3. An Ops Admin selects **Connect a cluster** and pastes the public key. A partner's cluster also needs its written consent.
4. Copy the key file to every server of the cluster and start the agent with the command the page shows.

For a pilot, open the RFQ in the Deal Room, then **Pilot Results** and **Start 24-hour pilot**. The test program writes its results to a file, and the agent sends them with `--results` (format at the top of the script). The result appears by itself after 24 hours.

## Market data

Open **Partner Ops**, then **Market Data** (Ops Admin only).

1. Turn a source on after reading its terms, then select **Collect now**. It also collects by itself on the schedule you choose.
2. Check the changes. Approve or reject each one, or approve all that have no warnings.
3. Select **Publish**. This makes a new data version and everyone starts using it.

To go back, select **Use version** beside an earlier one. Versions are stored in `backend/atlas_versions/`, beside the runtime database, so back up both together. The original in `data/` never changes. The schedule runs only while the backend is running.

## Docker Compose

```bash
docker compose up
```
Mounts `data/` strictly read-only (`:ro`), with the API on `127.0.0.1:8000` and the UI on `127.0.0.1:5173`. Only this computer can reach them. The first start downloads packages and takes a few minutes.

## Production

[deploy/README.md](deploy/README.md) explains how to install the whole product on a server: PostgreSQL, HTTPS, daily tested backups and monitoring.

The runtime database is the file `backend/app_state.db`, or PostgreSQL when `DATABASE_URL` is set. Both run the same tests. To run them on PostgreSQL, start a server made only for testing:

```powershell
docker run -d --rm --name disha-test-db -e POSTGRES_PASSWORD=test-only -p 127.0.0.1:55432:5432 postgres:17-alpine
$env:TEST_DATABASE_URL = "postgresql://postgres:test-only@127.0.0.1:55432"; .\.venv\Scripts\python.exe -m pytest -q
```

To change the database structure, add a numbered file to `backend/migrations/`. It is applied at the next start.

## 8 Application Views
1. **Global Compute War Room:** Vector map of 165 matchable sites (+ toggleable intel layers), overlapping-pin multi-selector across the 8 stacked metro hubs, `< Prev` / `Next >` keyboard nav, estimated latency rings from 7 hubs, and slide-over Facility Dossier Drawer (Power Reality Bar, Epoch 2018–2030 ramp chart, clean vs flagged pricing, provenance).
2. **Client Requirement Portal & Match Mode:** Structured form + RFP PDF upload + 3 one-click demo presets (*Indian BFSI Sovereign Bank*, *Global Hybrid 70B Train + India Infer*, *Private 128-GPU GB200 Build-to-Own*), compiled BoM, 5-dimension Fit Scores, ESDS Native elevation, and dashed Champagne split-architecture arcs.
3. **Comparison Matrix, 3-Year TCO Simulator & Blind RFQ Deal Room:** Side-by-side 2–5 pin matrix, interactive sliders, Rent vs. Turnkey Build chart, Cost-of-Delay alert, `.xlsx` BoQ and proposal PDF exports, sovereignty scorecard, anonymized Blind RFQ dispatch with standalone `/vendor-quote/:token` submission portal, and Proof-of-Goodput pilot benchmark tracker.
4. **Global Pricing Directory:** All 201 providers, including a 1-click **`Unmapped Priced Clouds (91)`** filter exposing AmCompute providers without fake map pins.
5. **ESDS Executive Demand Radar:** Live aggregation of client demand vs. tracked supply by GPU SKU and region, pipeline value in USD & INR (₹ Cr), and strategic ESDS CapEx expansion guidance.
6. **ESDS Rate Card:** ESDS prices for 1, 3 and 5 years, a price for a client's need, and other companies' public prices beside it.
7. **Sales & Billing:** quotes, contracts and draft GST invoices, with sample data.
8. **GPU Health:** GPU use, power and faults of connected clusters, with sample readings.

## Data Attribution
Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS. See the in-app **Sources & Provenance** modal for full citations and links.
