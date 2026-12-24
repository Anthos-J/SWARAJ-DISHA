"""GPU agent: runs on each GPU server and sends signed health readings to SWARAJ DISHA.

It is one file and needs only Python 3.10+ and `cryptography`. It reads `nvidia-smi` and the
InfiniBand link states, and sends numbers only: no files, prompts, users or client names.

1. Create the cluster's key once, and copy the public key into the GPU Health page:
     python gpu_agent.py key --key-file cluster.key
2. Copy the key file to every server of that cluster, and start the agent on each one:
     python gpu_agent.py run --url https://disha.example.com --cluster CLU_... --key-file cluster.key

Pilot results: the test program appends one JSON line per run to a file given with --results:
  {"at": "2027-01-05T10:00:00Z", "nccl_busbw_gbps": 380, "tokens_per_sec": 1950, "storage_read_gbps": 82}
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SIGNATURE_PREFIX = b"swaraj-disha-telemetry-v1\n"  # must match backend/telemetry.py
EVERY_SECONDS = 60
MAX_WAITING = 500  # readings kept in memory while the network is down
INFINIBAND = Path("/sys/class/infiniband")
SMI_FIELDS = (
    "utilization.gpu",
    "temperature.gpu",
    "power.draw",
    "clocks_throttle_reasons.hw_thermal_slowdown",
    "clocks_throttle_reasons.sw_thermal_slowdown",
)


def create_key(path: Path) -> str:
    """Create a new private key file that only this user can read, and return the public key."""
    key = Ed25519PrivateKey.generate()
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never replaces a key
    with os.fdopen(handle, "wb") as f:
        f.write(base64.b64encode(key.private_bytes_raw()))
    return base64.b64encode(key.public_key().public_bytes_raw()).decode()


def load_key(path: Path) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_bytes()))


def nvidia_smi() -> str:
    command = ["nvidia-smi", f"--query-gpu={','.join(SMI_FIELDS)}", "--format=csv,noheader,nounits"]
    return subprocess.run(command, capture_output=True, text=True, check=True, timeout=30).stdout


def parse_smi(text: str) -> dict[str, Any]:
    """Sum up one server. A value that any GPU does not give is left out, never guessed."""
    rows = [[cell.strip() for cell in line.split(",")] for line in text.splitlines() if line.strip()]

    def numbers(column: int) -> list[float] | None:
        try:
            return [float(row[column]) for row in rows]
        except (ValueError, IndexError):
            return None

    use, heat, watts = numbers(0), numbers(1), numbers(2)
    slowdown = [row[3:5] for row in rows]
    known = all(len(pair) == 2 and all(v in ("Active", "Not Active") for v in pair) for pair in slowdown)
    return {
        "gpu_count": len(rows),
        "gpu_util_pct": round(sum(use) / len(use), 1) if use else None,
        "gpu_temp_c_max": max(heat) if heat else None,
        "power_kw": round(sum(watts) / 1000, 3) if watts else None,
        "throttled_gpus": sum("Active" in pair for pair in slowdown) if known else None,
    }


def infiniband_links(root: Path = INFINIBAND) -> dict[str, int]:
    """Count InfiniBand ports. A server without any reports nothing."""
    states = [p.read_text() for p in root.glob("*/ports/*/state")]
    return {"ib_links_up": sum("ACTIVE" in s for s in states), "ib_links_total": len(states)} if states else {}


def take_reading() -> dict[str, Any]:
    return {
        "node": socket.gethostname()[:64],
        "at": datetime.now(timezone.utc).isoformat(),
        **parse_smi(nvidia_smi()),
        **infiniband_links(),
    }


def read_results(path: Path | None) -> list[dict[str, Any]]:
    """Test runs from the last 23 hours. Sending one twice is harmless."""
    if path is None or not path.exists():
        return []
    oldest = datetime.now(timezone.utc) - timedelta(hours=23)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if datetime.fromisoformat(r["at"].replace("Z", "+00:00")) > oldest][-100:]


def build_report(
    key: Ed25519PrivateKey, cluster_id: str, readings: list[dict[str, Any]], results: list[dict[str, Any]]
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "cluster_id": cluster_id,
            "sent_at": datetime.now(timezone.utc).isoformat(),
            "readings": readings,
            "results": results,
        }
    ).encode()
    signature = base64.b64encode(key.sign(SIGNATURE_PREFIX + body)).decode()
    return body, {"Content-Type": "application/json", "X-Cluster-Id": cluster_id, "X-Signature": signature}


def check_url(url: str) -> str:
    """Readings travel encrypted, except to this same computer."""
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")):
        raise SystemExit("Use an https:// address.")
    return url.rstrip("/") + "/api/telemetry/reports"


def send(url: str, body: bytes, headers: dict[str, str]) -> None:
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=20) as r:
        r.read()


def run(url: str, cluster_id: str, key: Ed25519PrivateKey, results: Path | None, once: bool) -> None:
    waiting: list[dict[str, Any]] = []
    while True:
        try:
            waiting = [*waiting, take_reading()][-MAX_WAITING:]
            send(url, *build_report(key, cluster_id, waiting, read_results(results)))
            waiting = []
        except urllib.error.HTTPError as exc:
            print(f"Refused ({exc.code}): {exc.read(300).decode(errors='replace')}", file=sys.stderr)
            if exc.code != 403 and exc.code < 500:
                waiting = []  # the same readings would be refused again
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            print(f"Will try again: {exc}", file=sys.stderr)
        if once:
            return
        time.sleep(EVERY_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Send signed GPU health readings to SWARAJ DISHA.")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("key", help="create the cluster's key")
    make.add_argument("--key-file", type=Path, required=True)
    go = commands.add_parser("run", help="send readings every minute")
    go.add_argument("--url", required=True)
    go.add_argument("--cluster", required=True)
    go.add_argument("--key-file", type=Path, required=True)
    go.add_argument("--results", type=Path)
    go.add_argument("--once", action="store_true", help="send one reading and stop")
    args = parser.parse_args()
    if args.command == "key":
        print(f"Public key: {create_key(args.key_file)}")
        print("Keep the key file private. Paste only the public key into the GPU Health page.")
    else:
        run(check_url(args.url), args.cluster, load_key(args.key_file), args.results, args.once)


if __name__ == "__main__":
    main()
