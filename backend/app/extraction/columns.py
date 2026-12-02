"""Canonical invoice columns and the header synonyms used to map spreadsheets."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

COLUMN_SYNONYMS: dict[str, list[str]] = {
    "invoice_number": [
        "invoice number", "invoice no", "invoice #", "invoice id", "inv no", "inv #", "inv number",
        "invoice", "bill no", "bill number", "document number", "doc no", "reference", "invoice ref",
    ],
    "invoice_date": ["invoice date", "date", "inv date", "issue date", "date of issue", "bill date", "document date"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from", "issued by",
                      "billed by", "company"],
    "customer_name": ["customer", "customer name", "client", "client name", "bill to", "billed to", "buyer",
                      "sold to", "invoice to"],
    "subtotal": ["subtotal", "sub total", "net amount", "net total", "amount before tax", "taxable amount", "net"],
    "tax": ["tax", "vat", "gst", "tax amount", "vat amount", "sales tax", "total tax"],
    "total": ["total", "grand total", "invoice total", "total amount", "amount due", "total due", "gross amount",
              "gross total", "balance due"],
    "currency": ["currency", "curr", "ccy", "currency code"],
    "description": ["description", "item", "item description", "product", "service", "particulars", "details",
                    "line description"],
    "quantity": ["quantity", "qty", "units", "hours", "hrs", "qnty"],
    "unit_price": ["unit price", "price", "rate", "unit cost", "price per unit", "unit rate"],
    "amount": ["amount", "line total", "line amount", "extended price", "ext price", "value"],
}

LINE_ITEM_FIELDS = {"description", "quantity", "unit_price", "amount"}
HEADER_FIELDS = {"invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total",
                 "currency"}

_ALL_SYNONYMS = {syn for syns in COLUMN_SYNONYMS.values() for syn in syns}


def norm_header(value: object) -> str:
    s = str(value or "").lower().replace("_", " ")
    s = s.replace("#", " # ").replace("no.", "no ")
    s = re.sub(r"[^a-z0-9# ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def looks_like_header(value: object) -> bool:
    n = norm_header(value)
    return bool(n) and (n in _ALL_SYNONYMS or any(n.startswith(s + " ") for s in _ALL_SYNONYMS if len(s) > 3))


def map_columns(columns: list[str]) -> dict[str, str]:
    """Map original column names -> canonical field. Exact synonyms win over fuzzy ones."""
    mapping: dict[str, str] = {}
    used: set[str] = set()
    normed = {c: norm_header(c) for c in columns}
    # pass 1: exact synonym match (more specific synonyms first)
    for col, n in normed.items():
        for field, syns in COLUMN_SYNONYMS.items():
            if n in syns and field not in used:
                mapping[col] = field
                used.add(field)
                break
    # pass 2: fuzzy match for remaining columns
    for col, n in normed.items():
        if col in mapping or not n:
            continue
        best_field, best_score = None, 0.0
        for field, syns in COLUMN_SYNONYMS.items():
            if field in used:
                continue
            for syn in syns:
                score = SequenceMatcher(None, n, syn).ratio()
                if score > best_score:
                    best_field, best_score = field, score
        if best_field and best_score >= 0.86:
            mapping[col] = best_field
            used.add(best_field)
    return mapping
