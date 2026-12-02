"""Cross-verification between two documents (PDF↔PDF, PDF↔Excel/CSV, image↔Excel ...).

Typical use: a 1,000-page PDF batch of supplier invoices against the ERP/ledger
export (XLSX) of the same period, or an invoice PDF against a purchase-order /
delivery-note PDF. Invoices are matched by normalised invoice number (exact,
then OCR-tolerant fuzzy), falling back to supplier + date + total; every
matched pair is compared field by field.
"""
from __future__ import annotations

from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from app.extraction.normalize import norm_invoice_number, norm_key
from app.models import Invoice

COMPARE_FIELDS = ["invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _values_match(field: str, a: Any, b: Any, tol: Decimal) -> bool | None:
    if a is None or b is None:
        return None  # cannot compare
    if field in ("supplier_name", "customer_name"):
        return _ratio(norm_key(a), norm_key(b)) >= 0.85
    if isinstance(a, Decimal):
        return abs(a - b) <= tol
    return a == b


def _summ(inv: Invoice) -> dict[str, Any]:
    return {
        "invoice_id": str(inv.id), "invoice_number": inv.invoice_number, "supplier_name": inv.supplier_name,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "total": str(inv.total) if inv.total is not None else None, "currency": inv.currency,
        "page_start": inv.page_start, "source_ref": inv.source_ref,
    }


def _serial(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def cross_verify(source: list[Invoice], target: list[Invoice], tolerance: Decimal = Decimal("0.02")) -> dict[str, Any]:
    unmatched_target = {t.id: t for t in target}
    by_number: dict[str, list[Invoice]] = {}
    for t in target:
        by_number.setdefault(norm_invoice_number(t.invoice_number), []).append(t)

    results: list[dict[str, Any]] = []
    for s in source:
        key = norm_invoice_number(s.invoice_number)
        match: Invoice | None = None
        method = None
        if key:
            cands = [t for t in by_number.get(key, []) if t.id in unmatched_target]
            if cands:
                match, method = cands[0], "invoice_number"
            else:
                best, best_r = None, 0.0
                for t in unmatched_target.values():
                    r = _ratio(key, norm_invoice_number(t.invoice_number))
                    if r > best_r:
                        best, best_r = t, r
                if best is not None and best_r >= 0.9:
                    match, method = best, f"invoice_number_fuzzy({best_r:.2f})"
        if match is None:
            for t in unmatched_target.values():
                if (s.total is not None and t.total is not None and abs(s.total - t.total) <= tolerance
                        and s.invoice_date and s.invoice_date == t.invoice_date
                        and _ratio(norm_key(s.supplier_name), norm_key(t.supplier_name)) >= 0.85):
                    match, method = t, "supplier_date_total"
                    break
        if match is None:
            results.append({"status": "missing_in_target", "source": _summ(s), "target": None, "differences": []})
            continue
        unmatched_target.pop(match.id, None)
        diffs = []
        not_compared = []
        for f in COMPARE_FIELDS:
            ok = _values_match(f, getattr(s, f), getattr(match, f), tolerance)
            if ok is False:
                diffs.append({"field": f, "source": _serial(getattr(s, f)), "target": _serial(getattr(match, f))})
            elif ok is None:
                not_compared.append(f)
        s_items = [li.amount for li in s.line_items if li.amount is not None]
        t_items = [li.amount for li in match.line_items if li.amount is not None]
        if s_items and t_items:
            if len(s.line_items) != len(match.line_items):
                diffs.append({"field": "line_item_count", "source": len(s.line_items), "target": len(match.line_items)})
            elif abs(sum(s_items, Decimal(0)) - sum(t_items, Decimal(0))) > tolerance * len(s_items):
                diffs.append({"field": "line_items_sum", "source": str(sum(s_items, Decimal(0))),
                              "target": str(sum(t_items, Decimal(0)))})
        results.append({
            "status": "mismatch" if diffs else "matched", "match_method": method,
            "source": _summ(s), "target": _summ(match), "differences": diffs, "not_compared": not_compared,
        })
    for t in unmatched_target.values():
        results.append({"status": "missing_in_source", "source": None, "target": _summ(t), "differences": []})

    counts = {k: sum(1 for r in results if r["status"] == k)
              for k in ("matched", "mismatch", "missing_in_target", "missing_in_source")}
    compared = counts["matched"] + counts["mismatch"]
    summary = {
        **counts,
        "source_invoices": len(source), "target_invoices": len(target),
        "match_rate": round(counts["matched"] / compared, 4) if compared else None,
        "fields_with_differences": sorted({d["field"] for r in results for d in r["differences"]}),
    }
    return {"summary": summary, "results": results}
