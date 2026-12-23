"""Executive proposal PDF: summary, comparison and sovereignty, rent vs. build.

Pages 1-3 are client-safe: partner wholesale rates never appear, and partners are unnamed
unless `reveal_partner_names` is set. Page 4 (ESDS margin) exists only on request. All scores
and money come from the engine and the scorecard; nothing is recalculated here.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from backend.client_labels import PartnerLabels
from backend.config import ATTRIBUTION, IST, get_fx_rate
from backend.engine import (
    COLO_USD_PER_KW_MONTH,
    ESDS_ELEVATION_GAP,
    HOURS_PER_MONTH,
    PUE_OVERHEAD_MULTIPLIER,
    TURNKEY_SYSTEM_CAPEX_MULTIPLIER,
    compute_brokerage_margin,
    evaluate_shortlist,
    is_operational_or_active,
    run_match,
    to_client_view,
)
from backend.exporter import OWNERSHIP_LABELS, InvalidShortlistError
from backend.rate_card import SAMPLE_NOTICE
from backend.schemas import (
    FacilityMatch,
    ProposalPDFRequest,
    SiteScorecard,
    SovereigntyScorecardRequest,
    SovereigntyScorecardResponse,
)
from backend.sovereignty import build_scorecard, infer_sector, infer_target

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
FONT, BOLD = "AtlasSans", "AtlasSans-Bold"

LEGAL_LINE = "Indicative — not legal advice or a binding offer"
INTERNAL_STAMP = "CONFIDENTIAL — ESDS INTERNAL PRESALES ONLY"

INK = colors.HexColor("#0F172A")
MUTED = colors.HexColor("#475569")
HAIRLINE = colors.HexColor("#CBD5E1")
PANEL = colors.HexColor("#F1F5F9")
GOLD = colors.HexColor("#8A6420")
RENT_BLUE = colors.HexColor("#2563A8")
BUILD_GOLD = colors.HexColor("#B7791F")
STAMP_RED = colors.HexColor("#991B1B")
BAND_FILL = {
    "Pass": colors.HexColor("#E0ECF8"),
    "Conditional": colors.HexColor("#FEF3C7"),
    "Gap": colors.HexColor("#FEE2E2"),
}

SECTOR_LABELS = {"general": "General enterprise", "bfsi": "Banking & financial services", "government": "Government"}
TIER_LABELS = {
    "reserved_3yr_plus": "3-year reserved",
    "reserved_2yr": "2-year reserved",
    "reserved_1yr": "1-year reserved",
    "reserved_short": "Short-term reserved",
    "reserved_unspecified": "Reserved, term not stated",
    "rate_card_1yr": "ESDS 1-year rate",
    "rate_card_3yr": "ESDS 3-year rate",
    "rate_card_5yr": "ESDS 5-year rate",
    "on_demand": "On-demand",
}
INTERCONNECT_CONFIRM = "Confirm via RFQ"

MARGIN = 16 * mm
CONTENT_WIDTH = A4[0] - 2 * MARGIN


def _register_fonts() -> None:
    if FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT, str(FONT_DIR / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont(BOLD, str(FONT_DIR / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=BOLD, italic=FONT, boldItalic=BOLD)


def _style(name: str, size: float, bold: bool = False, color: Any = INK, **kw: Any) -> ParagraphStyle:
    return ParagraphStyle(
        name, fontName=BOLD if bold else FONT, fontSize=size, leading=kw.pop("leading", size * 1.35), textColor=color, **kw
    )


TITLE = _style("title", 20, bold=True)
H2 = _style("h2", 11.5, bold=True, spaceBefore=5, spaceAfter=3)
BODY = _style("body", 8.5)
SMALL = _style("small", 7, color=MUTED)
SAMPLE = _style("sample", 7, bold=True, color=STAMP_RED)
CELL = _style("cell", 7.2)
CELL_BOLD = _style("cellb", 7.2, bold=True)
CELL_RIGHT = _style("cellr", 7.2, alignment=TA_RIGHT)
HEAD = _style("head", 7, bold=True, color=MUTED)
HEAD_RIGHT = _style("headr", 7, bold=True, color=MUTED, alignment=TA_RIGHT)
EYEBROW = _style("eyebrow", 8, bold=True, color=GOLD)
STAMP = _style("stamp", 11, bold=True, color=colors.white)


def _plain(text: Any) -> str:
    """Text the embedded font can draw; anything else becomes "?" instead of a black box."""
    glyphs = pdfmetrics.getFont(FONT).face.charToGlyph
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text))
    return "".join(c if ord(c) in glyphs else "?" for c in cleaned)


def _p(text: Any, style: ParagraphStyle = CELL) -> Paragraph:
    """Paragraph from plain text. External text is escaped, so it cannot inject markup."""
    return Paragraph(escape(_plain(text)), style)


def _usd(value: Optional[float]) -> str:
    return "Enterprise Quote" if value is None else f"${value:,.0f}"


def _usd_or_undisclosed(value: Optional[float]) -> str:
    return "Undisclosed" if value is None else f"${value:,.0f}"


def _inr_cr(value: Optional[float], fx: float) -> str:
    return "—" if value is None else f"₹{value * fx / 10_000_000:,.2f} Cr"


def _table(rows: list[list[Any]], widths: list[float], extra: Optional[list[tuple]] = None) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), PANEL),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, HAIRLINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 2.6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                *(extra or []),
            ]
        )
    )
    return table


class _NumberedCanvas(Canvas):
    """Draws the footer once the page count is known."""

    internal = False
    has_samples = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict[str, Any]] = []

    def showPage(self) -> None:  # noqa: N802 - reportlab's name
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setStrokeColor(HAIRLINE)
            self.line(MARGIN, 14 * mm, A4[0] - MARGIN, 14 * mm)
            self.setFillColor(MUTED)
            self.setFont(FONT, 6.5)
            self.drawString(MARGIN, 10.5 * mm, ATTRIBUTION)
            self.drawString(MARGIN, 7.3 * mm, LEGAL_LINE)
            self.drawRightString(A4[0] - MARGIN, 10.5 * mm, f"Page {self._pageNumber} of {total}")
            if self.has_samples:
                self.setFillColor(STAMP_RED)
                self.setFont(BOLD, 6.5)
                self.drawString(MARGIN, 4.1 * mm, SAMPLE_NOTICE)
            if self.internal:
                self.setFillColor(STAMP_RED)
                self.setFont(BOLD, 6.5)
                self.drawRightString(A4[0] - MARGIN, 7.3 * mm, INTERNAL_STAMP)
            super().showPage()
        super().save()


def _canvas(is_internal: bool, with_samples: bool) -> type[_NumberedCanvas]:
    """Stamps every page of a file that shows ESDS margin or made-up prices."""

    class Stamped(_NumberedCanvas):
        internal = is_internal
        has_samples = with_samples

    return Stamped


def _wrap(text: str, width: float, size: float) -> list[str]:
    """At most two lines; the full name is always in the table above the chart."""
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if line and pdfmetrics.stringWidth(trial, FONT, size) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    if len(lines) > 2:
        lines = [lines[0], lines[1] + "…"]
    return lines


def rent_vs_build_chart(bars: list[tuple[str, float, bool]]) -> Drawing:
    """Horizontal bars, one per option, each labelled with its name and total."""
    row, label_w, value_w = 25, 170, 62
    plot = CONTENT_WIDTH - label_w - value_w
    height = row * len(bars) + 6
    drawing = Drawing(CONTENT_WIDTH, height)
    top = max(v for _, v, _ in bars)
    drawing.add(Line(label_w, 2, label_w, height - 2, strokeColor=HAIRLINE, strokeWidth=0.6))
    for i, (name, value, is_build) in enumerate(bars):
        y = height - row * (i + 1)
        lines = _wrap(_plain(name), label_w - 10, 7)
        for j, text in enumerate(lines):
            offset = 9 + (len(lines) - 1) * 4.5 - j * 9
            drawing.add(String(0, y + offset, text, fontName=FONT, fontSize=7, fillColor=INK))
        width = max(1.0, plot * value / top)
        drawing.add(
            Rect(label_w, y + 5, width, 13, fillColor=BUILD_GOLD if is_build else RENT_BLUE, strokeColor=None)
        )
        drawing.add(
            String(label_w + width + 5, y + 8.5, f"${value / 1e6:,.2f}M", fontName=BOLD, fontSize=7.5, fillColor=INK)
        )
    return drawing


def _summary_page(
    req: ProposalPDFRequest,
    client: str,
    today: str,
    sizing: Any,
    matches: list[FacilityMatch],
    in_scope: frozenset[str],
    cards: dict[str, SiteScorecard],
    scorecard: SovereigntyScorecardResponse,
    labels: PartnerLabels,
    split: Any,
) -> list[Any]:
    lead = matches[0]
    card = cards[lead.facility_id]
    if lead.facility_id in in_scope:
        headline = f"Lead option: {labels.full(lead)}"
    else:
        headline = f"No shortlisted site meets every filter in the brief. Closest: {labels.full(lead)}"
    detail = (
        f"Fit score {lead.fit_score:.1f} of 100. Sovereignty for {scorecard.target_residency}: "
        f"{card.overall_band} ({card.overall_score:.1f} of 100). "
        + (
            "The site is operating."
            if is_operational_or_active(lead.model_dump())
            else "The site is not confirmed as operating yet."
        )
    )
    gaps = [g for p in card.pillars for g in p.gaps]
    if gaps:
        detail += " To confirm: " + " ".join(gaps[:3])

    box = Table([[[_p(headline, _style("lead", 11, bold=True)), Spacer(1, 3), _p(detail, BODY)]]], colWidths=[CONTENT_WIDTH])
    box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), PANEL),
                ("LINEBEFORE", (0, 0), (0, -1), 3, BUILD_GOLD),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    bom = [
        [_p("Requirement", HEAD), _p("Specification", HEAD)],
        ["GPU model", sizing.selected_gpu],
        ["GPU count", f"{sizing.gpu_count:,} GPUs in {sizing.node_count_8gpu:,} nodes of 8"],
        ["Memory per GPU", f"{sizing.vram_per_gpu_gb:.0f} GB"],
        ["Cluster power", f"{sizing.cluster_power_mw:.3f} MW, including {PUE_OVERHEAD_MULTIPLIER:.2f}× overhead"],
        ["Contract term", f"{req.contract_months} months"],
        ["Handover target", f"{req.timeline_weeks} weeks from order"],
        ["Commercial model", OWNERSHIP_LABELS[req.ownership_mode]],
        ["Data residency", req.residency_country or "Not specified in the brief"],
        ["Compliance asked for", ", ".join(c.replace("_", " ") for c in req.compliance_required) or "None specified"],
    ]
    bom = [bom[0]] + [[_p(a, CELL_BOLD), _p(b)] for a, b in bom[1:]]
    flow: list[Any] = [
        _p("SWARAJ DISHA", EYEBROW),
        _p("AI infrastructure proposal", TITLE),
        Spacer(1, 4),
        _p(f"Prepared for {client} by ESDS Software Solution, {today}", BODY),
        Spacer(1, 12),
        box,
        Spacer(1, 8),
        _p("What you asked for", H2),
        _table(bom, [CONTENT_WIDTH * 0.3, CONTENT_WIDTH * 0.7]),
    ]
    if split is not None and scorecard.split_plan is not None:
        train, infer = split.training_leg, split.inference_leg
        legs = scorecard.split_plan
        rows = [[_p(h, HEAD) for h in ("Workload", "Site", "Sovereignty")]]
        for role, leg, leg_card in (("Training", train, legs.training), ("Live service", infer, legs.inference)):
            rows.append(
                [_p(role, CELL_BOLD), _p(labels.full(leg)), _p(f"{leg_card.overall_band} ({leg_card.overall_score:.1f})")]
            )
        saving = (
            f" Estimated saving against renting everything locally: about {split.estimated_savings_pct:.0f}%, if 65% of the computing is training."
            if split.estimated_savings_pct is not None
            else ""
        )
        flow.append(
            KeepTogether(
                [
                    Spacer(1, 6),
                    _p("Option: train in one region, serve from another", H2),
                    _p(f"{legs.label}{saving}", BODY),
                    Spacer(1, 4),
                    _table(rows, [CONTENT_WIDTH * 0.17, CONTENT_WIDTH * 0.6, CONTENT_WIDTH * 0.23]),
                ]
            )
        )
    return flow


def _comparison_page(
    matches: list[FacilityMatch],
    in_scope: frozenset[str],
    cards: dict[str, SiteScorecard],
    scorecard: SovereigntyScorecardResponse,
    labels: PartnerLabels,
) -> list[Any]:
    rows = [[_p(h, HEAD) for h in ("#", "Site", "Fit", "Power", "Rate per GPU-hour", "Interconnect")]]
    for m in matches:
        rate = m.pricing.usd_per_gpu_hour
        mw = "Undisclosed" if m.energized_mw is None else f"{m.energized_mw:g} MW"
        cell = [_p(labels.full(m), CELL_BOLD)]
        if m.facility_id not in in_scope:
            cell.append(_p("Outside the brief's filters", SMALL))
        rate_cell = [_p("Enterprise Quote" if rate is None else f"${rate:,.2f}")]
        if rate is not None:
            rate_cell.append(_p(TIER_LABELS.get(m.pricing.commitment_tier or "", "Term on request"), SMALL))
        if m.pricing.is_sample:
            rate_cell.append(_p("SAMPLE PRICE", SAMPLE))
        fabric = m.pricing.interconnect
        rows.append(
            [
                _p(m.rank),
                cell,
                _p(f"{m.fit_score:.1f}"),
                _p(mw),
                rate_cell,
                _p(INTERCONNECT_CONFIRM if fabric == "unverified_confirm_rfq" else fabric),
            ]
        )
    w = CONTENT_WIDTH
    comparison = _table(rows, [w * x for x in (0.05, 0.42, 0.08, 0.13, 0.17, 0.15)])

    ordered = [cards[m.facility_id] for m in matches]
    label_w = w * 0.25
    site_w = (w - label_w) / len(ordered)
    head = [_p("Pillar (weight)", HEAD)]
    for m in matches:
        name = m.site_name if labels.is_named(m) else labels.provider(m)
        head.append(_p(f"{m.rank}. {name}", HEAD))
    grid: list[list[Any]] = [head]
    shading: list[tuple] = []
    for r, pillar in enumerate(ordered[0].pillars, start=1):
        line = [_p(f"{pillar.label} ({pillar.weight_pct}%)", CELL)]
        for c, card in enumerate(ordered, start=1):
            item = card.pillars[r - 1]
            line.append(_p(f"{item.band} {item.score:.0f}"))
            shading.append(("BACKGROUND", (c, r), (c, r), BAND_FILL[item.band]))
        grid.append(line)
    last = len(grid)
    grid.append(
        [_p("Overall", CELL_BOLD)] + [_p(f"{c.overall_band} {c.overall_score:.1f}", CELL_BOLD) for c in ordered]
    )
    shading += [("BACKGROUND", (c, last), (c, last), BAND_FILL[card.overall_band]) for c, card in enumerate(ordered, 1)]

    method = (
        f"Scored for {scorecard.target_residency}, {SECTOR_LABELS[scorecard.sector].lower()}. "
        "Pass is 80 or more, Conditional 55 to 79, Gap below 55. A site outside the target country, or not yet "
        "operating, cannot be an overall Pass. Compliance claims are as listed publicly; certificates are still to be checked."
    )
    if scorecard.include_esds_wrapper:
        method += " Scores include ESDS-managed control plane and INR billing."

    half = (len(scorecard.rfq_checklist) + 1) // 2
    questions = [_p(f"☐ {q}", CELL) for q in scorecard.rfq_checklist]
    columns = Table([[questions[:half], questions[half:]]], colWidths=[w / 2, w / 2])
    columns.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))

    flow: list[Any] = [
        _p("Shortlist comparison", H2),
        comparison,
        Spacer(1, 3),
        _p(
            f"Fit is out of 100. An ESDS site is listed first when it scores within {ESDS_ELEVATION_GAP:g} points of the best score.",
            SMALL,
        ),
        Spacer(1, 4),
        _p("Sovereignty scorecard", H2),
        _table(grid, [label_w] + [site_w] * len(ordered), shading),
        Spacer(1, 3),
        _p(method, SMALL),
    ]
    if scorecard.citations:
        flow += [Spacer(1, 4), _p("Rules considered", H2)]
        for c in scorecard.citations:
            flow.append(_p(f"{c.title}. {c.claim} Checked {c.date_checked}: {c.source_url}", SMALL))
        if any(c.approver is None for c in scorecard.citations):
            flow.append(_p("This regulatory wording is awaiting approval by ESDS.", SMALL))
    flow += [Spacer(1, 4), _p("To confirm with suppliers before signing", H2), columns]
    return flow


def _cost_page(
    req: ProposalPDFRequest, sizing: Any, matches: list[FacilityMatch], labels: PartnerLabels, fx: float
) -> list[Any]:
    months = req.contract_months
    rows = [
        [
            _p("Option", HEAD),
            _p("Rate basis", HEAD),
            _p(f"{months}-month total (USD)", HEAD_RIGHT),
            _p("Total (INR)", HEAD_RIGHT),
        ]
    ]
    bars: list[tuple[str, float, bool]] = []
    unpriced = 0
    has_samples = any(m.pricing.is_sample for m in matches)
    for m in matches:
        total = m.tco.total_rental_usd
        name = f"Rent: {labels.full(m)}"
        rate = m.pricing.usd_per_gpu_hour
        basis = "On request"
        if rate is not None:
            tier = TIER_LABELS.get(m.pricing.commitment_tier or "", "Term on request")
            basis = f"${rate:,.2f}/GPU-hour, {tier if tier.startswith('ESDS') else tier.lower()}"
            if m.pricing.price_source == "esds_client_rate":
                basis += ", ESDS client rate"
        basis_cell = [_p(basis)]
        # A rate-card price was set in rupees, so it converts back at the rate it came from
        row_fx = fx
        if m.pricing.price_source == "esds_rate_card":
            row_fx = get_fx_rate()
            basis_cell.append(_p(f"₹{m.pricing.inr_per_gpu_hour:,.2f} on the rate card", SMALL))
        if m.pricing.is_sample:
            basis_cell.append(_p("SAMPLE PRICE", SAMPLE))
            name = f"SAMPLE {name}"
        rows.append([_p(name), basis_cell, _p(_usd(total), CELL_RIGHT), _p(_inr_cr(total, row_fx), CELL_RIGHT)])
        if total is None:
            unpriced += 1
        else:
            bars.append((name, total, False))
    build = matches[0].tco
    rows.append(
        [
            _p("Build and own", CELL_BOLD),
            _p(
                f"Equipment {_usd_or_undisclosed(build.turnkey_capex_usd)}; colocation "
                f"{_usd_or_undisclosed(build.turnkey_colocation_opex_usd)}"
            ),
            _p(_usd_or_undisclosed(build.turnkey_total_usd), CELL_RIGHT),
            _p(_inr_cr(build.turnkey_total_usd, fx), CELL_RIGHT),
        ]
    )
    if build.turnkey_total_usd is not None:
        bars.append(("Build and own", build.turnkey_total_usd, True))

    w = CONTENT_WIDTH
    flow: list[Any] = [
        _p(f"Rent or build: {months}-month cost", H2),
        _table(rows, [w * x for x in (0.4, 0.28, 0.17, 0.15)]),
        Spacer(1, 10),
    ]
    if len(bars) > 1:
        flow += [_p("Total cost by option, USD millions", H2), rent_vs_build_chart(bars)]
    if unpriced:
        sites = "1 site has" if unpriced == 1 else f"{unpriced} sites have"
        note = f"{sites} no published price and need{'s' if unpriced == 1 else ''} a quote."
        if len(bars) > 1:
            note += " They are left out of the chart." if unpriced > 1 else " It is left out of the chart."
        else:
            note += " A cost chart can be drawn once quotes arrive."
        flow.append(_p(note, SMALL))
    assumptions = [
        f"{HOURS_PER_MONTH} hours of use per month for {sizing.gpu_count:,} GPUs over {months} months.",
        f"Rental totals add {req.storage_network_uplift_pct:g}% for storage and network and {req.managed_aiops_pct:g}% for ESDS managed operations.",
        f"Cluster power is chip power × {PUE_OVERHEAD_MULTIPLIER:.2f} for host and cooling overhead.",
        f"Equipment cost is the estimated chip price × {TURNKEY_SYSTEM_CAPEX_MULTIPLIER:.2f} for servers, network and installation.",
        f"Colocation is ${COLO_USD_PER_KW_MONTH:.0f} per kW per month. Staff, tax and resale value are not included.",
        f"₹{fx:g} per USD. This is a planning assumption, not a forward rate.",
        "Published prices are market list prices with outliers removed. They are not binding quotes.",
    ]
    if any(m.pricing.price_source == "esds_rate_card" for m in matches):
        assumptions.append(f"ESDS prices are set in rupees, before GST, and converted at ₹{get_fx_rate():g} per USD.")
    if has_samples:
        flow.append(_p(SAMPLE_NOTICE, SAMPLE))
    flow += [Spacer(1, 8), _p("Assumptions", H2)] + [_p(f"• {a}", BODY) for a in assumptions]
    return flow


def _margin_page(req: ProposalPDFRequest) -> list[Any]:
    scenario = req.brokerage_scenario
    assert scenario is not None
    r = compute_brokerage_margin(scenario)
    fx = scenario.fx_usd_to_inr
    stamp = Table([[_p(INTERNAL_STAMP, STAMP)]], colWidths=[CONTENT_WIDTH])
    stamp.setStyle(
        TableStyle([("BACKGROUND", (0, 0), (-1, -1), STAMP_RED), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)])
    )
    rows = [[_p("Item", HEAD), _p("USD", HEAD_RIGHT), _p("INR", HEAD_RIGHT)]]
    for label, value in (
        ("Partner wholesale cost", r.wholesale_total_usd),
        ("SWARAJ Portable Cloud", r.swaraj_cloud_usd),
        ("SWARAJ Bodhi AIOps", r.swaraj_bodhi_usd),
        ("24×7 managed security", r.managed_security_usd),
        ("INR FX hedge buffer", r.fx_hedge_usd),
        ("Wholesale spread", r.spread_usd),
        ("Total ESDS margin", r.total_uplift_usd),
        ("Client contract value", r.client_total_usd),
    ):
        rows.append([_p(label), _p(f"${value:,.2f}", CELL_RIGHT), _p(_inr_cr(value, fx), CELL_RIGHT)])
    w = CONTENT_WIDTH
    return [
        stamp,
        Spacer(1, 8),
        _p("ESDS brokerage margin", H2),
        _p(
            f"{scenario.gpu_count:,}× {scenario.gpu_label}, {scenario.contract_months} months, partner rate "
            f"${scenario.wholesale_usd_hr:,.4f}/GPU-hour, ₹{fx:g} per USD.",
            BODY,
        ),
        Spacer(1, 6),
        _table(rows, [w * 0.5, w * 0.27, w * 0.23]),
        Spacer(1, 8),
        _p(f"Gross margin: {r.gross_margin_pct:.2f}% of client revenue. Markup on wholesale: {r.total_markup_pct:.2f}%.", BODY),
        _p(f"Effective client rate: ${r.effective_client_usd_hr:,.4f} per GPU-hour.", BODY),
    ]


def generate_proposal_pdf(req: ProposalPDFRequest) -> bytes:
    """Build the proposal and return raw PDF bytes."""
    if req.include_internal_margin and req.brokerage_scenario is None:
        raise InvalidShortlistError("The internal margin page needs a brokerage scenario.")
    _register_fonts()
    spec = req.to_brief()
    evaluation = evaluate_shortlist(spec, req.facility_ids)
    if evaluation.unavailable_ids:
        raise InvalidShortlistError(
            "These facilities cannot be exported (unknown or captive intel): "
            + ", ".join(evaluation.unavailable_ids)
        )
    sizing = evaluation.sizing
    matches = [to_client_view(m, sizing, spec, req.brokerage_scenario) for m in evaluation.matches]
    split = run_match(spec).split_plan
    legs = [split.training_leg, split.inference_leg] if split else []

    scorecard = build_scorecard(
        SovereigntyScorecardRequest(
            facility_ids=[m.facility_id for m in matches],
            target_residency=req.target_residency or infer_target(spec),
            sector=req.sector or infer_sector(req.compliance_required),
            include_esds_wrapper=req.include_esds_wrapper,
            split_training_facility_id=legs[0].facility_id if legs else None,
            split_inference_facility_id=legs[1].facility_id if legs else None,
        )
    )
    cards = {s.facility_id: s for s in scorecard.sites}
    labels = PartnerLabels([*matches, *legs], reveal=req.reveal_partner_names)
    client = req.anonymized_code or ("a confidential client" if req.is_confidential else req.client_name)
    today = datetime.now(IST).strftime("%d %B %Y")
    fx = req.brokerage_scenario.fx_usd_to_inr if req.brokerage_scenario else get_fx_rate()

    flow = _summary_page(
        req, client, today, sizing, matches, evaluation.in_scope_ids, cards, scorecard, labels, split
    )
    flow += [PageBreak(), *_comparison_page(matches, evaluation.in_scope_ids, cards, scorecard, labels)]
    flow += [PageBreak(), *_cost_page(req, sizing, matches, labels, fx)]
    if req.include_internal_margin:
        flow += [PageBreak(), *_margin_page(req)]

    internal = req.include_internal_margin
    buf = io.BytesIO()
    SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=MARGIN - 6,  # reportlab adds 6 pt inside each edge
        rightMargin=MARGIN - 6,
        topMargin=13 * mm,
        bottomMargin=17 * mm,
        title="SWARAJ DISHA proposal" + (" (ESDS INTERNAL)" if req.include_internal_margin else ""),
        author="ESDS Software Solution",
        subject="AI infrastructure proposal",
        creator="SWARAJ DISHA",
    ).build(flow, canvasmaker=_canvas(internal, any(m.pricing.is_sample for m in matches)))
    return buf.getvalue()
