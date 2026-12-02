"""API request/response schemas. Money is serialised as strings to avoid float rounding."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LineItemOut(ORM):
    id: uuid.UUID
    position: int
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


class IssueOut(ORM):
    id: uuid.UUID
    invoice_id: uuid.UUID | None
    code: str
    severity: str
    field: str | None
    message: str
    details: dict[str, Any] | None
    created_at: dt.datetime


class CorrectionOut(ORM):
    id: uuid.UUID
    field: str
    old_value: str | None
    new_value: str | None
    corrected_by: str | None
    reason: str | None
    created_at: dt.datetime


class InvoiceOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    segment_index: int
    page_start: int | None
    page_end: int | None
    source_ref: str | None
    invoice_number: str | None
    invoice_date: dt.date | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None
    field_confidence: dict[str, float]
    evidence: dict[str, str]
    extraction_method: str
    extraction_warnings: list[str]
    needs_review: bool
    review_status: str
    is_corrected: bool
    line_items: list[LineItemOut]
    issues: list[IssueOut] = []
    created_at: dt.datetime
    updated_at: dt.datetime


class InvoiceSummary(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    invoice_number: str | None
    invoice_date: dt.date | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None
    needs_review: bool
    review_status: str
    is_corrected: bool
    page_start: int | None
    source_ref: str | None


class DocumentStatusOut(ORM):
    id: uuid.UUID
    status: str
    stage: str | None
    progress: int
    attempts: int
    error_code: str | None
    error_message: str | None
    invoice_count: int
    page_count: int | None
    updated_at: dt.datetime


class DocumentOut(DocumentStatusOut):
    original_filename: str
    file_type: str
    mime_type: str
    size_bytes: int
    sha256: str
    ocr_page_count: int | None
    warnings: list[str] | None
    duplicate_of_id: uuid.UUID | None
    processing_ms: int | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    completed_at: dt.datetime | None
    needs_review_count: int = 0
    issue_counts: dict[str, int] = {}


class DocumentDetail(DocumentOut):
    invoices: list[InvoiceOut]
    document_issues: list[IssueOut]


class Page(BaseModel):
    total: int
    limit: int
    offset: int


class DocumentList(Page):
    items: list[DocumentOut]


class InvoiceList(Page):
    items: list[InvoiceSummary]


class UploadAccepted(BaseModel):
    id: uuid.UUID
    filename: str
    file_type: str | None
    size_bytes: int
    status: str
    duplicate_of_id: uuid.UUID | None = None
    warning: str | None = None


class UploadRejectedOut(BaseModel):
    filename: str
    code: str
    message: str


class UploadResponse(BaseModel):
    accepted: list[UploadAccepted]
    rejected: list[UploadRejectedOut]


class PageTextOut(ORM):
    page_number: int
    sheet_name: str | None
    method: str
    ocr_confidence: float | None
    char_count: int
    text: str


class PageTextList(Page):
    items: list[PageTextOut]


class EventOut(ORM):
    id: uuid.UUID
    attempt: int
    stage: str
    status: str
    message: str | None
    duration_ms: int | None
    details: dict[str, Any] | None
    created_at: dt.datetime


class HistoryOut(BaseModel):
    events: list[EventOut]
    corrections: list[dict[str, Any]]


class LineItemIn(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class InvoiceCorrection(BaseModel):
    """Only the fields present in the request are changed. Send null to clear a value."""

    model_config = ConfigDict(extra="forbid")

    invoice_number: str | None = Field(default=None, max_length=128)
    invoice_date: dt.date | None = None
    supplier_name: str | None = Field(default=None, max_length=512)
    customer_name: str | None = Field(default=None, max_length=512)
    subtotal: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)
    tax: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)
    total: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    line_items: list[LineItemIn] | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=1000)
    corrected_by: str | None = Field(default=None, max_length=128)


class ApproveIn(BaseModel):
    approved_by: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=1000)


class ReprocessFailedIn(BaseModel):
    error_code: str | None = None
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=1000)


class ReconciliationIn(BaseModel):
    source_document_id: uuid.UUID
    target_document_id: uuid.UUID
    tolerance: Decimal = Field(default=Decimal("0.02"), ge=0, le=1000)


class ReconciliationOut(ORM):
    id: uuid.UUID
    source_document_id: uuid.UUID
    target_document_id: uuid.UUID
    kind: str
    summary: dict[str, Any]
    results: list[dict[str, Any]]
    created_at: dt.datetime


SearchMode = Literal["keyword", "semantic", "hybrid"]
