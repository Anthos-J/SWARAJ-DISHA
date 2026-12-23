"""The ESDS rate card: the prices ESDS charges for GPUs and services over 1, 3 and 5 years.

The newest uploaded card is the active one. Until ESDS uploads its own, made-up sample prices
are used and marked as samples everywhere. Rate-card prices never enter the market data, the
fair-price model, fit scores or ranking.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from backend.config import IST
from backend.db import get_state_conn, new_id, utc_now_iso

SAMPLE_PATH = Path(__file__).resolve().parent / "reference" / "sample_rate_card.json"
SAMPLE_NOTICE = "SAMPLE PRICES. Made up for the demo, not ESDS prices."
TermYears = Literal[1, 3, 5]
TERMS: tuple[TermYears, ...] = (1, 3, 5)
MAX_INR = 1_000_000_000.0


class TermPrices(BaseModel):
    """One rupee price per contract length. An empty price means "Enterprise Quote"."""

    inr_1yr: Optional[float] = Field(default=None, gt=0, le=MAX_INR)
    inr_3yr: Optional[float] = Field(default=None, gt=0, le=MAX_INR)
    inr_5yr: Optional[float] = Field(default=None, gt=0, le=MAX_INR)

    def price(self, years: TermYears) -> Optional[float]:
        return {1: self.inr_1yr, 3: self.inr_3yr, 5: self.inr_5yr}[years]

    @model_validator(mode="after")
    def need_one_price(self) -> TermPrices:
        if all(self.price(t) is None for t in TERMS):
            raise ValueError("needs at least one price")
        return self


class GpuRate(TermPrices):
    gpu_label: str = Field(min_length=1, max_length=60)


class ServiceRate(TermPrices):
    category: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=100)
    unit: str = Field(min_length=1, max_length=60)
    billing: Literal["monthly", "one_time"]


class RateCard(BaseModel):
    card_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=100)
    is_sample: bool
    valid_until: Optional[date] = None
    uploaded_by: Optional[str] = None
    uploaded_at: Optional[str] = None
    gpus: list[GpuRate] = Field(min_length=1)
    services: list[ServiceRate] = Field(default_factory=list)

    @property
    def is_expired(self) -> bool:
        return self.valid_until is not None and self.valid_until < datetime.now(IST).date()

    def gpu_rate(self, gpu_label: str, years: TermYears) -> Optional[float]:
        """Rupees per GPU-hour for exactly this GPU. Expired cards give no price."""
        if self.is_expired:
            return None
        row = next((g for g in self.gpus if g.gpu_label == gpu_label), None)
        return row.price(years) if row else None


def term_for_months(months: int) -> Optional[TermYears]:
    """The longest card term the contract fully covers. Under a year there is no card price."""
    return next((t for t in reversed(TERMS) if months >= t * 12), None)


def format_inr(value: float) -> str:
    """₹10,00,000 style: the last three digits, then pairs. Paise only when there are any."""
    whole, paise = f"{value:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    pairs = [head[max(0, i - 2) : i] for i in range(len(head), 0, -2)][::-1]
    return "₹" + ",".join([*pairs, tail]) + ("" if paise == "00" else f".{paise}")


def load_sample() -> RateCard:
    return RateCard.model_validate(json.loads(SAMPLE_PATH.read_text(encoding="utf-8")))


def load_active() -> RateCard:
    """The newest uploaded card, or the samples when none has been uploaded."""
    with get_state_conn() as conn:
        row = conn.execute("SELECT * FROM rate_cards ORDER BY rowid DESC LIMIT 1").fetchone()
    if row is None:
        return load_sample()
    card = RateCard.model_validate_json(row["content_json"])
    return card.model_copy(
        update={k: row[k] for k in ("card_id", "uploaded_by", "uploaded_at")}
    )


def save(conn: sqlite3.Connection, card: RateCard, uploaded_by: str) -> str:
    """Make this the active card, in the caller's transaction. Earlier cards stay in the table."""
    card_id = new_id("RC")
    content = card.model_dump_json(exclude={"card_id", "uploaded_by", "uploaded_at"})
    conn.execute(
        "INSERT INTO rate_cards (card_id, is_sample, content_json, uploaded_by, uploaded_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (card_id, int(card.is_sample), content, uploaded_by, utc_now_iso()),
    )
    return card_id


def prices_same_as_sample(card: RateCard) -> list[str]:
    """Rows whose prices all still equal the made-up sample. A real card may not contain any."""
    sample = load_sample()

    def key(row: GpuRate | ServiceRate) -> tuple[str, Optional[float], Optional[float], Optional[float]]:
        label = row.gpu_label if isinstance(row, GpuRate) else row.name
        return label, row.inr_1yr, row.inr_3yr, row.inr_5yr

    known = {key(r) for r in [*sample.gpus, *sample.services]}
    return [key(r)[0] for r in [*card.gpus, *card.services] if key(r) in known]
