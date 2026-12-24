"""Environment configuration, loaded before any other backend module reads it.

`backend.db` imports this module first, so every value in `.env` is visible to
module-level reads such as `STATE_DB_PATH`. Real environment variables win over `.env`.
"""

from __future__ import annotations

import math
import os
from datetime import timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

DEFAULT_USD_TO_INR_RATE = 85.0
ATTRIBUTION = "Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS"  # required on every surface
IST = timezone(timedelta(hours=5, minutes=30))  # "today" in reports and PDFs is the date in India


def get_rfq_link_days() -> int:
    """How long a supplier's quote link works, from 1 to 90 days."""
    try:
        return min(max(int(os.getenv("RFQ_LINK_DAYS", "").strip() or 14), 1), 90)
    except ValueError:
        return 14


def get_telemetry_days() -> int:
    """How long GPU readings are kept, from 7 to 365 days. A pilot needs up to 3 days of them."""
    try:
        return min(max(int(os.getenv("TELEMETRY_KEEP_DAYS", "").strip() or 30), 7), 365)
    except ValueError:
        return 30


def get_fx_rate() -> float:
    """Return the one USD to INR planning rate used across the product.

    Read on every call so Demand Radar and the Brokerage Desk can never disagree.
    Missing or invalid values fall back to the documented planning rate.
    """
    try:
        rate = float(os.getenv("USD_TO_INR_RATE", "").strip() or DEFAULT_USD_TO_INR_RATE)
    except ValueError:
        return DEFAULT_USD_TO_INR_RATE
    return rate if math.isfinite(rate) and 0.0 < rate <= 500.0 else DEFAULT_USD_TO_INR_RATE
