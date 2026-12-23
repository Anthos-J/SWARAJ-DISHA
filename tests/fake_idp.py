"""A small OpenID Connect provider for tests. It is never part of the app."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "http://localhost:9400"
CLIENT_ID = "swaraj-test"
CLIENT_SECRET = "test-only-secret"


class FakeIdp:
    """Answers discovery, keys and token calls, and checks PKCE as a real provider does."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "key-1"
        self.codes: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.token_changes: dict[str, Any] = {}  # tests use this to send a bad token
        self.sign_with: Any = None
        self.algorithm = "RS256"
        self.issuer_in_metadata = ISSUER

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def approve(self, authorization_url: str, sub: str, roles: list[str], **claims: Any) -> tuple[str, str]:
        """Act as the user signing in. Returns (code, state) as the browser would carry them back."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(authorization_url).query).items()}
        assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
        code = f"code-{len(self.codes)}"
        self.codes[code] = {"q": q, "sub": sub, "claims": {"roles": roles, **claims}}
        return code, q["state"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer_in_metadata,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/keys",
                },
            )
        if path == "/keys":
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}]})
        if path == "/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            grant = self.codes.pop(form.get("code", ""), None)
            if grant is None or form["client_secret"] != CLIENT_SECRET:
                return httpx.Response(400, json={"error": "invalid_grant"})
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant["q"]["code_challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            now = int(time.time())
            claims = {
                "iss": ISSUER,
                "aud": CLIENT_ID,
                "sub": grant["sub"],
                "iat": now,
                "exp": now + 300,
                "nonce": grant["q"]["nonce"],
                "name": grant["sub"].title(),
                **grant["claims"],
                **self.token_changes,
            }
            token = jwt.encode(
                claims, self.sign_with or self.key, algorithm=self.algorithm, headers={"kid": self.kid}
            )
            return httpx.Response(200, json={"id_token": token, "access_token": "unused"})
        return httpx.Response(404, json={})
