"""Extraction result models (engine-internal, independent of the ORM)."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

INVOICE_FIELDS = [
    "invoice_number", "invoice_date", "supplier_name", "customer_name",
    "subtotal", "tax", "total", "currency",
]
AMOUNT_FIELDS = {"subtotal", "tax", "total"}


class LineItemData(BaseModel):
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class InvoiceData(BaseModel):
    invoice_number: str | None = None
    invoice_date: dt.date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    currency: str | None = None
    line_items: list[LineItemData] = Field(default_factory=list)

    field_confidence: dict[str, float] = Field(default_factory=dict)
    evidence: dict[str, str] = Field(default_factory=dict)
    method: str = "rules"
    warnings: list[str] = Field(default_factory=list)

    # provenance
    page_start: int | None = None
    page_end: int | None = None
    source_ref: str | None = None
    raw: dict[str, Any] | None = None

    def set(self, field: str, value: Any, confidence: float, evidence: str | None = None) -> None:
        setattr(self, field, value)
        self.field_confidence[field] = round(max(0.0, min(confidence, 1.0)), 3)
        if evidence:
            self.evidence[field] = evidence.strip()[:300]

    def filled_fields(self) -> list[str]:
        return [f for f in INVOICE_FIELDS if getattr(self, f) is not None]
