"""Styled 3-sheet Commercial BoQ Excel (.xlsx) generator using openpyxl."""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.client_labels import PartnerLabels
from backend.config import ATTRIBUTION, IST, get_fx_rate
from backend.engine import (
    HOURS_PER_MONTH,
    ShortlistEvaluation,
    count_flagged_offerings,
    evaluate_shortlist,
    to_client_view,
)
from backend.rate_card import SAMPLE_NOTICE
from backend.schemas import BOQExportRequest, FacilityMatch, PricingOption

# Onyx & Champagne palette matching the frontend
HEADER_FILL = PatternFill(start_color="1C1917", end_color="1C1917", fill_type="solid")
ACCENT_FILL = PatternFill(start_color="D6B472", end_color="D6B472", fill_type="solid")
SUBHEADER_FILL = PatternFill(start_color="292524", end_color="292524", fill_type="solid")
ZEBRA_FILL = PatternFill(start_color="F7F4EE", end_color="F7F4EE", fill_type="solid")
WHITE_FILL = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")

HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="F5F2EB")
ACCENT_FONT = Font(name="Calibri", size=12, bold=True, color="1C1917")
TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="D6B472")
BODY_FONT = Font(name="Calibri", size=10, color="1C1917")
MUTED_FONT = Font(name="Calibri", size=9, italic=True, color="57534E")

THIN_BORDER = Border(
    left=Side(style="thin", color="D6D3D1"),
    right=Side(style="thin", color="D6D3D1"),
    top=Side(style="thin", color="D6D3D1"),
    bottom=Side(style="thin", color="D6D3D1"),
)


OWNERSHIP_LABELS = {
    "rent_cloud": "Rent (GPU cloud)",
    "build_own": "Build and own (OEM + colocation)",
    "either": "Rent or build",
}
PRICING_STATUS_LABELS = {
    "verified_clean": "Verified Clean",
    "esds_client_rate": "ESDS Client Rate",
    "esds_rate_card": "ESDS Rate Card",
    "enterprise_quote": "Enterprise Quote",
}
SAMPLE_STATUS = "SAMPLE — not an ESDS price"
SAMPLE_FONT = Font(name="Calibri", size=11, bold=True, color="991B1B")


class InvalidShortlistError(ValueError):
    """Raised when a BoQ asks for facilities that do not exist or are captive intel."""


def _put(ws: Any, row: int, column: int, value: Any) -> Any:
    """Write a value that is never a formula.

    openpyxl turns any string starting with "=" into a live formula. Provider, site and
    client names come from outside ESDS, so every string goes in as plain text here.
    """
    if not isinstance(value, str):
        return ws.cell(row=row, column=column, value=value)
    text = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell = ws.cell(row=row, column=column, value=text)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        cell.data_type = "s"
        cell.quotePrefix = True
    return cell


def _put_formula(ws: Any, row: int, column: int, formula: str) -> Any:
    """Write one of this module's own formulas. Never pass external text here."""
    return ws.cell(row=row, column=column, value=formula)


def _auto_fit_columns(ws: Any, min_w: int = 12, max_w: int = 46) -> None:
    for col_idx in range(1, ws.max_column + 1):
        letter = get_column_letter(col_idx)
        max_len = min_w
        for row in ws.iter_rows(min_col=col_idx, max_col=col_idx):
            val = row[0].value
            if val is not None:
                max_len = max(max_len, min(max_w, len(str(val)) + 3))
        ws.column_dimensions[letter].width = max_len


def _write_banner(ws: Any, title: str, subtitle: str, num_cols: int) -> int:
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=num_cols)
    c1 = _put(ws, 1, 1, title)
    c1.fill = HEADER_FILL
    c1.font = TITLE_FONT
    c1.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 28

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=num_cols)
    c2 = _put(ws, 2, 1, subtitle)
    c2.fill = ACCENT_FILL
    c2.font = ACCENT_FONT
    c2.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 20
    return 4


def _write_footer(ws: Any, row: int, num_cols: int, fx: float) -> None:
    """Attribution and the INR planning rate, required on every sheet."""
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=num_cols)
    cell = _put(
        ws, row, 1, f"{ATTRIBUTION}  |  ₹{fx:g} per USD is a planning assumption, not a forward rate."
    )
    cell.font = MUTED_FONT


def _style_table_header(ws: Any, row_idx: int, headers: list[str]) -> None:
    for col_idx, text in enumerate(headers, start=1):
        cell = _put(ws, row_idx, col_idx, text)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.border = THIN_BORDER
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[row_idx].height = 26
    ws.freeze_panes = f"A{row_idx + 1}"


def generate_boq_workbook(req: BOQExportRequest) -> bytes:
    """Build styled 3-sheet .xlsx Commercial BoQ and return raw bytes.

    Scores, order and prices come from the engine, exactly as the match results show them.
    Sheets 1-3 are always client-safe; partner wholesale rates appear only on Sheet 4.
    """
    spec = req.to_brief()
    evaluation: ShortlistEvaluation = evaluate_shortlist(spec, req.facility_ids)
    if evaluation.unavailable_ids:
        raise InvalidShortlistError(
            "These facilities cannot be exported (unknown or captive intel): "
            + ", ".join(evaluation.unavailable_ids)
        )
    sizing = evaluation.sizing
    enriched: list[FacilityMatch] = [
        to_client_view(m, sizing, spec, req.brokerage_scenario) for m in evaluation.matches
    ]
    # A workbook that carries the margin sheet is an internal file, so it names partners
    internal_file = req.brokerage_scenario is not None and req.include_internal_sheet
    labels = PartnerLabels(enriched, reveal=req.reveal_partner_names or internal_file)
    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    fx = req.brokerage_scenario.fx_usd_to_inr if req.brokerage_scenario else get_fx_rate()
    client_label = req.anonymized_code or ("CONFIDENTIAL CLIENT" if req.is_confidential else req.client_name)

    wb = Workbook()

    # ── Sheet 1: Executive Shortlist ──
    ws1 = wb.active
    ws1.title = "Executive Shortlist"
    s1_headers = [
        "Rank",
        "Facility ID",
        "Provider",
        "Site Name",
        "Supply Bucket",
        "Country",
        "Coord Precision",
        "Energized MW",
        "Peak Planned MW",
        "HW (30%)",
        "Ready (25%)",
        "TCO (20%)",
        "Comp (15%)",
        "Trust (10%)",
        "Fit Score",
        "Key Risks / RFQ Notes",
    ]
    r_idx = _write_banner(
        ws1,
        "SWARAJ DISHA — EXECUTIVE SHORTLIST",
        f"Client: {client_label}  |  Cluster: {sizing.gpu_count}× {sizing.selected_gpu} ({sizing.cluster_power_mw:.3f} MW)  |  Generated: {today_str}",
        len(s1_headers),
    )
    _style_table_header(ws1, r_idx, s1_headers)
    for rank, m in enumerate(enriched, start=1):
        row_vals = [
            m.rank,
            labels.facility_id(m),
            labels.provider(m),
            labels.site(m),
            m.supply_bucket,
            m.country,
            m.coord_precision,
            m.energized_mw if m.energized_mw is not None else "Undisclosed",
            m.peak_planned_mw if m.peak_planned_mw is not None else "Undisclosed",
            m.sub_scores.hardware,
            m.sub_scores.readiness,
            m.sub_scores.tco,
            m.sub_scores.compliance,
            m.sub_scores.trust,
            m.fit_score,
            labels.clean(" | ".join(m.risks), m) if m.risks else "None flagged",
        ]
        fill = ZEBRA_FILL if rank % 2 == 0 else WHITE_FILL
        cur_row = r_idx + rank
        for c_idx, val in enumerate(row_vals, start=1):
            cell = _put(ws1, cur_row, c_idx, val)
            cell.font = BODY_FONT
            cell.fill = fill
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=(c_idx in (4, 16)))
    _write_footer(ws1, r_idx + len(enriched) + 2, len(s1_headers), fx)
    _auto_fit_columns(ws1)

    # ── Sheet 2: 3-Year Rent vs Build TCO ──
    ws2 = wb.create_sheet("3-Year Rent vs Build TCO")
    s2_headers = [
        "Provider / Site",
        "Pricing Status",
        "Commitment Tier",
        "Rate ($/GPU-hr)",
        "12-Mo Rental ($)",
        "24-Mo Rental ($)",
        "36-Mo Rental ($)",
        "Turnkey CapEx ($)",
        f"{req.contract_months}-Mo Colo OpEx ($)",
        "Turnkey Total ($)",
        "Payback Month",
        "Monthly Cost-of-Delay ($)",
    ]
    # The columns above stop at 36 months, so another term gets its own total
    has_term_column = req.contract_months not in (12, 24, 36)
    if has_term_column:
        s2_headers.append(f"{req.contract_months}-Mo Rental ($)")
    r2 = _write_banner(
        ws2,
        "SWARAJ DISHA — 3-YEAR RENT VS. TURNKEY PRIVATE BUILD TCO",
        f"Assumptions: 730 hrs/mo  |  +{req.storage_network_uplift_pct:.0f}% Storage/Net  |  +{req.managed_aiops_pct:.0f}% ESDS AIOps  |  Clean offerings only ({count_flagged_offerings()} outliers excluded)",
        len(s2_headers),
    )
    _style_table_header(ws2, r2, s2_headers)
    for i, m in enumerate(enriched, start=1):
        p: PricingOption = m.pricing
        t = m.tco
        vals = [
            f"{labels.provider(m)} — {labels.site(m)}",
            SAMPLE_STATUS if p.is_sample else PRICING_STATUS_LABELS.get(p.pricing_status, "Enterprise Quote"),
            p.commitment_tier or "RFQ",
            p.usd_per_gpu_hour if p.usd_per_gpu_hour is not None else "Enterprise Quote",
            t.rental_12m_usd if t.rental_12m_usd is not None else "Enterprise Quote",
            t.rental_24m_usd if t.rental_24m_usd is not None else "Enterprise Quote",
            t.rental_36m_usd if t.rental_36m_usd is not None else "Enterprise Quote",
            t.turnkey_capex_usd if t.turnkey_capex_usd is not None else "Undisclosed",
            t.turnkey_colocation_opex_usd if t.turnkey_colocation_opex_usd is not None else "Undisclosed",
            t.turnkey_total_usd if t.turnkey_total_usd is not None else "Undisclosed",
            t.payback_month if t.payback_month is not None else "N/A",
            t.cost_of_delay_monthly_usd,
        ]
        if has_term_column:
            vals.append(t.total_rental_usd if t.total_rental_usd is not None else "Enterprise Quote")
        fill = ZEBRA_FILL if i % 2 == 0 else WHITE_FILL
        cur_row = r2 + i
        for c_idx, val in enumerate(vals, start=1):
            cell = _put(ws2, cur_row, c_idx, val)
            cell.font = BODY_FONT
            cell.fill = fill
            cell.border = THIN_BORDER
            if c_idx == 4 and isinstance(val, (int, float)):
                cell.number_format = "$#,##0.00"
            elif c_idx in (5, 6, 7, 8, 9, 10, 12, 13) and isinstance(val, (int, float)):
                cell.number_format = "$#,##0"

    end2 = r2 + len(enriched) + 2
    if any(m.pricing.is_sample for m in enriched):
        ws2.merge_cells(start_row=end2, start_column=1, end_row=end2, end_column=len(s2_headers))
        _put(ws2, end2, 1, SAMPLE_NOTICE).font = SAMPLE_FONT
        end2 += 1
    _write_footer(ws2, end2, len(s2_headers), fx)
    _auto_fit_columns(ws2)

    # ── Sheet 3: Blind RFQ Spec Sheet ──
    ws3 = wb.create_sheet("Blind RFQ Spec Sheet")
    s3_headers = ["Section", "Parameter / Checklist Item", "Required Value / Verification Note"]
    r3 = _write_banner(
        ws3,
        "SWARAJ DISHA — ANONYMIZED BLIND RFQ SPECIFICATION",
        f"Reference Code: {req.anonymized_code or 'ESDS-BLIND-DRAFT'}  |  Client Identity Protected via ESDS Gateway",
        len(s3_headers),
    )
    _style_table_header(ws3, r3, s3_headers)
    spec_rows = [
        ("Identity", "Client Reference Code", req.anonymized_code or "ESDS-BLIND-DRAFT"),
        ("Identity", "Confidentiality Mode", "BLIND — End-client name withheld" if req.is_confidential else req.client_name),
        ("Hardware BoM", "Target GPU SKU", f"{sizing.selected_gpu} (physics: {sizing.physics_chip_name})"),
        ("Hardware BoM", "GPU Count", f"{sizing.gpu_count:,} GPUs ({sizing.node_count_8gpu} × 8-GPU nodes)"),
        ("Hardware BoM", "Minimum VRAM / GPU", f"{sizing.vram_per_gpu_gb:.0f} GB HBM"),
        ("Power Envelope", "Estimated Cluster Power (MW)", f"{sizing.cluster_power_mw:.4f} MW (incl. 1.45× PUE & host overhead)"),
        ("Commercial", "Contract Term", f"{req.contract_months} months ({req.contract_months * 730:,} hrs)"),
        ("Commercial", "Target Handover Timeline", f"{req.timeline_weeks} weeks from PO"),
        ("Compliance", "Required Jurisdictions / Tags", ", ".join(req.compliance_required) if req.compliance_required else "Confirm per target country"),
        ("Compliance", "Data Residency", spec.residency_country or "Not specified"),
        ("Commercial", "Ownership Mode", OWNERSHIP_LABELS[spec.ownership_mode]),
        ("Mandatory Check", "Interconnect Fabric Verification", "CONFIRM VIA RFQ: InfiniBand NDR/XDR, Spectrum-X RoCEv2, or NVLink domain size (public pricing unverified for 1,012 rows)."),
        ("Mandatory Check", "NCCL Goodput & Thermal SLA", "Require ≥ 24-hr pilot burn-in with NCCL bus bandwidth (GB/s), tokens/sec, and zero thermal throttling."),
        ("Mandatory Check", "Spare Node Ratio & Uptime SLA", "Quote guaranteed spare node % (e.g. 5%+) and contractual uptime SLA (99.9%+)."),
        ("Mandatory Check", "Power & Cooling Disclosure", "Confirm dedicated energized MW, liquid-cooling readiness (DLC), and expansion timeline."),
    ]
    for i, vals in enumerate(spec_rows, start=1):
        fill = ZEBRA_FILL if i % 2 == 0 else WHITE_FILL
        for c_idx, val in enumerate(vals, start=1):
            cell = _put(ws3, r3 + i, c_idx, val)
            cell.font = BODY_FONT
            cell.fill = fill
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=(c_idx == 3))
    _write_footer(ws3, r3 + len(spec_rows) + 2, len(s3_headers), fx)
    _auto_fit_columns(ws3, min_w=18, max_w=72)

    # ── Optional Sheet 4: ESDS Brokerage Margin (INTERNAL ONLY — omitted for client files) ──
    if internal_file:
        scen = req.brokerage_scenario
        ws4 = wb.create_sheet("ESDS Brokerage Margin")
        s4_cols = 5
        warn_fill = PatternFill(start_color="991B1B", end_color="991B1B", fill_type="solid")
        warn_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")

        ws4.merge_cells(start_row=1, start_column=1, end_row=1, end_column=s4_cols)
        c1 = ws4.cell(row=1, column=1, value="INTERNAL — ESDS PRESALES ONLY · DO NOT SHARE WITH CLIENT")
        c1.fill = warn_fill
        c1.font = warn_font
        c1.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws4.row_dimensions[1].height = 26

        ws4.merge_cells(start_row=2, start_column=1, end_row=2, end_column=s4_cols)
        c2 = _put(
            ws4,
            2,
            1,
            f"SWARAJ DISHA — ESDS Brokerage Margin  |  {scen.gpu_count}× {scen.gpu_label}  |  {scen.contract_months} Months  |  Generated: {today_str}",
        )
        c2.fill = ACCENT_FILL
        c2.font = ACCENT_FONT
        c2.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws4.row_dimensions[2].height = 20

        # Assumptions block (rows 4–9) with live formula cells
        _style_table_header(ws4, 4, ["Commercial Parameter", "Value", "Units", "Formula / Source", "Notes"])
        params = [
            ("GPU Count", scen.gpu_count, "GPUs", "Input", "Target cluster size"),
            ("Contract Term", scen.contract_months, "Months", "Input", f"{HOURS_PER_MONTH} hrs/mo basis"),
            ("Total GPU-Hours", "=B5*B6*730", "GPU-hrs", "=B5*B6*730", "Billable cluster hours"),
            ("Partner Wholesale Rate", scen.wholesale_usd_hr, "USD/GPU-hr", "Input / Quote", "Verified clean or RFQ quote"),
            ("FX Rate (USD → INR)", scen.fx_usd_to_inr, "INR/USD", "Input / Env", "Planning assumption"),
            ("Total Partner Wholesale Cost", "=B7*B8", "USD", "=B7*B8", "Pass-through baseline cost"),
        ]
        for idx, (label, val, unit, src, note) in enumerate(params, start=5):
            fill = ZEBRA_FILL if idx % 2 == 0 else WHITE_FILL
            for c_idx, v in enumerate((label, val, unit, src, note), start=1):
                # Column 2 holds the live values; column 4 only describes the formula.
                is_formula = c_idx == 2 and isinstance(v, str)
                cell = _put_formula(ws4, idx, c_idx, v) if is_formula else _put(ws4, idx, c_idx, v)
                cell.font = Font(name="Calibri", size=10, bold=(idx == 10 and c_idx in (1, 2)), color="1C1917")
                cell.fill = fill
                cell.border = THIN_BORDER
            if idx == 7:
                ws4.cell(row=idx, column=2).number_format = "#,##0"
            elif idx == 8:
                ws4.cell(row=idx, column=2).number_format = "$#,##0.0000"
            elif idx == 9:
                ws4.cell(row=idx, column=2).number_format = "₹#,##0.00"
            elif idx == 10:
                ws4.cell(row=idx, column=2).number_format = "$#,##0.00"

        # Line-item uplift breakdown (rows 12–17)
        line_hdr_row = 12
        _style_table_header(ws4, line_hdr_row, ["ESDS Value-Add Line Item", "Enabled", "% of Wholesale", "Amount (USD)", "Amount (INR Cr)"])
        lines = [
            ("SWARAJ Portable Cloud", scen.include_swaraj_portable_cloud, scen.swaraj_portable_cloud_pct / 100.0),
            ("SWARAJ Bodhi AIOps", scen.include_swaraj_bodhi_aiops, scen.swaraj_bodhi_aiops_pct / 100.0),
            ("24×7 Managed Security (Hansa / Nandi / Garuda)", scen.include_managed_security, scen.managed_security_pct / 100.0),
            ("INR FX Hedge Buffer", scen.include_fx_hedge_buffer, scen.fx_hedge_buffer_pct / 100.0),
            ("Wholesale Brokerage Spread", True, scen.wholesale_spread_pct / 100.0),
        ]
        for offset, (label, enabled, pct_dec) in enumerate(lines, start=1):
            r = line_hdr_row + offset
            fill = ZEBRA_FILL if offset % 2 == 0 else WHITE_FILL
            ws4.cell(row=r, column=1, value=label)
            ws4.cell(row=r, column=2, value="YES" if enabled else "NO")
            ws4.cell(row=r, column=3, value=pct_dec if enabled else 0.0).number_format = "0.0%"
            _put_formula(ws4, r, 4, f'=IF(B{r}="YES",$B$10*C{r},0)').number_format = "$#,##0.00"
            _put_formula(ws4, r, 5, f"=D{r}*$B$9/10000000").number_format = '"₹"#,##0.00'
            for c_idx in range(1, 6):
                c = ws4.cell(row=r, column=c_idx)
                c.font = BODY_FONT
                c.fill = fill
                c.border = THIN_BORDER

        # Totals block with live Excel formulas
        tot_start = line_hdr_row + len(lines) + 2
        _style_table_header(ws4, tot_start, ["Executive Margin Summary", "Amount / Rate", "INR Equivalent", "Formula Basis", "Notes"])
        # Ensure exact dynamic row refs match tot_start + 1..6
        r_wh = tot_start + 1
        r_up = tot_start + 2
        r_cl = tot_start + 3
        summaries = [
            ("Partner Wholesale Cost", "=$B$10", "=$B$10*$B$9/10000000", "=$B$10", "$#,##0.00", '"₹"#,##0.00 "Cr"', "Vendor payout"),
            ("Total ESDS Margin / Uplift", "=SUM(D13:D17)", "=SUM(E13:E17)", "=SUM(D13:D17)", "$#,##0.00", '"₹"#,##0.00 "Cr"', "SWARAJ + Spread"),
            ("Total Client Contract Value", f"=B{r_wh}+B{r_up}", f"=C{r_wh}+C{r_up}", "=Wholesale+Uplift", "$#,##0.00", '"₹"#,##0.00 "Cr"', "Billed to client"),
            ("Effective Client Rate ($/GPU-hr)", f"=B{r_cl}/B7", f"=B{r_cl + 1}*$B$9", "=ClientTotal/Hours", "$#,##0.0000", '"₹"#,##0.00"/hr"', "Blended hourly rate"),
            ("Total Markup over Wholesale (%)", f"=B{r_up}/B{r_wh}", "", "=Uplift/Wholesale", "0.00%", "@", "Cost-based markup"),
            ("ESDS Gross Margin (% of Revenue)", f"=B{r_up}/B{r_cl}", "", "=Uplift/ClientTotal", "0.00%", "@", "True gross margin %"),
        ]
        for offset, (lbl, v_b, v_c, f_lbl, fmt_b, fmt_c, note) in enumerate(summaries, start=1):
            r = tot_start + offset
            is_key = offset in (2, 3, 6)
            fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid") if offset == 6 else (ZEBRA_FILL if offset % 2 == 0 else WHITE_FILL)
            ws4.cell(row=r, column=1, value=lbl)
            _put_formula(ws4, r, 2, v_b).number_format = fmt_b
            _put_formula(ws4, r, 3, v_c).number_format = fmt_c
            _put(ws4, r, 4, f_lbl)
            ws4.cell(row=r, column=5, value=note)
            for c_idx in range(1, 6):
                c = ws4.cell(row=r, column=c_idx)
                c.font = Font(name="Calibri", size=10, bold=(is_key and c_idx in (1, 2, 3)), color="1C1917")
                c.fill = fill
                c.border = THIN_BORDER

        # Optional multi-vendor comparison items
        if req.brokerage_items:
            mv_row = tot_start + len(summaries) + 2
            _style_table_header(
                ws4,
                mv_row,
                ["Partner / Vendor", "Wholesale ($/hr)", "Wholesale Total ($)", "Client Total ($)", "Gross Margin %"],
            )
            for idx, item in enumerate(req.brokerage_items, start=1):
                r = mv_row + idx
                _put(ws4, r, 1, item.provider_name or item.site_name or "Vendor")
                wh_hr = item.wholesale_usd_hr
                ws4.cell(row=r, column=2, value=wh_hr if wh_hr is not None else "N/A").number_format = "$#,##0.00"
                ws4.cell(row=r, column=3, value=f"=B{r}*$B$7" if wh_hr is not None else "N/A").number_format = "$#,##0"
                ws4.cell(row=r, column=4, value=f"=C{r}*(1+SUM($C$13:$C$17))" if wh_hr is not None else "N/A").number_format = "$#,##0"
                ws4.cell(row=r, column=5, value=f"=(D{r}-C{r})/D{r}" if wh_hr is not None else "N/A").number_format = "0.00%"
                for c_idx in range(1, 6):
                    ws4.cell(row=r, column=c_idx).border = THIN_BORDER
                    ws4.cell(row=r, column=c_idx).font = BODY_FONT

        _write_footer(ws4, ws4.max_row + 2, s4_cols, fx)
        _auto_fit_columns(ws4, min_w=16, max_w=46)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
