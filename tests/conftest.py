"""Pytest fixtures isolating runtime app_state.db per test module."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.main import app


@pytest.fixture(scope="module")
def test_client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    """Provide a FastAPI TestClient wired to an isolated temp app_state.db."""
    temp_dir = tmp_path_factory.mktemp("atlas_state")
    temp_state_db: Path = temp_dir / "test_app_state.db"

    orig_state_path = db.STATE_DB_PATH
    db.STATE_DB_PATH = temp_state_db
    # Clear module cache inside main if referenced directly
    from backend import main as main_mod
    orig_main_state_path = main_mod.STATE_DB_PATH
    main_mod.STATE_DB_PATH = temp_state_db

    try:
        db.init_state_db(temp_state_db, seed=True)
        with TestClient(app) as client:
            yield client
    finally:
        db.STATE_DB_PATH = orig_state_path
        main_mod.STATE_DB_PATH = orig_main_state_path
