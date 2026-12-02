"""Anti-hallucination guard: every extracted value must be traceable to the source text.

Values that cannot be found (exactly or with OCR-tolerant fuzzy matching) are
removed and a warning is recorded, so the system returns null rather than an
invented value. This also neutralises prompt-injection attempts that try to
make the model emit values that are not in the document.
"""
from __future__ import annotations

import re
from decimal import Decimal
from difflib import SequenceMatcher

from app.extraction.normalize import CURRENCY_SYMBOLS, find_amounts, find_dates
from app.extraction.schema import InvoiceData


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


class SourceIndex:
    def __init__(self, text: str, day_first: bool = True):
        self.text = text
        self.norm = _norm(text)
        self.compact = self.norm.replace(" ", "")
        self.lines = [_norm(ln) for ln in text.splitlines() if ln.strip()]
        self.amounts: set[Decimal] = set()
        for ln in text.splitlines():
            for val, _ in find_amounts(ln):
                self.amounts.add(abs(val).quantize(Decimal("0.01")))
        self.dates = set()
        for d, _raw, amb in find_dates(text, day_first):
            self.dates.add(d)
        for d, _raw, amb in find_dates(text, not day_first):
            self.dates.add(d)  # either reading of ambiguous dates counts as grounded

    def string_score(self, value: str) -> float:
        v = _norm(value)
        if not v:
            return 0.0
        if f" {v} " in f" {self.norm} " or v.replace(" ", "") in self.compact:
            return 1.0
        best = 0.0
        n_tokens = len(v.split())
        for line in self.lines:
            if abs(len(line) - len(v)) > max(40, len(v)):
                # compare against windows of the line with the same token count
                toks = line.split()
                for i in range(0, max(1, len(toks) - n_tokens + 1)):
                    window = " ".join(toks[i:i + n_tokens])
                    best = max(best, SequenceMatcher(None, v, window).ratio())
            else:
                best = max(best, SequenceMatcher(None, v, line).ratio())
                toks = line.split()
                for i in range(0, max(1, len(toks) - n_tokens + 1)):
                    window = " ".join(toks[i:i + n_tokens])
                    best = max(best, SequenceMatcher(None, v, window).ratio())
            if best >= 0.99:
                break
        return best


def ground(inv: InvoiceData, text: str, *, day_first: bool = True, fuzzy_threshold: float = 0.82) -> InvoiceData:
    src = SourceIndex(text, day_first)

    def drop(field: str, value) -> None:
        setattr(inv, field, None)
        inv.field_confidence.pop(field, None)
        inv.evidence.pop(field, None)
        inv.warnings.append(f"discarded ungrounded {field} value '{value}' (not found in document)")

    for f in ("invoice_number", "supplier_name", "customer_name"):
        v = getattr(inv, f)
        if v is None:
            continue
        score = src.string_score(v)
        if score >= 1.0:
            continue
        if score >= fuzzy_threshold:
            inv.field_confidence[f] = round(min(inv.field_confidence.get(f, 0.5), score * 0.8), 3)
        else:
            drop(f, v)

    for f in ("subtotal", "tax", "total"):
        v = getattr(inv, f)
        if v is not None and abs(v).quantize(Decimal("0.01")) not in src.amounts:
            drop(f, v)

    if inv.invoice_date is not None and inv.invoice_date not in src.dates:
        drop("invoice_date", inv.invoice_date)

    if inv.currency is not None:
        code = inv.currency
        symbols = [s for s, c in CURRENCY_SYMBOLS.items() if c == code]
        present = re.search(rf"\b{code}\b", text, re.I) or any(s in text for s in symbols) or (
            code == "BDT" and re.search(r"\b(tk|taka)\b", text, re.I))
        if not present:
            drop("currency", code)

    kept = []
    for item in inv.line_items:
        if item.amount is not None and abs(item.amount).quantize(Decimal("0.01")) not in src.amounts:
            inv.warnings.append(f"discarded ungrounded line item '{item.description}'")
            continue
        kept.append(item)
    if len(kept) != len(inv.line_items):
        inv.line_items = kept
        inv.field_confidence["line_items"] = min(inv.field_confidence.get("line_items", 0.5), 0.5)
    return inv
