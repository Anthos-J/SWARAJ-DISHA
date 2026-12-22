"""Data integrity and non-negotiable guardrail tests against read-only atlas.db."""

from __future__ import annotations

import json
import sqlite3

import pytest

from backend.db import ATLAS_DB_PATH, MAP_GEOJSON_PATH, get_atlas_conn, get_atlas_ro_uri
from backend.engine import load_clean_offerings, run_match
from backend.schemas import ClientBriefInput


def test_atlas_db_opens_windows_safe_read_only_uri() -> None:
    uri = get_atlas_ro_uri(ATLAS_DB_PATH)
    assert uri.startswith("file:///")
    assert uri.endswith("?mode=ro")

    with get_atlas_conn() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO data_sources_attribution (source_name) VALUES ('should_fail')"
            )


def test_table_counts_and_geojson_parity() -> None:
    with get_atlas_conn() as conn:
        counts = {
            t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            for t in (
                "providers",
                "facilities",
                "compute_offerings",
                "facility_timelines",
                "facility_chip_quantities",
                "chip_specs",
                "data_sources_attribution",
            )
        }

    assert counts["providers"] == 201
    assert counts["facilities"] == 202
    assert counts["compute_offerings"] == 1089
    assert counts["facility_timelines"] == 625
    assert counts["facility_chip_quantities"] == 276
    assert counts["chip_specs"] == 33
    assert counts["data_sources_attribution"] == 5

    gj = json.loads(MAP_GEOJSON_PATH.read_text(encoding="utf-8"))
    assert gj["type"] == "FeatureCollection"
    assert len(gj["features"]) == counts["facilities"]


def test_foreign_key_integrity() -> None:
    with get_atlas_conn() as conn:
        orphan_fac = conn.execute(
            """
            SELECT COUNT(*) FROM facilities f
            LEFT JOIN providers p ON f.provider_id = p.provider_id
            WHERE p.provider_id IS NULL
            """
        ).fetchone()[0]
        orphan_off = conn.execute(
            """
            SELECT COUNT(*) FROM compute_offerings o
            LEFT JOIN providers p ON o.provider_id = p.provider_id
            WHERE p.provider_id IS NULL
            """
        ).fetchone()[0]
        orphan_tl = conn.execute(
            """
            SELECT COUNT(*) FROM facility_timelines t
            LEFT JOIN facilities f ON t.facility_id = f.facility_id
            WHERE f.facility_id IS NULL
            """
        ).fetchone()[0]
        orphan_cq = conn.execute(
            """
            SELECT COUNT(*) FROM facility_chip_quantities c
            LEFT JOIN facilities f ON c.facility_id = f.facility_id
            WHERE f.facility_id IS NULL
            """
        ).fetchone()[0]

    assert orphan_fac == 0
    assert orphan_off == 0
    assert orphan_tl == 0
    assert orphan_cq == 0


def test_outlier_offerings_strictly_excluded() -> None:
    with get_atlas_conn() as conn:
        flagged_cnt = conn.execute(
            "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 1"
        ).fetchone()[0]
        clean_cnt = conn.execute(
            "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 0"
        ).fetchone()[0]
    assert flagged_cnt == 68
    assert clean_cnt == 1021

    clean = load_clean_offerings()
    assert len(clean) == 1021
    assert all(int(r["is_outlier_flagged"]) == 0 for r in clean)


def test_non_matchable_and_captive_never_recommended() -> None:
    # Default match must exclude captive_intel, depin_marketplace, consumer_only_cloud
    default_res = run_match(
        ClientBriefInput(
            workload_type="pre_training",
            requested_gpu="B300",
            requested_gpu_count=64,
            ownership_mode="either",
        ),
        top_k=200,
    )
    default_buckets = {m.supply_bucket for m in default_res.matches}
    assert "captive_intel" not in default_buckets
    assert "depin_marketplace" not in default_buckets
    assert "consumer_only_cloud" not in default_buckets

    # Even with explicit toggles ON, captive_intel MUST NEVER appear
    toggled_res = run_match(
        ClientBriefInput(
            workload_type="pre_training",
            requested_gpu="H100 SXM",
            requested_gpu_count=32,
            ownership_mode="either",
            include_depin=True,
            include_consumer=True,
        ),
        top_k=250,
    )
    assert all(m.supply_bucket != "captive_intel" for m in toggled_res.matches)


def test_eight_overlapping_metro_coordinates_present() -> None:
    with get_atlas_conn() as conn:
        overlaps = conn.execute(
            """
            SELECT lat, lng, COUNT(*) AS c
            FROM facilities
            GROUP BY lat, lng
            HAVING c > 1
            """
        ).fetchall()
    assert len(overlaps) == 8
