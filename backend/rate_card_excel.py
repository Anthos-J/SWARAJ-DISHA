"""The rate card as an Excel file: download it, fill in prices, upload it again."""

from __future__ import annotations

import io
import math
import zipfile
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment
from openpyxl.worksheet.datavalidation import DataValidation
from pydantic import ValidationError

from backend.config import get_fx_rate
from backend.db import get_atlas_conn
from backend.engine import CHIP_PHYSICS_ALIASES, normalize_gpu_label
from backend.exporter import (
    BODY_FONT,
    THIN_BORDER,
    _auto_fit_columns,
    _put,
    _style_table_header,
    _write_banner,
    _write_footer,
)
from backend.rate_card import SAMPLE_NOTICE, GpuRate, RateCard, ServiceRate

MAX_FILE_BYTES = 1_000_000
MAX_UNZIPPED_BYTES = 20_000_000
MAX_ROWS = 500
MAX_PROBLEMS = 20

DETAILS, GPUS, SERVICES = "Card details", "GPU prices", "Services"
DETAIL_HEADERS = ["Detail", "Value", "How to fill it in"]
GPU_HEADERS = ["GPU model", "1 year (₹ per GPU-hour)", "3 years (₹ per GPU-hour)", "5 years (₹ per GPU-hour)"]
SERVICE_HEADERS = ["Category", "Service", "Unit", "Billing", "1 year (₹ per unit)", "3 years (₹ per unit)", "5 years (₹ per unit)"]
BILLING = {"monthly": "Monthly", "one_time": "One-time"}
PRICE_FIELDS = ("inr_1yr", "inr_3yr", "inr_5yr")
FOOTER_START = "Data: "
SPARE_ROWS = 30


class RateCardFileError(ValueError):
    """The upload is not a readable rate card. The message is safe to show."""


def build_workbook(card: RateCard) -> bytes:
    """The active card in the layout that upload expects, so it doubles as the template."""
    wb = Workbook()
    fx = get_fx_rate()
    notice = SAMPLE_NOTICE if card.is_sample else "Prices in rupees, before GST"

    def sheet(ws: Any, title: str, headers: list[str], rows: list[list[Any]], spare: int) -> int:
        start = _write_banner(ws, title, notice, len(headers))
        _style_table_header(ws, start, headers)
        for r, values in enumerate(rows + [[None] * len(headers)] * spare, start=start + 1):
            for c, value in enumerate(values, start=1):
                cell = _put(ws, r, c, value)
                cell.font = BODY_FONT
                cell.border = THIN_BORDER
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                if "₹" in headers[c - 1]:
                    cell.number_format = "#,##0.00"
        last = start + len(rows) + spare
        _write_footer(ws, last + 2, len(headers), fx)
        _auto_fit_columns(ws, min_w=16, max_w=60)
        return last

    ws = wb.active
    ws.title = DETAILS
    sheet(
        ws,
        "ESDS RATE CARD",
        DETAIL_HEADERS,
        [
            ["Name", card.name, "Any name, for example: ESDS rate card, April 2027"],
            ["Status", "SAMPLE" if card.is_sample else "REAL", "Change to REAL when every price is a real ESDS price"],
            ["Valid until", card.valid_until, "Optional, as YYYY-MM-DD. After this date the prices are no longer used"],
        ],
        0,
    )
    status = DataValidation(type="list", formula1='"SAMPLE,REAL"', allow_blank=False)
    ws.add_data_validation(status)
    status.add("B6")
    ws["B7"].number_format = "yyyy-mm-dd"

    sheet(
        wb.create_sheet(GPUS),
        "GPU PRICES",
        GPU_HEADERS,
        [[g.gpu_label, g.inr_1yr, g.inr_3yr, g.inr_5yr] for g in card.gpus],
        SPARE_ROWS,
    )
    ws = wb.create_sheet(SERVICES)
    last = sheet(
        ws,
        "SERVICES",
        SERVICE_HEADERS,
        [[s.category, s.name, s.unit, BILLING[s.billing], s.inr_1yr, s.inr_3yr, s.inr_5yr] for s in card.services],
        SPARE_ROWS,
    )
    billing = DataValidation(type="list", formula1='"Monthly,One-time"', allow_blank=True)
    ws.add_data_validation(billing)
    billing.add(f"D5:D{last}")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _known_gpus() -> set[str]:
    with get_atlas_conn() as conn:
        chips = {r[0] for r in conn.execute("SELECT amcompute_gpu_label FROM chip_specs") if r[0]}
        offered = {r[0] for r in conn.execute("SELECT DISTINCT gpu_label FROM compute_offerings") if r[0]}
    return chips | offered | set(CHIP_PHYSICS_ALIASES)


def _open(content: bytes) -> Any:
    if len(content) > MAX_FILE_BYTES:
        raise RateCardFileError("The file is larger than 1 MB. Use the rate card template.")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED_BYTES:
                raise RateCardFileError("The file is too large when opened. Use the rate card template.")
        # data_only reads the last saved result of a formula and never runs one
        return load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except RateCardFileError:
        raise
    except Exception as exc:  # openpyxl raises many types for a damaged file
        raise RateCardFileError("This is not an Excel (.xlsx) file that can be opened.") from exc


def _rows(wb: Any, name: str, headers: list[str]) -> Iterator[tuple[int, list[Any]]]:
    """Filled rows under the heading row, with their Excel row numbers."""
    if name not in wb.sheetnames:
        raise RateCardFileError(f'The sheet "{name}" is missing. Use the rate card template.')
    found = False
    width = len(headers)
    for number, raw in enumerate(
        wb[name].iter_rows(max_row=MAX_ROWS + 1, max_col=width, values_only=True), start=1
    ):
        values = [v.strip() or None if isinstance(v, str) else v for v in raw]
        values += [None] * (width - len(values))
        if not found:
            found = values == headers
            continue
        if all(v is None for v in values) or str(values[0]).startswith(FOOTER_START):
            continue
        if number > MAX_ROWS:
            raise RateCardFileError(f'The sheet "{name}" has more than {MAX_ROWS} rows.')
        yield number, values
    if not found:
        raise RateCardFileError(f'The heading row on "{name}" was changed. Use the rate card template.')


def _prices(values: list[Any], where: str, problems: list[str]) -> dict[str, Optional[float]]:
    out: dict[str, Optional[float]] = {}
    for field, years, value in zip(PRICE_FIELDS, ("1-year", "3-year", "5-year"), values):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if value is None:
            out[field] = None
        elif ok and math.isfinite(value) and value > 0:
            out[field] = float(value)
        else:
            problems.append(f"{where}: the {years} price must be a number above 0, without ₹ or text.")
    return out


def _reason(exc: ValidationError) -> str:
    err = exc.errors(include_url=False, include_input=False)[0]
    field = str(err["loc"][-1]).replace("_", " ") if err["loc"] else ""
    return f"{field} {err['msg'].removeprefix('Value error, ')}".strip()


def _valid_until(value: Any, problems: list[str]) -> Optional[date]:
    where = f"{DETAILS}: Valid until"
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value.date()
    else:
        try:
            parsed = date.fromisoformat(str(value))
        except ValueError:
            problems.append(f"{where} must be a date like 2027-03-31.")
            return None
    return parsed


def parse_workbook(content: bytes) -> tuple[Optional[RateCard], list[str]]:
    """Read an uploaded card. Returns the card, or every problem found so all can be fixed at once."""
    wb = _open(content)
    problems: list[str] = []
    try:
        details = {str(v[0]): v[1] for _, v in _rows(wb, DETAILS, DETAIL_HEADERS)}
        gpu_rows = list(_rows(wb, GPUS, GPU_HEADERS))
        service_rows = list(_rows(wb, SERVICES, SERVICE_HEADERS))
    except RateCardFileError:
        raise
    except Exception as exc:  # a damaged sheet can fail while it is being read
        raise RateCardFileError("This Excel file is damaged and cannot be read.") from exc
    finally:
        wb.close()

    status = str(details.get("Status") or "").upper()
    if status not in ("SAMPLE", "REAL"):
        problems.append(f"{DETAILS}: Status must be SAMPLE or REAL.")
    valid_until = _valid_until(details.get("Valid until"), problems)

    known = _known_gpus()
    gpus: list[GpuRate] = []
    for number, values in gpu_rows:
        where = f"{GPUS}, row {number}"
        before = len(problems)
        label = normalize_gpu_label(str(values[0] or ""))
        if label not in known:
            problems.append(f"{where}: the GPU model is not one this app knows.")
        elif any(g.gpu_label == label for g in gpus):
            problems.append(f"{where}: {label} is listed twice.")
        prices = _prices(values[1:], where, problems)
        if len(problems) == before:
            try:
                gpus.append(GpuRate(gpu_label=label, **prices))
            except ValidationError as exc:
                problems.append(f"{where}: {_reason(exc)}.")
    if not gpu_rows:
        problems.append(f"{GPUS}: add at least one GPU.")

    billing_codes = {v.lower(): k for k, v in BILLING.items()}
    services: list[ServiceRate] = []
    for number, values in service_rows:
        where = f"{SERVICES}, row {number}"
        before = len(problems)
        category, name, unit, billing = (str(v or "") for v in values[:4])
        if billing.lower() not in billing_codes:
            problems.append(f"{where}: Billing must be Monthly or One-time.")
        if any(s.name.lower() == name.lower() for s in services):
            problems.append(f"{where}: this service is listed twice.")
        prices = _prices(values[4:], where, problems)
        if len(problems) == before:
            try:
                services.append(
                    ServiceRate(
                        category=category, name=name, unit=unit, billing=billing_codes[billing.lower()], **prices
                    )
                )
            except ValidationError as exc:
                problems.append(f"{where}: {_reason(exc)}.")

    if problems:
        return None, problems[:MAX_PROBLEMS]
    try:
        card = RateCard(
            name=str(details.get("Name") or ""),
            is_sample=status == "SAMPLE",
            valid_until=valid_until,
            gpus=gpus,
            services=services,
        )
    except ValidationError as exc:
        return None, [f"{DETAILS}: {_reason(exc)}."]
    if card.is_expired:
        return None, [f"{DETAILS}: Valid until is in the past."]
    return card, []
