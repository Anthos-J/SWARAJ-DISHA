"""Phase 3C: collecting market data, checking it, publishing versions and going back.

Nothing here reaches the internet. The files are built from the original data in the sources' own format.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import db, engine, freshness, market_data
from backend.pricing_ml import get_pricing_evaluator
from tests.conftest import sha256
from tests.test_phase2d import PUBLIC

API = "/api/market"
PRICES, SITES, NEWS = "american_compute", "epoch_timelines", "eu_digital_news"
TODAY = date(2026, 12, 14)  # the day the original site figures were taken
Row = dict[str, Any]


def atlas(sql: str, *args: Any, path: Path | None = None) -> list[Row]:
    with db.get_atlas_conn(path) as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def price_rows() -> list[Row]:
    names = {
        "gpu": "gpu_slug", "gpu_label": "gpu_label", "provider": "raw_provider_label", "as_listed": "as_listed",
        "commitment": "commitment_raw", "usd_per_gpu_hour": "usd_per_gpu_hour", "gpus_per_instance": "gpus_per_instance",
        "region": "region_raw", "listed_currency": "listed_currency", "listed_price": "listed_price",
        "check": "flag_reason", "source_url": "source_url", "checked": "checked_date",
    }  # fmt: skip
    return [
        {k: "" if r[v] is None else r[v] for k, v in names.items()}
        | {
            "from_price": "true" if r["is_from_price"] else "false",
            "interconnect": "" if r["interconnect"] == "unverified_confirm_rfq" else r["interconnect"],
        }
        for r in atlas("SELECT * FROM compute_offerings", path=db.ATLAS_DB_PATH)
    ]


def site_rows() -> list[Row]:
    return [
        {head: "" if r[col] is None else r[col] for head, col in market_data.TIMELINE_COLUMNS.items()}
        for r in atlas("SELECT * FROM facility_timelines", path=db.ATLAS_DB_PATH)
    ]


def as_csv(rows: list[Row], note: str = "") -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return (note + out.getvalue()).encode()


def prices_file(change: Callable[[list[Row]], Any] = lambda rows: None, day: str = "2026-12-20") -> bytes:
    rows = price_rows()
    change(rows)
    return as_csv(rows, f"# GPU Cloud Price Comparison, updated {day}. Free to use with attribution.\n")


def raise_one(rows: list[Row]) -> None:
    next(r for r in rows if r["provider"] == "CoreWeave" and not r["check"])["usd_per_gpu_hour"] = 7.77


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch, test_client: TestClient) -> Callable[..., Row]:
    """source(PRICES, body) serves that file, turns the source on and collects it."""

    def run(source_id: str, body: bytes | Exception) -> Row:
        def download(url: str, max_bytes: int) -> bytes:
            assert url == market_data.SOURCES[source_id]["url"]
            if isinstance(body, Exception):
                raise body
            return body

        monkeypatch.setattr(freshness, "download", download)
        ok(test_client.post(f"{API}/sources/{source_id}", json={"is_on": True, "terms_confirmed": True}))
        return ok(test_client.post(f"{API}/sources/{source_id}/collect"))

    return run


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def refused(response: Any, words: str) -> None:
    assert response.status_code == 409 and words in response.json()["detail"], response.text


def waiting(client: TestClient, status: str = "pending") -> list[Row]:
    return [c for c in ok(client.get(f"{API}/overview"))["changes"] if c["status"] == status]


def approve_all(client: TestClient) -> None:
    ids = [c["change_id"] for c in waiting(client)]
    ok(client.post(f"{API}/changes/decide", json={"change_ids": ids, "decision": "approved"}))


def rows_of(name: str) -> Callable[[list[Row]], list[Row]]:
    return lambda rows: [r for r in rows if r["provider"] == name]


# ── Reading files ──


def test_the_same_file_changes_nothing(source: Callable[..., Row]) -> None:
    res = source(PRICES, prices_file())
    assert res["status"] == "ok" and res["changes"] == 0 and res["skipped"] == []


def test_same_timelines_give_the_stored_site_figures() -> None:
    with db.get_atlas_conn() as conn:
        found = market_data.read_timelines(as_csv(site_rows()), conn, TODAY)
    assert found["changes"] == [] and found["unchanged"] == 101 and found["skipped"] == []


def test_stored_company_figures_can_be_rebuilt_exactly() -> None:
    offers = atlas("SELECT * FROM compute_offerings")
    for p in atlas("SELECT * FROM providers"):
        figures = market_data.provider_figures([o for o in offers if o["provider_id"] == p["provider_id"]])
        assert figures == {k: p[k] for k in figures}, p["provider_id"]


def test_price_change_names_old_and_new(source: Callable[..., Row], test_client: TestClient) -> None:
    assert source(PRICES, prices_file(raise_one))["changes"] == 1
    [change] = waiting(test_client)
    assert change["target_name"] == "CoreWeave" and change["summary"]["changed"] == 1
    [line] = ok(test_client.get(f"{API}/changes/{change['change_id']}"))["lines"]
    assert line["what"] == "changed" and line["after"] == 7.77 and line["before"] not in (None, 7.77)


def test_newer_check_dates_are_one_change(source: Callable[..., Row], test_client: TestClient) -> None:
    def later(rows: list[Row]) -> None:
        for r in rows:
            r["checked"] = "2026-12-20"

    assert source(PRICES, prices_file(later))["changes"] == 1
    assert waiting(test_client)[0]["kind"] == "recheck"
    approve_all(test_client)
    ok(test_client.post(f"{API}/publish"))
    assert atlas("SELECT DISTINCT checked_date d FROM compute_offerings") == [{"d": "2026-12-20"}]
    same = "SELECT offering_id, usd_per_gpu_hour, flag_reason FROM compute_offerings ORDER BY 1"
    assert atlas(same) == atlas(same, path=db.ATLAS_DB_PATH)


def test_unknown_company_and_gpu_are_reported_not_added(source: Callable[..., Row]) -> None:
    def add(rows: list[Row]) -> None:
        rows.append({**rows[0], "provider": "Brand New Cloud"})
        rows.append({**rows[0], "gpu_label": "Z900"})

    res = source(PRICES, prices_file(add))
    assert res["changes"] == 0
    assert {(s["why"].split(":")[0], s["names"][0]) for s in res["skipped"]} == {
        ("New company", "Brand New Cloud"), ("GPU model we do not know", "Z900"),
    }  # fmt: skip


@pytest.mark.parametrize(
    "field, value",
    [
        ("usd_per_gpu_hour", "0"), ("usd_per_gpu_hour", "nan"), ("usd_per_gpu_hour", ""), ("usd_per_gpu_hour", "-1"),
        ("source_url", "javascript:alert(1)"), ("commitment", "Forever"), ("interconnect", "Magic"),
        ("checked", "soon"), ("checked", "2999-01-01"), ("from_price", "maybe"),
    ],
)  # fmt: skip
def test_unreadable_row_keeps_the_companys_old_list(source: Callable[..., Row], field: str, value: str) -> None:
    res = source(PRICES, prices_file(lambda rows: rows_of("CoreWeave")(rows)[0].update({field: value})))
    assert res["changes"] == 0 and res["skipped"][0]["names"] == ["CoreWeave"]
    assert "old list is kept" in res["skipped"][0]["why"]


@pytest.mark.parametrize(
    "body, words",
    [
        (b"a,b\n1,2\n", "columns have changed"),
        (b"\xff\xfe\x00", "not readable"),
        (b"", "columns have changed"),
        (prices_file(lambda rows: rows.__delitem__(slice(300, None))), "looks incomplete"),
        (freshness.DownloadError("timeout"), "too long"),
        (freshness.DownloadError("http_500"), "did not give us"),
    ],
)
def test_bad_file_changes_nothing(source: Callable[..., Row], test_client: TestClient, body: Any, words: str) -> None:
    source(PRICES, prices_file(raise_one))
    res = source(PRICES, body)
    assert res["status"] == "failed" and words in res["problem"]
    assert len(waiting(test_client)) == 1, "an earlier collection must survive a failed one"


def test_warnings_for_big_moves_and_missing_companies(source: Callable[..., Row], test_client: TestClient) -> None:
    def shake(rows: list[Row]) -> None:
        for r in rows_of("CoreWeave")(rows):
            r["usd_per_gpu_hour"] = float(r["usd_per_gpu_hour"]) * 3
        rows[:] = [r for r in rows if r["provider"] != "Lambda"]
        first = rows_of("Yotta")(rows)[0]
        rows.append({**first, "commitment": "Spot / preemptible", "usd_per_gpu_hour": 0.05})

    source(PRICES, prices_file(shake))
    warnings = {c["target_name"]: " ".join(c["warnings"]) for c in waiting(test_client)}
    assert "by more than 50%" in warnings["CoreWeave"] and "Lowest" in warnings["CoreWeave"]
    assert "no longer in the source" in warnings["Lambda"]
    assert warnings["Yotta Data Services"] == "", "a first spot price is not a drop of the on-demand price"


def test_new_timeline_moves_the_site_figures(source: Callable[..., Row], test_client: TestClient) -> None:
    rows = site_rows()
    last = max((r for r in rows if r["Data center"] == "Colossus 2" and r["Date"] <= "2026-12-14"), key=lambda r: r["Date"])
    rows.append({**last, "Date": "2026-12-15", "IT power (MW)": 3000, "Construction status": "More power."})
    source(SITES, as_csv(rows))
    change = next(c for c in waiting(test_client) if c["target_name"] == "Colossus 2")
    assert change["summary"]["after"]["energized_mw"] == 3000 and change["warnings"]
    approve_all(test_client)
    ok(test_client.post(f"{API}/publish"))
    [site] = atlas("SELECT * FROM facilities WHERE facility_id = 'EPC_001'")
    assert site["energized_mw"] == 3000 and site["verified_date"] >= "2026-12-14"


def test_missing_power_stays_missing() -> None:
    row = {**dict.fromkeys(market_data.TIMELINE_COLUMNS.values()), "date": "2026-01-01"}
    figures, _ = market_data.site_power([row], TODAY)
    assert set(figures.values()) == {None}, "never 0 MW"


FEED = """<?xml version="1.0"?><rss version="2.0"><channel>{}</channel></rss>"""
ITEM = "<item><title>{}</title><link>{}</link><pubDate>Mon, 14 Dec 2026 12:00:00 +0000</pubDate></item>"
LINK = "https://digital-strategy.ec.europa.eu/en/news/ai-factories"


def test_news_is_published_after_approval(source: Callable[..., Row], test_client: TestClient) -> None:
    feed = FEED.format(
        ITEM.format("New AI Factories chosen", LINK)
        + ITEM.format("AI Factories, wrong site", "https://evil.example/ai")
        + ITEM.format("AI Factories, script", "javascript:alert(1)")
        + ITEM.format("Rules for online shops", LINK + "-2")
    ).encode()
    assert source(NEWS, feed)["changes"] == 1
    assert ok(test_client.get(f"{API}/summary"))["news"] == []
    approve_all(test_client)
    ok(test_client.post(f"{API}/publish"))
    assert [n["url"] for n in ok(test_client.get(f"{API}/summary"))["news"]] == [LINK]
    assert source(NEWS, feed)["changes"] == 0, "news we have is not proposed again"


@pytest.mark.parametrize("body", [b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', b"<rss><channel></channel></rss>", b"<rss>"])
def test_strange_feeds_are_refused(source: Callable[..., Row], body: bytes) -> None:
    assert source(NEWS, body)["status"] == "failed"


# ── Sources and decisions ──


def test_source_needs_confirmed_terms(test_client: TestClient) -> None:
    refused(test_client.post(f"{API}/sources/{PRICES}", json={"is_on": True}), "terms")
    refused(test_client.post(f"{API}/sources/{PRICES}/collect"), "Turn this source on")
    assert test_client.post(f"{API}/sources/nope", json={"is_on": True, "terms_confirmed": True}).status_code == 404
    extra = {"is_on": True, "terms_confirmed": True, "url": "https://evil.example"}
    assert test_client.post(f"{API}/sources/{PRICES}", json=extra).status_code == 422


def test_decisions_survive_a_new_collection(source: Callable[..., Row], test_client: TestClient) -> None:
    body = prices_file(raise_one)
    for decision in ("rejected", "approved"):
        source(PRICES, body)
        [change] = [*waiting(test_client), *waiting(test_client, "rejected")]
        ids = [change["change_id"]]
        ok(test_client.post(f"{API}/changes/decide", json={"change_ids": ids, "decision": decision}))
        assert source(PRICES, body)["changes"] == 0
        assert [c["change_id"] for c in waiting(test_client, decision)] == ids
    source(PRICES, prices_file())  # the source went back to the old price
    assert ok(test_client.get(f"{API}/overview"))["changes"] == []
    refused(test_client.post(f"{API}/changes/decide", json={"change_ids": ids, "decision": "approved"}), "no longer waiting")


# ── Publishing and going back ──


def test_full_refresh_is_published_and_rolled_back(source: Callable[..., Row], test_client: TestClient) -> None:
    before = {p: sha256(p) for p in (db.ATLAS_DB_PATH, db.MAP_GEOJSON_PATH)}
    directory = ok(test_client.get("/api/providers"))
    model = get_pricing_evaluator()
    refused(test_client.post(f"{API}/publish"), "Approve at least one")

    source(PRICES, prices_file(raise_one))
    assert ok(test_client.get("/api/providers")) == directory, "collecting alone changes nothing"
    approve_all(test_client)
    made = ok(test_client.post(f"{API}/publish"))
    assert made["number"] == 2 and made["model_score"] >= market_data.MIN_CV_R2

    assert 7.77 in {o["usd_per_gpu_hour"] for o in engine.load_clean_offerings()}
    assert get_pricing_evaluator() is not model, "the model is retrained for each version"
    credit = next(s for s in ok(test_client.get("/api/attribution"))["sources"] if s["source_name"].startswith("American"))
    assert credit["updated"] == "2026-12-20" and "updated 2026-12-20" in credit["citation"]
    first, original = ok(test_client.get(f"{API}/overview"))["versions"]
    file = db.atlas_versions_dir() / db.active_atlas_path().name
    assert first["is_active"] and first["sha256"] == sha256(file) and original["sha256"] == before[db.ATLAS_DB_PATH]

    ok(test_client.post(f"{API}/versions/original/use"))
    assert ok(test_client.get("/api/providers")) == directory and get_pricing_evaluator() is model
    ok(test_client.post(f"{API}/versions/{made['version_id']}/use"))
    assert ok(test_client.get(f"{API}/summary"))["number"] == 2
    refused(test_client.post(f"{API}/versions/{made['version_id']}/use"), "already in use")
    assert test_client.post(f"{API}/versions/ATLAS_NONE/use").status_code == 404
    assert {p: sha256(p) for p in before} == before, "data/ is never written"

    actions = [e["action"] for e in ok(test_client.get("/api/ops/audit"))["entries"]]
    assert actions[:4] == ["use_atlas_version", "use_atlas_version", "publish_atlas_version", "decide_market_changes"]


def test_flagged_prices_never_set_the_lowest(source: Callable[..., Row], test_client: TestClient) -> None:
    def flag(rows: list[Row]) -> None:
        rows.append({**rows_of("CoreWeave")(rows)[0], "usd_per_gpu_hour": 0.01, "check": "Too low; confirm"})

    source(PRICES, prices_file(flag))
    approve_all(test_client)
    ok(test_client.post(f"{API}/publish"))
    assert engine.count_flagged_offerings() == 69
    [p] = atlas("SELECT min_clean_usd_hr m FROM providers WHERE provider_name = 'CoreWeave'")
    assert p["m"] > 0.01 and all(o["usd_per_gpu_hour"] > 0.01 for o in engine.load_clean_offerings())


def nothing_published(client: TestClient, state_db: Path) -> None:
    assert ok(client.get(f"{API}/summary"))["number"] == 1
    assert not list((state_db.parent / "atlas_versions").glob("*")), "a failed version leaves no file"
    assert len(waiting(client, "approved")) == 1


def test_accuracy_floor_stops_a_version(
    source: Callable[..., Row], test_client: TestClient, state_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source(PRICES, prices_file(raise_one))
    approve_all(test_client)
    monkeypatch.setattr(market_data, "MIN_CV_R2", 0.99)
    refused(test_client.post(f"{API}/publish"), "too inaccurate")
    nothing_published(test_client, state_db)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE providers SET is_matchable = 1 WHERE supply_bucket = 'captive_intel'",
        "UPDATE facilities SET lat = 0 WHERE facility_id = 'ESDS_002'",
        "UPDATE compute_offerings SET usd_per_gpu_hour = 0 WHERE offering_id = 'OFF_0001'",
        "UPDATE compute_offerings SET is_outlier_flagged = 0",
        "DELETE FROM compute_offerings WHERE rowid % 3",
    ],
)
def test_safety_checks_stop_a_broken_version(
    source: Callable[..., Row], test_client: TestClient, state_db: Path, monkeypatch: pytest.MonkeyPatch, sql: str
) -> None:
    source(PRICES, prices_file(raise_one))
    approve_all(test_client)
    real = market_data._apply

    def breaks(conn: sqlite3.Connection, *args: Any) -> None:
        real(conn, *args)
        conn.execute(sql)

    monkeypatch.setattr(market_data, "_apply", breaks)
    refused(test_client.post(f"{API}/publish"), "nothing was published")
    nothing_published(test_client, state_db)


def test_damaged_version_is_never_used(source: Callable[..., Row], test_client: TestClient) -> None:
    source(PRICES, prices_file(raise_one))
    approve_all(test_client)
    made = ok(test_client.post(f"{API}/publish"))
    path = db.active_atlas_path()
    market_data.check_active_version()
    assert db.active_atlas_path() == path
    path.write_bytes(path.read_bytes()[:-1] + b"x")
    market_data.check_active_version()
    assert db.active_atlas_path() == db.ATLAS_DB_PATH
    assert "missing or damaged" in ok(test_client.get(f"{API}/overview"))["problem"]
    refused(test_client.post(f"{API}/versions/{made['version_id']}/use"), "cannot be used")


def test_only_one_job_at_a_time(source: Callable[..., Row], test_client: TestClient) -> None:
    source(PRICES, prices_file())
    with market_data._work_lock:
        refused(test_client.post(f"{API}/publish"), "running")
        refused(test_client.post(f"{API}/sources/{PRICES}/collect"), "running")


# ── Schedule ──


def test_schedule_collects_once_when_due_and_never_publishes(source: Callable[..., Row], test_client: TestClient) -> None:
    source(PRICES, prices_file(raise_one))

    def runs() -> int:
        with db.get_state_conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM market_runs WHERE started_by = 'Schedule'").fetchone()[0]

    market_data.collect_due()
    assert runs() == 0, "not due yet"
    with db.get_state_conn() as conn:
        conn.execute("UPDATE market_sources SET next_run_at = '2026-01-01T00:00:00+00:00'")
    market_data.collect_due()
    market_data.collect_due()
    assert runs() == 1 and len(waiting(test_client)) == 1
    assert ok(test_client.get(f"{API}/summary"))["number"] == 1
    stop = threading.Event()
    stop.set()
    market_data.run_schedule(stop, 0)  # returns at once when the app stops


# ── Download safety ──


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Row:
    state: Row = {"sent": [], "reply": lambda url: (200, None, b"data"), "dns": {}}

    def send(method: str, target: freshness.Target, address: str, timeout: float, body: bytearray, max_bytes: int) -> Any:
        url = f"{target.scheme}://{target.host}{target.path}"
        state["sent"].append(url)
        status, location, data = state["reply"](url)
        if status == 200:
            body += data
        return status, location

    monkeypatch.setattr(freshness, "_resolve", lambda host, port: state["dns"].get(host, [PUBLIC]))
    monkeypatch.setattr(freshness, "_send", send)
    return state


def test_download_follows_the_link_rules(net: Row) -> None:
    assert freshness.download("https://a.example/x", 100) == b"data"
    net["dns"]["inside.example"] = ["10.0.0.1"]
    for url, why in (
        ("http://a.example/x", "scheme_not_allowed"),
        ("https://inside.example/x", "address_not_public"),
        ("https://127.0.0.1/x", "address_not_public"),
    ):
        net["sent"].clear()
        with pytest.raises(freshness.DownloadError, match=why):
            freshness.download(url, 100)
        assert net["sent"] == []
    for location, why in (("http://a.example/y", "scheme"), ("https://inside.example/", "address"), ("/x", "too_many")):
        net["reply"] = lambda url, to=location: (302, to, b"")
        with pytest.raises(freshness.DownloadError, match=why):
            freshness.download("https://a.example/x", 100)
    net["reply"] = lambda url: (404, None, b"")
    with pytest.raises(freshness.DownloadError, match="http_404"):
        freshness.download("https://a.example/x", 100)


@pytest.mark.parametrize("head, limit, error", [
    (b"Content-Length: 5", 100, None),
    (b"Content-Length: 5", 4, "too_large"),
    (b"Content-Length: 50", 100, "bad_response"),
])  # fmt: skip
def test_real_download_limits(head: bytes, limit: int, error: str | None) -> None:
    """A real socket: a file that is too large or cut off is never used."""
    import socket

    with socket.create_server(("127.0.0.1", 0)) as server:

        def answer() -> None:
            conn, _ = server.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(b"HTTP/1.1 200 OK\r\n" + head + b"\r\n\r\nhello")

        threading.Thread(target=answer, daemon=True).start()
        target = freshness.Target("http", "a.example", server.getsockname()[1], "/")
        body = bytearray()
        try:
            freshness._send("GET", target, "127.0.0.1", 3, body, limit)
            assert error is None and bytes(body) == b"hello"
        except Exception as exc:  # noqa: BLE001
            assert error in (str(exc), freshness._error_class(exc))


def test_sources_are_official_https_with_a_licence() -> None:
    for s in market_data.SOURCES.values():
        assert s["url"].startswith("https://") and s["licence"] and s["terms_url"].startswith("https://")
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", s["terms_read_on"]) and s["kind"] in market_data.READERS
