"""Market data: collect from official sources, let a person check, then publish a new data version.

- Collecting only fills a waiting list. Nothing changes for users until an Ops Admin approves the
  changes and publishes them.
- Publishing copies the version in use to a new file, applies the approved changes, checks the
  result, retrains the pricing model, and only then switches. Files in data/ are never written, and
  published files never change, so going back is a switch to an earlier file.
- Collected text is untrusted. A company or site we do not know is reported, never added, because
  a person must decide what kind of supplier it is.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import math
import re
import shutil
import sqlite3
import threading
import xml.etree.ElementTree as ElementTree
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend import audit, db, freshness
from backend.auth import Principal
from backend.config import IST
from backend.db import get_atlas_conn, get_state_conn, new_id, utc_now_iso
from backend.pricing_ml import FairMarketQuoteEvaluator

MAX_FILE_BYTES = 8 * 1024 * 1024
MIN_CV_R2 = 0.70  # accuracy floor for the pricing model; the original data gives 0.776
MIN_ROWS_KEPT = 0.5  # a file or version with fewer rows than this share looks broken
BIG_MOVE = 0.5
ORIGINAL = "original"
NEWS_DAYS = 180
NEWS_WORDS = re.compile(
    r"\bAI (giga)?factor|gigafactor|EuroHPC|supercomput|data cent(er|re)|\bGPU|AI Continent|cloud and AI", re.I
)
BLACKWELL = ("B200", "B300", "GB200", "GB300")
UNKNOWN_FABRIC = "unverified_confirm_rfq"
FABRICS = {"": UNKNOWN_FABRIC, "InfiniBand": "InfiniBand", "NVLink": "NVLink", "RoCE / Ethernet": "RoCE / Ethernet"}
TIERS = {
    "On-demand": "on_demand",
    "Spot / preemptible": "spot",
    "Reserved, 1 month or less": "reserved_short",
    "Reserved, 3 months": "reserved_short",
    "Reserved, 6 months": "reserved_short",
    "Reserved, 1 year": "reserved_1yr",
    "Reserved, 2 years": "reserved_2yr",
    "Reserved, 3 years": "reserved_3yr_plus",
    "Reserved, 4 to 5 years": "reserved_3yr_plus",
    "Reserved, term not stated": "reserved_unspecified",
    "Indicative quote range": "indicative_quote",
}
PRICE_COLUMNS = {
    "gpu", "gpu_label", "provider", "as_listed", "commitment", "usd_per_gpu_hour", "from_price",
    "gpus_per_instance", "region", "interconnect", "listed_currency", "listed_price", "check", "source_url", "checked",
}  # fmt: skip
OFFERING_FIELDS = (
    "offering_id", "provider_id", "provider_name", "raw_provider_label", "gpu_label", "gpu_slug", "as_listed",
    "commitment_raw", "commitment_tier", "usd_per_gpu_hour", "is_from_price", "gpus_per_instance", "region_raw",
    "interconnect", "listed_currency", "listed_price", "is_outlier_flagged", "flag_reason", "source_url",
    "checked_date", "data_source",
)  # fmt: skip
PRICE_ORIGIN = "American Compute (amcompute.com/gpu-cloud-prices)"
TIMELINE_COLUMNS = {
    "Data center": "data_center",
    "Date": "date",
    "Construction status": "construction_status",
    "Buildings operational": "buildings_operational",
    "IT power (MW)": "it_power_mw",
    "Power (MW)": "power_mw",
    "H100 equivalents": "h100_equivalents",
    "Performance (8-bit OP/s)": "performance_8_bit_op_s",
    "Total capital cost (2025 USD billions)": "total_capital_cost_2025_usd_billions",
    "Compute cost (2025 USD billions)": "compute_cost_2025_usd_billions",
    "Construction cost (2025 USD billions)": "construction_cost_2025_usd_billions",
    "Annual operating cost (2025 USD billions)": "annual_operating_cost_2025_usd_billions",
    "Water use (MGD)": "water_use_mgd",
    "Current H100 equivalents (from Data center)": "current_h100_equivalents_from_data_center",
}
TIMELINE_TEXT = ("data_center", "date", "construction_status")
PROVIDER_PRICE_FIELDS = (
    "clean_offering_count", "min_clean_usd_hr", "min_h100_usd_hr", "min_blackwell_usd_hr",
    "has_blackwell", "has_infiniband_listed",
)  # fmt: skip
SITE_POWER_FIELDS = (
    "energized_mw", "peak_planned_mw", "current_h100e", "projected_h100e", "current_capex_usd_b", "next_expansion_date",
)  # fmt: skip

SOURCES: dict[str, dict[str, Any]] = {
    s["source_id"]: s
    for s in json.loads(
        (Path(__file__).parent / "reference" / "market_sources.json").read_text(encoding="utf-8")
    )["sources"]
}
log = logging.getLogger("uvicorn.error")


class MarketError(ValueError):
    """A step that is not allowed now. The message is safe to show."""


class NotFoundError(LookupError):
    pass


class BadFile(ValueError):
    """The collected file cannot be used. The message is safe to show."""


# ── Reading the collected files ──


def _number(text: str | None, low: float, high: float) -> float | None:
    """A blank is None. Anything that is not a number in the range raises ValueError."""
    if text is None or not text.strip():
        return None
    value = float(text)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(text)
    return value


def _web_link(text: str) -> bool:
    try:
        parts = urlsplit(text)
        return parts.scheme in ("http", "https") and bool(parts.hostname) and len(text) <= 1000 and " " not in text
    except ValueError:
        return False


def _table(text: str, needed: Iterable[str]) -> list[dict[str, str]]:
    reader = csv.DictReader(text.splitlines(keepends=True))
    if not set(needed) <= set(reader.fieldnames or []):
        raise BadFile("The file's columns have changed. Nothing was taken from it.")
    return list(reader)


def _decode(body: bytes) -> str:
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BadFile("The file is not readable text. Nothing was taken from it.") from exc


def _price_row(raw: dict[str, str]) -> dict[str, Any]:
    """One stored price. Raises ValueError or KeyError when a value is not one we can trust."""
    price = _number(raw["usd_per_gpu_hour"], 0.001, 1000)
    checked = date.fromisoformat(raw["checked"])
    if price is None or not _web_link(raw["source_url"]) or raw["from_price"] not in ("true", "false"):
        raise ValueError
    if checked > datetime.now(timezone.utc).date() + timedelta(days=1):
        raise ValueError
    flag = raw["check"].strip()[:300] or None
    return {
        "raw_provider_label": raw["provider"][:200],
        "gpu_label": raw["gpu_label"],
        "gpu_slug": raw["gpu"][:80],
        "as_listed": raw["as_listed"][:200],
        "commitment_raw": raw["commitment"],
        "commitment_tier": TIERS[raw["commitment"]],
        "usd_per_gpu_hour": price,
        "is_from_price": int(raw["from_price"] == "true"),
        "gpus_per_instance": _number(raw["gpus_per_instance"], 1, 100_000),
        "region_raw": raw["region"][:300] or None,
        "interconnect": FABRICS[raw["interconnect"]],
        "listed_currency": raw["listed_currency"][:3],
        "listed_price": _number(raw["listed_price"], 0, 1e9),
        "is_outlier_flagged": int(flag is not None),
        "flag_reason": flag,
        "source_url": raw["source_url"],
        "checked_date": raw["checked"],
        "data_source": PRICE_ORIGIN,
    }


# ── Comparing price lists ──

_MATCH_ON = (
    ("gpu_label", "as_listed", "commitment_raw", "region_raw", "gpus_per_instance", "interconnect", "source_url"),
    ("gpu_label", "as_listed", "commitment_raw", "region_raw", "gpus_per_instance"),
    ("gpu_label", "as_listed", "commitment_raw", "gpus_per_instance"),
)
_NOT_COMPARED = {"offering_id", "provider_id", "provider_name", "raw_provider_label", "checked_date", "data_source"}


def _pair(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[tuple[Any, Any]]:
    """Match old and new prices of one company, closest description first. None means no partner."""
    pairs: list[tuple[Any, Any]] = []
    for keys in _MATCH_ON:
        waiting: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for row in sorted(old, key=lambda r: r["usd_per_gpu_hour"], reverse=True):
            waiting[tuple(row[k] for k in keys)].append(row)
        rest = []
        for row in sorted(new, key=lambda r: r["usd_per_gpu_hour"]):
            partners = waiting[tuple(row[k] for k in keys)]
            if partners:
                pairs.append((partners.pop(), row))
            else:
                rest.append(row)
        new = rest
        old = [r for rows in waiting.values() for r in rows]
    return pairs + [(o, None) for o in old] + [(None, n) for n in new]


def _lowest(rows: Iterable[dict[str, Any]]) -> float | None:
    return min((r["usd_per_gpu_hour"] for r in rows if not r["is_outlier_flagged"]), default=None)


def _price_change(provider_id: str, old: list[dict[str, Any]], new: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the new list, keeping the ID of every price that has a partner, and describe the difference."""
    counts: Counter[str] = Counter()
    lines, rows, used, big_moves = [], [], set(), 0
    for before, after in _pair(old, new):
        if after is not None:
            if before is not None:
                after["offering_id"] = before["offering_id"]
            else:
                seed = json.dumps([provider_id, *(after[k] for k in _MATCH_ON[0]), after["usd_per_gpu_hour"]])
                n = 0
                while (made := "OFF_" + hashlib.sha256(f"{seed}{n}".encode()).hexdigest()[:12].upper()) in used:
                    n += 1
                after["offering_id"] = made
            used.add(after["offering_id"])
            rows.append(after)
        if before is None:
            what = "added"
        elif after is None:
            what = "removed"
        elif any(before[k] != after[k] for k in before if k not in _NOT_COMPARED):
            what = "changed"
            clean = not before["is_outlier_flagged"] and not after["is_outlier_flagged"]
            big_moves += clean and abs(after["usd_per_gpu_hour"] / before["usd_per_gpu_hour"] - 1) > BIG_MOVE
        else:
            counts["same"] += 1
            continue
        counts[what] += 1
        shown = after or before
        lines.append(
            {
                "what": what,
                "gpu": shown["gpu_label"],
                "as_listed": shown["as_listed"],
                "term": shown["commitment_raw"],
                "region": shown["region_raw"],
                "before": before and before["usd_per_gpu_hour"],
                "after": after and after["usd_per_gpu_hour"],
                "flag": shown["flag_reason"],
                "url": shown["source_url"],
            }
        )
    lowest = _lowest(old), _lowest(new)
    warnings = []
    if not new:
        warnings.append("This company is no longer in the source, so all its prices would be removed.")
    elif counts["removed"] > len(old) / 2:
        warnings.append("More than half of its old prices are gone.")
    if big_moves:
        warnings.append(f"{big_moves} {'price moves' if big_moves == 1 else 'prices move'} by more than 50%.")
    # Same GPU and same term only: starting to sell a cheaper GPU, or spot, is not a price drop
    for gpu, term in sorted({(r["gpu_label"], r["commitment_raw"]) for r in new}):
        a, b = (
            _lowest(r for r in side if (r["gpu_label"], r["commitment_raw"]) == (gpu, term)) for side in (old, new)
        )
        if a and b and abs(b / a - 1) > BIG_MOVE:
            warnings.append(f"Lowest {gpu} price ({term}) moves from ${a:.2f} to ${b:.2f}.")
    order = {"changed": 0, "added": 1, "removed": 2}
    lines.sort(key=lambda x: (order[x["what"]], x["gpu"], x["as_listed"]))
    return {
        "rows": rows,
        "lines": lines,
        "warnings": warnings,
        "summary": {k: counts[k] for k in ("added", "removed", "changed", "same")}
        | {"lowest_before": lowest[0], "lowest_after": lowest[1]},
    }


# ── The three collectors ──
# Each returns {"source_date", "changes": [...], "unchanged", "skipped": [{"why", "names", "rows"}]}


def _change(kind: str, target_id: str, name: str, summary: Any, warnings: list[str], payload: Any, same_as: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "target_id": target_id,
        "target_name": name,
        "summary": summary,
        "warnings": warnings,
        "payload": payload,
        "fingerprint": hashlib.sha256(json.dumps([kind, target_id, same_as], sort_keys=True).encode()).hexdigest(),
    }


def _skipped(reasons: dict[str, Counter[str]]) -> list[dict[str, Any]]:
    return [
        {"why": why, "rows": sum(names.values()), "names": [n for n, _ in names.most_common(100)]}
        for why, names in reasons.items()
    ]


def read_prices(body: bytes, atlas: sqlite3.Connection, today: date) -> dict[str, Any]:
    text = _decode(body)
    source_date = None
    while text.startswith("#"):  # the file opens with a note that carries its date
        note, _, text = text.partition("\n")
        found = re.search(r"updated (\d{4}-\d{2}-\d{2})", note)
        source_date = found.group(1) if found else source_date
    raw_rows = _table(text, PRICE_COLUMNS)

    providers = {r["provider_id"]: dict(r) for r in atlas.execute("SELECT * FROM providers")}
    known: dict[str, str] = {}
    aliases = json.loads((db.REPO_ROOT / "data" / "bridge" / "provider_aliases.json").read_text(encoding="utf-8"))
    for label, (provider_id, *_rest) in aliases.items():
        known[label.lower()] = provider_id
    old: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in atlas.execute("SELECT * FROM compute_offerings"):
        known[r["raw_provider_label"].lower()] = r["provider_id"]
        old[r["provider_id"]].append(dict(r))
    gpus = {r[0] for r in atlas.execute("SELECT DISTINCT gpu_label FROM compute_offerings")}

    if len(raw_rows) < MIN_ROWS_KEPT * sum(map(len, old.values())):
        raise BadFile("The file has far fewer prices than before, so it looks incomplete. Nothing was taken from it.")
    new: dict[str, list[dict[str, Any]]] = defaultdict(list)
    skipped: dict[str, Counter[str]] = defaultdict(Counter)
    unreadable: set[str] = set()
    for raw in raw_rows:
        label = (raw["provider"] or "").strip()
        provider_id = known.get(label.lower())
        if provider_id not in providers:
            skipped["New company: a person must classify it first"][label[:120]] += 1
        elif providers[provider_id]["supply_bucket"] == "captive_intel":
            skipped["Private site, not for sale"][label[:120]] += 1
        elif raw["gpu_label"] not in gpus:
            skipped["GPU model we do not know"][str(raw["gpu_label"])[:120]] += 1
        else:
            try:
                row = _price_row(raw)
            except (ValueError, KeyError, TypeError, AttributeError):
                # Half a list would look like removed prices, so this company waits for the next file
                unreadable.add(provider_id)
                skipped["Unreadable values, so the company's old list is kept"][label[:120]] += 1
                continue
            row |= {"provider_id": provider_id, "provider_name": providers[provider_id]["provider_name"]}
            new[provider_id].append(row)
    if skipped and sum(map(len, new.values())) < MIN_ROWS_KEPT * sum(map(len, old.values())):
        raise BadFile("Too few prices could be read. Nothing was taken from the file.")

    changes, unchanged, redated = [], 0, {}
    for provider_id in sorted((old.keys() | new.keys()) - unreadable):
        change = _price_change(provider_id, old[provider_id], new[provider_id])
        counts = change["summary"]
        if counts["added"] or counts["removed"] or counts["changed"]:
            content = sorted(
                json.dumps([r[k] for k in OFFERING_FIELDS if k not in ("offering_id", "checked_date")])
                for r in change["rows"]
            )
            changes.append(
                _change(
                    "prices", provider_id, providers[provider_id]["provider_name"], counts, change["warnings"],
                    {"rows": change["rows"], "lines": change["lines"]}, content,
                )  # fmt: skip
            )
        elif {r["offering_id"]: r["checked_date"] for r in change["rows"]} != {
            r["offering_id"]: r["checked_date"] for r in old[provider_id]
        }:
            redated[provider_id] = change["rows"]
        else:
            unchanged += 1
    if redated:
        names = sorted(providers[p]["provider_name"] for p in redated)
        dates = sorted({r["checked_date"] for rows in redated.values() for r in rows})
        changes.append(
            _change(
                "recheck", "prices", "Same prices, newer check date", {"count": len(redated)}, [],
                {"price_lists": redated, "names": names}, [names, dates],
            )  # fmt: skip
        )
    return {"source_date": source_date, "changes": changes, "unchanged": unchanged, "skipped": _skipped(skipped)}


def _plain(row: dict[str, Any]) -> dict[str, Any]:
    """A timeline row without last-digit rounding noise or spacing, so only real changes show."""
    return {
        k: float(f"{v:.9g}") if isinstance(v, (int, float)) else " ".join(v.split()) if isinstance(v, str) else v
        for k, v in row.items()
    }


def site_power(rows: list[dict[str, Any]], today: date) -> tuple[dict[str, Any], bool]:
    """Site figures from its timeline, and whether they agree with the source's own current figure."""

    def rounded(value: float | None, digits: int) -> float | None:
        return None if value is None else round(value, digits)

    rows = sorted(rows, key=lambda r: r["date"])
    day = today.isoformat()
    now = next((r for r in reversed(rows) if r["date"] <= day), None)
    coming = [r["date"] for r in rows if r["date"] > day]
    figures = {
        "energized_mw": now and now["it_power_mw"],
        "peak_planned_mw": max((r["power_mw"] for r in rows if r["power_mw"] is not None), default=None),
        "current_h100e": rounded(now and now["h100_equivalents"], 1),
        "projected_h100e": rounded(max((r["h100_equivalents"] for r in rows if r["h100_equivalents"] is not None), default=None), 1),
        "current_capex_usd_b": rounded(now and now["total_capital_cost_2025_usd_billions"], 3),
        "next_expansion_date": coming[0] if coming else None,
    }
    stated = rows[-1]["current_h100_equivalents_from_data_center"]
    agrees = stated is None or abs(stated - (figures["current_h100e"] or 0)) <= max(1.0, stated * 0.01)
    return figures, agrees


def read_timelines(body: bytes, atlas: sqlite3.Connection, today: date) -> dict[str, Any]:
    raw_rows = _table(_decode(body), TIMELINE_COLUMNS)
    old: dict[str, list[dict[str, Any]]] = defaultdict(list)
    site_of: dict[str, str] = {}
    for r in atlas.execute("SELECT * FROM facility_timelines"):
        old[r["facility_id"]].append({k: r[k] for k in TIMELINE_COLUMNS.values()})
        site_of[r["data_center"]] = r["facility_id"]
    sites = {r["facility_id"]: dict(r) for r in atlas.execute("SELECT * FROM facilities")}

    new: dict[str, list[dict[str, Any]]] = defaultdict(list)
    skipped: dict[str, Counter[str]] = defaultdict(Counter)
    unreadable: set[str] = set()
    for raw in raw_rows:
        name = (raw["Data center"] or "").strip()
        site = site_of.get(name)
        if site is None:
            skipped["New site: a person must place and classify it first"][name[:120]] += 1
            continue
        try:
            row = {
                col: ((raw[head] or "").strip()[:8000] or None) if col in TIMELINE_TEXT else _number(raw[head], 0, 1e30)
                for head, col in TIMELINE_COLUMNS.items()
            }
            date.fromisoformat(row["date"] or "")
            new[site].append(row)
        except (ValueError, TypeError):
            unreadable.add(site)
            skipped["Unreadable values, so the site's old timeline is kept"][name[:120]] += 1
    if len(new) < MIN_ROWS_KEPT * len(old):
        raise BadFile("The file has far fewer sites than before, so it looks incomplete. Nothing was taken from it.")

    changes, checked = [], []
    for site in sorted(new.keys() - unreadable):
        before = {k: sites[site][k] for k in SITE_POWER_FIELDS}
        after, agrees = site_power(new[site], today)
        was = {r["date"]: _plain(r) for r in old[site]}
        now = {r["date"]: _plain(r) for r in new[site]}
        counts = {
            "added": len(now.keys() - was.keys()),
            "removed": len(was.keys() - now.keys()),
            "changed": sum(now[d] != was[d] for d in now.keys() & was.keys()),
        }
        if not any(counts.values()) and before == after:
            checked.append(site)
            continue
        warnings = []
        a, b = before["energized_mw"], after["energized_mw"]
        if a is not None and b is None:
            warnings.append("The power in use is no longer stated.")
        elif a and b is not None and abs(b / a - 1) > BIG_MOVE:
            warnings.append("Power in use moves by more than 50%.")
        if counts["removed"]:
            warnings.append("Dates that we had are gone from the source.")
        if not agrees:
            warnings.append("The timeline does not agree with the source's own current figure.")
        lines = [
            {
                "what": "added" if d not in was else "removed" if d not in now else "changed",
                "date": d,
                "before": was[d]["it_power_mw"] if d in was else None,
                "after": now[d]["it_power_mw"] if d in now else None,
                "text": (now.get(d) or was[d])["construction_status"],
            }
            for d in sorted(now.keys() | was.keys(), reverse=True)
            if was.get(d) != now.get(d)
        ]
        changes.append(
            _change(
                "timeline", site, sites[site]["site_name"], counts | {"before": before, "after": after}, warnings,
                {"rows": new[site], "figures": after, "lines": lines}, [sorted(now.items()), after],
            )  # fmt: skip
        )
    to_date = [s for s in checked if sites[s]["verified_date"] != today.isoformat()]
    if to_date:
        names = sorted(sites[s]["site_name"] for s in to_date)
        changes.append(
            _change(
                "recheck", "sites", "Same timelines, newer check date", {"count": len(to_date)}, [],
                {"facility_ids": to_date, "names": names}, [to_date, today.isoformat()],
            )  # fmt: skip
        )
    return {
        "source_date": None,
        "changes": changes,
        "unchanged": len(checked) - len(to_date),
        "skipped": _skipped(skipped),
    }


def read_news(body: bytes, atlas: sqlite3.Connection, today: date) -> dict[str, Any]:
    # A feed needs no document type, and refusing one keeps out XML tricks
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise BadFile("The feed has a form we do not accept. Nothing was taken from it.")
    try:
        items = ElementTree.fromstring(body).findall("./channel/item")
    except ElementTree.ParseError as exc:
        raise BadFile("The feed could not be read. Nothing was taken from it.") from exc
    if not items:
        raise BadFile("The feed is empty. Nothing was taken from it.")
    have = {n["url"] for n in news(atlas)}
    changes, unchanged = [], 0
    skipped: dict[str, Counter[str]] = defaultdict(Counter)
    for item in items:
        title = " ".join((item.findtext("title") or "").split())[:300]
        link = (item.findtext("link") or "").strip()
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "").date()
        except ValueError:
            published = None
        host = (urlsplit(link).hostname or "") if _web_link(link) else ""
        if not title or not published or not host.endswith("europa.eu") or not link.startswith("https://"):
            skipped["Incomplete news item"][title or "No title"] += 1
        elif not NEWS_WORDS.search(f"{title} {item.findtext('description') or ''}") or (today - published).days > NEWS_DAYS:
            skipped["Not about AI infrastructure, or old"][title] += 1
        elif link in have:
            unchanged += 1
        else:
            have.add(link)
            row = {"url": link, "title": title, "published": published.isoformat()}
            changes.append(_change("news", link, title, {"published": row["published"]}, [], row, link))
    return {"source_date": None, "changes": changes, "unchanged": unchanged, "skipped": _skipped(skipped)}


READERS: dict[str, Callable[[bytes, sqlite3.Connection, date], dict[str, Any]]] = {
    "prices": read_prices,
    "timelines": read_timelines,
    "news": read_news,
}

# ── Collecting ──

_work_lock = threading.Lock()  # collecting and publishing never overlap in one server


def _source(source_id: str) -> dict[str, Any]:
    if source_id not in SOURCES:
        raise NotFoundError(source_id)
    return SOURCES[source_id]


def set_source(conn: sqlite3.Connection, who: Principal, source_id: str, is_on: bool, every_days: int, terms_confirmed: bool) -> None:
    _source(source_id)
    old = conn.execute("SELECT * FROM market_sources WHERE source_id = ?", (source_id,)).fetchone()
    if is_on and not (old and old["is_on"]) and not terms_confirmed:
        raise MarketError("Read the source's terms and confirm them before turning it on.")
    if old is None and not is_on:
        return
    keep = old is not None and bool(old["is_on"])  # changing the days is not a new confirmation
    conn.execute(
        "INSERT INTO market_sources VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(source_id) DO UPDATE SET "
        "is_on = excluded.is_on, every_days = excluded.every_days, terms_confirmed_by = excluded.terms_confirmed_by, "
        "terms_confirmed_at = excluded.terms_confirmed_at, next_run_at = excluded.next_run_at",
        (
            source_id, int(is_on), every_days,
            old["terms_confirmed_by"] if keep or not is_on else who.name,
            old["terms_confirmed_at"] if keep or not is_on else utc_now_iso(),
            _in_days(every_days),
        ),
    )  # fmt: skip
    audit.record(conn, who, "change_market_source", "market_source", source_id, is_on=is_on, every_days=every_days)


def _in_days(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat()


_PROBLEMS = {
    "timeout": "The source took too long to answer.",
    "dns_error": "The source could not be found. Check this computer's internet connection.",
    "connection_error": "The source could not be reached. Check this computer's internet connection.",
    "too_large": "The file is larger than expected. Nothing was taken from it.",
}


def collect(source_id: str, started_by: str, today: date | None = None) -> dict[str, Any]:
    """Download one source and put the differences on the waiting list."""
    source = _source(source_id)
    with get_state_conn() as conn:
        row = conn.execute("SELECT is_on FROM market_sources WHERE source_id = ?", (source_id,)).fetchone()
    if row is None or not row["is_on"]:
        raise MarketError("Turn this source on first.")
    if not _work_lock.acquire(blocking=False):
        raise MarketError("Another collection or publication is running. Try again when it finishes.")
    try:
        run_id = new_id("RUN")
        sha, problem = None, None
        found: dict[str, Any] = {"source_date": None, "changes": [], "unchanged": 0, "skipped": []}
        base = db.active_atlas_path()
        try:
            body = freshness.download(source["url"], MAX_FILE_BYTES)
            sha = hashlib.sha256(body).hexdigest()
            with get_atlas_conn(base) as atlas:
                found = READERS[source["kind"]](body, atlas, today or datetime.now(IST).date())
        except freshness.DownloadError as exc:
            log.warning("Market source %s: download failed (%s)", source_id, exc)
            problem = _PROBLEMS.get(str(exc), "The source did not give us the file.")
        except BadFile as exc:
            problem = str(exc)

        with get_state_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if problem is None and db.active_atlas_path() != base:
                problem = "The data version changed meanwhile. Collect again."
                found["changes"] = []
            report = {"unchanged": found["unchanged"], "skipped": found["skipped"], "changes": 0}
            conn.execute(
                "INSERT INTO market_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, source_id, started_by, utc_now_iso(), "failed" if problem else "ok", problem,
                    found["source_date"], sha, "{}",
                ),
            )  # fmt: skip
            if problem is None:
                report["changes"] = _put_on_list(conn, run_id, source_id, found["changes"])
            conn.execute("UPDATE market_runs SET report_json = ? WHERE run_id = ?", (json.dumps(report), run_id))
        return {"run_id": run_id, "status": "failed" if problem else "ok", "problem": problem, **report}
    finally:
        _work_lock.release()


def _put_on_list(conn: sqlite3.Connection, run_id: str, source_id: str, changes: list[dict[str, Any]]) -> int:
    """Replace this source's waiting changes. A decision already made on the same content stands."""
    decided = {
        r["fingerprint"]
        for r in conn.execute(
            "SELECT fingerprint FROM market_changes WHERE source_id = ? AND status IN ('approved', 'rejected') ",
            (source_id,),
        )
    }
    found = {c["fingerprint"] for c in changes}
    conn.execute("UPDATE market_changes SET status = 'replaced' WHERE source_id = ? AND status = 'pending'", (source_id,))
    for fingerprint in decided - found:  # the source has moved on since
        conn.execute(
            "UPDATE market_changes SET status = 'replaced' "
            "WHERE source_id = ? AND fingerprint = ? AND status IN ('approved', 'rejected')",
            (source_id, fingerprint),
        )
    fresh = [c for c in changes if c["fingerprint"] not in decided]
    conn.executemany(
        "INSERT INTO market_changes (change_id, run_id, source_id, kind, target_id, target_name, fingerprint, "
        "summary_json, warnings_json, payload_json, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
        [
            (
                new_id("CHG"), run_id, source_id, c["kind"], c["target_id"], c["target_name"], c["fingerprint"],
                json.dumps(c["summary"]), json.dumps(c["warnings"]), json.dumps(c["payload"]),
            )
            for c in fresh
        ],
    )  # fmt: skip
    # What is no longer needed keeps its record, not its bulk
    conn.execute("UPDATE market_changes SET payload_json = '{}' WHERE status IN ('replaced', 'outdated')")
    return len(fresh)


def collect_due() -> None:
    """Collect every source whose time has come. Only one server process can claim each turn."""
    now = utc_now_iso()
    with get_state_conn() as conn:
        due = conn.execute("SELECT * FROM market_sources WHERE is_on = 1 AND next_run_at <= ?", (now,)).fetchall()
    for row in due:
        if row["source_id"] not in SOURCES:
            continue
        with get_state_conn() as conn:
            claimed = conn.execute(
                "UPDATE market_sources SET next_run_at = ? WHERE source_id = ? AND is_on = 1 AND next_run_at = ?",
                (_in_days(row["every_days"]), row["source_id"], row["next_run_at"]),
            ).rowcount
        if claimed:
            try:
                collect(row["source_id"], "Schedule")
            except MarketError as exc:
                log.warning("Market source %s was not collected: %s", row["source_id"], exc)


def run_schedule(stop: threading.Event, every_s: float = 600) -> None:
    while not stop.wait(every_s):
        try:
            collect_due()
        except Exception:  # noqa: BLE001 - the schedule must survive one bad turn
            log.exception("Scheduled market collection failed")


# ── Checking ──


def decide(conn: sqlite3.Connection, who: Principal, change_ids: list[str], decision: str) -> int:
    """Approve, reject or put back. Published and replaced changes cannot be decided again."""
    done = 0
    for change_id in dict.fromkeys(change_ids):
        done += conn.execute(
            "UPDATE market_changes SET status = ?, decided_by = ? "
            "WHERE change_id = ? AND status IN ('pending', 'approved', 'rejected')",
            (decision, None if decision == "pending" else who.name, change_id),
        ).rowcount
    if done != len(set(change_ids)):
        raise MarketError("Some of these changes are no longer waiting. Refresh the page and try again.")
    audit.record(conn, who, "decide_market_changes", "market_data", None, decision=decision, changes=done)
    return done


def change_detail(conn: sqlite3.Connection, change_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM market_changes WHERE change_id = ?", (change_id,)).fetchone()
    if row is None:
        raise NotFoundError(change_id)
    payload = json.loads(row["payload_json"])
    return _public_change(row) | {
        "lines": payload.get("lines", []),
        "names": payload.get("names", []),
        "url": payload.get("url"),
    }


def _public_change(r: sqlite3.Row) -> dict[str, Any]:
    keep = ("change_id", "source_id", "kind", "target_id", "target_name", "status", "decided_by")
    return {k: r[k] for k in keep} | {
        "summary": json.loads(r["summary_json"]),
        "warnings": json.loads(r["warnings_json"]),
    }


# ── Building a version ──


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set(conn: sqlite3.Connection, table: str, key: str, value: str, fields: dict[str, Any]) -> None:
    names = ", ".join(f"{k} = ?" for k in fields)  # column names are constants of this module
    conn.execute(f"UPDATE {table} SET {names} WHERE {key} = ?", (*fields.values(), value))


def provider_figures(offerings: list[dict[str, Any]]) -> dict[str, Any]:
    """The price columns stored on each company, worked out from its clean prices."""
    clean = [o for o in offerings if not o["is_outlier_flagged"]]
    if not clean:
        return dict.fromkeys((*PROVIDER_PRICE_FIELDS, "priced_gpus"))
    return {
        "clean_offering_count": float(len(clean)),
        "priced_gpus": ";".join(sorted({o["gpu_label"] for o in clean})),
        "min_clean_usd_hr": _lowest(clean),
        "min_h100_usd_hr": _lowest(o for o in clean if o["gpu_label"].startswith("H100")),
        "min_blackwell_usd_hr": _lowest(o for o in clean if o["gpu_label"] in BLACKWELL),
        "has_blackwell": float(any(o["gpu_label"] in BLACKWELL for o in clean)),
        "has_infiniband_listed": float(any(o["interconnect"] == "InfiniBand" for o in clean)),
    }


def _store_prices(conn: sqlite3.Connection, provider_id: str, rows: list[dict[str, Any]]) -> None:
    conn.execute("DELETE FROM compute_offerings WHERE provider_id = ?", (provider_id,))
    conn.executemany(
        f"INSERT INTO compute_offerings ({', '.join(OFFERING_FIELDS)}) VALUES ({', '.join('?' * len(OFFERING_FIELDS))})",
        [tuple(r[k] for k in OFFERING_FIELDS) for r in rows],
    )
    figures = provider_figures(rows)
    _set(conn, "providers", "provider_id", provider_id, figures)
    _set(conn, "facilities", "provider_id", provider_id, {k: figures[k] for k in PROVIDER_PRICE_FIELDS})


def _apply(conn: sqlite3.Connection, change: sqlite3.Row, collected_on: str) -> None:
    payload = json.loads(change["payload_json"])
    if change["kind"] == "prices":
        _store_prices(conn, change["target_id"], payload["rows"])
    elif change["kind"] == "timeline":
        columns = ("facility_id", *TIMELINE_COLUMNS.values())
        conn.execute("DELETE FROM facility_timelines WHERE facility_id = ?", (change["target_id"],))
        conn.executemany(
            f"INSERT INTO facility_timelines ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            [(change["target_id"], *(r[c] for c in columns[1:])) for r in payload["rows"]],
        )
        _set(conn, "facilities", "facility_id", change["target_id"], payload["figures"] | {"verified_date": collected_on})
    elif change["kind"] == "recheck":
        for provider_id, rows in payload.get("price_lists", {}).items():
            _store_prices(conn, provider_id, rows)
        for facility_id in payload.get("facility_ids", []):
            _set(conn, "facilities", "facility_id", facility_id, {"verified_date": collected_on})
    else:
        conn.execute(
            "INSERT OR IGNORE INTO market_news (url, title, published, source) VALUES (?, ?, ?, ?)",
            (payload["url"], payload["title"], payload["published"], SOURCES[change["source_id"]]["name"]),
        )


def _credit(conn: sqlite3.Connection, source_id: str, source_date: str) -> None:
    """Keep the date in the source's required credit line true."""
    start = SOURCES[source_id]["attribution_name_starts"]
    if start is None:
        return
    for r in conn.execute(
        "SELECT rowid, citation FROM data_sources_attribution WHERE source_name LIKE ?", (start + "%",)
    ).fetchall():
        citation = re.sub(r"updated \d{4}-\d{2}-\d{2}", f"updated {source_date}", r["citation"])
        conn.execute(
            "UPDATE data_sources_attribution SET updated = ?, citation = ? WHERE rowid = ?",
            (source_date, citation, r["rowid"]),
        )


def check_version(path: Path, before: Path) -> None:
    """Refuse a version that breaks a rule the rest of the app relies on."""
    derived = ", ".join((*PROVIDER_PRICE_FIELDS, *SITE_POWER_FIELDS, "verified_date"))
    with get_atlas_conn(path) as new, get_atlas_conn(db.ATLAS_DB_PATH) as original, get_atlas_conn(before) as old:

        def fixed(conn: sqlite3.Connection, table: str, changing: str) -> list[tuple[Any, ...]]:
            skip = set(changing.split(", "))
            columns = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})") if r["name"] not in skip]
            return sorted((tuple(r) for r in conn.execute(f"SELECT {', '.join(columns)} FROM {table}")), key=repr)

        one = lambda conn, sql: conn.execute(sql).fetchone()[0]  # noqa: E731
        clean = "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 0"
        problems = [
            one(new, "PRAGMA integrity_check") != "ok",
            fixed(new, "providers", derived + ", priced_gpus") != fixed(original, "providers", derived + ", priced_gpus"),
            fixed(new, "facilities", derived) != fixed(original, "facilities", derived),
            one(new, "SELECT COUNT(*) - COUNT(DISTINCT offering_id) FROM compute_offerings") != 0,
            one(new, "SELECT COUNT(*) FROM compute_offerings WHERE usd_per_gpu_hour IS NULL OR usd_per_gpu_hour <= 0") != 0,
            one(new, "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged != (flag_reason IS NOT NULL)") != 0,
            one(new, "SELECT COUNT(*) FROM compute_offerings o LEFT JOIN providers p USING (provider_id) "
                     "WHERE p.provider_id IS NULL OR p.supply_bucket = 'captive_intel'") != 0,
        ]  # fmt: skip
        if any(problems):
            log.error("New data version failed checks %s", [i for i, bad in enumerate(problems) if bad])
            raise MarketError("The new version failed its safety checks, so nothing was published.")
        if one(new, clean) < MIN_ROWS_KEPT * one(old, clean):
            raise MarketError("The new version would lose more than half of the prices, so nothing was published.")


def publish(who: Principal) -> dict[str, Any]:
    """Make a new version from the approved changes and switch to it. Any failure changes nothing."""
    if not _work_lock.acquire(blocking=False):
        raise MarketError("Another collection or publication is running. Try again when it finishes.")
    version_id = new_id("ATLAS")
    folder = db.atlas_versions_dir()
    path = folder / f"atlas_{version_id}.db"
    done = False
    try:
        base = db.active_atlas_path()
        with get_state_conn() as conn:
            changes = conn.execute(
                "SELECT c.*, r.source_date, r.finished_at FROM market_changes c JOIN market_runs r USING (run_id) "
                "WHERE c.status = 'approved' ORDER BY r.finished_at, c.change_id"
            ).fetchall()
            based_on = conn.execute("SELECT version_id FROM atlas_active").fetchone()[0]
            _require_intact(conn, based_on)
        if not changes:
            raise MarketError("Approve at least one change first.")

        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base, path)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute(
                "CREATE TABLE IF NOT EXISTS market_news (url TEXT PRIMARY KEY, title TEXT NOT NULL, "
                "published TEXT NOT NULL, source TEXT NOT NULL)"
            )
            for change in changes:
                collected_on = datetime.fromisoformat(change["finished_at"]).astimezone(IST).date().isoformat()
                _apply(conn, change, collected_on)
                _credit(conn, change["source_id"], change["source_date"] or collected_on)
        check_version(path, base)
        model = FairMarketQuoteEvaluator(path)
        if not model.cv_r2 >= MIN_CV_R2:
            raise MarketError(
                f"The pricing model would be too inaccurate with these changes (score {model.cv_r2:.2f}, "
                f"at least {MIN_CV_R2:.2f} needed), so nothing was published."
            )

        with get_state_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT version_id FROM atlas_active").fetchone()[0] != based_on:
                raise MarketError("The data version changed meanwhile, so nothing was published. Try again.")
            number = conn.execute("SELECT COALESCE(MAX(number), 1) + 1 FROM atlas_versions").fetchone()[0]
            report = {
                "changes": len(changes),
                "clean_prices": model.training_rows,
                "flagged_prices": model.outlier_rows_excluded,
                "model_score": round(model.cv_r2, 3),
                "model_error_usd": round(model.cv_mae_usd_hr, 2),
            }
            conn.execute(
                "INSERT INTO atlas_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (version_id, number, based_on, path.name, _file_hash(path), utc_now_iso(), who.name, json.dumps(report)),
            )
            for change in changes:
                moved = conn.execute(
                    "UPDATE market_changes SET status = 'published', version_id = ?, payload_json = '{}' "
                    "WHERE change_id = ? AND status = 'approved'",
                    (version_id, change["change_id"]),
                ).rowcount
                if not moved:
                    raise MarketError("A decision changed meanwhile, so nothing was published. Try again.")
            conn.execute("UPDATE atlas_active SET version_id = ?, problem = NULL", (version_id,))
            audit.record(conn, who, "publish_atlas_version", "atlas_version", version_id, number=number, changes=len(changes))
        done = True
        return {"version_id": version_id, "number": number, **report}
    finally:
        if not done:
            path.unlink(missing_ok=True)
        _work_lock.release()


def _require_intact(conn: sqlite3.Connection, version_id: str | None) -> None:
    """The stored hash proves that a published file is still the one that was checked."""
    if version_id is None:
        return
    row = conn.execute("SELECT * FROM atlas_versions WHERE version_id = ?", (version_id,)).fetchone()
    if row is None:
        raise NotFoundError(version_id)
    path = db.atlas_versions_dir() / row["file_name"]
    if not path.is_file() or _file_hash(path) != row["sha256"]:
        raise MarketError("This version's file is missing or was changed, so it cannot be used.")


def use_version(conn: sqlite3.Connection, who: Principal, version_id: str) -> int:
    """Switch to an earlier or later version. Returns how many waiting changes must be collected again."""
    wanted = None if version_id == ORIGINAL else version_id
    _require_intact(conn, wanted)
    if conn.execute("SELECT version_id FROM atlas_active").fetchone()[0] == wanted:
        raise MarketError("This version is already in use.")
    conn.execute("UPDATE atlas_active SET version_id = ?, problem = NULL", (wanted,))
    # They were compared with the version that is no longer in use
    outdated = conn.execute(
        "UPDATE market_changes SET status = 'outdated', payload_json = '{}' "
        "WHERE status IN ('pending', 'approved', 'rejected')"
    ).rowcount
    audit.record(conn, who, "use_atlas_version", "atlas_version", version_id, outdated=outdated)
    return outdated


def check_active_version() -> None:
    """At startup: a damaged version is never used. The original always works."""
    with get_state_conn() as conn:
        active = conn.execute("SELECT version_id FROM atlas_active").fetchone()[0]
        try:
            _require_intact(conn, active)
        except (MarketError, NotFoundError):
            log.error("Data version %s is missing or damaged. The original data is used instead.", active)
            conn.execute(
                "UPDATE atlas_active SET version_id = NULL, problem = ?",
                ("The last published version was missing or damaged, so the original data is in use.",),
            )
            conn.execute(
                "UPDATE market_changes SET status = 'outdated', payload_json = '{}' "
                "WHERE status IN ('pending', 'approved', 'rejected')"
            )


# ── What the pages show ──


def news(atlas: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    if not atlas.execute("SELECT 1 FROM sqlite_master WHERE name = 'market_news'").fetchone():
        return []  # the original data has no news
    return [dict(r) for r in atlas.execute("SELECT * FROM market_news ORDER BY published DESC, url LIMIT ?", (limit,))]


def summary() -> dict[str, Any]:
    """Which data version every page is using, and its approved news."""
    with get_state_conn() as conn:
        row = conn.execute(
            "SELECT v.number, v.created_at FROM atlas_active a LEFT JOIN atlas_versions v USING (version_id)"
        ).fetchone()
    with get_atlas_conn() as atlas:
        checked = atlas.execute(
            "SELECT MAX(checked_date) FROM compute_offerings WHERE is_outlier_flagged = 0"
        ).fetchone()[0]
        flagged = atlas.execute("SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 1").fetchone()[0]
        return {
            "number": row["number"] or 1,
            "published_at": row["created_at"],
            "prices_checked_to": checked,
            "flagged_prices": flagged,
            "news": news(atlas),
        }


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    settings = {r["source_id"]: r for r in conn.execute("SELECT * FROM market_sources")}
    sources = []
    for source_id, s in SOURCES.items():
        mine = settings.get(source_id)
        run = conn.execute(
            "SELECT * FROM market_runs WHERE source_id = ? ORDER BY finished_at DESC, rowid DESC LIMIT 1", (source_id,)
        ).fetchone()
        sources.append(
            {k: s[k] for k in ("source_id", "name", "kind", "licence", "terms_url")}
            | {
                "is_on": bool(mine and mine["is_on"]),
                "every_days": mine["every_days"] if mine else 7,
                "next_run_at": mine["next_run_at"] if mine and mine["is_on"] else None,
                "terms_confirmed_by": mine["terms_confirmed_by"] if mine else None,
                "last_run": run
                and {k: run[k] for k in ("finished_at", "started_by", "status", "problem", "source_date")}
                | json.loads(run["report_json"]),
            }
        )
    active = conn.execute("SELECT * FROM atlas_active").fetchone()
    changes = conn.execute(
        "SELECT * FROM market_changes WHERE status IN ('pending', 'approved', 'rejected') "
        "ORDER BY warnings_json = '[]', source_id, LOWER(target_name) LIMIT 1000"
    ).fetchall()
    versions = [
        {
            "version_id": r["version_id"],
            "number": r["number"],
            "created_at": r["created_at"],
            "created_by": r["created_by"],
            "sha256": r["sha256"],
            "is_active": r["version_id"] == active["version_id"],
            **json.loads(r["report_json"]),
        }
        for r in conn.execute("SELECT * FROM atlas_versions ORDER BY number DESC")
    ]
    versions.append(
        {
            "version_id": ORIGINAL,
            "number": 1,
            "created_at": None,
            "created_by": None,
            "sha256": _file_hash(db.ATLAS_DB_PATH),
            "is_active": active["version_id"] is None,
        }
    )
    return {
        "sources": sources,
        "changes": [_public_change(r) for r in changes],
        "versions": versions,
        "problem": active["problem"],
        "min_model_score": MIN_CV_R2,
    }
