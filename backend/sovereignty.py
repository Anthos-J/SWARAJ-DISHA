"""Deterministic sovereignty scorecard: can this data legally and safely be hosted here?

Scores are indicative, not legal advice. Every regulatory statement comes from
`reference/regulations.json`, ownership from `reference/operator_jurisdictions.json` and tag
meanings from `reference/compliance_tags.json`. Unknown facts are reported as unknown and
become RFQ questions. RFQ questions go to every invited supplier, so they never name a site,
a provider or a client.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from backend.db import get_atlas_conn, get_state_conn, load_merged_facilities
from backend.engine import EU_EEA_COUNTRIES, is_operational_or_active
from backend.schemas import (
    ClientBriefInput,
    PillarScore,
    RegulatoryCitation,
    ScorecardEvidence,
    SectorType,
    SiteScorecard,
    SovereigntyScorecardRequest,
    SovereigntyScorecardResponse,
    SplitScorecard,
)

REFERENCE_DIR = Path(__file__).resolve().parent / "reference"

DISCLAIMER = "Indicative — not legal advice."
SPLIT_LABEL = (
    "Training abroad: de-identified data only — needs client compliance approval."
)
UNDISCLOSED = "Undisclosed — confirm via RFQ"
PARTNER_NOTE_LABEL = "Partner-stated, not independently verified"

PILLARS: tuple[tuple[str, str, int], ...] = (
    ("data_residency", "Data residency", 25),
    ("control_jurisdiction", "Control plane & jurisdiction", 20),
    ("regulatory_alignment", "Regulatory alignment", 20),
    ("auditability", "Auditability & provenance", 10),
    ("inr_billing", "INR billing & FX", 10),
    ("operations", "Operations, power & SLA", 15),
)
PASS_MIN = 80.0
CONDITIONAL_MIN = 55.0

OWNER_CONFIDENCE_POINTS: dict[str, int] = {
    "verified_public": 50,
    "official_eurohpc": 50,
    "confident": 40,
    "partner_verified": 40,
    "likely": 25,
    "amcompute_region_tag": 20,
    "speculative": 10,
    "unknown": 10,
}
COORD_PRECISION_POINTS: dict[str, int] = {
    "exact_city": 30,
    "city_county_verified": 30,
    "hq_verified": 25,
    "metro_hub": 20,
    "partner_verified": 20,
    "capital_country_level": 10,
    "amcompute_region_centroid": 10,
}

MEITY = "MeitY"
REQUIRED_TAGS: dict[str, dict[str, list[str]]] = {
    "INDIA": {
        "general": ["India_Data_Residency"],
        "bfsi": ["India_Data_Residency", MEITY, "RBI"],
        "government": ["India_Data_Residency", MEITY, "STQC"],
    },
    "EU": {
        "general": ["GDPR"],
        "bfsi": ["GDPR", "EU_AI_Act"],
        "government": ["GDPR", "EU_AI_Act"],
    },
    "UAE": {s: ["UAE_IAS"] for s in ("general", "bfsi", "government")},
    "SAUDI": {s: ["Saudi_NCA"] for s in ("general", "bfsi", "government")},
}


class UnknownFacilityError(ValueError):
    """Raised when a scorecard asks for a site that does not exist or is captive intel."""


@dataclass(frozen=True)
class Target:
    label: str
    countries: frozenset[str]
    tag_set: Optional[str]  # key into REQUIRED_TAGS, or None when no set is defined

    @property
    def is_india(self) -> bool:
        return self.tag_set == "INDIA"


@lru_cache(maxsize=1)
def load_regulations() -> dict[str, dict[str, Any]]:
    data = json.loads((REFERENCE_DIR / "regulations.json").read_text(encoding="utf-8"))
    return {e["id"]: e for e in data["entries"]}


@lru_cache(maxsize=1)
def load_operators() -> dict[str, dict[str, Any]]:
    data = json.loads((REFERENCE_DIR / "operator_jurisdictions.json").read_text(encoding="utf-8"))
    return data["operators"]


@lru_cache(maxsize=1)
def load_tag_dictionary() -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Return ({lower-case tag: meaning}, {requirement: readable label})."""
    data = json.loads((REFERENCE_DIR / "compliance_tags.json").read_text(encoding="utf-8"))
    return {k.lower(): v for k, v in data["tags"].items()}, data["requirements"]


def band_for(score: float) -> str:
    if score >= PASS_MIN:
        return "Pass"
    return "Conditional" if score >= CONDITIONAL_MIN else "Gap"


def resolve_target(raw: Optional[str]) -> Target:
    """Turn a residency name into the countries that satisfy it. Empty means India."""
    name = (raw or "").strip()
    key = name.lower()
    if key in ("", "india", "in", "global", "any", "none"):
        return Target("India", frozenset({"India"}), "INDIA")
    if key in ("eu", "eea", "eu/eea", "europe", "european union"):
        return Target("EU/EEA", EU_EEA_COUNTRIES, "EU")
    if key in ("uae", "united arab emirates"):
        return Target("United Arab Emirates", frozenset({"United Arab Emirates"}), "UAE")
    if key in ("saudi arabia", "ksa"):
        return Target("Saudi Arabia", frozenset({"Saudi Arabia"}), "SAUDI")
    if key in ("gcc", "middle east"):
        return Target("GCC", frozenset({"Saudi Arabia", "United Arab Emirates"}), None)
    match = next((c for c in EU_EEA_COUNTRIES if c.lower() == key), None)
    if match:
        return Target(match, frozenset({match}), "EU")
    label = name if name != key else name.title()
    return Target(label, frozenset({label}), None)


def infer_target(spec: ClientBriefInput) -> str:
    """The residency a brief implies, for exports that were not given one."""
    return resolve_target(spec.residency_country).label


def infer_sector(compliance_required: list[str]) -> SectorType:
    tags = {c.strip().lower() for c in compliance_required}
    if tags & {"rbi", "sebi", "irdai", "bfsi", "bfsi_community_cloud"}:
        return "bfsi"
    if tags & {"stqc", "govt_psu"}:
        return "government"
    return "general"


def _split_tags(raw: Any, separators: str = r";") -> list[str]:
    return [t.strip() for t in re.split(separators, str(raw or "")) if t.strip()]


def _site_tags(fac: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (atlas tags, partner-stated tags).

    New LIVE_* sites carry the partner's own notes in `compliance_tags`, so those are
    partner-stated too. Partner text counts only when a whole comma, semicolon or
    line-separated item is a known tag; a sentence never does.
    """
    is_live_site = str(fac["facility_id"]).startswith("LIVE_")
    atlas = [] if is_live_site else _split_tags(fac.get("compliance_tags"))
    partner = _split_tags(fac.get("live_compliance_notes"), r"[;,\n\r]")
    return atlas, partner


def _tag_credit(requirement: str, atlas: list[str], partner: list[str]) -> tuple[float, str]:
    """Best credit for one requirement: 1 listed claim, 0.5 aligned or partner-stated, 0 none."""
    dictionary, _ = load_tag_dictionary()
    best, source = 0.0, "none"
    for tag in atlas:
        meaning = dictionary.get(tag.lower())
        if meaning is None or requirement not in meaning["satisfies"]:
            continue
        credit = 0.5 if meaning["kind"] == "aligned" else 1.0
        if credit > best:
            best, source = credit, "aligned" if credit < 1 else "listed"
    if best < 0.5:
        for tag in partner:
            meaning = dictionary.get(tag.lower())
            if meaning is not None and requirement in meaning["satisfies"]:
                return 0.5, "partner"
    return best, source


def _cite(pillar: str, target: Target, sector: str) -> list[str]:
    if not target.is_india:
        return []
    return [
        r["id"]
        for r in load_regulations().values()
        if r["status"] == "in_force" and pillar in r["pillars"] and sector in r["sectors"]
    ]


class _Pillar:
    """Collects one pillar's findings while it is being scored."""

    def __init__(self) -> None:
        self.score = 0.0
        self.evidence: list[ScorecardEvidence] = []
        self.gaps: list[str] = []
        self.questions: list[str] = []

    def saw(self, text: str, source: str, url: Optional[str] = None) -> None:
        self.evidence.append(ScorecardEvidence(text=text, source=source, url=url))


def _score_residency(fac: dict[str, Any], target: Target, sector: str) -> _Pillar:
    p = _Pillar()
    country = str(fac["country"])
    if str(fac["supply_bucket"]) == "turnkey_oem":
        p.score = 60.0
        p.saw(f"Hardware supplier based in {country}; this is not a hosting site.", "facilities.supply_bucket")
        p.gaps.append("Residency depends on where the hardware is hosted.")
        p.questions.append(f"Name the hosting site you propose and confirm that it is in {target.label}.")
    elif country in target.countries:
        p.score = 100.0
        p.saw(f"Site is in {country}.", "facilities.country")
    else:
        p.score = 20.0
        p.saw(f"Site is in {country}.", "facilities.country")
        p.gaps.append(f"Site is outside {target.label}.")
    p.questions.append(
        f"Confirm in writing that all client data, backups and logs stay in {target.label}."
    )
    if target.is_india and sector == "bfsi":
        p.questions.append(
            "Confirm that payment system data is stored only in India, and how copies processed abroad are deleted."
        )
    return p


def _score_control(fac: dict[str, Any], target: Target, wrapper: bool) -> _Pillar:
    p = _Pillar()
    op = load_operators().get(str(fac["provider_id"]))
    source = "reference/operator_jurisdictions.json"
    esds = str(fac["supply_bucket"]) == "esds_native"
    parent_country = op["parent_country"] if op else None

    if op is None:
        p.score = 60.0
        p.saw(f"Operator ownership: {UNDISCLOSED}", source)
    else:
        entity = op["legal_entity"] + (f" ({op['entity_country']})" if op["entity_country"] else "")
        owner = op["parent_name"]
        if op["control"] == "self_controlled":
            text = f"Operated by {entity}; no foreign parent identified."
        elif op["control"] == "joint_venture":
            text = f"Operated by {entity}; joint control: {owner}."
        elif parent_country:
            text = f"Operated by {entity}; parent {owner}, {parent_country}."
        else:
            text = f"Operated by {entity}; ultimate parent: {UNDISCLOSED}"
        p.saw(text, source, op["source_url"])
        if op.get("note"):
            p.saw(op["note"], source, op["source_url"])
        if esds and target.is_india:
            p.score = 95.0
        elif parent_country is None:
            p.score = 60.0
        else:
            p.score = 85.0 if parent_country in target.countries else 40.0

    if parent_country is None:
        p.gaps.append(
            "Control is shared between owners in different countries."
            if op and op["control"] == "joint_venture"
            else "Ultimate parent and its country are not confirmed."
        )
    elif parent_country not in target.countries:
        p.gaps.append(f"Parent company is in {parent_country}, outside {target.label}.")

    if not (esds and target.is_india):
        p.questions += [
            "State the legal entity that will sign, its ultimate parent, and the country each is registered in.",
            "State who holds administrator access and encryption keys, and from which countries.",
        ]
    # ESDS running the control plane only helps a client whose target is India
    if wrapper and target.is_india and not esds:
        lifted = max(p.score, min(90.0, p.score + 12.0))
        if lifted > p.score:
            p.saw("ESDS-managed control plane included: +12, capped at 90.", "include_esds_wrapper")
        p.score = lifted
    return p


def _score_regulatory(fac: dict[str, Any], target: Target, sector: str) -> _Pillar:
    p = _Pillar()
    _, labels = load_tag_dictionary()
    atlas, partner = _site_tags(fac)
    notes = str(fac.get("live_compliance_notes") or "").strip()
    if notes:
        p.saw(f"{PARTNER_NOTE_LABEL}: {notes}", "partner_submissions.compliance_notes")

    if target.tag_set is None:
        p.score = 60.0
        p.gaps.append(f"No requirement set is defined for {target.label}.")
        p.questions.append(
            f"List the data-protection and sector rules you meet in {target.label}, with current certificates."
        )
        return p

    required = REQUIRED_TAGS[target.tag_set][sector]
    credit = 0.0
    for req in required:
        value, how = _tag_credit(req, atlas, partner)
        credit += value
        label = labels[req]
        if how == "listed":
            p.saw(f"{label}: listed for this site.", "facilities.compliance_tags")
            p.questions.append(f"Provide current evidence of {label}.")
        elif how == "aligned":
            p.saw(f"{label}: described as aligned only.", "facilities.compliance_tags")
            p.gaps.append(f"{label}: aligned, not empanelled or certified.")
            p.questions.append(f"Provide the certificate or empanelment letter for {label}; aligned is not enough.")
        elif how == "partner":
            p.gaps.append(f"{label}: stated by the partner, not verified.")
            p.questions.append(f"Provide current evidence of {label}.")
        else:
            p.gaps.append(f"{label}: not listed.")
            p.questions.append(f"Provide current evidence of {label}.")
    p.score = 40.0 + 60.0 * credit / len(required)
    if target.is_india and sector == "bfsi":
        p.questions.append(
            "Confirm audit rights for the client and access for RBI, including at subcontractors."
        )
    return p


def _score_audit(fac: dict[str, Any]) -> _Pillar:
    p = _Pillar()
    confidence = str(fac.get("owner_confidence") or "unknown")
    precision = str(fac.get("coord_precision") or "")
    score = OWNER_CONFIDENCE_POINTS.get(confidence, 10) + COORD_PRECISION_POINTS.get(precision, 10)
    p.saw(f"Owner confidence: {confidence}.", "facilities.owner_confidence")
    p.saw(f"Location precision: {precision or 'unknown'}.", "facilities.coord_precision")
    url = fac.get("official_url")
    if str(fac["facility_id"]).startswith("LIVE_") and fac.get("live_evidence_url"):
        score += 10
        p.saw("Partner-supplied evidence link.", "live_facility_overlays.evidence_url", str(url))
    elif url:
        score += 20
        p.saw("Official page on record.", "facilities.official_url", str(url))
    else:
        p.gaps.append("No official page on record.")
    if confidence not in ("verified_public", "official_eurohpc"):
        p.gaps.append("Site ownership is not confirmed from an official public source.")
    if precision in ("capital_country_level", "amcompute_region_centroid"):
        p.gaps.append("Exact site location is not known.")
    p.score = float(score)
    p.questions.append("Provide the full site address and your latest independent audit report.")
    return p


def _score_inr(fac: dict[str, Any], currencies: set[str], wrapper: bool) -> _Pillar:
    p = _Pillar()
    source = "compute_offerings.listed_currency"
    if str(fac["supply_bucket"]) == "esds_native":
        p.score = 95.0
        p.saw("ESDS invoices in INR.", "facilities.supply_bucket")
        return p
    if "INR" in currencies:
        p.score = 85.0
        p.saw("Publishes prices in INR.", source)
    elif not currencies:
        p.score = 55.0
        p.saw("Billing currency: undisclosed.", source)
        p.gaps.append("Billing currency is not published.")
    else:
        p.score = 40.0
        p.saw(f"Publishes prices only in {', '.join(sorted(currencies))}.", source)
        p.gaps.append("Prices are in foreign currency only.")
    p.questions.append("Confirm whether you can invoice in INR and who carries exchange-rate risk.")
    if wrapper and p.score < 80.0:
        p.score = 80.0
        p.saw("ESDS invoices the client in INR: lifted to 80.", "include_esds_wrapper")
    return p


def _score_operations(fac: dict[str, Any]) -> _Pillar:
    p = _Pillar()
    esds = str(fac["supply_bucket"]) == "esds_native"
    live = bool(fac.get("has_live_overlay"))
    mw = fac.get("energized_mw")
    score = 80.0 + (5.0 if esds else 0.0) + (5.0 if live else 0.0)
    p.saw(f"Status: {fac.get('status') or 'unknown'}.", "facilities.status")
    p.saw(
        "Energised power: undisclosed." if mw is None else f"Energised power: {float(mw):g} MW.",
        "facilities.energized_mw",
    )
    if live:
        p.saw("ESDS-approved live capacity record.", "live_facility_overlays")
    if mw is None:
        score = min(score, 80.0)
        p.gaps.append("Energised power is not disclosed.")
    if not is_operational_or_active(fac):
        score = min(score, 40.0)
        p.gaps.append("Site is not confirmed as operating yet.")
    p.score = score
    p.questions += [
        "State the energised MW available for this cluster and the committed handover date.",
        "State the contractual uptime SLA and the remedies if it is missed.",
    ]
    return p


def _score_site(
    fac: dict[str, Any], target: Target, sector: str, wrapper: bool, currencies: set[str]
) -> tuple[list[PillarScore], float, str, list[str]]:
    found = {
        "data_residency": _score_residency(fac, target, sector),
        "control_jurisdiction": _score_control(fac, target, wrapper),
        "regulatory_alignment": _score_regulatory(fac, target, sector),
        "auditability": _score_audit(fac),
        "inr_billing": _score_inr(fac, currencies, wrapper),
        "operations": _score_operations(fac),
    }
    pillars = [
        PillarScore(
            key=key,
            label=label,
            weight_pct=weight,
            score=round(found[key].score, 1),
            band=band_for(round(found[key].score, 1)),
            evidence=found[key].evidence,
            gaps=found[key].gaps,
            rfq_questions=found[key].questions,
            citation_ids=_cite(key, target, sector),
        )
        for key, label, weight in PILLARS
    ]
    overall = round(sum(p.score * p.weight_pct for p in pillars) / 100.0, 1)
    band = band_for(overall)
    notes: list[str] = []
    by_key = {p.key: p.band for p in pillars}
    if band == "Pass" and by_key["data_residency"] != "Pass":
        band = "Conditional"
        notes.append("Capped at Conditional because data residency is not met.")
    if band == "Pass" and by_key["operations"] == "Gap":
        band = "Conditional"
        notes.append("Capped at Conditional because the site is not confirmed as operating yet.")
    return pillars, overall, band, notes


def _scorecard(
    fac: dict[str, Any], target: Target, sector: str, wrapper: bool, currencies: set[str]
) -> SiteScorecard:
    plain = _score_site(fac, target, sector, False, currencies)
    wrapped = _score_site(fac, target, sector, True, currencies)
    pillars, overall, band, notes = wrapped if wrapper else plain
    return SiteScorecard(
        facility_id=str(fac["facility_id"]),
        provider_id=str(fac["provider_id"]),
        provider_name=str(fac["provider_name"]),
        site_name=str(fac["site_name"]),
        supply_bucket=str(fac["supply_bucket"]),
        country=str(fac["country"]),
        is_esds_native=str(fac["supply_bucket"]) == "esds_native",
        overall_score=overall,
        overall_band=band,
        overall_without_wrapper=plain[1],
        overall_with_wrapper=wrapped[1],
        band_without_wrapper=plain[2],
        band_with_wrapper=wrapped[2],
        pillars=pillars,
        notes=notes,
    )


def _provider_currencies(provider_ids: set[str]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {pid: set() for pid in provider_ids}
    marks = ",".join("?" * len(provider_ids))
    with get_atlas_conn() as conn:
        for row in conn.execute(
            f"SELECT DISTINCT provider_id, listed_currency FROM compute_offerings "
            f"WHERE is_outlier_flagged = 0 AND provider_id IN ({marks})",
            sorted(provider_ids),
        ):
            if row["listed_currency"]:
                result[str(row["provider_id"])].add(str(row["listed_currency"]).upper())
    return result


def build_scorecard(req: SovereigntyScorecardRequest) -> SovereigntyScorecardResponse:
    """Score 1-5 sites, plus both legs of a split plan when one is given."""
    target = resolve_target(req.target_residency)
    site_ids = list(dict.fromkeys(req.facility_ids))
    legs = [req.split_training_facility_id, req.split_inference_facility_id]
    wanted = list(dict.fromkeys([*site_ids, *(x for x in legs if x)]))

    with get_atlas_conn() as atlas, get_state_conn() as state:
        facilities = {str(f["facility_id"]): f for f in load_merged_facilities(atlas, state)}
    bad = [
        fid
        for fid in wanted
        if fid not in facilities or str(facilities[fid]["supply_bucket"]) == "captive_intel"
    ]
    if bad:
        raise UnknownFacilityError(
            "These facilities cannot be scored (unknown or captive intel): " + ", ".join(bad)
        )

    currencies = _provider_currencies({str(facilities[fid]["provider_id"]) for fid in wanted})
    cards = {
        fid: _scorecard(
            facilities[fid],
            target,
            req.sector,
            req.include_esds_wrapper,
            currencies[str(facilities[fid]["provider_id"])],
        )
        for fid in wanted
    }
    sites = [cards[fid] for fid in site_ids]

    split = None
    if all(legs):
        split = SplitScorecard(label=SPLIT_LABEL, training=cards[legs[0]], inference=cards[legs[1]])

    checklist = list(dict.fromkeys(q for s in sites for p in s.pillars for q in p.rfq_questions))
    cited = list(dict.fromkeys(c for s in sites for p in s.pillars for c in p.citation_ids))
    regulations = load_regulations()
    return SovereigntyScorecardResponse(
        target_residency=target.label,
        sector=req.sector,
        include_esds_wrapper=req.include_esds_wrapper,
        sites=sites,
        split_plan=split,
        rfq_checklist=checklist,
        citations=[
            RegulatoryCitation(
                **{k: regulations[c][k] for k in ("id", "title", "claim", "source_url", "date_checked", "approver")}
            )
            for c in cited
        ],
        disclaimer=DISCLAIMER,
    )
