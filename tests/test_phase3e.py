"""Phase 3E: signed GPU readings, health rules, sample clusters and automatic pilot results."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from backend import db, telemetry
from scripts import gpu_agent
from tests.test_phase3a import Person, idp, person  # noqa: F401 - pytest fixtures

API = "/api/telemetry"
CONSENT = {"given_by": "P. Partner", "given_on": "2026-12-01", "reference": "Email 1"}


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A clock the test can move. The agent and the server share it."""

    class Clock:
        at = datetime(2027, 1, 5, 10, 0, tzinfo=timezone.utc)

        def forward(self, **delta: float) -> None:
            self.at += timedelta(**delta)

    clock = Clock()
    monkeypatch.setattr(telemetry, "utc_now", lambda: clock.at)
    return clock


class Machine:
    """A connected cluster of 16 GPUs in 2 servers that signs like the real agent."""

    def __init__(self, client: TestClient, clock: Any, **changes: Any) -> None:
        self.client, self.clock, self.key = client, clock, Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        body = {
            "facility_id": "ESDS_002", "name": "Real cluster", "gpu_label": "B300", "gpu_count": 16,
            "public_key": self.public, **changes,
        }  # fmt: skip
        self.id = ok(client.post(f"{API}/clusters", json=body))["cluster_id"]

    def reading(self, node: str = "a", at: datetime | None = None, **changes: Any) -> dict[str, Any]:
        return {
            "node": node, "at": (at or self.clock.at).isoformat(), "gpu_count": 8, "gpu_util_pct": 80,
            "gpu_temp_c_max": 60, "power_kw": 9, "throttled_gpus": 0, "gpu_faults": 0, "nvlink_errors": 0,
            "ib_links_up": 8, "ib_links_total": 8, **changes,
        }  # fmt: skip

    def result(self, at: datetime | None = None, nccl: float = 380) -> dict[str, Any]:
        return {
            "at": (at or self.clock.at).isoformat(),
            "nccl_busbw_gbps": nccl, "tokens_per_sec": 2000, "storage_read_gbps": 80,
        }  # fmt: skip

    def body(self, readings: Any = (), results: Any = (), **changes: Any) -> bytes:
        return json.dumps(
            {
                "cluster_id": self.id, "sent_at": self.clock.at.isoformat(), "readings": list(readings),
                "results": list(results), **changes,
            }
        ).encode()  # fmt: skip

    def post(self, body: bytes, key: Any = None, cluster: str | None = None, prefix: bytes | None = None) -> Any:
        prefix = telemetry.SIGNATURE_PREFIX if prefix is None else prefix
        signature = base64.b64encode((key or self.key).sign(prefix + body)).decode()
        return self.client.post(
            f"{API}/reports", content=body, headers={"X-Cluster-Id": cluster or self.id, "X-Signature": signature}
        )

    def send(self, *readings: Any, results: Any = ()) -> dict[str, Any]:
        return ok(self.post(self.body(readings, results)))

    def health(self) -> dict[str, Any]:
        return next(c for c in ok(self.client.get(f"{API}/overview"))["clusters"] if c["cluster_id"] == self.id)


def ok(r: Any) -> dict[str, Any]:
    assert r.status_code == 200, r.text
    result: dict[str, Any] = r.json()
    return result


def rfq(client: TestClient, gpu: str = "B300") -> dict[str, Any]:
    return ok(
        client.post(
            "/api/rfq/create",
            json={
                "facility_ids": ["ESDS_002", "IND_003"], "client_label": "Secret Bank", "is_confidential": True,
                "gpu_label": gpu, "gpu_count": 16, "contract_months": 36, "timeline_weeks": 13,
                "compliance_required": [],
            },
        )
    )  # fmt: skip


def dispatch(pack: dict[str, Any], facility: str = "ESDS_002") -> str:
    return str(next(d["dispatch_id"] for d in pack["dispatches"] if d["facility_id"] == facility))


def start(client: TestClient, pack: dict[str, Any], cluster: str, facility: str = "ESDS_002", hours: int = 24) -> Any:
    body = {"dispatch_id": dispatch(pack, facility), "cluster_id": cluster, "hours": hours}
    return client.post(f"{API}/pilots", json=body)


def benchmarks(client: TestClient, pack: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = ok(client.get(f"/api/rfq/{pack['rfq_id']}"))["benchmarks"]
    return found


# ── Signatures ──


def test_signed_report_is_stored_once(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now)
    body = m.body([m.reading("a"), m.reading("b")], [m.result()])
    assert ok(m.post(body)) == {"new_readings": 2, "new_results": 1}
    assert ok(m.post(body)) == {"new_readings": 0, "new_results": 0}
    m.send(m.reading("a", gpu_util_pct=1))  # the same minute cannot be rewritten
    assert m.health()["gpu_util_pct"] == 80


def test_wrong_signatures_are_refused_the_same_way(test_client: TestClient, now: Any) -> None:
    m, other = Machine(test_client, now), Machine(test_client, now)
    body = m.body([m.reading()])
    good = base64.b64encode(m.key.sign(telemetry.SIGNATURE_PREFIX + body)).decode()

    def raw(data: bytes, **headers: str) -> Any:
        return test_client.post(f"{API}/reports", content=data, headers=headers)

    answers = [
        m.post(body, key=other.key),
        m.post(body, cluster=other.id),  # another cluster's name with this key
        other.post(body),  # another cluster's report, signed by the wrong owner
        m.post(body, prefix=b""),
        m.post(body, cluster="CLU_NONE"),
        m.post(body, cluster="CLU_SAMPLE_1"),
        raw(body.replace(b"80", b"90"), **{"X-Cluster-Id": m.id, "X-Signature": good}),
        raw(body, **{"X-Cluster-Id": m.id, "X-Signature": "not base64!"}),
        raw(body, **{"X-Cluster-Id": m.id}),
        raw(b""),
        m.post(m.body([m.reading()], sent_at=(now.at - timedelta(minutes=6)).isoformat())),
        m.post(m.body([m.reading()], cluster_id=other.id)),
    ]
    assert {(r.status_code, r.text) for r in answers} == {(403, '{"detail":"This report was not accepted."}')}
    assert m.health()["status"] == other.health()["status"] == "waiting"


def test_too_large_a_report_is_stopped(test_client: TestClient) -> None:
    r = test_client.post(f"{API}/reports", content=b"x" * (telemetry.MAX_REPORT_BYTES + 1))
    assert r.status_code == 413


@pytest.mark.parametrize(
    "bad",
    [
        {"gpu_util_pct": 101}, {"gpu_util_pct": float("nan")}, {"node": "a b"}, {"node": "x" * 65}, {"power_kw": -1},
        {"throttled_gpus": 9}, {"ib_links_up": 9}, {"ib_links_total": None}, {"extra": 1}, {"at": "2027-01-05T10:00:00"},
        {"at": "2027-01-04T09:00:00Z"}, {"at": "2027-01-05T10:06:00Z"},
    ],
)  # fmt: skip
def test_bad_values_are_refused(test_client: TestClient, now: Any, bad: dict[str, Any]) -> None:
    m = Machine(test_client, now)
    r = m.post(m.body([m.reading() | bad]))
    assert r.status_code == 409, r.text
    assert m.health()["status"] == "waiting"


def test_a_cluster_cannot_invent_servers(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now, gpu_count=2)
    m.send(m.reading("a", gpu_count=1), m.reading("b", gpu_count=1))
    assert "more servers" in m.post(m.body([m.reading("c", gpu_count=1)])).text


# ── Connecting ──


def test_connecting_checks(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now)
    base = {"facility_id": "ESDS_002", "name": "x", "gpu_label": "B300", "gpu_count": 8}

    def connect(**changes: Any) -> Any:
        key = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode()
        return test_client.post(f"{API}/clusters", json={**base, "public_key": key, **changes})

    assert "already in use" in connect(public_key=m.public).text
    assert connect(public_key="abc").status_code == 422
    assert "can sell from" in connect(facility_id="NOPE").text
    assert "consent" in connect(facility_id="IND_003").text
    assert "future" in connect(facility_id="IND_003", consent={**CONSENT, "given_on": "2027-02-01"}).text
    assert connect(facility_id="IND_003", consent=CONSENT).status_code == 200


def test_captive_sites_cannot_connect(test_client: TestClient, now: Any) -> None:
    with db.get_atlas_conn() as conn:
        captive = conn.execute("SELECT facility_id FROM facilities WHERE is_matchable = 0").fetchone()[0]
    key = base64.b64encode(bytes(range(32))).decode()
    body = {"facility_id": captive, "name": "x", "gpu_label": "B300", "gpu_count": 8, "public_key": key}
    assert test_client.post(f"{API}/clusters", json={**body, "consent": CONSENT}).status_code == 409


def test_disconnect_deletes_readings_and_keeps_results(test_client: TestClient, now: Any) -> None:
    m, pack = Machine(test_client, now), rfq(test_client)
    ok(start(test_client, pack, m.id, hours=1))
    m.send(m.reading("a"), m.reading("b"), results=[m.result()])
    now.forward(hours=1)
    m.send(m.reading("a"))
    ok(start(test_client, pack, m.id))
    ok(test_client.post(f"{API}/clusters/{m.id}/disconnect"))
    assert m.post(m.body([m.reading()])).status_code == 403
    with db.get_state_conn() as conn:
        for table in ("telemetry_readings", "telemetry_results"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        assert [r[0] for r in conn.execute("SELECT status FROM telemetry_pilots ORDER BY rowid")] == ["finished", "cancelled"]
    assert len(benchmarks(test_client, pack)) == 1
    assert test_client.post(f"{API}/clusters/{m.id}/disconnect").status_code == 409


def test_old_readings_are_deleted(test_client: TestClient, now: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEMETRY_KEEP_DAYS", "7")
    m = Machine(test_client, now)
    m.send(m.reading("old"), results=[m.result()])
    now.forward(days=7, minutes=1)
    m.send(m.reading("new"))
    assert [n["node"] for n in m.health()["nodes"]] == ["new"]
    with db.get_state_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM telemetry_results").fetchone()[0] == 0


# ── Health ──


@pytest.mark.parametrize(
    ("changes", "status", "text"),
    [
        ({}, "ok", None),
        ({"ib_links_up": 7}, "fault", "1 of 8 InfiniBand links down"),
        ({"gpu_faults": 2}, "fault", "2 GPU faults"),
        ({"throttled_gpus": 3}, "warning", "3 GPUs slowed down by heat"),
        ({"nvlink_errors": 5}, "warning", "5 NVLink errors"),
    ],
)
def test_health_rules(test_client: TestClient, now: Any, changes: dict, status: str, text: str | None) -> None:
    m = Machine(test_client, now)
    m.send(m.reading("a", **changes), m.reading("b"))
    health = m.health()
    assert (health["status"], health["gpus_reporting"], health["power_kw"]) == (status, 16, 18)
    problems = health["nodes"][0]["problems"]
    assert (text in problems[0]["text"]) if text else problems == []


def test_missing_values_are_never_zero(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now)
    blank = dict.fromkeys(telemetry.SIGNALS) | {"ib_links_total": None}
    m.send(m.reading("a", **blank), m.reading("b", **blank))
    health = m.health()
    assert health["gpu_util_pct"] is None and health["power_kw"] is None
    assert health["history"][0]["gpu_util_pct"] is None and health["history"][0]["power_kw"] is None
    assert health["nodes"][0]["not_reported"] == list(telemetry.SIGNALS.values())


def test_silence_is_noticed(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now)
    m.send(m.reading("a"))
    assert (m.health()["status"], m.health()["gpus_reporting"]) == ("silent", 8)  # the other server never reported
    m.send(m.reading("b"))
    assert m.health()["status"] == "ok"
    now.forward(minutes=16)
    m.send(m.reading("a"))
    health = m.health()
    assert health["status"] == "silent" and [n["status"] for n in health["nodes"]] == ["ok", "silent"]
    now.forward(hours=2)
    assert m.health()["gpus_reporting"] == 0 and m.health()["gpu_util_pct"] is None


def test_faults_clear_after_an_hour(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now)
    m.send(m.reading("a", gpu_faults=1), m.reading("b"))
    now.forward(minutes=59)
    m.send(m.reading("a"), m.reading("b"))
    assert m.health()["status"] == "fault"
    now.forward(minutes=2)
    m.send(m.reading("a"), m.reading("b"))
    assert m.health()["status"] == "ok"


def test_history_adds_power_and_weights_use(test_client: TestClient, now: Any) -> None:
    m = Machine(test_client, now)
    later = now.at + timedelta(minutes=2)
    m.send(m.reading("a", gpu_util_pct=100, gpu_count=12), m.reading("b", gpu_util_pct=0, gpu_count=4))
    m.send(m.reading("a", later, gpu_util_pct=100, gpu_count=12))
    assert m.health()["history"] == [{"at": "2027-01-05T10:00:00Z", "gpu_util_pct": 75.0, "power_kw": 18.0}]


# ── Samples ──


def test_samples_until_the_first_real_cluster(test_client: TestClient, now: Any) -> None:
    first = ok(test_client.get(f"{API}/overview"))
    assert first["is_sample"] and [c["is_sample"] for c in first["clusters"]] == [True, True]
    assert all(c["provider_id"] == telemetry.ESDS for c in first["clusters"])  # never another company
    assert [c["status"] for c in first["clusters"]] == ["ok", "fault"]
    assert len(first["clusters"][0]["history"]) in (24, 25)
    now.forward(hours=3)
    assert [c["status"] for c in ok(test_client.get(f"{API}/overview"))["clusters"]] == ["ok", "fault"]
    m = Machine(test_client, now)
    after = ok(test_client.get(f"{API}/overview"))
    assert not after["is_sample"] and [c["cluster_id"] for c in after["clusters"]] == [m.id]
    ok(test_client.post(f"{API}/clusters/{m.id}/disconnect"))
    assert ok(test_client.get(f"{API}/overview"))["clusters"] == []  # samples do not come back


@pytest.mark.parametrize("hours", [1, 24, 72])
def test_sample_pilot_is_ready_at_once_and_marked(test_client: TestClient, now: Any, hours: int) -> None:
    pack = rfq(test_client)
    ready = ok(test_client.get(f"{API}/pilots?rfq_id={pack['rfq_id']}"))
    assert [c["cluster_id"] for c in ready["clusters"]] == ["CLU_SAMPLE_1"]
    ok(start(test_client, pack, "CLU_SAMPLE_1", hours=hours))
    result = benchmarks(test_client, pack)[0]
    assert (result["source"], result["is_sample"], result["hours"], result["coverage_pct"]) == ("measured", True, hours, 100)
    assert result["test_runs"] == hours and result["verified_by"].startswith("Sample readings")


def test_sample_result_never_replaces_a_typed_one(test_client: TestClient, now: Any) -> None:
    pack = rfq(test_client)
    typed(test_client, pack)
    ok(start(test_client, pack, "CLU_SAMPLE_1"))
    assert [b["is_replaced"] for b in benchmarks(test_client, pack) if b["source"] == "typed"] == [False]


# ── Pilots ──


def typed(client: TestClient, pack: dict[str, Any]) -> None:
    provider = next(d["provider_id"] for d in pack["dispatches"] if d["facility_id"] == "ESDS_002")
    body = {
        "rfq_id": pack["rfq_id"], "provider_id": provider, "nccl_busbw_gbps": 1, "tokens_per_sec": 1,
        "storage_read_gbps": 1, "verified_by": "Staff",
    }  # fmt: skip
    ok(client.post("/api/benchmarks", json=body))


def test_result_arrives_by_itself_and_replaces_the_typed_one(test_client: TestClient, now: Any) -> None:
    m, pack = Machine(test_client, now), rfq(test_client)
    typed(test_client, pack)
    m.send(m.reading("a", throttled_gpus=1), results=[m.result(nccl=9)])
    now.forward(minutes=5)
    ok(start(test_client, pack, m.id, hours=2))
    for step in range(24):
        run = [m.result(nccl=300 + step)] if step in (0, 6, 12) else []
        m.send(m.reading("a"), *([m.reading("b")] if step < 12 else []), results=run)
        now.forward(minutes=5)
    assert len(benchmarks(test_client, pack)) == 1  # still only the typed one
    m.send(m.reading("a", throttled_gpus=8), results=[m.result(nccl=999)])  # after the end, so not counted
    measured, old = sorted(benchmarks(test_client, pack), key=lambda b: b["source"])
    assert measured["nccl_busbw_gbps"] == 306 and measured["test_runs"] == 3
    assert measured["thermal_throttle_detected"] is False and measured["coverage_pct"] == 75
    assert old["is_replaced"] and not measured["is_replaced"] and not measured["is_sample"]
    assert ok(test_client.get("/api/ops/audit"))["entries"][0]["actor_name"] == "Connected cluster"


def test_pilot_without_results_fails_with_a_reason(test_client: TestClient, now: Any) -> None:
    m, pack = Machine(test_client, now), rfq(test_client)
    pilot = ok(start(test_client, pack, m.id, hours=1))["pilot_id"]
    m.send(m.reading("a"))
    assert "No test results" in test_client.post(f"{API}/pilots/{pilot}/finish").text
    now.forward(hours=1)
    m.send(m.reading("a"))
    listed = ok(test_client.get(f"{API}/pilots?rfq_id={pack['rfq_id']}"))["pilots"][0]
    assert listed["status"] == "failed" and "No test results" in listed["problem"]
    assert benchmarks(test_client, pack) == []


def test_unknown_heat_is_not_called_a_pass(test_client: TestClient, now: Any) -> None:
    m, pack = Machine(test_client, now), rfq(test_client)
    pilot = ok(start(test_client, pack, m.id))["pilot_id"]
    m.send(m.reading("a", throttled_gpus=None), results=[m.result()])
    assert "heat" in test_client.post(f"{API}/pilots/{pilot}/finish").text
    now.forward(minutes=5)
    m.send(m.reading("a", throttled_gpus=1))
    ok(test_client.post(f"{API}/pilots/{pilot}/finish"))
    result = benchmarks(test_client, pack)[0]
    assert result["thermal_throttle_detected"] is True and result["coverage_pct"] == 0  # 2 of 576 readings


def test_pilot_rules(test_client: TestClient, now: Any) -> None:
    m, pack = Machine(test_client, now), rfq(test_client)
    assert "different site" in start(test_client, pack, m.id, "IND_003").text
    assert "H200" in start(test_client, rfq(test_client, "H200"), m.id).text
    assert start(test_client, pack, "CLU_SAMPLE_1").status_code == 404
    pilot = ok(start(test_client, pack, m.id))["pilot_id"]
    assert "already running" in start(test_client, pack, m.id).text
    ok(test_client.post(f"{API}/pilots/{pilot}/cancel"))
    for step in ("cancel", "finish"):
        assert test_client.post(f"{API}/pilots/{pilot}/{step}").status_code == 409
        assert test_client.post(f"{API}/pilots/none/{step}").status_code == 404
    assert test_client.get(f"{API}/pilots?rfq_id=none").status_code == 404
    ok(start(test_client, pack, m.id))


def test_the_cluster_never_learns_the_rfq_or_client(test_client: TestClient, now: Any) -> None:
    m, pack = Machine(test_client, now), rfq(test_client)
    ok(start(test_client, pack, m.id))
    assert set(m.send(m.reading("a"))) == {"new_readings", "new_results"}


def test_partners_cannot_see_health(person: Person) -> None:  # noqa: F811
    for role in ("partner", "client_viewer"):
        assert person(role, role).get(f"{API}/overview").status_code == 403


# ── The agent ──


def test_agent_reads_nvidia_smi() -> None:
    text = "90, 61, 900.5, Not Active, Not Active\n70, 74, 1000, Active, Not Active\n"
    assert gpu_agent.parse_smi(text) == {
        "gpu_count": 2, "gpu_util_pct": 80.0, "gpu_temp_c_max": 74.0, "power_kw": 1.901, "throttled_gpus": 1,
    }  # fmt: skip
    partly = gpu_agent.parse_smi("90, 61, [N/A], [N/A], Not Active\n")
    assert partly["power_kw"] is None and partly["throttled_gpus"] is None


def test_agent_counts_infiniband(tmp_path: Path) -> None:
    assert gpu_agent.infiniband_links(tmp_path) == {}
    for n, state in enumerate(("4: ACTIVE\n", "1: DOWN\n")):
        port = tmp_path / f"mlx5_{n}" / "ports" / "1"
        port.mkdir(parents=True)
        (port / "state").write_text(state)
    assert gpu_agent.infiniband_links(tmp_path) == {"ib_links_up": 1, "ib_links_total": 2}


def test_agent_to_server(test_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real script, from creating a key to a stored reading. Only nvidia-smi and the network are replaced."""
    key_file = tmp_path / "cluster.key"
    public = gpu_agent.create_key(key_file)
    with pytest.raises(FileExistsError):
        gpu_agent.create_key(key_file)
    body = {"facility_id": "ESDS_002", "name": "Real", "gpu_label": "B300", "gpu_count": 1, "public_key": public}
    cluster = ok(test_client.post(f"{API}/clusters", json=body))["cluster_id"]
    results = tmp_path / "results.jsonl"
    at = datetime.now(timezone.utc)
    line = {"nccl_busbw_gbps": 380, "tokens_per_sec": 1950, "storage_read_gbps": 82}
    results.write_text("".join(json.dumps({"at": t.isoformat(), **line}) + "\n" for t in (at - timedelta(days=2), at)))
    sent = []

    def deliver(url: str, data: bytes, headers: dict[str, str]) -> None:
        sent.append(ok(test_client.post(url.removeprefix("https://disha.test"), content=data, headers=headers)))

    monkeypatch.setattr(gpu_agent, "nvidia_smi", lambda: "90, 61, 900, Not Active, Not Active\n")
    monkeypatch.setattr(gpu_agent, "send", deliver)
    gpu_agent.run(gpu_agent.check_url("https://disha.test/"), cluster, gpu_agent.load_key(key_file), results, True)
    assert sent == [{"new_readings": 1, "new_results": 1}]
    health = ok(test_client.get(f"{API}/overview"))["clusters"][0]
    assert health["gpus_reporting"] == 1 and "NVLink" in health["nodes"][0]["not_reported"]


def test_agent_refuses_plain_http() -> None:
    for url in ("http://disha.example.com", "ftp://x", "http://localhost.example.com"):
        with pytest.raises(SystemExit):
            gpu_agent.check_url(url)
    assert gpu_agent.check_url("http://127.0.0.1:8010") == "http://127.0.0.1:8010/api/telemetry/reports"
    assert gpu_agent.SIGNATURE_PREFIX == telemetry.SIGNATURE_PREFIX
