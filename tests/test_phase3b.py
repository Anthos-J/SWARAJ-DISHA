"""Phase 3B: PostgreSQL and migrations, request limits, secrets, monitoring and backup status."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import config, db, limits, migrate, monitoring, sales
from backend.main import app
from tests.test_phase3a import idp, person  # noqa: F401  (fixtures)

Person = Callable[..., TestClient]


# ── Migrations ──


@pytest.fixture
def more_migrations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], None]:
    folder = tmp_path / "migrations"
    folder.mkdir()
    for path in migrate.FOLDER.glob("*.sql"):
        (folder / path.name).write_bytes(path.read_bytes())
    monkeypatch.setattr(migrate, "FOLDER", folder)
    return lambda name, sql: (folder / f"{name}.sql").write_text(sql, encoding="utf-8") and None


def test_migrations_are_numbered_without_gaps() -> None:
    assert [n for n, _ in migrate.available()] == list(range(1, len(migrate.available()) + 1))


def test_a_new_migration_runs_once_and_keeps_the_data(more_migrations: Callable[[str, str], None]) -> None:
    more_migrations("002_owner", "ALTER TABLE client_briefs ADD COLUMN owner TEXT; UPDATE client_briefs SET owner = 'x';")
    with db.get_state_conn() as conn:
        assert migrate.run(conn) == [2]
    with db.get_state_conn() as conn:
        assert migrate.run(conn) == []
        assert [r["owner"] for r in conn.execute("SELECT owner FROM client_briefs")] == ["x"] * 3


def test_a_failed_migration_changes_nothing(more_migrations: Callable[[str, str], None]) -> None:
    more_migrations("002_bad", "UPDATE client_briefs SET client_name = 'lost'; INSERT INTO no_such_table VALUES (1);")
    with pytest.raises(sqlite3.Error), db.get_state_conn() as conn:
        migrate.run(conn)
    with db.get_state_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM client_briefs WHERE client_name = 'lost'").fetchone()[0] == 0
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 1


def test_an_older_release_refuses_a_newer_database() -> None:
    with db.get_state_conn() as conn:
        conn.execute("INSERT INTO schema_migrations VALUES (99, 'later', '2030-01-01')")
    with pytest.raises(migrate.NewerDatabaseError), db.get_state_conn() as conn:
        migrate.run(conn)


# ── Both databases behave the same ──


def test_rows_values_and_errors() -> None:
    with db.get_state_conn() as conn:
        conn.execute("INSERT INTO id_counters (name, last_value) VALUES (?, ?)", ("50% off?", True))
        row = conn.execute("SELECT * FROM id_counters WHERE name LIKE '50%' AND last_value = ?", (1,)).fetchone()
        assert (row["last_value"], row[0], dict(row)) == (1, "50% off?", {"name": "50% off?", "last_value": 1})
        with pytest.raises(IndexError):
            row["nothing"]
    with pytest.raises(sqlite3.IntegrityError), db.get_state_conn() as conn:
        conn.execute("INSERT INTO id_counters (name, last_value) VALUES (?, 2)", ("50% off?",))


def test_saved_atlas_answers_match_the_file(tmp_path: Path) -> None:
    path = tmp_path / "copy.db"
    path.write_bytes(db.ATLAS_DB_PATH.read_bytes())
    sql = "SELECT provider_id FROM providers WHERE provider_id = ?"
    for _ in range(2):
        with db.get_atlas_conn(path) as conn:
            assert conn.execute(sql, ("PRV_ESDS",)).fetchone()[0] == "PRV_ESDS"
            assert conn.execute(sql, ("PRV_NEW",)).fetchone() is None
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("DELETE FROM providers")
    with sqlite3.connect(path) as raw:
        raw.execute("UPDATE providers SET provider_id = 'PRV_NEW_LONGER_NAME' || provider_id")
        raw.execute("CREATE TABLE padding AS SELECT * FROM providers")
    raw.close()
    with db.get_atlas_conn(path) as conn:
        assert conn.execute(sql, ("PRV_ESDS",)).fetchone() is None, "a different file gets its own answers"


def test_a_failed_request_saves_nothing() -> None:
    with pytest.raises(RuntimeError), db.get_state_conn() as conn:
        conn.execute("DELETE FROM client_briefs")
        raise RuntimeError
    with db.get_state_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM client_briefs").fetchone()[0] == 3


def test_people_working_together_never_get_the_same_number() -> None:
    def take(_: int) -> int:
        with db.get_state_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return sales.next_number(conn, "together")

    with ThreadPoolExecutor(12) as pool:
        assert sorted(pool.map(take, range(60))) == list(range(1, 61))


def test_a_nul_character_is_not_an_error(test_client: TestClient) -> None:
    resp = test_client.post("/api/briefs/match", json={"client_name": "A\x00B", "requested_gpu_count": 8})
    assert resp.status_code == 200


# ── Request limits ──


def test_strangers_are_limited_by_address(person: Person, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(limits, "ADDRESS", 3)
    member = person("a", "presales")
    limits.limiter.clear()
    stranger = TestClient(app)
    assert [stranger.get("/api/map").status_code for _ in range(5)] == [401, 401, 401, 429, 429]
    refused = stranger.get("/api/attribution")
    assert refused.status_code == 429 and 1 <= int(refused.headers["retry-after"]) <= 61
    assert stranger.get("/api/health").status_code == 200, "monitoring is never limited"
    assert member.get("/api/providers").status_code == 200, "people at the same address keep working"


def test_supplier_links_cannot_be_guessed_quickly(person: Person, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(limits, "ADDRESS_LINK", 2)
    stranger = TestClient(app)
    assert [stranger.get(f"/api/rfq/token/guess{i}").status_code for i in range(3)][-1] == 429


def test_slow_routes_have_their_own_limit(person: Person, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(limits, "PERSON_SLOW", 1)
    one, two = person("a", "presales"), person("b", "presales")
    assert [one.post("/api/export/boq", json={}).status_code for _ in range(2)][-1] == 429
    assert one.get("/api/providers").status_code == 200
    assert two.post("/api/export/boq", json={}).status_code != 429


def test_the_demo_has_no_limits(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "PERSON", 0)
    assert test_client.get("/api/attribution").status_code == 200


def test_every_limited_route_exists() -> None:
    from backend.access import POLICY

    assert limits.SLOW | limits.LINKS | limits.NO_LIMIT <= set(POLICY)


@pytest.mark.parametrize(
    ("host", "counted_as"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("::ffff:203.0.113.9", "203.0.113.9"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::2", "2001:db8:1:2::/64"),
    ],
)
def test_address(host: str, counted_as: str) -> None:
    assert limits.address_of(SimpleNamespace(client=SimpleNamespace(host=host))) == counted_as  # type: ignore[arg-type]


def test_a_new_minute_starts_again(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1_000_020.0
    monkeypatch.setattr(limits.time, "time", lambda: now)
    limiter = limits.Limiter()
    assert limiter.wait_seconds("k", 1) == 0 and limiter.wait_seconds("k", 1) == 61
    now += 60
    assert limiter.wait_seconds("k", 1) == 0


# ── Settings and secrets ──

GOOD = {
    "APP_ENV": "production",
    "DATABASE_URL": "postgresql://swaraj@db/swaraj",
    "APP_URL": "https://disha.example.com",
    "AUTH_MODE": "oidc",
}


@pytest.mark.parametrize(
    ("changes", "starts"),
    [
        ({}, True),
        ({"AUTH_MODE": "demo"}, False),
        ({"AUTH_MODE": ""}, False),
        ({"AUTH_MODE": "demo", "APP_URL": "https://localhost"}, True),
        ({"AUTH_MODE": "demo", "APP_URL": "https://localhost.example.com"}, False),
        ({"APP_URL": "http://disha.example.com"}, False),
        ({"APP_URL": ""}, False),
        ({"DATABASE_URL": ""}, False),
        ({"APP_ENV": "", "DATABASE_URL": "", "APP_URL": "", "AUTH_MODE": "demo"}, True),
    ],
)
def test_unsafe_production_settings_stop_the_app(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, str], starts: bool
) -> None:
    for name, value in (GOOD | changes).items():
        monkeypatch.setenv(name, value)
    if starts:
        config.check_production()
    else:
        with pytest.raises(config.ConfigError):
            config.check_production()


def test_secrets_can_come_from_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "kept")
    (tmp_path / "gemini").write_text("from-file\r\n", encoding="utf-8")
    (tmp_path / "groq").write_text("", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY_FILE", str(tmp_path / "gemini"))
    monkeypatch.setenv("GROQ_API_KEY_FILE", str(tmp_path / "groq"))
    config.load_secret_files()
    assert config.os.environ["GEMINI_API_KEY"] == "from-file"
    assert config.os.environ["GROQ_API_KEY"] == "kept", "an empty file is not a secret"
    monkeypatch.setenv("GEMINI_API_KEY_FILE", str(tmp_path / "missing"))
    with pytest.raises(config.ConfigError) as problem:
        config.load_secret_files()
    assert str(tmp_path) not in str(problem.value)


# ── Monitoring ──


def test_an_unexpected_error_gives_a_reference_only(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def breaks(*_: Any) -> None:
        raise ValueError("private detail")

    monkeypatch.setattr(monitoring, "system_status", breaks)
    before = monitoring.last_hour.totals()["errors"]
    resp = test_client.get("/api/ops/status")
    reference = resp.headers["x-request-id"]
    assert resp.status_code == 500 and "private" not in resp.text and reference in resp.json()["detail"]
    (entry,) = [r for r in caplog.records if r.name == "swaraj"]
    assert entry.fields["reference"] == reference and entry.exc_info  # type: ignore[attr-defined]
    assert monitoring.last_hour.totals()["errors"] == before + 1


def test_a_database_that_does_not_answer(test_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_: Any) -> None:
        raise sqlite3.OperationalError("secret-host refused")

    monkeypatch.setattr(monitoring, "needs_attention", down)
    resp = test_client.get("/api/health")
    assert resp.status_code == 503 and "secret-host" not in resp.text


def test_the_log_never_holds_a_supplier_link(test_client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "swaraj")
    test_client.get("/api/rfq/token/PRIVATE-TOKEN?x=PRIVATE")
    test_client.get("/api/PRIVATE-PATH")
    fields = [r.fields for r in caplog.records if r.name == "swaraj"]  # type: ignore[attr-defined]
    assert [f["route"] for f in fields] == ["/api/rfq/token/{token}", "(no such route)"]
    assert "PRIVATE" not in json.dumps(fields)


def backup_file(folder: Path, hours_ago: float, **changes: Any) -> str:
    finished = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
    path = folder / "backup.json"
    path.write_text(json.dumps({"finished_at": finished, "ok": True, "problem": "", "size_bytes": 9} | changes))
    return str(path)


def test_backup_problems_are_shown(test_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def alerts() -> list[str]:
        found = test_client.get("/api/ops/status").json()["alerts"]
        assert test_client.get("/api/health").json()["status"] == ("attention" if found else "ok")
        return found

    monkeypatch.setattr(monitoring, "LOW_DISK_BYTES", 0)
    assert alerts() == []
    monkeypatch.setenv("BACKUP_STATUS_FILE", str(tmp_path / "none.json"))
    assert alerts() == ["No backup has been made yet."]
    monkeypatch.setenv("BACKUP_STATUS_FILE", backup_file(tmp_path, 1))
    assert alerts() == []
    backup_file(tmp_path, 27)
    assert alerts() == ["The last backup is more than a day old."]
    backup_file(tmp_path, 1, ok=False, problem="see the log")
    assert alerts() == ["The last backup failed: see the log"]
    (tmp_path / "backup.json").write_text("{broken")
    assert alerts() == ["No backup has been made yet."]


def test_status_page(test_client: TestClient) -> None:
    body = test_client.get("/api/ops/status").json()
    assert body["database"]["kind"] == ("PostgreSQL" if db.DATABASE_URL else "SQLite file")
    assert body["database"]["size_bytes"] > 0 and body["database"]["schema"] == migrate.available()[-1][0]
    assert body["backup"] is None and body["signed_in_people"] is None
