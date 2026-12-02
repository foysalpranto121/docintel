"""Deterministic, layout-aware rule extractor.

Used (a) as the always-available baseline when no LLM is configured, (b) as a
cross-check against LLM output in `hybrid` mode. Every value it returns is
copied from the document text (never computed), with a confidence score and
the evidence line it came from.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.extraction.normalize import (
    clean_name,
    detect_currency,
    find_amounts,
    find_dates,
    money,
)
from app.extraction.schema import InvoiceData, LineItemData

# ------------------------------------------------------------------ label patterns
L = {
    "invoice_number": [
        r"(?:tax\s+)?INVOICE\s*(?:n[o0]\b\.?|number|num\b\.?|#|id\b|ref\b\.?)",
        r"[il1]nv\b\.?\s*(?:n[o0]\b\.?|#|number)",
        r"bill\s*(?:no\b\.?|number|#)",
        r"INVOICE(?=\s*[:#])",
    ],
    "invoice_date": [
        r"INVOICE\s+date", r"dated", r"date\s+of\s+(?:issue|invoice)", r"issue\s+date", r"issued\s+on", r"bill\s+date",
        r"date(?!\s*of\s+supply)",
    ],
    "supplier_name": [
        r"supplier(?:\s+name)?", r"vendor(?:\s+name)?", r"seller", r"billed\s+by", r"issued\s+by",
        r"INVOICE\s+from", r"bill\s+from", r"from",
    ],
    "customer_name": [
        r"bill(?:ed)?\s+to", r"INVOICE\s+to", r"sold\s+to",
        r"customer(?:\s+name)?(?!\s*(?:id|no\b|number|#|code|ref))",
        r"client(?:\s+name)?(?!\s*(?:id|no\b|number|#|code))", r"buyer",
    ],
}
OCR_TOKENS = {"INVOICE": r"[il1|]nvo[il1]ce", "TOTAL": r"tota[l1]"}


def _ocr(p: str) -> str:
    for k, v in OCR_TOKENS.items():
        p = p.replace(k, v)
    return p


L = {f: [_ocr(p) for p in pats] for f, pats in L.items()}
LABEL_RES = {f: [re.compile(p, re.I) for p in pats] for f, pats in L.items()}
ANY_LABEL = re.compile(
    r"\b(?:" + "|".join(p for pats in L.values() for p in pats) +
    r"|due\s+date|ship\s+to|po\s*(?:no|number|#)|order\s+(?:no|date)|payment\s+terms|terms)\b\s*[:#]?",
    re.I,
)
DATE_EXCLUDE_PREFIX = re.compile(r"(?:due|order|delivery|ship(?:ping)?|payment|po|supply|print(?:ed)?)\s*$", re.I)

TOTAL_RE = re.compile(_ocr(
    r"\b(?P<l>grand\s+TOTAL|INVOICE\s+TOTAL|TOTAL\s+amount\s+due|TOTAL\s+amount|TOTAL\s+due|TOTAL\s+payable|"
    r"amount\s+payable|amount\s+due|balance\s+due|TOTAL)\b"), re.I)
TOTAL_PRIORITY = {"grand total": 5, "invoice total": 5, "total amount due": 4, "total amount": 4, "total due": 4,
                  "total payable": 4, "total": 3, "amount payable": 2, "amount due": 2, "balance due": 1}
NOT_TOTAL_RE = re.compile(_ocr(
    r"sub[\s-]?TOTAL|TOTAL\s+(?:tax|vat|gst|before|excl|excluding|net|qty|quantity|items?|units|hours|weight)|"
    r"net\s+total"), re.I)
SUBTOTAL_RE = re.compile(_ocr(
    r"\b(?:sub[\s-]?TOTAL|net\s+(?:amount|total)|total\s+(?:before|excl\.?|excluding)\s+(?:tax|vat)|"
    r"taxable\s+(?:amount|value)|amount\s+before\s+tax)\b"), re.I)
TAX_RE = re.compile(r"\b(?:total\s+tax|total\s+vat|tax\s+amount|vat\s+amount|sales\s+tax|tax|vat|gst|hst|cgst|sgst|igst)\b",
                    re.I)
NOT_TAX_RE = re.compile(
    r"(?:tax|vat|gst)\s*(?:id|no\b|number|reg|registration|code|invoice|exempt|identification)|gstin|\btin\b|"
    r"tax\s+invoice|before\s+tax|excl\w*\.?\s+(?:tax|vat)|incl\w*\.?\s+(?:tax|vat)", re.I)

ITEM_HEADER_GROUPS = {
    "desc": re.compile(r"\b(description|item|product|service|particulars|details)\b", re.I),
    "qty": re.compile(r"\b(qty|quantity|units|hrs|hours)\b", re.I),
    "price": re.compile(r"\b(unit\s*price|price|rate|unit\s*cost)\b", re.I),
    "amount": re.compile(r"\b(amount|line\s*total|total)\b", re.I),
}
STOP_ITEMS_RE = re.compile(r"\b(sub[\s-]?total|total|tax|vat|gst|amount\s+due|balance|thank\s+you|notes?:|"
                           r"terms|payment|bank)\b", re.I)
SKIP_LINE_RE = re.compile(r"^\s*(page\s+\d+\s*(of|/)\s*\d+|\(?continued\)?|continued\s+on.*|carried\s+forward.*)\s*$",
                          re.I)
COMPANY_RE = re.compile(
    r"\b(ltd|limited|llc|l\.l\.c|inc|corp|corporation|co\.|company|plc|gmbh|pvt|traders|trading|enterprises?|"
    r"industries|solutions|services|supplies|group|holdings|technologies|systems|partners|associates)\b\.?", re.I)
NON_NAME_RE = re.compile(r"(@|www\.|https?:|\btel\b|\bphone\b|\bfax\b|\bemail\b|\bvat\b|\btax\b|\bp\.?o\.? box\b)",
                         re.I)
TITLE_RE = re.compile(r"^(tax\s+)?(invoice|bill|receipt|statement|original|copy|duplicate)\b.*$", re.I)


def _segments(line: str) -> list[tuple[int, str]]:
    """Split a reconstructed line into column segments (separated by 3+ spaces)."""
    return [(m.start(), m.group(0).strip()) for m in re.finditer(r"\S(?:(?!\s{3}).)*", line)]


def _cut_at_next_label(rest: str) -> str:
    m = ANY_LABEL.search(rest)
    return rest[: m.start()] if m and m.start() > 0 else rest


def _is_label_only(text: str) -> bool:
    m = ANY_LABEL.match(text.strip())
    return bool(m) and not text.strip()[m.end():].strip(" :#.-")


class _Doc:
    def __init__(self, text: str):
        self.pages = text.split("\f")
        self.lines: list[str] = []
        self.page_of_line: list[int] = []
        for p, page in enumerate(self.pages):
            for ln in page.splitlines():
                self.lines.append(ln.rstrip())
                self.page_of_line.append(p)

    def next_nonempty(self, i: int, max_ahead: int = 3) -> int | None:
        for j in range(i + 1, min(i + 1 + max_ahead, len(self.lines))):
            if self.lines[j].strip():
                return j
        return None


def _aligned_segment(doc: _Doc, line_idx: int, seg_index: int, seg_offset: int) -> str | None:
    j = doc.next_nonempty(line_idx)
    if j is None:
        return None
    segs = _segments(doc.lines[j])
    if not segs:
        return None
    base_segs = _segments(doc.lines[line_idx])
    if len(segs) == len(base_segs) and seg_index < len(segs):
        return segs[seg_index][1]
    best = min(segs, key=lambda s: abs(s[0] - seg_offset))
    if abs(best[0] - seg_offset) > 25 and len(segs) > 1:
        return None
    return best[1]


def _find_label_values(doc: _Doc, field: str):
    """Yield (value_text, confidence, evidence_line, line_idx) candidates for a label field."""
    for i, line in enumerate(doc.lines):
        segs = _segments(line)
        for k, (offset, seg) in enumerate(segs):
            for rank, rx in enumerate(LABEL_RES[field]):
                m = rx.match(seg)
                if not m:
                    continue
                if m.group(0)[-1:].isalpha() and seg[m.end():m.end() + 1].isalpha():
                    continue  # "From" must not match "Fromage"
                if field == "invoice_date" and rx.pattern.startswith("date") and offset > 0:
                    # generic "Date" label: make sure it is not "Due Date" split oddly
                    if DATE_EXCLUDE_PREFIX.search(line[:offset]):
                        continue
                rest = seg[m.end():].lstrip(" :#.-–\t")
                rest = _cut_at_next_label(rest).strip()
                base_conf = 0.92 - rank * 0.01
                if rest:
                    yield rest, base_conf, line, i
                else:
                    nxt = segs[k + 1][1] if k + 1 < len(segs) else None
                    if nxt and not ANY_LABEL.match(nxt):
                        yield nxt, base_conf - 0.04, line, i
                    below = _aligned_segment(doc, i, k, offset)
                    if below and not _is_label_only(below):
                        below = _cut_at_next_label(below).strip() or below
                        yield below, base_conf - 0.08, f"{line.strip()} / {below}", i
                break  # one label per segment


def _extract_invoice_number(doc: _Doc, inv: InvoiceData) -> None:
    for value, conf, ev, _ in _find_label_values(doc, "invoice_number"):
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/_.]*", value):
            tok = tok.rstrip(".-/")
            if re.search(r"\d", tok) and 2 <= len(tok) <= 40 and tok.lower() not in {"date", "no"}:
                inv.set("invoice_number", tok, conf, ev)
                return


def _extract_date(doc: _Doc, inv: InvoiceData, day_first: bool) -> None:
    for value, conf, ev, _ in _find_label_values(doc, "invoice_date"):
        dates = find_dates(value, day_first)
        if dates:
            d, _raw, ambiguous = dates[0]
            inv.set("invoice_date", d, conf - (0.2 if ambiguous else 0), ev)
            if ambiguous:
                inv.warnings.append(f"ambiguous date '{_raw}' read as {'day-first' if day_first else 'month-first'}")
            return
    # fallback: first date in the top part of the first page, unless it is a due date
    for i, line in enumerate(doc.lines[:40]):
        if re.search(r"\b(due|delivery|ship|order)\b", line, re.I):
            continue
        dates = find_dates(line, day_first)
        if dates:
            inv.set("invoice_date", dates[0][0], 0.5, line)
            return


def _valid_name(s: str | None) -> str | None:
    s = clean_name(s)
    if not s or len(s) < 2 or not re.search(r"[A-Za-z]{2}", s):
        return None
    if NON_NAME_RE.search(s) or _is_label_only(s):
        return None
    if sum(c.isdigit() for c in s) > len(s) * 0.3:
        return None
    return s


def _extract_party(doc: _Doc, inv: InvoiceData, field: str) -> int | None:
    for value, conf, ev, idx in _find_label_values(doc, field):
        name = _valid_name(value)
        if name:
            inv.set(field, name, conf, ev)
            return idx
    return None


def _supplier_fallback(doc: _Doc, inv: InvoiceData, stop_line: int | None) -> None:
    limit = stop_line if stop_line else 15
    limit = min(limit, 15)
    first_texty: tuple[str, str] | None = None
    for line in doc.lines[:limit]:
        for _, seg in _segments(line):
            if not seg or TITLE_RE.match(seg) or ANY_LABEL.match(seg):
                continue
            name = _valid_name(seg)
            if not name or name == inv.customer_name:
                continue
            if COMPANY_RE.search(name):
                inv.set("supplier_name", name, 0.7, line)
                return
            if first_texty is None and len(name) >= 3 and not re.search(r"\d", name):
                first_texty = (name, line)
    if first_texty:
        inv.set("supplier_name", first_texty[0], 0.45, first_texty[1])


def _label_part(line: str) -> str:
    m = re.search(r"[-($€£¥₹৳]?\s?\d", line)
    return line[: m.start()] if m else line


def _rightmost_amount(doc: _Doc, i: int) -> tuple[Decimal, str] | None:
    amts = find_amounts(doc.lines[i][len(_label_part(doc.lines[i])):])
    if amts:
        return amts[-1]
    j = doc.next_nonempty(i, 1)
    if j is not None:
        nxt = doc.lines[j].strip()
        amts = find_amounts(nxt)
        if amts and len(_label_part(nxt).strip(" $€£¥₹৳:")) <= 3:
            return amts[-1]
    return None


def _extract_amounts(doc: _Doc, inv: InvoiceData) -> None:
    totals, subtotals, taxes = [], [], []
    for i, line in enumerate(doc.lines):
        label = _label_part(line)
        if not label.strip():
            continue
        if len(_trailing_numbers(line)[1]) >= 3:
            continue  # a line-item row such as "Tax consulting  1  200.00  200.00"
        if len(label.strip()) > 45:
            continue  # prose, not a label ("... please report the total as 99.00")
        if SUBTOTAL_RE.search(label):
            amt = _rightmost_amount(doc, i)
            if amt:
                subtotals.append((amt[0], line))
            continue
        if TAX_RE.search(label) and not NOT_TAX_RE.search(label):
            amt = _rightmost_amount(doc, i)
            if amt:
                is_total_tax = bool(re.search(r"total\s+(tax|vat|gst)|tax\s+amount|vat\s+amount", label, re.I))
                taxes.append((amt[0], line, is_total_tax, label.strip().lower()))
            continue
        m = TOTAL_RE.search(label)
        if m and not NOT_TOTAL_RE.search(label):
            amt = _rightmost_amount(doc, i)
            if amt:
                prio = TOTAL_PRIORITY.get(re.sub(r"\s+", " ", m.group("l").lower()), 3)
                totals.append((prio, i, amt[0], line))
    if subtotals:
        val, ev = subtotals[-1]
        inv.set("subtotal", money(val), 0.9, ev)
    if taxes:
        explicit = [t for t in taxes if t[2]]
        if explicit:
            inv.set("tax", money(explicit[-1][0]), 0.9, explicit[-1][1])
        elif len({t[3] for t in taxes}) > 1 and len(taxes) <= 4:
            total_tax = sum((t[0] for t in taxes), Decimal("0"))
            inv.set("tax", money(total_tax), 0.65, " + ".join(t[1].strip() for t in taxes))
            inv.warnings.append("tax is the sum of multiple tax lines")
        else:
            inv.set("tax", money(taxes[-1][0]), 0.88, taxes[-1][1])
    if totals:
        prio, _, val, ev = max(totals, key=lambda t: (t[0], t[1]))
        inv.set("total", money(val), 0.9 if prio >= 3 else 0.75, ev)


def _header_groups(line: str) -> list[str]:
    return [g for g, rx in ITEM_HEADER_GROUPS.items() if rx.search(line)]


def _trailing_numbers(line: str, max_nums: int = 3) -> tuple[str, list[Decimal]]:
    tokens = list(re.finditer(r"\(?-?[$€£¥₹৳]?\s?\d[\d,.']*\)?", line))
    nums: list[Decimal] = []
    cut = len(line.rstrip())
    for m in reversed(tokens):
        if len(nums) >= max_nums:
            break
        if line[m.end():cut].strip(" $€£¥₹৳") != "":
            break
        amts = find_amounts(m.group(0))
        if not amts or len(amts) != 1:
            break
        nums.insert(0, amts[0][0])
        cut = m.start()
    return line[:cut].strip(), nums


def _extract_line_items(doc: _Doc, inv: InvoiceData) -> None:
    items: list[LineItemData] = []
    i = 0
    n = len(doc.lines)
    while i < n:
        groups = _header_groups(doc.lines[i])
        if not ("desc" in groups and len(groups) >= 2 and not find_amounts(doc.lines[i])):
            i += 1
            continue
        header = doc.lines[i]
        max_numeric = max(1, len([g for g in groups if g != "desc"])) if len(groups) >= 3 else 3
        strip_serial = bool(re.match(r"\s*(#|no\b|sl\b|s\.?\s?no|sr\b|item\s*(no|#))", header, re.I))
        page = doc.page_of_line[i]
        i += 1
        while i < n and doc.page_of_line[i] == page:
            line = doc.lines[i]
            if not line.strip() or SKIP_LINE_RE.match(line):
                i += 1
                continue
            label = _label_part(line)
            desc, nums = _trailing_numbers(line, max_numeric)
            if len(nums) < 3 and nums and (
                SUBTOTAL_RE.search(label) or TOTAL_RE.search(label) or
                (TAX_RE.search(label) and not NOT_TAX_RE.search(label))
            ):
                break
            if strip_serial:
                desc = re.sub(r"^\s*\d{1,4}[.)]?\s+", "", desc)
            else:
                desc = re.sub(r"^\s*\d{1,4}[.)]\s+", "", desc)
            desc = clean_name(desc)
            if not nums:
                if items and desc and not STOP_ITEMS_RE.match(desc) and len(desc) < 120:
                    items[-1].description = f"{items[-1].description or ''} {desc}".strip()
                    i += 1
                    continue
                if STOP_ITEMS_RE.search(line):
                    break
                i += 1
                continue
            item = LineItemData(description=desc)
            if len(nums) >= 3:
                item.quantity, item.unit_price, item.amount = nums[-3], nums[-2], money(nums[-1])
            elif len(nums) == 2:
                first, last = nums
                if first == first.to_integral_value() and abs(first) <= 10000 and "qty" in groups:
                    item.quantity, item.amount = first, money(last)
                else:
                    item.unit_price, item.amount = first, money(last)
            else:
                item.amount = money(nums[0])
            items.append(item)
            i += 1
    if items:
        inv.line_items = items
        inv.field_confidence["line_items"] = 0.75
        inv.evidence["line_items"] = f"{len(items)} table row(s)"


def _apply_consistency_boost(inv: InvoiceData) -> None:
    """Arithmetic agreement is strong evidence the OCR'd digits are right."""
    tol = Decimal("0.02")
    if inv.subtotal is not None and inv.tax is not None and inv.total is not None:
        if abs(inv.subtotal + inv.tax - inv.total) <= tol:
            for f in ("subtotal", "tax", "total"):
                inv.field_confidence[f] = max(inv.field_confidence.get(f, 0), 0.97)
    if inv.line_items and all(li.amount is not None for li in inv.line_items):
        s = sum((li.amount for li in inv.line_items), Decimal("0"))
        target = inv.subtotal if inv.subtotal is not None else inv.total
        if target is not None and abs(s - target) <= tol * len(inv.line_items):
            inv.field_confidence["line_items"] = 0.95
            if inv.subtotal is not None:
                inv.field_confidence["subtotal"] = max(inv.field_confidence.get("subtotal", 0), 0.97)


def extract_rules(text: str, *, ocr_confidence: float | None = None, day_first: bool = True) -> InvoiceData:
    doc = _Doc(text)
    inv = InvoiceData(method="rules")
    _extract_invoice_number(doc, inv)
    _extract_date(doc, inv, day_first)
    customer_line = _extract_party(doc, inv, "customer_name")
    if _extract_party(doc, inv, "supplier_name") is None:
        _supplier_fallback(doc, inv, customer_line)
    if inv.supplier_name and inv.customer_name and inv.supplier_name == inv.customer_name:
        inv.set("supplier_name", None, 0.0)
    _extract_amounts(doc, inv)
    code, conf, ev = detect_currency(text)
    if code:
        inv.set("currency", code, conf, ev)
    _extract_line_items(doc, inv)

    if ocr_confidence is not None:
        factor = max(0.5, min(1.0, ocr_confidence / 90.0))
        for f in list(inv.field_confidence):
            inv.field_confidence[f] = round(inv.field_confidence[f] * factor, 3)
    _apply_consistency_boost(inv)
    inv.field_confidence = {k: v for k, v in inv.field_confidence.items() if v > 0}
    return inv


def find_invoice_number(text: str) -> str | None:
    """Cheap helper used by page segmentation."""
    inv = InvoiceData()
    _extract_invoice_number(_Doc(text), inv)
    return inv.invoice_number
