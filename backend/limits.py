"""How many requests one person or address may make each minute.

Counts are kept in memory, so they start again when the server restarts, and each server
process has its own. They stop one caller from using up the app. A large attack from many
addresses has to be stopped before it reaches the app, by the hosting provider.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import Counter

from fastapi import HTTPException, Request

WINDOW_S = 60
PERSON = 600  # someone signed in
PERSON_SLOW = 30  # the same person, on routes that work hard or call other services
ADDRESS = 300  # not signed in. A whole office can share one address
ADDRESS_LINK = 60  # supplier links and sign-in, where someone might guess
CLUSTERS = 1200  # GPU agents send one small report a minute each

SLOW = frozenset(
    {
        ("POST", "/api/briefs/parse"),
        ("POST", "/api/export/boq"),
        ("POST", "/api/export/proposal-pdf"),
        ("POST", "/api/rate-card/upload"),
        ("POST", "/api/ops/freshness/probe"),
        ("POST", "/api/market/sources/{source_id}/collect"),
        ("POST", "/api/market/publish"),
    }
)
LINKS = frozenset(
    {
        ("GET", "/api/rfq/token/{token}"),
        ("POST", "/api/rfq/token/{token}/quote"),
        ("GET", "/api/auth/login"),
        ("GET", "/api/auth/callback"),
    }
)
NO_LIMIT = frozenset({("GET", "/api/health")})  # monitoring asks often


class Limiter:
    """Counts per clock minute. Every count is dropped when the minute ends, so memory stays small."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._window = 0
        self._counts: Counter[str] = Counter()

    def clear(self) -> None:
        with self._lock:
            self._counts.clear()

    def wait_seconds(self, key: str, limit: int) -> int:
        """Count one request. Returns 0 if it is allowed, or the seconds until the next minute."""
        now = time.time()
        window = int(now // WINDOW_S)
        with self._lock:
            if window != self._window:
                self._window = window
                self._counts.clear()
            self._counts[key] += 1
            return 0 if self._counts[key] <= limit else max(1, int((window + 1) * WINDOW_S - now) + 1)


limiter = Limiter()


def address_of(request: Request) -> str:
    """The caller's address. For IPv6 the whole /64, because one home or office owns all of it."""
    host = request.client.host if request.client else "unknown"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def enforce(request: Request, path: str, user_id: str | None) -> None:
    """Refuse a caller who has used up this minute."""
    route = (request.method, path)
    if route in NO_LIMIT:
        return
    if path == "/api/telemetry/reports":
        checks = [(f"cluster:{address_of(request)}", CLUSTERS)]
    elif route in LINKS:
        checks = [(f"link:{address_of(request)}", ADDRESS_LINK)]
    elif user_id is None:
        checks = [(f"address:{address_of(request)}", ADDRESS)]
    else:
        checks = [(f"person:{user_id}", PERSON)]
        if route in SLOW:
            checks.append((f"slow:{user_id}", PERSON_SLOW))
    for key, limit in checks:
        wait = limiter.wait_seconds(key, limit)
        if wait:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Wait a minute, then try again.",
                headers={"Retry-After": str(wait)},
            )
