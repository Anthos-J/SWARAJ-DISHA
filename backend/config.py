"""Environment configuration, loaded before any other backend module reads it.

`backend.db` imports this module first, so every value in `.env` is visible to
module-level reads such as `STATE_DB_PATH`. Real environment variables win over `.env`.
"""

from __future__ import annotations

import math
import os
from datetime import timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()

# Each of these may instead be given as NAME_FILE, the path of a file holding the value.
# Docker, Kubernetes and most secret stores hand secrets over as files.
SECRET_NAMES = ("DATABASE_PASSWORD", "OIDC_CLIENT_SECRET", "GEMINI_API_KEY", "GROQ_API_KEY")


class ConfigError(RuntimeError):
    """The settings are unsafe or incomplete, so the app must not start."""


def load_secret_files() -> None:
    for name in SECRET_NAMES:
        path = os.getenv(f"{name}_FILE", "").strip()
        if not path:
            continue
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(f"{name}_FILE cannot be read.") from exc
        if value:
            os.environ[name] = value


load_secret_files()


def is_production() -> bool:
    return os.getenv("APP_ENV", "").strip().lower() == "production"


def check_production() -> None:
    """Refuse to serve real users with demo settings. Demo sign-in is allowed only on this computer."""
    if not is_production():
        return
    if not os.getenv("DATABASE_URL", "").strip():
        raise ConfigError("APP_ENV=production needs DATABASE_URL (PostgreSQL).")
    url = urlsplit(os.getenv("APP_URL", "").strip())
    if url.scheme != "https" or not url.hostname:
        raise ConfigError("APP_ENV=production needs APP_URL, starting with https://.")
    on_this_computer = url.hostname in ("localhost", "127.0.0.1")
    if (os.getenv("AUTH_MODE", "").strip().lower() or "demo") == "demo" and not on_this_computer:
        raise ConfigError("AUTH_MODE=demo has no sign-in, so it runs only with APP_URL=https://localhost.")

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
