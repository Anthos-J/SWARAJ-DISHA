# SWARAJ DISHA — Global AI Factory Atlas (ESDS Software Solution)

An end-to-end **Global AI Factory Intelligence, Matchmaking, TCO, and Blind RFQ Brokerage Operating System** for **ESDS Software Solution** (7 India sovereign cloud/data center facilities + 8,208-GPU NVIDIA B300 Sydney AI Factory).

## Architecture
- **Frontend (`frontend/`):** React 18, Vite, Tailwind CSS v3, MapLibre GL JS, Recharts, Lucide icons. Light theme by default, with a one-click Onyx & Champagne dark theme. The base map comes from CARTO; if it fails, the app tries OpenFreeMap, then a plain background, so pins and rings still work offline.
- **Backend (`backend/`):** FastAPI, Pydantic v2, deterministic sizing/scoring/TCO engine (`engine.py`), optional Gemini/Groq RFP PDF parser with regex fallback (`rfp_parser.py`), `openpyxl` Commercial BoQ exporter (`exporter.py`: 3 client-safe sheets, plus an internal margin sheet only when asked for), and a `reportlab` client proposal PDF (`pdf_exporter.py`).
- **Databases:**
  - `data/processed/atlas.db` — **Strictly Read-Only** master intelligence DB (`?mode=ro`), 7 indexed tables (201 providers, 202 mapped facilities, 1,089 GPU cloud pricing rows, 625 Epoch AI ramp milestones, 276 chip quantity rows, 33 chip physics specs, 5 legal citations).
  - `backend/app_state.db` — **Read-Write** runtime DB (client briefs, Blind RFQ packs, vendor dispatches & quotes, Proof-of-Goodput pilot benchmarks). Seeded with 3 realistic sample briefs on first launch.

There is no login yet. Run the app only on a local or trusted network.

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

## Docker Compose

```bash
docker compose up
```
Mounts `data/` strictly read-only (`:ro`), with the API on `127.0.0.1:8000` and the UI on `127.0.0.1:5173`. Only this computer can reach them. The first start downloads packages and takes a few minutes.

## 5 Application Views
1. **Global Compute War Room:** Vector map of 165 matchable sites (+ toggleable intel layers), overlapping-pin multi-selector across the 8 stacked metro hubs, `< Prev` / `Next >` keyboard nav, estimated latency rings from 7 hubs, and slide-over Facility Dossier Drawer (Power Reality Bar, Epoch 2018–2030 ramp chart, clean vs flagged pricing, provenance).
2. **Client Requirement Portal & Match Mode:** Structured form + RFP PDF upload + 3 one-click demo presets (*Indian BFSI Sovereign Bank*, *Global Hybrid 70B Train + India Infer*, *Private 128-GPU GB200 Build-to-Own*), compiled BoM, 5-dimension Fit Scores, ESDS Native elevation, and dashed Champagne split-architecture arcs.
3. **Comparison Matrix, 3-Year TCO Simulator & Blind RFQ Deal Room:** Side-by-side 2–5 pin matrix, interactive sliders, Rent vs. Turnkey Build chart, Cost-of-Delay alert, `.xlsx` BoQ and proposal PDF exports, sovereignty scorecard, anonymized Blind RFQ dispatch with standalone `/vendor-quote/:token` submission portal, and Proof-of-Goodput pilot benchmark tracker.
4. **Global Pricing Directory:** All 201 providers, including a 1-click **`Unmapped Priced Clouds (91)`** filter exposing AmCompute providers without fake map pins.
5. **ESDS Executive Demand Radar:** Live aggregation of client demand vs. tracked supply by GPU SKU and region, pipeline value in USD & INR (₹ Cr), and strategic ESDS CapEx expansion guidance.

## Data Attribution
Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS. See the in-app **Sources & Provenance** modal for full citations and links.
