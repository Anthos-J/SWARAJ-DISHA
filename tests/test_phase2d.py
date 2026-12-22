"""Phase 2D: data freshness report and the source link checker.

Nothing here reaches the internet: DNS and sending are replaced, or point at a loopback server.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import db, freshness
from backend.freshness import ProbeResult, freshness_report, is_public_address, probe_url, run_probe
from tests.test_stage0 import WHOLESALE, approve_overlay

PUBLIC = "93.184.216.34"
PROBE = "/api/ops/freshness/probe"
Reply = tuple[int, "str | None"]


@pytest.fixture(autouse=True)
def net(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Fake DNS and server. `dns` maps a host to addresses; `reply` answers each request."""
    state: dict[str, Any] = {"dns": {}, "sent": [], "reply": lambda method, url: (200, None)}

    def resolve(host: str, port: int) -> list[str]:
        found = state["dns"].get(host, [PUBLIC])
        if isinstance(found, Exception):
            raise found
        return found

    def send(method: str, target: freshness.Target, address: str, timeout: float) -> Reply:
        url = f"{target.scheme}://{target.host}{target.path}"
        state["sent"].append((method, url, address))
        assert 0 < timeout <= freshness.REQUEST_TIMEOUT_S
        out = state["reply"](method, url)
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(freshness, "_resolve", resolve)
    monkeypatch.setattr(freshness, "_send", send)
    return state


def logs(path: Any) -> list[dict[str, Any]]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM freshness_audit_logs ORDER BY audit_id")]
    finally:
        conn.close()


def category(report: dict[str, Any], key: str) -> dict[str, Any]:
    return next(c for c in report["categories"] if c["key"] == key)


# ── Age report ──


@pytest.mark.parametrize(
    ("day", "stale", "bands"),
    [
        (date(2026, 12, 23), 25, {"0-30": 996, "31-60": 0, "61-90": 25, "over-90": 0}),
        (date(2026, 12, 31), 25, {"0-30": 996, "31-60": 0, "61-90": 25, "over-90": 0}),
        (date(2027, 1, 1), 1021, {"0-30": 0, "31-60": 996, "61-90": 25, "over-90": 0}),
        (date(2027, 1, 16), 1021, {"0-30": 0, "31-60": 996, "61-90": 0, "over-90": 25}),
    ],
)
def test_price_ages_at_fixed_dates(day: date, stale: int, bands: dict[str, int]) -> None:
    prices = category(freshness_report(30, day), "prices")
    assert prices["total"] == 1021 and prices["stale"] == stale
    assert prices["bands"] == {**bands, "undated": 0}
    assert (prices["oldest"], prices["newest"]) == ("2026-10-17", "2026-12-01")


@pytest.mark.parametrize(("days", "stale"), [(21, 1021), (22, 25), (66, 25), (67, 0)])
def test_stale_means_older_than_the_threshold(days: int, stale: int) -> None:
    assert category(freshness_report(days, date(2026, 12, 23)), "prices")["stale"] == stale


def test_bad_and_future_dates() -> None:
    today = date(2026, 12, 23)
    for bad in (None, "", "soon", "2026-13-01"):
        assert freshness._band(freshness._age_days(bad, today)) == "undated"
    assert freshness._age_days("2027-01-01", today) == 0
    assert [freshness._band(n) for n in (0, 30, 31, 60, 61, 90, 91, 5000)] == [
        "0-30", "0-30", "31-60", "31-60", "61-90", "61-90", "over-90", "over-90",
    ]


def test_sources_add_up(test_client: TestClient) -> None:
    approve_overlay(test_client)
    report = freshness_report(30, date(2026, 12, 23))
    assert [category(report, k)["total"] for k in ("prices", "sites", "overlays")] == [1021, 202, 1]
    for c in report["categories"]:
        assert sum(s["total"] for s in c["sources"]) == c["total"] == sum(c["bands"].values())
        assert sum(s["stale"] for s in c["sources"]) == c["stale"]


def test_links_cover_clean_prices_and_sellable_sites() -> None:
    links = freshness_report()["links"]
    assert len(links) == len({x["url"] for x in links}) == 258
    with db.get_atlas_conn() as conn:
        intel = {r[0] for r in conn.execute("SELECT facility_id FROM facilities WHERE is_matchable = 0")}
        captive = {
            r[0] for r in conn.execute("SELECT provider_id FROM providers WHERE supply_bucket = 'captive_intel'")
        }
        pinned = {
            r[0]
            for r in conn.execute("SELECT provider_id FROM facilities WHERE is_matchable = 1")
        }
    for x in links:
        assert x["entity_id"] not in intel | captive
        assert x["claim"].get("facility_id") not in intel
        if "provider_id" in x["claim"]:
            assert x["claim"]["provider_id"] not in pinned  # a provider with a pin claims the pin


def test_today_is_the_date_in_india(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(freshness, "datetime", Clock)
    report = freshness_report()
    assert report["as_of"] == "2027-01-01" and category(report, "prices")["stale"] == 1021


def test_overlay_age_uses_the_date_in_india(test_client: TestClient, state_db: Any) -> None:
    approve_overlay(test_client)
    conn = sqlite3.connect(state_db)
    conn.execute("UPDATE live_facility_overlays SET approved_at = '2026-12-22T23:19:00+00:00'")
    conn.commit()
    conn.close()
    overlays = category(freshness_report(30, date(2026, 12, 23)), "overlays")
    assert overlays["oldest"] == "2026-12-23"


def test_report_route(test_client: TestClient) -> None:
    approve_overlay(test_client, evidence_url="https://partner.example/proof")
    resp = test_client.get("/api/ops/freshness?stale_days=30")
    assert resp.status_code == 200 and str(WHOLESALE) not in resp.text
    body = resp.json()
    assert body["coverage"]["total"] == 259 and body["coverage"]["runs_left"] == 18
    proof = next(x for x in body["links"] if x["url"] == "https://partner.example/proof")
    assert proof["entity_type"] == "overlay" and proof["claim"] == {"facility_id": "IND_003"}
    for bad in (0, -1, 3651, "x"):
        assert test_client.get(f"/api/ops/freshness?stale_days={bad}").status_code == 422


# ── Address rules ──


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
        "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255", "192.0.2.1",
        "::1", "::", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::10.0.0.1", "fe80::1", "fc00::1", "fec0::1",
        "ff02::1", "ff0e::1", "2002:a00:1::", "2001:0:a00:1::", "2001:db8::1",
        "64:ff9b::a00:1", "64:ff9b::7f00:1", "fe80::1%eth0", "", "localhost",
    ],
)  # fmt: skip
def test_non_public_addresses(address: str) -> None:
    assert not is_public_address(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"])
def test_public_addresses(address: str) -> None:
    assert is_public_address(address)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://localhost/", "address_not_public"),
        ("http://LOCALHOST./", "address_not_public"),
        ("http://app.localhost/", "address_not_public"),
        ("http://127.0.0.1/", "address_not_public"),
        ("http://10.0.0.5/", "address_not_public"),
        ("http://169.254.169.254/latest/meta-data/", "address_not_public"),
        ("http://[::1]/", "address_not_public"),
        ("http://[::ffff:127.0.0.1]/", "address_not_public"),
        ("http://[::ffff:a9fe:a9fe]/", "address_not_public"),
        ("http://2130706433/", "address_not_public"),
        ("http://0x7f000001/", "address_not_public"),
        ("http://0x7f.0.0.1/", "address_not_public"),
        ("http://127.1/", "address_not_public"),
        ("http://0177.0.0.1/", "address_not_public"),
        ("http://１２７.0.0.1/", "address_not_public"),
        ("ftp://example.com/", "scheme_not_allowed"),
        ("file:///C:/secret.txt", "scheme_not_allowed"),
        ("javascript:alert(1)", "scheme_not_allowed"),
        ("https://example.com:8443/", "port_not_allowed"),
        ("http://example.com:22/", "port_not_allowed"),
        ("http://example.com:99999/", "invalid_url"),
        ("https://user:pw@example.com/", "credentials_in_url"),
        ("https://example.com@127.0.0.1/", "credentials_in_url"),
        ("https:///path", "invalid_host"),
        ("https://exa mple.com/", "invalid_host"),
    ],
)
def test_forbidden_links_send_nothing(net: dict[str, Any], url: str, reason: str) -> None:
    r = probe_url(url)
    assert (r.result, r.error_class) == ("blocked", reason) and net["sent"] == []


@pytest.mark.parametrize("addresses", [["10.0.0.9"], [PUBLIC, "127.0.0.1"], ["::1"], ["::ffff:10.0.0.1"]])
def test_public_name_with_a_private_address_is_blocked(net: dict[str, Any], addresses: list[str]) -> None:
    net["dns"]["evil.example"] = addresses
    assert probe_url("https://evil.example/").result == "blocked" and net["sent"] == []


@pytest.mark.parametrize(
    "location",
    ["http://127.0.0.1/admin", "http://169.254.169.254/", "//inside.example/", "http://[::1]/", "file:///etc/passwd"],
)
def test_redirect_to_a_private_address_is_blocked(net: dict[str, Any], location: str) -> None:
    net["dns"]["inside.example"] = ["192.168.0.10"]
    net["reply"] = lambda method, url: (302, location)
    assert probe_url("https://ok.example/").result == "blocked"
    assert [s[1] for s in net["sent"]] == ["https://ok.example/"]


def test_connects_to_the_checked_address(net: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A name that answers differently the second time (DNS rebinding) gains nothing."""
    answers = iter([[PUBLIC], ["127.0.0.1"]])
    monkeypatch.setattr(freshness, "_resolve", lambda host, port: next(answers))
    assert probe_url("https://rebind.example/").result == "reachable"
    assert net["sent"] == [("HEAD", "https://rebind.example/", PUBLIC)]


# ── Results ──


@pytest.mark.parametrize(
    ("status", "result"),
    [
        (200, "reachable"), (204, "reachable"), (401, "restricted"), (403, "restricted"), (429, "restricted"),
        (404, "broken"), (410, "broken"), (500, "server_error"), (503, "server_error"), (405, "restricted"),
    ],
)  # fmt: skip
def test_status_codes(net: dict[str, Any], status: int, result: str) -> None:
    net["reply"] = lambda method, url: (status, None)
    r = probe_url("https://a.example/")
    assert (r.result, r.http_code, r.error_class) == (result, status, None)


@pytest.mark.parametrize("refusal", [405, 404, 403, 500, ConnectionResetError(), http.client.BadStatusLine("x")])
def test_get_is_tried_when_head_fails(net: dict[str, Any], refusal: Any) -> None:
    net["reply"] = lambda method, url: refusal if method == "HEAD" and isinstance(refusal, Exception) else (
        (refusal, None) if method == "HEAD" else (200, None)
    )
    assert probe_url("https://a.example/").result == "reachable"
    assert [s[0] for s in net["sent"]] == ["HEAD", "GET"]


def test_a_rate_limited_site_is_not_asked_twice(net: dict[str, Any]) -> None:
    net["reply"] = lambda method, url: (429, None)
    probe_url("https://a.example/")
    assert len(net["sent"]) == 1


@pytest.mark.parametrize(
    ("error", "name"),
    [
        (TimeoutError(), "timeout"),
        (ConnectionRefusedError(), "connection_error"),
        (ssl.SSLCertVerificationError("bad"), "certificate_error"),
        (ssl.SSLError("bad"), "tls_error"),
        (http.client.BadStatusLine("x"), "bad_response"),
        (RuntimeError("unexpected"), "connection_error"),
    ],
)
def test_failures_are_named(net: dict[str, Any], error: Exception, name: str) -> None:
    net["reply"] = lambda method, url: error
    r = probe_url("https://a.example/")
    assert (r.result, r.http_code, r.error_class) == ("unreachable", None, name)


def test_unknown_host(net: dict[str, Any]) -> None:
    net["dns"]["gone.example"] = socket.gaierror("no such host")
    assert probe_url("https://gone.example/").error_class == "dns_error"


@pytest.mark.parametrize(("hops", "result"), [(3, "reachable"), (4, "unreachable")])
def test_three_redirects_at_most(net: dict[str, Any], hops: int, result: str) -> None:
    def reply(method: str, url: str) -> Reply:
        n = int(url.rsplit("/", 1)[1])
        return (200, None) if n == hops else (301, f"/{n + 1}")

    net["reply"] = reply
    assert probe_url("https://a.example/0").result == result
    assert len(net["sent"]) == 4


def test_paths_are_encoded_and_fragments_dropped(net: dict[str, Any]) -> None:
    probe_url("https://a.example/a b/é?q=1&r=%20x#part")
    assert net["sent"][0][1] == "https://a.example/a%20b/%C3%A9?q=1&r=%20x"
    assert freshness.parse_target("https://bücher.example/").host == "xn--bcher-kva.example"


def test_slow_dns_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(freshness, "REQUEST_TIMEOUT_S", 0.1)
    monkeypatch.setattr(freshness, "_resolve", lambda host, port: time.sleep(1))
    assert probe_url("https://slow.example/").error_class == "timeout"


# ── The real request code, against a loopback server ──


@pytest.fixture
def loopback(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Any]]:
    monkeypatch.undo()  # bring back the real _send
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(dict(self.headers))
            if self.path == "/drip":
                try:
                    for _ in range(100):
                        self.wfile.write(b"H")
                        time.sleep(0.05)
                except OSError:
                    return
            self.send_response(302)
            self.send_header("Location", "/next")
            self.send_header("Set-Cookie", "a=b")
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def send(path: str, timeout: float = 3.0) -> tuple[Reply, dict[str, str]]:
        target = freshness.Target("http", "site.example", server.server_port, path)
        return freshness._send("GET", target, "127.0.0.1", timeout), seen[-1]

    yield send
    server.shutdown()
    server.server_close()


def test_request_carries_no_identity(loopback: Callable[..., Any]) -> None:
    (status, location), headers = loopback("/")
    assert (status, location) == (302, "/next")
    assert headers["Host"].startswith("site.example:")
    assert set(headers) == {"Host", "User-Agent", "Accept", "Accept-Encoding", "Connection"}
    assert "esds" not in str(headers).lower() and "@" not in str(headers)


def test_a_dripping_server_is_cut_off(loopback: Callable[..., Any]) -> None:
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        loopback("/drip", timeout=0.4)
    assert time.monotonic() - started < 2


# ── Runs and the log ──


@pytest.mark.parametrize("limit", [0, 16, -1, "all", None])
def test_limits_are_enforced(test_client: TestClient, limit: Any) -> None:
    assert test_client.post(PROBE, json={"limit": limit}).status_code == 422


def test_callers_cannot_supply_a_url(test_client: TestClient, net: dict[str, Any]) -> None:
    assert test_client.post(PROBE, json={"url": "http://10.0.0.1/"}).status_code == 422
    assert net["sent"] == []
    for bad in (0, 16):
        with pytest.raises(ValueError):
            run_probe(bad)


def test_a_run_is_logged(test_client: TestClient, state_db: Any) -> None:
    body = test_client.post(PROBE, json={"limit": 3}).json()
    assert body["checked"] == 3 and body["results"]["reachable"] == 3
    rows = logs(state_db)
    assert len(rows) == 3
    for r in rows:
        assert r["host"] in r["url"] and r["http_code"] == 200 and r["error_class"] is None
        assert r["latency_ms"] >= 0 and r["checked_at"].endswith("+00:00") and r["entity_id"]
    link = next(x for x in freshness_report()["links"] if x["url"] == rows[0]["url"])
    assert (link["result"], link["http_code"], link["checked_at"]) == ("reachable", 200, rows[0]["checked_at"])


def test_eighteen_runs_cover_everything_then_start_again(state_db: Any) -> None:
    for n in range(18):
        assert freshness_report()["coverage"]["runs_left"] == 18 - n
        run_probe()
    coverage = freshness_report()["coverage"]
    assert coverage["checked"] == coverage["total"] == 258 and coverage["runs_left"] == 0
    urls = [r["url"] for r in logs(state_db)]
    assert len(urls) == 270 and len(set(urls[:258])) == 258
    # The last run had 12 places to spare, so it began again with the oldest checks
    assert urls[258:] == urls[:12]
    run_probe()
    assert [r["url"] for r in logs(state_db)][270:] == urls[12:27]


def test_latest_result_wins(net: dict[str, Any], state_db: Any) -> None:
    for _ in range(18):
        run_probe()
    net["reply"] = lambda method, url: (404, None)
    run_probe(2)
    results = freshness_report()["coverage"]["results"]
    assert results["broken"] == 2 and results["reachable"] == 256


def test_partner_links_are_checked_as_untrusted(test_client: TestClient, net: dict[str, Any], state_db: Any) -> None:
    net["dns"]["aaa.example"] = ["10.0.0.1"]
    # Sorts before every real link, so it is in the first run
    approve_overlay(test_client, evidence_url="http://aaa.example/x")
    run_probe(1)
    (row,) = logs(state_db)
    assert (row["entity_type"], row["result"], row["error_class"]) == ("overlay", "blocked", "address_not_public")
    assert net["sent"] == []


def test_one_run_at_a_time(test_client: TestClient, net: dict[str, Any], state_db: Any) -> None:
    started, release = threading.Event(), threading.Event()

    def reply(method: str, url: str) -> Reply:
        started.set()
        release.wait(5)
        return 200, None

    net["reply"] = reply
    first = threading.Thread(target=run_probe, args=(1,))
    first.start()
    assert started.wait(5)
    try:
        busy = test_client.post(PROBE, json={"limit": 1})
        assert busy.status_code == 409 and freshness_report()["coverage"]["is_running"]
    finally:
        release.set()
        first.join(5)
    assert len(logs(state_db)) == 1
    assert test_client.post(PROBE, json={"limit": 1}).status_code == 200


def test_the_lock_is_released_after_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(url: str) -> ProbeResult:
        raise RuntimeError("boom")

    monkeypatch.setattr(freshness, "probe_url", fail)
    with pytest.raises(RuntimeError):
        run_probe(1)
    assert not freshness._run_lock.locked()


def test_probing_changes_no_ages() -> None:
    day = date(2026, 12, 23)
    before = freshness_report(30, day)["categories"]
    run_probe()
    assert freshness_report(30, day)["categories"] == before


def test_an_older_database_gains_the_table(tmp_path: Any) -> None:
    path = tmp_path / "old.db"
    db.init_state_db(path, seed=False)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE freshness_audit_logs")
    conn.commit()
    conn.close()
    db.init_state_db(path, seed=False)
    assert logs(path) == []
