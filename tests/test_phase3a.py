"""Phase 3A: sign-in, roles on every route, partner and client limits, link expiry and the audit log."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from backend import access, auth, db
from backend.main import app
from tests.fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdp

APP_URL = "http://localhost:5173"
ORIGIN = {"Origin": APP_URL}
ROLE_NAMES = {r: f"swaraj-{r.replace('_', '-')}" for r in auth.ALL_ROLES}
SHORTLIST = {"requested_gpu": "B300", "gpu_count": 64, "facility_ids": ["ESDS_002", "IND_003"]}
Person = Callable[..., TestClient]


@pytest.fixture
def idp(monkeypatch: pytest.MonkeyPatch) -> FakeIdp:
    """Turn sign-in on, against a fake provider."""
    fake = FakeIdp()
    settings = auth.AuthSettings(
        mode="oidc",
        issuer=ISSUER,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri="http://localhost:8010/api/auth/callback",
        app_url=APP_URL,
        role_names=tuple((name, role) for role, name in ROLE_NAMES.items()),
    )
    monkeypatch.setattr(auth, "settings", settings)
    monkeypatch.setattr(auth, "provider", auth.OidcProvider(fake.transport()))
    return fake


@pytest.fixture
def person(idp: FakeIdp) -> Iterator[Person]:
    """person("asha", "presales") returns a browser signed in as Asha."""
    clients: list[TestClient] = []

    def sign_in(sub: str, *roles: str) -> TestClient:
        client = TestClient(app, headers=ORIGIN, follow_redirects=False)
        clients.append(client)
        assert "auth_error" not in finish(client, idp, sub, [ROLE_NAMES[r] for r in roles])
        return client

    yield sign_in
    for c in clients:
        c.close()


def browser() -> TestClient:
    return TestClient(app, headers=ORIGIN, follow_redirects=False)


def finish(client: TestClient, idp: FakeIdp, sub: str, groups: list[str], path: str = "/", **claims: Any) -> str:
    """Run the whole sign-in and return where the browser ends up."""
    start = client.get("/api/auth/login", params={"return_to": path})
    code, state = idp.approve(start.headers["location"], sub, groups, **claims)
    return client.get("/api/auth/callback", params={"code": code, "state": state}).headers["location"]


def me(client: TestClient) -> dict[str, Any] | None:
    return client.get("/api/auth/me").json()["user"]


def rows(sql: str, *args: Any) -> list[sqlite3.Row]:
    with db.get_state_conn() as conn:
        return conn.execute(sql, args).fetchall()


def claim(**changes: Any) -> dict[str, Any]:
    return {
        "submission_type": "claim_existing_pin",
        "facility_id": "IND_003",
        "available_gpu_model": "B300",
        "available_gpu_count": 256,
        "wholesale_usd_hr": 4.8,
        "contact_name": "Test",
        "contact_email": "test@example.com",
        **changes,
    }


def provider_of(facility_id: str) -> str:
    with db.get_atlas_conn() as conn:
        return conn.execute(
            "SELECT provider_id FROM facilities WHERE facility_id = ?", (facility_id,)
        ).fetchone()[0]


def link_partner(ops: TestClient, partner: TestClient, facility_id: str = "IND_003") -> None:
    user_id = me(partner)["user_id"]
    r = ops.post(f"/api/ops/people/{user_id}", json={"provider_id": provider_of(facility_id)})
    assert r.status_code == 200, r.text


# ── Every route, every role ──


def test_policy_lists_exactly_the_routes_that_exist() -> None:
    schema = app.openapi()["paths"]
    real = {(m.upper(), path) for path, methods in schema.items() for m in methods}
    assert real == set(access.POLICY)


@pytest.mark.parametrize("route", sorted(access.POLICY), ids=lambda r: f"{r[0]} {r[1]}")
def test_role_by_route_matrix(route: tuple[str, str], person: Person) -> None:
    method, template = route
    allowed = access.POLICY[route]
    url = re.sub(r"\{\w+\}", "none", template)

    def call(client: TestClient) -> tuple[int, str]:
        # A list is never a valid body, so an allowed call stops at validation and changes nothing
        r = client.request(method, url, json=None if method == "GET" else [])
        return r.status_code, r.text

    status, _ = call(browser())
    assert (status == 401) == (allowed is not access.PUBLIC)
    for role in auth.ALL_ROLES:
        status, text = call(person(role, role))
        refused = status == 403 and "does not have access" in text
        assert refused == (bool(allowed) and role not in allowed), f"{role} got {status}"
        assert status != 401 and status < 500


def test_unlisted_route_is_refused(monkeypatch: pytest.MonkeyPatch, person: Person) -> None:
    monkeypatch.delitem(access.POLICY, ("GET", "/api/chips"))
    assert person("asha", "ops_admin").get("/api/chips").status_code == 403


def test_demo_mode_needs_no_sign_in(test_client: TestClient) -> None:
    body = test_client.get("/api/auth/me").json()
    assert body["mode"] == "demo" and set(body["user"]["roles"]) == set(auth.ALL_ROLES)
    assert test_client.get("/api/map").status_code == 200


def test_health_hides_counts_from_strangers(person: Person) -> None:
    assert browser().get("/api/health").json() == {"status": "ok"}
    assert person("p", "partner").get("/api/health").json() == {"status": "ok"}
    assert "state_db" in person("a", "presales").get("/api/health").json()


# ── Sign-in ──


def test_sign_in_returns_to_the_page_and_stores_no_secret(idp: FakeIdp) -> None:
    client = browser()
    assert finish(client, idp, "asha", ["swaraj-presales"], path="/partner-claim") == f"{APP_URL}/partner-claim"
    assert me(client)["roles"] == ["presales"]
    cookie = client.cookies.get(auth.SESSION_COOKIE)
    assert cookie and cookie not in str([tuple(r) for r in rows("SELECT * FROM auth_sessions")])


def test_session_cookie_is_locked_down(idp: FakeIdp) -> None:
    client = browser()
    start = client.get("/api/auth/login")
    code, state = idp.approve(start.headers["location"], "asha", ["swaraj-presales"])
    cookies = client.get("/api/auth/callback", params={"code": code, "state": state}).headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith(auth.SESSION_COOKIE)).lower()
    assert "httponly" in session and "samesite=lax" in session


@pytest.mark.parametrize("path", ["//evil.example", "https://evil.example", "/\\evil.example", "/a\nb", "", None])
def test_return_path_cannot_leave_the_app(path: str | None) -> None:
    assert auth.safe_return_path(path) == "/"


def test_sign_in_answer_works_once(idp: FakeIdp) -> None:
    client = browser()
    start = client.get("/api/auth/login")
    code, state = idp.approve(start.headers["location"], "asha", ["swaraj-presales"])
    params = {"code": code, "state": state}
    assert client.get("/api/auth/callback", params=params).headers["location"] == f"{APP_URL}/"
    assert "auth_error=expired" in client.get("/api/auth/callback", params=params).headers["location"]


def test_sign_in_started_in_another_browser_is_refused(idp: FakeIdp) -> None:
    start = browser().get("/api/auth/login")
    code, state = idp.approve(start.headers["location"], "attacker", ["swaraj-ops-admin"])
    victim = browser()
    r = victim.get("/api/auth/callback", params={"code": code, "state": state})
    assert "auth_error=expired" in r.headers["location"] and me(victim) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "another-app"},
        {"iss": "http://localhost:9999"},
        {"nonce": "wrong"},
        {"exp": 1},
        {"aud": [CLIENT_ID, "another-app"]},
    ],
    ids=["audience", "issuer", "nonce", "expired", "authorised-party"],
)
def test_bad_id_tokens_are_refused(idp: FakeIdp, changes: dict[str, Any]) -> None:
    idp.token_changes = changes
    client = browser()
    assert "auth_error=invalid_token" in finish(client, idp, "asha", ["swaraj-presales"])
    assert me(client) is None


def test_token_signed_by_someone_else_is_refused(idp: FakeIdp) -> None:
    idp.sign_with = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert "auth_error=invalid_token" in finish(browser(), idp, "asha", ["swaraj-presales"])


def test_token_signed_with_the_shared_secret_is_refused(idp: FakeIdp) -> None:
    idp.sign_with, idp.algorithm = "x" * 64, "HS256"
    assert "auth_error=invalid_token" in finish(browser(), idp, "asha", ["swaraj-presales"])


def test_key_rotation_is_picked_up(idp: FakeIdp, monkeypatch: pytest.MonkeyPatch) -> None:
    finish(browser(), idp, "asha", ["swaraj-presales"])
    monkeypatch.setattr(auth.OidcProvider, "KEY_RETRY_SECONDS", -1)
    idp.key, idp.kid = rsa.generate_private_key(public_exponent=65537, key_size=2048), "key-2"
    assert "auth_error" not in finish(browser(), idp, "asha", ["swaraj-presales"])


def test_wrong_issuer_in_provider_settings(idp: FakeIdp) -> None:
    idp.issuer_in_metadata = "http://localhost:9999"
    r = browser().get("/api/auth/login")
    assert r.headers["location"] == f"{APP_URL}/?auth_error=provider_error"


def test_user_without_a_role_gets_no_session(idp: FakeIdp) -> None:
    client = browser()
    assert "auth_error=no_role" in finish(client, idp, "stranger", ["some-other-group"])
    assert me(client) is None and not rows("SELECT * FROM app_users")


def test_nested_role_claim(idp: FakeIdp, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    monkeypatch.setattr(auth, "settings", replace(auth.settings, role_claim="realm_access.roles"))
    client = browser()
    finish(client, idp, "asha", [], realm_access={"roles": ["swaraj-ops-admin"]})
    assert me(client)["roles"] == ["ops_admin"]


def test_sign_out_and_expiry(person: Person) -> None:
    client = person("asha", "presales")
    copied = dict(client.cookies)
    client.post("/api/auth/logout")
    thief = TestClient(app, headers=ORIGIN, cookies=copied)
    assert me(thief) is None

    idle = person("ben", "presales")
    with db.get_state_conn() as conn:
        conn.execute("UPDATE auth_sessions SET last_seen_at = '2020-01-01T00:00:00+00:00'")
    assert idle.get("/api/map").status_code == 401
    old = person("cam", "presales")
    with db.get_state_conn() as conn:
        conn.execute("UPDATE auth_sessions SET expires_at = '2020-01-01T00:00:00+00:00'")
    assert old.get("/api/map").status_code == 401


@pytest.mark.parametrize("origin", ["https://evil.example", "null", None])
def test_other_websites_cannot_use_a_session(person: Person, origin: str | None) -> None:
    client = person("asha", "presales")
    client.headers.pop("origin")
    r = client.post("/api/briefs/match", json={}, headers={"Origin": origin} if origin else {})
    assert r.status_code == 403 and len(rows("SELECT * FROM client_briefs")) == 3


@pytest.mark.parametrize(
    "env",
    [
        {"AUTH_MODE": "off"},
        {"AUTH_MODE": "oidc"},
        {"OIDC_ISSUER": "http://login.example.com"},
        {"APP_URL": "http://disha.example.com"},
        {"SESSION_HOURS": "999"},
        {"OIDC_ROLE_PARTNER": "swaraj-ops-admin"},
    ],
    ids=["unknown-mode", "missing-values", "plain-http-issuer", "plain-http-app", "long-session", "same-role-name"],
)
def test_unsafe_settings_stop_the_app(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    good = {
        "AUTH_MODE": "oidc",
        "OIDC_ISSUER": "https://login.example.com",
        "OIDC_CLIENT_ID": "x",
        "OIDC_CLIENT_SECRET": "y",
        "OIDC_REDIRECT_URI": "https://disha.example.com/api/auth/callback",
        "APP_URL": "https://disha.example.com",
    }
    for name in good:
        monkeypatch.delenv(name, raising=False)
    for name, value in (env if len(env) == 1 and "AUTH_MODE" in env else {**good, **env}).items():
        monkeypatch.setenv(name, value)
    with pytest.raises(auth.AuthConfigError):
        auth.load_settings()


def test_good_settings_use_secure_cookies(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "AUTH_MODE": "oidc",
        "OIDC_ISSUER": "https://login.example.com",
        "OIDC_CLIENT_ID": "x",
        "OIDC_CLIENT_SECRET": "y",
        "OIDC_REDIRECT_URI": "https://disha.example.com/api/auth/callback",
        "APP_URL": "https://disha.example.com/",
    }.items():
        monkeypatch.setenv(name, value)
    s = auth.load_settings()
    assert s.secure_cookies and s.app_url == "https://disha.example.com"


# ── Partners ──


def test_partner_submits_only_for_their_own_provider(person: Person) -> None:
    ops, partner = person("olga", "ops_admin"), person("pat", "partner")
    assert partner.post("/api/partners/submissions", json=claim()).status_code == 403  # not linked yet
    link_partner(ops, partner)
    assert partner.post("/api/partners/submissions", json=claim()).status_code == 200
    assert partner.post("/api/partners/submissions", json=claim(facility_id="IND_001")).status_code == 403
    other = claim(submission_type="map_unmapped_provider", facility_id=None, provider_id="PRV_ESDS")
    assert partner.post("/api/partners/submissions", json=other).status_code == 403
    sites = partner.get("/api/partners/me").json()["sites"]
    assert "IND_003" in [s["facility_id"] for s in sites] and "IND_001" not in [s["facility_id"] for s in sites]


def test_partner_cannot_name_another_provider_on_a_new_site(person: Person) -> None:
    ops, partner = person("olga", "ops_admin"), person("pat", "partner")
    site = claim(
        submission_type="new_facility", facility_id=None, provider_name="X", site_name="Y",
        country="India", city_or_region="Pune", lat=18.5, lng=73.8,
    )
    assert partner.post("/api/partners/submissions", json={**site, "provider_id": "PRV_ESDS"}).status_code == 403
    assert partner.post("/api/partners/submissions", json=site).status_code == 200
    link_partner(ops, partner)
    saved = partner.post("/api/partners/submissions", json=site).json()["submission"]
    assert saved["provider_id"] == provider_of("IND_003")


def test_partner_sees_only_their_own_submissions(person: Person) -> None:
    ops = person("olga", "ops_admin")
    pat, sam = person("pat", "partner"), person("sam", "partner")
    link_partner(ops, pat)
    sub = pat.post("/api/partners/submissions", json=claim()).json()["submission"]["submission_id"]
    ops.post(f"/api/partners/submissions/{sub}/reject", json={"reviewer_notes": "private note"})
    mine = pat.get("/api/partners/my-submissions")
    assert [s["submission_id"] for s in mine.json()["submissions"]] == [sub]
    assert "private note" not in mine.text and "reviewer" not in mine.text
    assert sam.get("/api/partners/my-submissions").json()["submissions"] == []


# ── Two-person approval ──


def test_overlay_needs_two_different_people(person: Person) -> None:
    ann, bob = person("ann", "ops_admin"), person("bob", "ops_admin")
    partner = person("pat", "partner")
    link_partner(ann, partner)
    sub = partner.post("/api/partners/submissions", json=claim()).json()["submission"]["submission_id"]
    url = f"/api/partners/submissions/{sub}/approve"

    first = ann.post(url)
    assert first.status_code == 200 and first.json()["published"] is False
    assert ann.post(url).status_code == 409
    assert ann.get("/api/partners/overlays").json()["count"] == 0
    listed = bob.get("/api/partners/submissions?status=pending_review").json()["submissions"][0]
    assert listed["approvals_required"] == 2 and [a["approver_name"] for a in listed["approvals"]] == ["Ann"]

    assert bob.post(url).json()["published"] is True
    assert ann.get("/api/partners/overlays").json()["count"] == 1
    actions = [r["action"] for r in rows("SELECT action FROM audit_log WHERE target_type != 'user'")]
    assert actions == ["submit_capacity", "approve_submission", "approve_submission", "publish_overlay"]


def test_nobody_approves_their_own_submission(person: Person) -> None:
    ann = person("ann", "ops_admin")
    sub = ann.post("/api/partners/submissions", json=claim()).json()["submission"]["submission_id"]
    assert ann.post(f"/api/partners/submissions/{sub}/approve").status_code == 403
    # Ann entered it, so Bob is the second person
    assert person("bob", "ops_admin").post(f"/api/partners/submissions/{sub}/approve").json()["published"] is True


def test_failed_publish_records_no_approval(person: Person) -> None:
    ann = person("ann", "ops_admin")
    assert ann.post("/api/partners/submissions/none/approve").status_code == 404
    assert not rows("SELECT * FROM submission_approvals")


# ── People ──


def test_disabled_account_is_signed_out_and_stays_out(person: Person, idp: FakeIdp) -> None:
    ops, asha = person("olga", "ops_admin"), person("asha", "presales")
    user_id = me(asha)["user_id"]
    assert ops.post(f"/api/ops/people/{user_id}", json={"is_disabled": True}).status_code == 200
    assert asha.get("/api/map").status_code == 401
    assert "auth_error=disabled" in finish(browser(), idp, "asha", ["swaraj-presales"])


def test_people_changes_are_limited(person: Person) -> None:
    ops, asha, pat = person("olga", "ops_admin"), person("asha", "presales"), person("pat", "partner")
    own, staff, partner = (f"/api/ops/people/{me(c)['user_id']}" for c in (ops, asha, pat))
    assert ops.post(own, json={"is_disabled": True}).status_code == 400
    assert ops.post(staff, json={"provider_id": provider_of("IND_003")}).status_code == 400
    assert ops.post(partner, json={"provider_id": "PRV_NOPE"}).status_code == 400
    assert ops.post(partner, json={"roles": ["ops_admin"]}).status_code == 422
    with db.get_atlas_conn() as conn:
        captive = conn.execute(
            "SELECT provider_id FROM providers WHERE supply_bucket = 'captive_intel' LIMIT 1"
        ).fetchone()[0]
    assert ops.post(partner, json={"provider_id": captive}).status_code == 400


# ── Client files ──


def test_client_sees_only_their_own_client_safe_files(person: Person) -> None:
    from io import BytesIO

    from openpyxl import load_workbook

    staff, cleo, dev = person("asha", "presales"), person("cleo", "client_viewer"), person("dev", "client_viewer")
    share = {
        "user_id": me(cleo)["user_id"],
        "title": "Bill of quantities",
        "boq": {
            **SHORTLIST,
            "reveal_partner_names": True,
            "include_internal_sheet": True,
            "brokerage_scenario": {"wholesale_usd_hr": 4.0},
        },
    }
    made = staff.post("/api/client-documents", json=share)
    assert made.status_code == 200, made.text
    doc = made.json()["document_id"]

    assert [d["document_id"] for d in cleo.get("/api/client-documents").json()["documents"]] == [doc]
    assert dev.get("/api/client-documents").json()["documents"] == []
    assert dev.get(f"/api/client-documents/{doc}/download").status_code == 404

    book = load_workbook(BytesIO(cleo.get(f"/api/client-documents/{doc}/download").content))
    text = " ".join(str(c.value) for ws in book for row in ws for c in row if c.value is not None)
    assert len(book.sheetnames) == 3 and "E2E" not in text and "holesale" not in text

    staff.post(f"/api/client-documents/{doc}/revoke")
    assert cleo.get("/api/client-documents").json()["documents"] == []
    assert cleo.get(f"/api/client-documents/{doc}/download").status_code == 404


def test_files_can_go_only_to_clients(person: Person) -> None:
    staff, pat = person("asha", "presales"), person("pat", "partner")
    body = {"user_id": me(pat)["user_id"], "title": "x", "proposal": SHORTLIST}
    assert staff.post("/api/client-documents", json=body).status_code == 400
    assert staff.post("/api/client-documents", json={**body, "boq": SHORTLIST}).status_code == 422
    assert staff.get("/api/client-documents/recipients").json()["recipients"] == []


# ── Supplier links ──


def make_rfq(client: TestClient) -> dict[str, Any]:
    r = client.post("/api/rfq/create", json={"facility_ids": ["IND_003"], "gpu_label": "B300", "gpu_count": 64})
    assert r.status_code == 200, r.text
    return r.json()


QUOTE = {"quoted_usd_hr": 4.9, "commitment_offered": "3-Year Reserved", "handover_weeks": 8, "sla_uptime_pct": 99.9}


def test_supplier_needs_no_account_but_the_link_expires(person: Person) -> None:
    staff = person("asha", "presales")
    d = make_rfq(staff)["dispatches"][0]
    supplier, url = browser(), f"/api/rfq/token/{d['token']}"
    assert supplier.get(url).status_code == 200
    with db.get_state_conn() as conn:
        conn.execute("UPDATE rfq_dispatches SET expires_at = '2020-01-01T00:00:00+00:00'")
    assert supplier.get(url).status_code == 410
    assert supplier.post(f"{url}/quote", json=QUOTE).status_code == 410
    assert not rows("SELECT 1 FROM rfq_dispatches WHERE quoted_usd_hr IS NOT NULL")


def test_revoke_and_renew_a_supplier_link(person: Person) -> None:
    staff = person("asha", "presales")
    rfq = make_rfq(staff)
    d, supplier = rfq["dispatches"][0], browser()
    base = f"/api/rfq/dispatch/{d['dispatch_id']}"
    assert staff.post(f"{base}/revoke").status_code == 200
    assert supplier.get(f"/api/rfq/token/{d['token']}").status_code == 410
    new_path = staff.post(f"{base}/renew").json()["quote_path"]
    new_token = new_path.rsplit("/", 1)[1]
    assert supplier.get(f"/api/rfq/token/{d['token']}").status_code == 404
    assert supplier.get(f"/api/rfq/token/{new_token}").status_code == 200
    detail = staff.get(f"/api/rfq/{rfq['rfq_id']}").json()["dispatches"][0]
    assert detail["link_state"] == "open" and detail["expires_at"] > db.utc_now_iso()
    staff.post(f"/api/rfq/{rfq['rfq_id']}/close")
    assert staff.post(f"{base}/renew").status_code == 409


def test_links_from_before_this_phase_also_expire(test_client: TestClient) -> None:
    token = make_rfq(test_client)["dispatches"][0]["token"]
    with db.get_state_conn() as conn:
        conn.execute("UPDATE rfq_dispatches SET expires_at = NULL")
    assert test_client.get(f"/api/rfq/token/{token}").status_code == 200
    with db.get_state_conn() as conn:
        conn.execute("UPDATE rfq_packs SET created_at = '2020-01-01T00:00:00+00:00'")
    assert test_client.get(f"/api/rfq/token/{token}").status_code == 410


# ── Audit log ──


def test_audit_log_records_exports_without_secrets(person: Person) -> None:
    staff, ops = person("asha", "presales"), person("olga", "ops_admin")
    d = make_rfq(staff)["dispatches"][0]
    assert staff.post("/api/export/boq", json={**SHORTLIST, "reveal_partner_names": True}).status_code == 200
    log = ops.get("/api/ops/audit").json()["entries"]
    assert not any(e["actor_name"].startswith("USR_") for e in log)
    export = next(e for e in log if e["action"] == "export_boq")
    assert export["actor_name"] == "Asha" and export["detail"]["partner_names_shown"] is True
    assert d["token"] not in str(log)
    page = ops.get("/api/ops/audit", params={"limit": 1, "before_id": log[0]["audit_id"]}).json()["entries"]
    assert [e["audit_id"] for e in page] == [log[1]["audit_id"]]


@pytest.mark.parametrize("sql", ["UPDATE audit_log SET actor_name = 'x'", "DELETE FROM audit_log"])
def test_audit_log_cannot_be_changed(person: Person, sql: str) -> None:
    person("asha", "presales")
    with pytest.raises(sqlite3.IntegrityError), db.get_state_conn() as conn:
        conn.execute(sql)
    assert rows("SELECT * FROM audit_log")


@pytest.mark.sqlite_file
def test_demo_reset_keeps_the_audit_log(person: Person, state_db: Path) -> None:
    person("asha", "presales")
    with db.get_state_conn(state_db) as conn:
        db.clear_runtime_data(conn)
    assert rows("SELECT * FROM audit_log") and not rows("SELECT * FROM app_users")
