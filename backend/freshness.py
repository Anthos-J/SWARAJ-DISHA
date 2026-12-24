"""Data freshness: how old each record is, and whether its source link still answers.

Report: read-only age counts for clean prices, sites and approved partner overlays.
Probe: checks a few source links per run and logs the results in app_state.db.

Partner evidence links are untrusted, so every link is treated as hostile. Before each request,
redirects included, the scheme, port and every resolved address are checked, and the connection
goes to the checked address itself. A second DNS answer can therefore never redirect it.

The watcher never edits a price or a date, and a link that answers does not prove a price.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import sqlite3
import ssl
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from typing import Any, TypeVar
from urllib.parse import quote, urljoin, urlsplit

import certifi

from backend.config import IST
from backend.db import get_atlas_conn, get_state_conn, utc_now_iso

MAX_PROBE_URLS = 15
REQUEST_TIMEOUT_S = 5.0
URL_BUDGET_S = 15.0  # HEAD, GET and redirects together
DOWNLOAD_BUDGET_S = 45.0
MAX_REDIRECTS = 3
PROBE_WORKERS = 5
USER_AGENT = "Mozilla/5.0 (compatible; LinkFreshnessCheck/1.0)"

BANDS: tuple[tuple[str, int, int], ...] = (
    ("0-30", 0, 30),
    ("31-60", 31, 60),
    ("61-90", 61, 90),
    ("over-90", 91, 10**6),
)
UNDATED = "undated"

REACHABLE = "reachable"
RESTRICTED = "restricted"
BROKEN = "broken"
SERVER_ERROR = "server_error"
UNREACHABLE = "unreachable"
BLOCKED = "blocked"
RESULTS = (REACHABLE, RESTRICTED, BROKEN, SERVER_ERROR, UNREACHABLE, BLOCKED)

_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_GLOBAL_IPV6 = ipaddress.ip_network("2000::/3")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

T = TypeVar("T")


class ProbeBusyError(RuntimeError):
    """Another probe run has not finished."""


class PolicyError(ValueError):
    """The link breaks the safety rules. The message is stored as the error class."""


# ── Safety checks ──


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    path: str


def is_public_address(text: str) -> bool:
    """True only for ordinary public internet addresses.

    `is_global` alone is not enough: it accepts multicast, `::10.0.0.1`, `fec0::1` and NAT64
    forms of private addresses.
    """
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_address(str(ip.ipv4_mapped))
        if ip in _NAT64:
            return is_public_address(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        if ip not in _GLOBAL_IPV6 or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not ip.is_multicast


def parse_target(url: str) -> Target:
    """Split a link into its parts, or raise PolicyError if its form is not allowed."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise PolicyError("invalid_url") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise PolicyError("scheme_not_allowed")
    if parts.username is not None or parts.password is not None:
        raise PolicyError("credentials_in_url")
    if port is None:
        port = 443 if scheme == "https" else 80
    if port not in (80, 443):
        raise PolicyError("port_not_allowed")

    host = (parts.hostname or "").rstrip(".")
    if ":" not in host:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise PolicyError("invalid_host") from exc
        if not re.fullmatch(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*", host):
            raise PolicyError("invalid_host")
        # "2130706433", "0x7f.1" and "127.1" are other spellings of an IPv4 address
        if re.fullmatch(r"\d+|0x[0-9a-f]*", host.rsplit(".", 1)[-1]) and not is_public_address(host):
            raise PolicyError("address_not_public")
        if host == "localhost" or host.endswith(".localhost"):
            raise PolicyError("address_not_public")
    elif not is_public_address(host):
        raise PolicyError("address_not_public")

    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=~-._?")
    return Target(scheme, host, port, path)


def _resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    # IPv4 first: many networks have no IPv6 route
    infos.sort(key=lambda i: i[0] != socket.AF_INET)
    return list(dict.fromkeys(str(i[4][0]) for i in infos))


def _within(seconds: float, call: Callable[[], T]) -> T:
    """Run a call that has no timeout of its own, such as a DNS lookup."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = call()
        except Exception as exc:  # noqa: BLE001 - re-raised in the caller below
            box["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise TimeoutError
    if "error" in box:
        raise box["error"]
    return box["value"]


def _checked_addresses(target: Target, timeout: float) -> list[str]:
    """Resolve the host once. One non-public address is enough to refuse it."""
    addresses = _within(timeout, lambda: _resolve(target.host, target.port))
    if not addresses:
        raise socket.gaierror("no address")
    if not all(is_public_address(a) for a in addresses):
        raise PolicyError("address_not_public")
    return addresses


# ── One request ──


@lru_cache(maxsize=1)
def _tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


def _send(
    method: str, target: Target, address: str, timeout: float, body: bytearray | None = None, max_bytes: int = 0
) -> tuple[int, str | None]:
    """Make one request to an already checked address. Returns the status and Location header.

    Only headers are read, unless `body` is given to collect a 200 answer. A timer closes the socket at the deadline, because a per-read timeout
    alone would let a server that drips one byte at a time hold the connection open.
    """
    deadline = time.monotonic() + timeout
    sock = socket.create_connection((address, target.port), timeout=timeout)
    expired = threading.Event()
    timer: threading.Timer | None = None
    try:
        if target.scheme == "https":
            sock = _tls_context().wrap_socket(
                sock, server_hostname=target.host, do_handshake_on_connect=False
            )

        def expire(open_sock: socket.socket = sock) -> None:
            expired.set()
            try:
                socket.socket.shutdown(open_sock, socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(max(0.01, deadline - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
        if isinstance(sock, ssl.SSLSocket):
            sock.do_handshake()

        conn = http.client.HTTPConnection(target.host, target.port)
        conn.sock = sock
        default_port = 443 if target.scheme == "https" else 80
        host = f"[{target.host}]" if ":" in target.host else target.host
        conn.putrequest(method, target.path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host if target.port == default_port else f"{host}:{target.port}")
        conn.putheader("User-Agent", USER_AGENT)
        conn.putheader("Accept", "*/*")
        conn.putheader("Accept-Encoding", "identity")
        conn.putheader("Connection", "close")
        conn.endheaders()
        resp = conn.getresponse()
        result = resp.status, resp.getheader("Location")
        if body is not None and resp.status == 200:
            body += resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise PolicyError("too_large")
            if expired.is_set() or resp.length:  # cut off before the end
                raise http.client.IncompleteRead(b"")
        resp.close()
        return result
    except Exception as exc:
        if expired.is_set():
            raise TimeoutError from exc
        raise
    finally:
        if timer is not None:
            timer.cancel()
        sock.close()


def _error_class(exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, socket.gaierror):
        return "dns_error"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "certificate_error"
    if isinstance(exc, ssl.SSLError):
        return "tls_error"
    if isinstance(exc, http.client.HTTPException):
        return "bad_response"
    return "connection_error"


# ── One link ──


@dataclass(frozen=True)
class ProbeResult:
    result: str
    http_code: int | None = None
    error_class: str | None = None
    latency_ms: int = 0


def _classify(status: int) -> str:
    if 200 <= status < 300:
        return REACHABLE
    if status in (404, 410):
        return BROKEN
    if 500 <= status < 600:
        return SERVER_ERROR
    # 401, 403, 429 and other refusals: the server answered, so the link is not dead
    return RESTRICTED


def _follow(url: str) -> ProbeResult:
    ends_at = time.monotonic() + URL_BUDGET_S

    def time_left() -> float:
        left = min(REQUEST_TIMEOUT_S, ends_at - time.monotonic())
        if left <= 0:
            raise TimeoutError
        return left

    method = "HEAD"
    redirects = 0
    status: int | None = None
    try:
        while True:
            target = parse_target(url)
            addresses = _checked_addresses(target, time_left())
            try:
                status, location = _send(method, target, addresses[0], time_left())
            except (OSError, http.client.HTTPException) as exc:
                # Some servers drop HEAD, so GET gets one try. A bad certificate will not improve.
                if method == "HEAD" and not isinstance(exc, ssl.SSLCertVerificationError):
                    method = "GET"
                    continue
                raise
            if status in _REDIRECT_CODES and location:
                redirects += 1
                if redirects > MAX_REDIRECTS:
                    return ProbeResult(UNREACHABLE, status, "too_many_redirects")
                url = urljoin(url, location)
                continue
            if method == "HEAD" and status != 429 and _classify(status) != REACHABLE:
                method = "GET"
                continue
            return ProbeResult(_classify(status), status)
    except PolicyError as exc:
        return ProbeResult(BLOCKED, status, str(exc))
    except Exception as exc:  # noqa: BLE001 - one bad link must never stop the run
        return ProbeResult(UNREACHABLE, None, _error_class(exc))


def probe_url(url: str) -> ProbeResult:
    """Check one link: HEAD first, then GET if HEAD is refused. Never raises."""
    started = time.monotonic()
    r = _follow(url)
    return ProbeResult(r.result, r.http_code, r.error_class, round((time.monotonic() - started) * 1000))


class DownloadError(RuntimeError):
    """A download failed. The message is an error class, never the server's own text."""


def download(url: str, max_bytes: int) -> bytes:
    """Fetch one fixed https file under the same address rules as the link checks."""
    ends_at = time.monotonic() + DOWNLOAD_BUDGET_S
    try:
        for _ in range(MAX_REDIRECTS + 1):
            target = parse_target(url)
            if target.scheme != "https":
                raise PolicyError("scheme_not_allowed")
            address = _checked_addresses(target, REQUEST_TIMEOUT_S)[0]
            left = ends_at - time.monotonic()
            if left <= 0:
                raise TimeoutError
            body = bytearray()
            status, location = _send("GET", target, address, left, body, max_bytes)
            if status in _REDIRECT_CODES and location:
                url = urljoin(url, location)
                continue
            if status != 200:
                raise PolicyError(f"http_{status}")
            return bytes(body)
        raise PolicyError("too_many_redirects")
    except PolicyError as exc:
        raise DownloadError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - reported as a plain class
        raise DownloadError(_error_class(exc)) from exc


# ── What to check ──


def _source_name(label: str | None) -> str:
    """First source in a label: 'Epoch AI (CC BY 4.0) + Spheron' becomes 'Epoch AI'."""
    name = re.split(r"\s*[(/+]", label or "", maxsplit=1)[0].strip()
    return name.replace("Epoch AI AI Data Centers", "Epoch AI Data Centers") or "Not stated"


def _load_records(
    atlas: sqlite3.Connection, state: sqlite3.Connection
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    prices = atlas.execute(
        """
        SELECT provider_id, provider_name, source_url AS url, checked_date AS dated, data_source
        FROM compute_offerings WHERE is_outlier_flagged = 0
        """
    )
    sites = atlas.execute(
        """
        SELECT facility_id, provider_id, site_name, is_matchable, official_url AS url,
               verified_date AS dated, data_source
        FROM facilities ORDER BY facility_id
        """
    )
    overlays = state.execute(
        """
        SELECT facility_id, provider_id, site_name, evidence_url AS url, approved_at AS dated,
               'Partner submission' AS data_source
        FROM live_facility_overlays ORDER BY facility_id
        """
    )
    overlay_rows = [dict(r) for r in overlays]
    for row in overlay_rows:  # approval times are stored in UTC
        row["dated"] = datetime.fromisoformat(row["dated"]).astimezone(IST).date().isoformat()
    return [dict(r) for r in prices], [dict(r) for r in sites], overlay_rows


def _build_links(
    prices: list[dict[str, Any]], sites: list[dict[str, Any]], overlays: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """One entry per distinct link. Intel-only sites are left out: ESDS never sells them."""
    links: dict[str, dict[str, Any]] = {}
    provider_site: dict[str, str] = {}
    for row in [*sites, *overlays]:
        if row.get("is_matchable", 1):
            provider_site.setdefault(row["provider_id"], row["facility_id"])

    def add(row: dict[str, Any], kind: str, entity_id: str, label: str, claim: dict[str, str]) -> None:
        url = (row["url"] or "").strip()
        if not url:
            return
        link = links.setdefault(
            url,
            {
                "url": url,
                "host": _host(url),
                "entity_type": kind,
                "entity_id": entity_id,
                "label": label,
                "claim": claim,
                "records": 0,
                "dated": None,
            },
        )
        link["records"] += 1
        dated = (row["dated"] or "")[:10] or None
        if dated and (link["dated"] is None or dated < link["dated"]):
            link["dated"] = dated

    for row in overlays:
        add(row, "overlay", row["facility_id"], row["site_name"], {"facility_id": row["facility_id"]})
    for row in sites:
        if row["is_matchable"]:
            add(row, "site", row["facility_id"], row["site_name"], {"facility_id": row["facility_id"]})
    for row in prices:
        pid = row["provider_id"]
        site = provider_site.get(pid)
        claim = {"facility_id": site} if site else {"provider_id": pid}
        add(row, "price", pid, row["provider_name"], claim)
    return links


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _latest_checks(state: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = state.execute(
        """
        SELECT * FROM freshness_audit_logs
        WHERE audit_id IN (SELECT MAX(audit_id) FROM freshness_audit_logs GROUP BY url)
        """
    )
    return {str(r["url"]): dict(r) for r in rows}


# ── Report ──


def _age_days(dated: str | None, today: date) -> int | None:
    try:
        return max(0, (today - date.fromisoformat((dated or "")[:10])).days)
    except ValueError:
        return None


def _band(age: int | None) -> str:
    if age is None:
        return UNDATED
    return next(name for name, low, high in BANDS if low <= age <= high)


def _summarise(name: str, rows: Iterable[dict[str, Any]], stale_days: int, today: date) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": name,
        "total": 0,
        "stale": 0,
        "oldest": None,
        "newest": None,
        "bands": {**{b[0]: 0 for b in BANDS}, UNDATED: 0},
    }
    for row in rows:
        age = _age_days(row["dated"], today)
        out["total"] += 1
        out["bands"][_band(age)] += 1
        if age is None:
            continue
        out["stale"] += age > stale_days
        day = row["dated"][:10]
        out["oldest"] = min(out["oldest"] or day, day)
        out["newest"] = max(out["newest"] or day, day)
    return out


def freshness_report(stale_days: int = 30, today: date | None = None) -> dict[str, Any]:
    """Age counts by source, plus every link with its last check. Changes nothing."""
    today = today or datetime.now(IST).date()
    with get_atlas_conn() as atlas, get_state_conn() as state:
        prices, sites, overlays = _load_records(atlas, state)
        checks = _latest_checks(state)

    categories = []
    for key, name, rows in (
        ("prices", "Prices", prices),
        ("sites", "Sites", sites),
        ("overlays", "Partner overlays", overlays),
    ):
        by_source: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_source.setdefault(_source_name(row["data_source"]), []).append(row)
        sources = [_summarise(s, r, stale_days, today) for s, r in by_source.items()]
        sources.sort(key=lambda s: (-s["total"], s["name"]))
        categories.append({"key": key, **_summarise(name, rows, stale_days, today), "sources": sources})

    links = []
    counts = dict.fromkeys(RESULTS, 0)
    last_run = None
    for link in _build_links(prices, sites, overlays).values():
        check = checks.get(link["url"])
        age = _age_days(link["dated"], today)
        if check:
            counts[check["result"]] += 1
            last_run = max(last_run or "", check["checked_at"])
        links.append(
            {
                **link,
                "age_days": age,
                "is_stale": age is not None and age > stale_days,
                "result": check["result"] if check else None,
                "http_code": check["http_code"] if check else None,
                "error_class": check["error_class"] if check else None,
                "latency_ms": check["latency_ms"] if check else None,
                "checked_at": check["checked_at"] if check else None,
            }
        )
    links.sort(key=lambda x: (x["label"].lower(), x["url"]))
    checked = sum(counts.values())
    unchecked = len(links) - checked
    return {
        "as_of": today.isoformat(),
        "stale_days": stale_days,
        "band_order": [*(b[0] for b in BANDS), UNDATED],
        "categories": categories,
        "coverage": {
            "total": len(links),
            "checked": checked,
            "runs_left": -(-unchecked // MAX_PROBE_URLS),
            "last_checked_at": last_run,
            "results": counts,
            "is_running": _run_lock.locked(),
        },
        "links": links,
    }


# ── Probe run ──

_run_lock = threading.Lock()


def run_probe(limit: int = MAX_PROBE_URLS) -> dict[str, Any]:
    """Check up to `limit` links, least recently checked first, and log every result."""
    if not 1 <= limit <= MAX_PROBE_URLS:
        raise ValueError(f"limit must be between 1 and {MAX_PROBE_URLS}")
    if not _run_lock.acquire(blocking=False):
        raise ProbeBusyError("A link check is already running. Try again when it finishes.")
    try:
        with get_atlas_conn() as atlas, get_state_conn() as state:
            links = _build_links(*_load_records(atlas, state))
            last_id = {url: c["audit_id"] for url, c in _latest_checks(state).items()}
        batch = sorted(links.values(), key=lambda x: (last_id.get(x["url"], 0), x["url"]))[:limit]

        # No database connection is held open while waiting on the network
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
            results = list(pool.map(lambda x: (probe_url(x["url"]), utc_now_iso()), batch))

        with get_state_conn() as state:
            state.executemany(
                """
                INSERT INTO freshness_audit_logs (
                    url, host, entity_type, entity_id, result, http_code, latency_ms,
                    checked_at, error_class
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        x["url"], x["host"], x["entity_type"], x["entity_id"],
                        r.result, r.http_code, r.latency_ms, at, r.error_class,
                    )
                    for x, (r, at) in zip(batch, results)
                ],
            )
    finally:
        _run_lock.release()

    counts = dict.fromkeys(RESULTS, 0)
    for r, _ in results:
        counts[r.result] += 1
    return {"checked": len(results), "results": counts}
