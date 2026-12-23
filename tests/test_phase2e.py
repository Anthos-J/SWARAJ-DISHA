"""Phase 2E: branding, attribution, input limits, error safety and the demo reset."""

from __future__ import annotations

import io
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend import db, rfp_parser
from backend.config import ATTRIBUTION
from backend.schemas import MAX_BRIEF_CHARS
from scripts import demo_reset

SITES = ["ESDS_002", "IND_001"]
SCENARIO = {"gpu_label": "B300", "gpu_count": 64, "wholesale_usd_hr": 4.0, "fx_usd_to_inr": 90}


def test_api_title_is_branded(test_client: TestClient) -> None:
    assert test_client.get("/openapi.json").json()["info"]["title"] == "SWARAJ DISHA API"


def test_health_shows_no_file_paths(test_client: TestClient) -> None:
    resp = test_client.get("/api/health")
    assert resp.status_code == 200 and "path" not in resp.json()["atlas_db"]
    for leak in (".db", str(db.REPO_ROOT.name), "\\\\", "/processed"):
        assert leak not in resp.text


@pytest.mark.parametrize("scenario, rate", [(None, "₹85 per USD"), (SCENARIO, "₹90 per USD")])
def test_every_excel_sheet_has_brand_attribution_and_rate(
    test_client: TestClient, scenario: Any, rate: str
) -> None:
    resp = test_client.post(
        "/api/export/boq", json={"facility_ids": SITES, "brokerage_scenario": scenario}
    )
    book = load_workbook(io.BytesIO(resp.content))
    assert len(book.sheetnames) == (4 if scenario else 3)
    for sheet in book:
        text = "\n".join(str(c.value) for row in sheet.iter_rows() for c in row if c.value)
        assert "SWARAJ DISHA" in text and ATTRIBUTION in text, sheet.title
        assert rate in text and "planning assumption" in text, sheet.title


LONG = "x" * 201


@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/briefs/match", {"requested_gpu": LONG}),
        ("/api/briefs/match", {"residency_country": LONG}),
        ("/api/briefs/match", {"compliance_required": ["RBI"] * 31}),
        ("/api/briefs/match", {"compliance_required": [LONG]}),
        ("/api/briefs/match", {"raw_input_text": "x" * (MAX_BRIEF_CHARS + 1)}),
        ("/api/briefs/match", {"max_budget_usd": 1e300}),
        ("/api/compare/evaluate", {"facility_ids": SITES, "client_name": LONG}),
        ("/api/compare/evaluate", {"facility_ids": [LONG]}),
        ("/api/compare/evaluate", {"facility_ids": SITES, "target_region": LONG}),
        ("/api/export/boq", {"facility_ids": SITES, "brokerage_items": [{}] * 21}),
        ("/api/export/proposal-pdf", {"facility_ids": SITES, "client_name": LONG}),
        ("/api/sovereignty/scorecard", {"facility_ids": [LONG]}),
        ("/api/rfq/create", {"facility_ids": SITES, "client_label": LONG}),
        ("/api/rfq/create", {"facility_ids": SITES, "compliance_required": ["a"] * 31}),
        ("/api/rfq/create", {"facility_ids": SITES, "cluster_power_mw": 1e300}),
    ],
)
def test_oversized_input_is_refused(test_client: TestClient, path: str, body: Any) -> None:
    assert test_client.post(path, json=body).status_code == 422


@pytest.mark.parametrize("url", ["/api/map?search=", "/api/providers?search=", "/api/map?gpu="])
def test_query_text_is_limited(test_client: TestClient, url: str) -> None:
    assert test_client.get(url + "x" * 200).status_code == 200
    assert test_client.get(url + "x" * 201).status_code == 422


@pytest.mark.parametrize("body", [b"{not json", b"\xff\xfe", b"[1]", b"null"])
def test_bad_json_is_a_clear_client_error(test_client: TestClient, body: bytes) -> None:
    resp = test_client.post(
        "/api/briefs/parse", content=body, headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 422 and "JSON" in resp.json()["detail"]


def test_long_brief_text(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "64 B300 GPUs in India. "
    longest = text + "x" * (MAX_BRIEF_CHARS - len(text))
    ok = test_client.post("/api/briefs/parse", json={"raw_text": longest})
    assert ok.status_code == 200 and ok.json()["spec"]["requested_gpu_count"] == 64
    assert test_client.post("/api/briefs/parse", json={"raw_text": longest + "x"}).status_code == 413
    assert test_client.post("/api/briefs/parse", data={"raw_text": longest + "x"}).status_code == 413

    monkeypatch.setattr(rfp_parser, "extract_text_from_pdf", lambda _: longest + "tail")
    pdf = test_client.post("/api/briefs/parse", files={"file": ("a.pdf", b"%PDF", "application/pdf")})
    assert pdf.status_code == 200 and "200,000" in " ".join(pdf.json()["warnings"])


def test_pdf_failure_does_not_leak_the_reason(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: bytes) -> str:
        raise RuntimeError("C:/secret/path")

    monkeypatch.setattr(rfp_parser, "extract_text_from_pdf", broken)
    resp = test_client.post("/api/briefs/parse", files={"file": ("a.pdf", b"x", "application/pdf")})
    assert resp.status_code == 200 and "secret" not in resp.text
    assert "could not be read" in " ".join(resp.json()["warnings"])


@pytest.mark.parametrize("text", ["' OR 1=1 --", '"; DROP TABLE client_briefs; --', "%", "\x00"])
def test_sql_text_is_only_data(test_client: TestClient, text: str) -> None:
    for url in ("/api/map", "/api/providers"):
        assert test_client.get(url, params={"search": text}).status_code == 200
    assert test_client.get("/api/map", params={"search": "' OR 1=1 --"}).json()["features"] == []
    for body in ({"facility_ids": [text]}, {"facility_ids": SITES, "brief_id": text}):
        assert test_client.post("/api/rfq/create", json=body).status_code in (200, 400)
    assert test_client.get("/api/briefs").json()["count"] == 3


# ── Demo reset ──


def fill(path: Path) -> None:
    """Leave one row in every table, plus an issued LIVE number."""
    with db.get_state_conn(path) as conn:
        conn.executescript(
            """
            INSERT INTO client_briefs VALUES ('BRF_X','Secret Bank',1,'t','{}','{}','[]',NULL,1,'2026');
            INSERT INTO rfq_packs (rfq_id, brief_id, anonymized_code, spec_snapshot_json, created_at)
              VALUES ('RFQ_X','BRF_X','ESDS-BLIND-X','{}','2026');
            INSERT INTO rfq_dispatches (dispatch_id, rfq_id, token, facility_id, provider_id,
              provider_name, updated_at)
              VALUES ('D','RFQ_X','tok','LIVE_007','P','N','2026');
            """
        )


@pytest.fixture
def demo(state_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(demo_reset, "DEMO_DB", state_db)
    monkeypatch.setattr(demo_reset, "BACKUP_DIR", tmp_path / "backups")
    fill(state_db)
    return state_db


def answer(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt="": text)


def ids(path: Path, table: str, column: str) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute(f"SELECT {column} FROM {table} ORDER BY 1")]
    finally:
        conn.close()


def test_reset_backs_up_and_restores_the_samples(
    demo: Path, monkeypatch: pytest.MonkeyPatch, test_client: TestClient
) -> None:
    answer(monkeypatch, "RESET")
    assert demo_reset.main() == 0
    assert ids(demo, "client_briefs", "brief_id") == [f"BRF_SEED_00{n}" for n in (1, 2, 3)]
    assert ids(demo, "rfq_packs", "rfq_id") == ids(demo, "rfq_dispatches", "token") == []
    (backup,) = demo_reset.BACKUP_DIR.iterdir()
    assert "BRF_X" in ids(backup, "client_briefs", "brief_id")
    assert ids(backup, "rfq_dispatches", "token") == ["tok"]
    assert test_client.get("/api/briefs").json()["count"] == 3  # a running server carries on
    with db.get_state_conn(demo) as conn:
        assert db.next_live_facility_id(conn) == "LIVE_008"  # numbers are never reused

    assert demo_reset.main() == 0
    assert len(list(demo_reset.BACKUP_DIR.iterdir())) == 2


@pytest.mark.parametrize("reply", ["", "y", "yes", "reset"])
def test_reset_needs_the_exact_word(
    demo: Path, monkeypatch: pytest.MonkeyPatch, reply: str
) -> None:
    answer(monkeypatch, reply)
    assert demo_reset.main() == 1
    assert "RFQ_X" in ids(demo, "rfq_packs", "rfq_id") and not demo_reset.BACKUP_DIR.exists()


def test_reset_without_a_keyboard_changes_nothing(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def closed(_prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    assert demo_reset.main() == 1 and "RFQ_X" in ids(demo, "rfq_packs", "rfq_id")


def test_reset_refuses_any_other_path(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer(monkeypatch, "RESET")
    monkeypatch.setattr(demo_reset, "DEMO_DB", tmp_path / "other.db")
    assert demo_reset.main() == 2
    assert "RFQ_X" in ids(demo, "rfq_packs", "rfq_id") and not demo_reset.BACKUP_DIR.exists()


def test_real_reset_target_is_the_project_database() -> None:
    assert demo_reset.DEMO_DB == db.REPO_ROOT / "backend" / "app_state.db"


def test_failed_reset_never_touches_the_live_data(demo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = db.init_state_db

    def fails_when_seeding(path: Path, seed: bool = True) -> None:
        if seed:
            raise RuntimeError("seed failed")
        real(path, seed=False)

    before = demo.read_bytes()
    monkeypatch.setattr(db, "init_state_db", fails_when_seeding)
    with pytest.raises(RuntimeError, match="seed failed"):
        demo_reset.reset()
    assert demo.read_bytes() == before and db.STATE_DB_PATH == demo
    assert "BRF_X" in ids(demo, "client_briefs", "brief_id")


def test_process_killed_during_reset_keeps_the_data(demo: Path, tmp_path: Path) -> None:
    code = (
        "import os, sys; from pathlib import Path; from scripts import demo_reset as r\n"
        "r.DEMO_DB = Path(sys.argv[1]); r.BACKUP_DIR = Path(sys.argv[2])\n"
        "real = r.db.init_state_db\n"
        "r.db.init_state_db = lambda p, seed=True: os._exit(9) if seed else real(p, seed=False)\n"
        "r.reset()"
    )
    args = [sys.executable, "-c", code, str(demo), str(tmp_path / "b")]
    env = {**os.environ, "STATE_DB_PATH": str(demo)}
    assert subprocess.run(args, cwd=db.REPO_ROOT, env=env, timeout=60).returncode == 9
    assert "BRF_X" in ids(demo, "client_briefs", "brief_id")


def test_reset_works_without_an_existing_database(demo: Path) -> None:
    demo.unlink()
    assert demo_reset.reset() is None
    assert len(ids(demo, "client_briefs", "brief_id")) == 3


def test_busy_database_is_reported(demo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answer(monkeypatch, "RESET")

    def locked() -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(demo_reset, "reset", locked)
    assert demo_reset.main() == 3
