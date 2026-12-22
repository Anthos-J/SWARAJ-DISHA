# Global AI Factory Atlas — Master Data Pack (Reference for Antigravity & Claude)

Generated: 2026-12-21 | Verified v2 Audit: 2026-12-22
Status: Cleaned, deduplicated, relational master dataset — zero hallucinations, all integrity assertions passed.

## Workspace & Storage Boundary
- **Workspace root:** `AI_Factories/`
- **STRICTLY READ-ONLY (`data/`):** Never modify, overwrite, or write runtime records into `data/processed/atlas.db` or `data/processed/map_pins.geojson`. Open `atlas.db` in SQLite read-only URI mode (`?mode=ro`).
- **Runtime read-write state:** Store all user-created client briefs, shortlists, blind RFQs, vendor quotes, and pilot benchmarks in a separate SQLite database at `backend/app_state.db`.
- **Map input:** Feed `data/processed/map_pins.geojson` directly into MapLibre GL JS (e.g., `https://tiles.openfreemap.org/styles/dark`).

## SQLite Tables inside `data/processed/atlas.db` (7 Indexed Tables)
- `providers` (**201** unique canonical companies — **167** matchable, **34** excluded by default; **110** mapped, **91** unmapped)
- `facilities` (**202** verified deduplicated map pins across **45** clean countries — **165** matchable, **37** intel-only toggles; mirrored in `map_pins.geojson`)
- `compute_offerings` (**1,089** GPU pricing rows from American Compute — **1,021** clean, **68** flagged `is_outlier_flagged = 1`)
- `facility_timelines` (**625** Epoch AI 2018–2030 ramp milestones, 100% joined to `EPC_*` facilities)
- `facility_chip_quantities` (**276** Epoch AI chip-count entries, 100% joined to `EPC_*` facilities)
- `chip_specs` (**33** accelerator specs: TDP watts, HBM GB, bandwidth, H100e multiplier, approx. chip USD cost)
- `data_sources_attribution` (**5** mandatory licensing & citation records for the app footer)

## Non-Negotiable Guardrails
- **Matchability isolation:** NEVER match or recommend `is_matchable = 0` rows by default (`captive_intel`, `depin_marketplace`, `consumer_only_cloud`). Show them on the map only via user toggles, and NEVER recommend `captive_intel` under any circumstance.
- **Pricing hygiene:** ALWAYS filter `is_outlier_flagged = 0` in `compute_offerings` when computing TCO, min prices, medians, or rankings. Display flagged rows in the Dossier UI only with a warning showing `flag_reason`.
- **Interconnect rule:** `1,012` pricing rows have `interconnect = 'unverified_confirm_rfq'` (`44` InfiniBand, `20` NVLink, `13` RoCE / Ethernet). NEVER treat `'unverified_confirm_rfq'` as "No InfiniBand" or disqualify providers for it — surface it as `"Confirm via RFQ"`.
- **Coordinate honesty:** ALWAYS display `coord_precision` inside the Facility Dossier Drawer (`city_county_verified`: 101, `exact_city`: 56, `amcompute_region_centroid`: 18, `metro_hub`: 14, `capital_country_level`: 11, `hq_verified`: 2).
- **Unmapped priced providers (91):** Listed in `data/bridge/providers_needing_hq_coords.csv` and stored in `providers` (`has_map_pin = 0`) + `compute_offerings`. Expose them in the Global Pricing Directory tab — do NOT invent fake map coordinates for them.
- **No fabricated nulls:** When `energized_mw`, `peak_planned_mw`, or pricing is `NULL`, display `"Undisclosed"` or `"Enterprise Quote"` honestly.
- **Mandatory Footer Attribution:** `Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS` (sourced from `data_sources_attribution`).

## Map UX Requirement: 8 Overlapping Metro Coordinates
Exactly **8** `(lat, lng)` coordinates host 2–3 distinct facilities each:
1. Sydney (`-33.8688, 151.2093`): `ESDS_001, APAC_001`
2. Mumbai (`19.0760, 72.8777`): `IND_005, IND_006, OEM_016`
3. India Region (`20.5937, 78.9629`): `AMC_001, AMC_008`
4. Noida (`28.5355, 77.3910`): `ESDS_006, IND_003, IND_007`
5. New York (`40.7128, -74.0060`): `OEM_014, AMC_011`
6. Vienna (`48.2082, 16.3738`): `EU_AIF_008, AMC_007`
7. Frankfurt (`50.1109, 8.6821`): `AMC_013, AMC_020`
8. Amsterdam (`52.3676, 4.9041`): `OEM_018, AMC_015`

Use MapLibre `queryRenderedFeatures` multi-pin click popovers (or clustering) so every overlapping facility is selectable and never hidden behind another pin.

## Verified v2 Data Fixes Already Baked Into `atlas.db`
- Normalized all country strings (**45** clean countries; zero mixed `USA`/`United States` or regional labels).
- Fixed 3DS Outscale (`AMC_016`) `eu-west-2` to Paris/Aubergenville, France and Evroc (`AMC_006`) to Stockholm, Sweden.
- Updated `ESDS_007` (ESDS - CEL Ghaziabad Green DC) with verified `30.0 MW` planned capacity.
- Merged 3 cross-source duplicate sites (`Stargate UAE`, `YTL Johor`, `Firmus Southgate Melbourne`) so MW totals never double-count.
- Excluded raw `data_center_chillers.csv` and `data_center_cooling_towers.csv` (standalone HVAC catalogs with no foreign key to facilities).
