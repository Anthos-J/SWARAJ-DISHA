"""Who may call each route. One table, checked before any route runs.

A route missing from POLICY is refused, so a new route cannot be left open by mistake.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from backend import auth, limits
from backend.auth import CLIENT_VIEWER, OPS_ADMIN, PARTNER, PRESALES

PUBLIC: frozenset[str] = frozenset()  # no sign-in needed
SIGNED_IN = frozenset({PRESALES, OPS_ADMIN, PARTNER, CLIENT_VIEWER})
STAFF = frozenset({PRESALES, OPS_ADMIN})
OPS = frozenset({OPS_ADMIN})
SUPPLY = frozenset({OPS_ADMIN, PARTNER})
SUPPLY_OR_STAFF = STAFF | {PARTNER}
DOCUMENT_READERS = STAFF | {CLIENT_VIEWER}

POLICY: dict[tuple[str, str], frozenset[str]] = {
    ("GET", "/api/health"): PUBLIC,
    ("GET", "/api/attribution"): PUBLIC,
    ("GET", "/api/auth/me"): PUBLIC,
    ("GET", "/api/auth/login"): PUBLIC,
    ("GET", "/api/auth/callback"): PUBLIC,
    ("POST", "/api/auth/logout"): PUBLIC,
    # Suppliers hold a private link instead of an account
    ("GET", "/api/rfq/token/{token}"): PUBLIC,
    ("POST", "/api/rfq/token/{token}/quote"): PUBLIC,
    # Atlas and deals
    ("GET", "/api/map"): STAFF,
    ("GET", "/api/facilities/{facility_id}"): STAFF,
    ("GET", "/api/providers"): STAFF,
    ("GET", "/api/chips"): STAFF,
    ("POST", "/api/briefs/parse"): STAFF,
    ("POST", "/api/briefs/match"): STAFF,
    ("GET", "/api/briefs"): STAFF,
    ("GET", "/api/briefs/{brief_id}"): STAFF,
    ("POST", "/api/compare/evaluate"): STAFF,
    ("POST", "/api/sovereignty/scorecard"): STAFF,
    ("POST", "/api/pricing/evaluate-quote"): STAFF,
    ("GET", "/api/pricing/model-stats"): STAFF,
    ("POST", "/api/brokerage/simulate"): STAFF,
    ("GET", "/api/brokerage/defaults"): STAFF,
    ("GET", "/api/rfq/list"): STAFF,
    ("POST", "/api/rfq/create"): STAFF,
    ("GET", "/api/rfq/{rfq_id}"): STAFF,
    ("POST", "/api/rfq/{rfq_id}/close"): STAFF,
    ("POST", "/api/rfq/dispatch/{dispatch_id}/revoke"): STAFF,
    ("POST", "/api/rfq/dispatch/{dispatch_id}/renew"): STAFF,
    ("POST", "/api/benchmarks"): STAFF,
    ("POST", "/api/export/boq"): STAFF,
    ("POST", "/api/export/proposal-pdf"): STAFF,
    ("GET", "/api/analytics/demand-radar"): STAFF,
    # ESDS rate card
    ("GET", "/api/rate-card"): STAFF,
    ("POST", "/api/rate-card/estimate"): STAFF,
    ("GET", "/api/rate-card/template"): STAFF,
    ("POST", "/api/rate-card/upload"): OPS,
    # Sales and billing: Presales sells, Ops Admin approves and bills
    ("GET", "/api/sales/overview"): STAFF,
    ("POST", "/api/sales/quotes/preview"): STAFF,
    ("POST", "/api/sales/quotes"): STAFF,
    ("PUT", "/api/sales/quotes/{quote_id}"): STAFF,
    ("POST", "/api/sales/quotes/{quote_id}/approve"): OPS,
    ("POST", "/api/sales/quotes/{quote_id}/reopen"): STAFF,
    ("POST", "/api/sales/quotes/{quote_id}/decline"): STAFF,
    ("POST", "/api/sales/quotes/{quote_id}/accept"): STAFF,
    ("GET", "/api/sales/quotes/{quote_id}/pdf"): STAFF,
    ("POST", "/api/sales/contracts/{contract_id}/sign"): OPS,
    ("POST", "/api/sales/contracts/{contract_id}/cancel"): OPS,
    ("GET", "/api/sales/contracts/{contract_id}/pdf"): STAFF,
    ("POST", "/api/sales/contracts/{contract_id}/invoices"): OPS,
    ("POST", "/api/sales/invoices/{invoice_id}/approve"): OPS,
    ("POST", "/api/sales/invoices/{invoice_id}/paid"): OPS,
    ("POST", "/api/sales/invoices/{invoice_id}/void"): OPS,
    ("GET", "/api/sales/invoices/{invoice_id}/pdf"): STAFF,
    # Market data. Staff see the version in use; Ops Admin collects, checks and publishes
    ("GET", "/api/market/summary"): STAFF,
    ("GET", "/api/market/overview"): OPS,
    ("POST", "/api/market/sources/{source_id}"): OPS,
    ("POST", "/api/market/sources/{source_id}/collect"): OPS,
    ("GET", "/api/market/changes/{change_id}"): OPS,
    ("POST", "/api/market/changes/decide"): OPS,
    ("POST", "/api/market/publish"): OPS,
    ("POST", "/api/market/versions/{version_id}/use"): OPS,
    # GPU health. The agent on a cluster has no account; its signature is checked instead
    ("GET", "/api/telemetry/overview"): STAFF,
    ("POST", "/api/telemetry/reports"): PUBLIC,
    ("POST", "/api/telemetry/clusters"): OPS,
    ("POST", "/api/telemetry/clusters/{cluster_id}/disconnect"): OPS,
    ("GET", "/api/telemetry/pilots"): STAFF,
    ("POST", "/api/telemetry/pilots"): STAFF,
    ("POST", "/api/telemetry/pilots/{pilot_id}/finish"): STAFF,
    ("POST", "/api/telemetry/pilots/{pilot_id}/cancel"): STAFF,
    # Partners
    ("GET", "/api/partners/me"): SUPPLY,
    ("GET", "/api/partners/my-submissions"): SUPPLY,
    ("POST", "/api/partners/price-check"): SUPPLY_OR_STAFF,
    ("POST", "/api/partners/submissions"): SUPPLY,
    ("GET", "/api/partners/submissions"): OPS,
    ("GET", "/api/partners/overlays"): OPS,
    ("POST", "/api/partners/submissions/{submission_id}/approve"): OPS,
    ("POST", "/api/partners/submissions/{submission_id}/reject"): OPS,
    ("DELETE", "/api/partners/overlays/{overlay_id}"): OPS,
    # Operations
    ("GET", "/api/ops/freshness"): STAFF,
    ("POST", "/api/ops/freshness/probe"): OPS,
    ("GET", "/api/ops/audit"): OPS,
    ("GET", "/api/ops/people"): OPS,
    ("POST", "/api/ops/people/{user_id}"): OPS,
    ("GET", "/api/ops/status"): OPS,
    # Files shared with a client
    ("GET", "/api/client-documents"): DOCUMENT_READERS,
    ("GET", "/api/client-documents/recipients"): STAFF,
    ("POST", "/api/client-documents"): STAFF,
    ("GET", "/api/client-documents/{document_id}/download"): DOCUMENT_READERS,
    ("POST", "/api/client-documents/{document_id}/revoke"): STAFF,
}

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def allowed_origins(request: Request) -> frozenset[str]:
    return frozenset(request.app.state.allow_origins)


def enforce(request: Request) -> None:
    """Runs before every route: check the policy, the user and where the request came from."""
    path = getattr(request.scope.get("route"), "path", "")
    roles = POLICY.get((request.method, path))
    if roles is None:
        raise HTTPException(status_code=403, detail="This action is not available.")
    principal = auth.principal_from_request(request)
    request.state.principal = principal
    if not auth.settings.is_demo:  # the demo has one user, on this computer
        limits.enforce(request, path, principal.user_id if principal else None)
    if not auth.settings.is_demo and principal and request.method not in SAFE_METHODS:
        # Another website cannot fake the Origin header, so this stops it using someone's session
        if request.headers.get("origin") not in allowed_origins(request):
            raise HTTPException(status_code=403, detail="This request came from an unknown website.")
    if roles is PUBLIC:
        return
    if principal is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    if not principal.roles & roles:
        raise HTTPException(status_code=403, detail="Your account does not have access to this.")
