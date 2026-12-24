"""Pytest fixtures that keep every test away from real runtime data.

Every test gets its own seeded copy of app_state.db. The variables below are set before the
backend is imported, so `.env` can neither point tests at a real database nor let them call
a paid LLM, and no module can pick up the real path by value.

Set TEST_DATABASE_URL to a PostgreSQL server made for testing to run the same tests there.
Every test then gets its own new database on it, dropped afterwards.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="atlas_tests_"))
os.environ["STATE_DB_PATH"] = str(_TEST_DIR / "session_state.db")
for _name in ("DATABASE_URL", "DATABASE_PASSWORD", "APP_ENV", "ATLAS_VERSIONS_DIR", "BACKUP_STATUS_FILE"):
    os.environ[_name] = ""
os.environ["AUTH_MODE"] = "demo"
os.environ["RFQ_LINK_DAYS"] = "14"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["USD_TO_INR_RATE"] = "85.0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import db, limits  # noqa: E402
from backend.main import app  # noqa: E402

TEST_SERVER = os.getenv("TEST_DATABASE_URL", "").rstrip("/")
RUN = f"test_{uuid.uuid4().hex[:8]}"
REAL_STATE_DB = db.REPO_ROOT / "backend" / "app_state.db"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "sqlite_file: always uses the SQLite file, such as the demo reset")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def server(sql: str) -> None:
    import psycopg

    with psycopg.connect(f"{TEST_SERVER}/postgres", autocommit=True) as conn:
        conn.execute(sql)


@contextmanager
def new_database(name: str, copy_of: str = "template1") -> Iterator[str]:
    from backend import pg

    url = f"{TEST_SERVER}/{name}"
    server(f"CREATE DATABASE {name} TEMPLATE {copy_of}")
    try:
        yield url
    finally:
        pg.close(url)
        server(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture(scope="session")
def _server_databases() -> Iterator[None]:
    """A seeded database that tests copy, and one for requests made outside a test."""
    if not TEST_SERVER:
        yield
        return
    from backend import pg

    with new_database(f"{RUN}_seeded") as seeded:
        db.DATABASE_URL = seeded
        db.init_state_db(seed=True)
        pg.close(seeded)  # a database in use cannot be copied
        with new_database(f"{RUN}_shared", f"{RUN}_seeded") as shared:
            db.DATABASE_URL = shared
            yield
        db.DATABASE_URL = ""


@pytest.fixture(scope="session", autouse=True)
def _protect_real_data(_server_databases: None) -> Iterator[None]:
    """Fail the run if a test changes data/ or creates the real runtime database."""
    before = {p: sha256(p) for p in (db.ATLAS_DB_PATH, db.MAP_GEOJSON_PATH)}
    real_db_existed = REAL_STATE_DB.exists()
    db.init_state_db(db.STATE_DB_PATH, seed=True)
    yield
    after = {p: sha256(p) for p in before}
    created_real_db = not real_db_existed and REAL_STATE_DB.exists()
    shutil.rmtree(_TEST_DIR, ignore_errors=True)
    assert after == before, "A test changed read-only files in data/."
    assert not created_real_db, "A test created the real backend/app_state.db."


@pytest.fixture(autouse=True)
def state_db(
    _protect_real_data: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Path]:
    """Give each test a fresh copy of the seeded database, whatever order tests run in."""
    path = tmp_path / "app_state.db"
    shutil.copyfile(_TEST_DIR / "session_state.db", path)
    monkeypatch.setattr(db, "STATE_DB_PATH", path)
    if not TEST_SERVER:
        yield path
    elif request.node.get_closest_marker("sqlite_file"):
        monkeypatch.setattr(db, "DATABASE_URL", "")
        yield path
    else:
        with new_database(f"{RUN}_{uuid.uuid4().hex[:8]}", f"{RUN}_seeded") as url:
            monkeypatch.setattr(db, "DATABASE_URL", url)
            yield path


@pytest.fixture(autouse=True)
def _fresh_limits() -> None:
    limits.limiter.clear()


@pytest.fixture(scope="module")
def test_client(_protect_real_data: None) -> Iterator[TestClient]:
    """FastAPI TestClient with startup events. The DB path is resolved on each request."""
    with TestClient(app) as client:
        yield client
