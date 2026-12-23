"""Pytest fixtures that keep every test away from real runtime data.

Every test gets its own seeded copy of app_state.db. The variables below are set before the
backend is imported, so `.env` can neither point tests at a real database nor let them call
a paid LLM, and no module can pick up the real path by value.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="atlas_tests_"))
os.environ["STATE_DB_PATH"] = str(_TEST_DIR / "session_state.db")
os.environ["AUTH_MODE"] = "demo"
os.environ["RFQ_LINK_DAYS"] = "14"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["USD_TO_INR_RATE"] = "85.0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import db  # noqa: E402
from backend.main import app  # noqa: E402

REAL_STATE_DB = db.REPO_ROOT / "backend" / "app_state.db"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="session", autouse=True)
def _protect_real_data() -> Iterator[None]:
    """Fail the run if a test changes data/ or creates the real runtime database."""
    before = {p: sha256(p) for p in (db.ATLAS_DB_PATH, db.MAP_GEOJSON_PATH)}
    real_db_existed = REAL_STATE_DB.exists()
    db.init_state_db(seed=True)
    yield
    after = {p: sha256(p) for p in before}
    created_real_db = not real_db_existed and REAL_STATE_DB.exists()
    shutil.rmtree(_TEST_DIR, ignore_errors=True)
    assert after == before, "A test changed read-only files in data/."
    assert not created_real_db, "A test created the real backend/app_state.db."


@pytest.fixture(autouse=True)
def state_db(
    _protect_real_data: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Give each test a fresh copy of the seeded database, whatever order tests run in."""
    path = tmp_path / "app_state.db"
    shutil.copyfile(_TEST_DIR / "session_state.db", path)
    monkeypatch.setattr(db, "STATE_DB_PATH", path)
    return path


@pytest.fixture(scope="module")
def test_client(_protect_real_data: None) -> Iterator[TestClient]:
    """FastAPI TestClient with startup events. The DB path is resolved on each request."""
    with TestClient(app) as client:
        yield client
