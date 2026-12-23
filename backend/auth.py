"""Sign-in through ESDS's identity provider (OpenID Connect), server-side sessions and roles.

Two modes, set by AUTH_MODE:
- demo (default): no sign-in. Every caller is one shared internal user. Local use only.
- oidc: everyone except suppliers with a quote link must sign in.

The browser holds only a random session ID in an HttpOnly cookie. The database stores its hash.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import HTTPException, Request

from backend import db

log = logging.getLogger("swaraj.auth")

PRESALES = "presales"
OPS_ADMIN = "ops_admin"
PARTNER = "partner"
CLIENT_VIEWER = "client_viewer"
ALL_ROLES = (PRESALES, OPS_ADMIN, PARTNER, CLIENT_VIEWER)
STAFF = frozenset({PRESALES, OPS_ADMIN})

SESSION_COOKIE = "swaraj_session"
LOGIN_COOKIE = "swaraj_login"
LOGIN_MINUTES = 10
IDLE_MINUTES = 60
SIGNING_ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384"]


class AuthConfigError(RuntimeError):
    """The sign-in settings are incomplete or unsafe. The API must not start."""


class SignInError(Exception):
    """Sign-in failed. `code` is safe to show; the message is for the server log only."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_loopback(url: str) -> bool:
    return (urlsplit(url).hostname or "") in {"localhost", "127.0.0.1", "::1"}


def _safe_url(name: str, value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" and not (parts.scheme == "http" and _is_loopback(value)):
        raise AuthConfigError(f"{name} must start with https:// (http:// only on this computer).")
    if not parts.hostname:
        raise AuthConfigError(f"{name} is not a full web address.")
    return value


@dataclass(frozen=True)
class AuthSettings:
    mode: str
    issuer: str = ""
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = ""
    app_url: str = ""
    scopes: str = "openid profile email"
    role_claim: str = "roles"
    role_names: tuple[tuple[str, str], ...] = ()  # (name at the provider, our role)
    session_hours: int = 8

    @property
    def is_demo(self) -> bool:
        return self.mode == "demo"

    @property
    def secure_cookies(self) -> bool:
        return self.redirect_uri.startswith("https://")


def load_settings() -> AuthSettings:
    """Read and check the settings. Anything missing or unsafe raises, so nothing starts half set up."""
    env = lambda name, default="": os.getenv(name, "").strip() or default  # noqa: E731
    mode = env("AUTH_MODE", "demo").lower()
    if mode == "demo":
        return AuthSettings(mode="demo")
    if mode != "oidc":
        raise AuthConfigError("AUTH_MODE must be 'demo' or 'oidc'.")
    required = ("OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI", "APP_URL")
    missing = [name for name in required if not env(name)]
    if missing:
        raise AuthConfigError(f"AUTH_MODE=oidc also needs: {', '.join(missing)}")
    try:
        hours = int(env("SESSION_HOURS", "8"))
    except ValueError as exc:
        raise AuthConfigError("SESSION_HOURS must be a whole number.") from exc
    if not 1 <= hours <= 24:
        raise AuthConfigError("SESSION_HOURS must be between 1 and 24.")
    names = tuple(
        (env(f"OIDC_ROLE_{role.upper()}", f"swaraj-{role.replace('_', '-')}"), role) for role in ALL_ROLES
    )
    if len({n for n, _ in names}) != len(names):
        raise AuthConfigError("Each OIDC_ROLE_* setting needs a different name.")
    return AuthSettings(
        mode="oidc",
        issuer=_safe_url("OIDC_ISSUER", env("OIDC_ISSUER")),
        client_id=env("OIDC_CLIENT_ID"),
        client_secret=env("OIDC_CLIENT_SECRET"),
        redirect_uri=_safe_url("OIDC_REDIRECT_URI", env("OIDC_REDIRECT_URI")),
        app_url=_safe_url("APP_URL", env("APP_URL")).rstrip("/"),
        scopes=env("OIDC_SCOPES", "openid profile email"),
        role_claim=env("OIDC_ROLE_CLAIM", "roles"),
        role_names=names,
        session_hours=hours,
    )


settings = load_settings()


@dataclass(frozen=True)
class Principal:
    """Who is calling. `provider_id` is set only for a partner linked by an Ops Admin."""

    user_id: str
    name: str
    email: Optional[str]
    roles: frozenset[str]
    provider_id: Optional[str] = None
    is_demo: bool = False

    @property
    def is_staff(self) -> bool:
        return bool(self.roles & STAFF)

    def public(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "name": self.name,
            "email": self.email,
            "roles": sorted(self.roles),
            "provider_id": self.provider_id,
        }


DEMO_PRINCIPAL = Principal("demo", "Demo user", None, frozenset(ALL_ROLES), is_demo=True)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.replace(microsecond=0).isoformat()


# ── Sessions ──


def create_session(user_id: str, roles: frozenset[str]) -> str:
    """Store a new session and return its secret ID for the cookie."""
    secret = secrets.token_urlsafe(32)
    now = _now()
    with db.get_state_conn() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (_iso(now),))
        conn.execute(
            "INSERT INTO auth_sessions (session_hash, user_id, roles, created_at, last_seen_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                _hash(secret),
                user_id,
                ",".join(sorted(roles)),
                _iso(now),
                _iso(now),
                _iso(now + timedelta(hours=settings.session_hours)),
            ),
        )
    return secret


def end_session(secret: str | None) -> None:
    if secret:
        with db.get_state_conn() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE session_hash = ?", (_hash(secret),))


def principal_from_request(request: Request) -> Optional[Principal]:
    """Return the signed-in user, or None. Expired, idle and disabled users count as signed out."""
    if settings.is_demo:
        return DEMO_PRINCIPAL
    secret = request.cookies.get(SESSION_COOKIE)
    if not secret:
        return None
    now = _now()
    with db.get_state_conn() as conn:
        row = conn.execute(
            """
            SELECT s.session_hash, s.roles, s.last_seen_at, u.user_id, u.name, u.email, u.provider_id
            FROM auth_sessions s JOIN app_users u ON u.user_id = s.user_id
            WHERE s.session_hash = ? AND s.expires_at > ? AND s.last_seen_at > ? AND u.is_disabled = 0
            """,
            (_hash(secret), _iso(now), _iso(now - timedelta(minutes=IDLE_MINUTES))),
        ).fetchone()
        if row is None:
            return None
        if row["last_seen_at"] < _iso(now - timedelta(minutes=1)):  # at most one write a minute
            conn.execute(
                "UPDATE auth_sessions SET last_seen_at = ? WHERE session_hash = ?",
                (_iso(now), row["session_hash"]),
            )
    return Principal(
        user_id=row["user_id"],
        name=row["name"],
        email=row["email"],
        roles=frozenset(r for r in row["roles"].split(",") if r in ALL_ROLES),
        provider_id=row["provider_id"],
    )


def current_user(request: Request) -> Principal:
    """The caller, already checked by `access.enforce`."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return principal


# ── OpenID Connect ──


class OidcProvider:
    """Talks to the identity provider. Its settings and signing keys are cached for an hour."""

    CACHE_SECONDS = 3600
    KEY_RETRY_SECONDS = 30

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self._lock = threading.Lock()
        self._metadata: dict[str, Any] = {}
        self._metadata_at = 0.0
        self._keys: dict[str, Any] = {}
        self._keys_at = 0.0

    def _call(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            with httpx.Client(
                transport=self._transport, timeout=10.0, follow_redirects=False, trust_env=False
            ) as client:
                resp = client.request(method, url, **kwargs)
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SignInError("provider_unavailable", f"{urlsplit(url).path}: {type(exc).__name__}") from exc
        if resp.status_code != 200 or not isinstance(body, dict):
            code = body.get("error") if isinstance(body, dict) else None
            raise SignInError("provider_error", f"{urlsplit(url).path}: HTTP {resp.status_code} {code}")
        return body

    def metadata(self) -> dict[str, Any]:
        with self._lock:
            if self._metadata and time.monotonic() - self._metadata_at < self.CACHE_SECONDS:
                return self._metadata
            url = settings.issuer.rstrip("/") + "/.well-known/openid-configuration"
            meta = self._call("GET", url)
            if meta.get("issuer") != settings.issuer:
                raise SignInError("provider_error", "The provider's issuer does not match OIDC_ISSUER.")
            for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                try:
                    _safe_url(name, str(meta.get(name) or ""))
                except AuthConfigError as exc:
                    raise SignInError("provider_error", str(exc)) from exc
            self._metadata, self._metadata_at = meta, time.monotonic()
            return meta

    def _signing_key(self, kid: str | None) -> Any:
        jwks_uri = self.metadata()["jwks_uri"]
        with self._lock:
            age = time.monotonic() - self._keys_at
            stale = not self._keys or age > self.CACHE_SECONDS
            # An unknown key can mean the provider rotated keys, so look again, but not on every try
            if stale or (kid not in self._keys and age > self.KEY_RETRY_SECONDS):
                keys: dict[str, Any] = {}
                for item in self._call("GET", jwks_uri).get("keys", []):
                    if item.get("use", "sig") != "sig":
                        continue
                    try:
                        keys[item.get("kid")] = jwt.PyJWK(item).key
                    except jwt.PyJWTError:
                        continue  # a key type we do not use
                self._keys, self._keys_at = keys, time.monotonic()
            if kid is None and len(self._keys) == 1:
                return next(iter(self._keys.values()))
            if kid not in self._keys:
                raise SignInError("invalid_token", "The ID token was signed with an unknown key.")
            return self._keys[kid]

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
        query = urlencode(
            {
                "response_type": "code",
                "client_id": settings.client_id,
                "redirect_uri": settings.redirect_uri,
                "scope": settings.scopes,
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge.decode(),
                "code_challenge_method": "S256",
            }
        )
        endpoint = str(self.metadata()["authorization_endpoint"])
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"

    def claims_from_code(self, code: str, verifier: str, nonce: str) -> dict[str, Any]:
        """Swap the one-time code for an ID token and check every part of it."""
        tokens = self._call(
            "POST",
            str(self.metadata()["token_endpoint"]),
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.redirect_uri,
                "client_id": settings.client_id,
                "client_secret": settings.client_secret,
                "code_verifier": verifier,
            },
        )
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise SignInError("invalid_token", "The provider sent no ID token.")
        try:
            header = jwt.get_unverified_header(id_token)
            claims = jwt.decode(
                id_token,
                self._signing_key(header.get("kid")),
                algorithms=SIGNING_ALGORITHMS,
                audience=settings.client_id,
                issuer=settings.issuer,
                leeway=60,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise SignInError("invalid_token", f"ID token refused: {type(exc).__name__}") from exc
        if not secrets.compare_digest(str(claims.get("nonce") or ""), nonce):
            raise SignInError("invalid_token", "The ID token nonce does not match.")
        if isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and claims.get("azp") != settings.client_id:
            raise SignInError("invalid_token", "The ID token was issued to another app.")
        return claims


provider = OidcProvider()


def roles_from_claims(claims: dict[str, Any]) -> frozenset[str]:
    """Map the provider's group names to our roles. A dot in the claim name reads a nested value."""
    value: Any = claims.get(settings.role_claim)
    if value is None:
        value = claims
        for part in settings.role_claim.split("."):
            value = value.get(part) if isinstance(value, dict) else None
    names = {value} if isinstance(value, str) else {v for v in value or [] if isinstance(v, str)}
    return frozenset(role for name, role in settings.role_names if name in names)


def safe_return_path(path: str | None) -> str:
    """Allow only a path inside this app, so sign-in can never send someone to another site."""
    if not path or not path.startswith("/") or path.startswith("//") or len(path) > 300:
        return "/"
    return "/" if any(c in path for c in "\\\r\n\t") else path


def begin_login(return_to: str | None) -> tuple[str, str]:
    """Start sign-in. Returns the provider URL and a secret that ties it to this browser."""
    state, nonce, verifier, binding = (secrets.token_urlsafe(48) for _ in range(4))
    url = provider.authorization_url(state, nonce, verifier)
    now = _now()
    with db.get_state_conn() as conn:
        conn.execute("DELETE FROM auth_logins WHERE expires_at <= ?", (_iso(now),))
        conn.execute(
            "INSERT INTO auth_logins (state_hash, binding_hash, nonce, code_verifier, return_to, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                _hash(state),
                _hash(binding),
                nonce,
                verifier,
                safe_return_path(return_to),
                _iso(now + timedelta(minutes=LOGIN_MINUTES)),
            ),
        )
    return url, binding


def finish_login(state: str, code: str, binding: str | None, issuer: str | None) -> tuple[str, str, Principal]:
    """Complete sign-in. Returns (session secret, return path, user)."""
    with db.get_state_conn() as conn:
        # Deleted as it is read, so a sign-in link works once
        row = conn.execute(
            "DELETE FROM auth_logins WHERE state_hash = ? RETURNING *", (_hash(state),)
        ).fetchone()
    if row is None or row["expires_at"] <= _iso(_now()):
        raise SignInError("expired", "Unknown, used or expired sign-in state.")
    if not binding or not secrets.compare_digest(_hash(binding), row["binding_hash"]):
        raise SignInError("expired", "The sign-in was started in another browser.")
    if issuer is not None and issuer != settings.issuer:
        raise SignInError("provider_error", "The answer came from another provider.")
    claims = provider.claims_from_code(code, row["code_verifier"], row["nonce"])
    roles = roles_from_claims(claims)
    if not roles:
        raise SignInError("no_role", "The user has none of the configured roles.")

    user_id = "USR_" + _hash(f"{claims['iss']}|{claims['sub']}")[:24].upper()
    email = str(claims["email"])[:200] if claims.get("email") else None
    name = str(claims.get("name") or claims.get("preferred_username") or email or user_id)[:160]
    now = _iso(_now())
    with db.get_state_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_users (user_id, name, email, roles, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET name = excluded.name, email = excluded.email,
                roles = excluded.roles, last_login_at = excluded.last_login_at
            """,
            (user_id, name, email, ",".join(sorted(roles)), now, now),
        )
        user = conn.execute("SELECT is_disabled FROM app_users WHERE user_id = ?", (user_id,)).fetchone()
    if user["is_disabled"]:
        raise SignInError("disabled", f"{user_id} is disabled.")
    return create_session(user_id, roles), row["return_to"], Principal(user_id, name, email, roles)
