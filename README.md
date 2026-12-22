# Global AI Factory Atlas — ESDS Software Solution

An end-to-end **Global AI Factory Intelligence, Matchmaking, TCO, and Blind RFQ Brokerage Operating System** for **ESDS Software Solution** (7 India sovereign cloud/data center facilities + 8,208-GPU NVIDIA B300 Sydney AI Factory).

## Architecture
- **Frontend (`frontend/`):** React 18, Vite, Tailwind CSS v3, MapLibre GL JS (`tiles.openfreemap.org/styles/dark`), Recharts, Lucide icons — Onyx & Champagne tactical command-center UI.
- **Backend (`backend/`):** FastAPI, Pydantic v2, deterministic sizing/scoring/TCO engine (`engine.py`), optional Gemini/Groq RFP PDF parser with regex fallback (`rfp_parser.py`), `openpyxl` 3-sheet Commercial BoQ exporter (`exporter.py`).
- **Databases:**
  - `data/processed/atlas.db` — **Strictly Read-Only** master intelligence DB (`?mode=ro`), 7 indexed tables (201 providers, 202 mapped facilities, 1,089 GPU cloud pricing rows, 625 Epoch AI ramp milestones, 276 chip quantity rows, 33 chip physics specs, 5 legal citations).
  - `backend/app_state.db` — **Read-Write** runtime DB (client briefs, Blind RFQ packs, vendor dispatches & quotes, Proof-of-Goodput pilot benchmarks). Seeded with 3 realistic sample briefs on first launch.

## Quickstart (Local Dev)

```powershell
# 1. Create Python venv & install backend deps
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt

# 2. Run automated test suite
.\.venv\Scripts\python.exe -m pytest -v

# 3. Start backend API (http://localhost:8000)
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000

# 4. Install & start frontend (http://localhost:5173)
$env:PATH = "$env:APPDATA\fnm\node-versions\v24.24.0\installation;$env:PATH"
cd frontend
npm install
npm run dev -- --port 5173
```

## Docker Compose

```bash
docker compose up --build
```
Mounts `data/` strictly read-only (`:ro`), exposing API on `:8000` and UI on `:5173`.

## 5 Application Views
1. **Global Compute War Room:** Dark vector map of 165 matchable sites (+ toggleable intel layers), overlapping-pin multi-selector across the 8 stacked metro hubs, `< Prev` / `Next >` keyboard nav, and slide-over Facility Dossier Drawer (Power Reality Bar, Epoch 2018–2030 ramp chart, clean vs flagged pricing, provenance).
2. **Client Requirement Portal & Match Mode:** Structured form + RFP PDF upload + 3 one-click demo presets (*Indian BFSI Sovereign Bank*, *Global Hybrid 70B Train + India Infer*, *Private 128-GPU GB200 Build-to-Own*), compiled BoM, 5-dimension Fit Scores, ESDS Native elevation, and dashed Champagne split-architecture arcs.
3. **Comparison Matrix, 3-Year TCO Simulator & Blind RFQ Deal Room:** Side-by-side 2–5 pin matrix, interactive sliders, Rent vs. Turnkey Build chart, Cost-of-Delay alert, styled 3-sheet `.xlsx` BoQ export, anonymized Blind RFQ dispatch with standalone `/vendor-quote/:token` submission portal, and Proof-of-Goodput pilot benchmark tracker.
4. **Global Pricing Directory:** All 201 providers, including a 1-click **`Unmapped Priced Clouds (91)`** filter exposing AmCompute providers without fake map pins.
5. **ESDS Executive Demand Radar:** Live aggregation of client demand vs. tracked supply by GPU SKU and region, pipeline value in USD & INR (₹ Cr), and strategic ESDS CapEx expansion guidance.

## Data Attribution
Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS. See the in-app **Sources & Provenance** modal for full citations and links.
