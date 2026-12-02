"""Extraction orchestrator: rules, LLM, or hybrid (LLM + rules cross-check)."""
from __future__ import annotations

import logging
from decimal import Decimal

from app.config import Settings
from app.extraction.grounding import ground
from app.extraction.llm import LLMError, LLMExtractor, LLMUnavailableError
from app.extraction.normalize import norm_invoice_number, norm_key
from app.extraction.rules import extract_rules
from app.extraction.schema import INVOICE_FIELDS, InvoiceData

log = logging.getLogger(__name__)


def _same(field: str, a, b) -> bool:
    if a is None or b is None:
        return False
    if field == "invoice_number":
        return norm_invoice_number(a) == norm_invoice_number(b)
    if field in ("supplier_name", "customer_name"):
        return norm_key(a) == norm_key(b)
    if isinstance(a, Decimal):
        return abs(a - b) <= Decimal("0.01")
    return a == b


def merge(rules: InvoiceData, llm: InvoiceData) -> InvoiceData:
    """Field-level merge. Agreement raises confidence; disagreement lowers it and flags review."""
    out = InvoiceData(method="hybrid", raw={"llm": llm.raw, "rules_warnings": rules.warnings})
    out.warnings = list(dict.fromkeys(rules.warnings + llm.warnings))
    for f in INVOICE_FIELDS:
        rv, lv = getattr(rules, f), getattr(llm, f)
        rc, lc = rules.field_confidence.get(f, 0.0), llm.field_confidence.get(f, 0.0)
        if rv is None and lv is None:
            continue
        if _same(f, rv, lv):
            value = lv if f in ("supplier_name", "customer_name") else rv
            out.set(f, value, min(0.99, max(rc, lc) + 0.1), llm.evidence.get(f) or rules.evidence.get(f))
        elif lv is None:
            out.set(f, rv, rc, rules.evidence.get(f))
        elif rv is None:
            out.set(f, lv, lc * 0.9, llm.evidence.get(f))
        else:
            # Both engines found different grounded values: keep the LLM value
            # (better at layout/semantics) but force a human review.
            out.set(f, lv, min(lc, 0.55), llm.evidence.get(f))
            out.warnings.append(f"{f}: LLM read '{lv}' but rules read '{rv}'")
    # line items: prefer the set that reconciles with the subtotal/total
    target = out.subtotal if out.subtotal is not None else out.total

    def reconciles(items) -> bool:
        if not items or target is None or any(i.amount is None for i in items):
            return False
        return abs(sum((i.amount for i in items), Decimal(0)) - target) <= Decimal("0.02") * len(items)

    if reconciles(llm.line_items) or not reconciles(rules.line_items):
        out.line_items = llm.line_items or rules.line_items
        src = llm if llm.line_items else rules
    else:
        out.line_items = rules.line_items
        src = rules
    if out.line_items:
        out.field_confidence["line_items"] = src.field_confidence.get("line_items", 0.6)
    return out


class Extractor:
    def __init__(self, settings: Settings, llm: LLMExtractor | None = None):
        self.settings = settings
        self.llm = llm or LLMExtractor(settings)

    @property
    def mode(self) -> str:
        if self.settings.extractor in ("llm", "hybrid") and not (self.settings.llm_configured or self.llm._client):
            return "rules"
        return self.settings.extractor

    def extract(self, text: str, *, ocr_confidence: float | None = None) -> InvoiceData:
        day_first = self.settings.date_day_first
        rules = extract_rules(text, ocr_confidence=ocr_confidence, day_first=day_first)
        mode = self.mode
        if mode == "rules":
            return rules
        try:
            llm = ground(self.llm.extract(text), text, day_first=day_first)
        except LLMUnavailableError as exc:
            rules.warnings.append(f"LLM unavailable ({exc}); used rule-based extraction")
            return rules
        except LLMError as exc:
            log.warning("LLM extraction failed, falling back to rules: %s", exc)
            rules.warnings.append("LLM extraction failed; used rule-based extraction")
            return rules
        if mode == "llm":
            return llm
        return merge(rules, llm)
