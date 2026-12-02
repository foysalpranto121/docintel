"""Map parsed spreadsheet tables to invoices.

Handles the common shapes of finance spreadsheets:
1. one row per invoice (header-level columns only),
2. one row per line item with invoice columns repeated (grouped by invoice number),
3. a header sheet + a line-item sheet joined by invoice number,
across any number of sheets in the workbook.
"""
from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal
from typing import Any

from app.extraction.columns import HEADER_FIELDS, LINE_ITEM_FIELDS, map_columns
from app.extraction.normalize import (
    clean_name,
    money,
    norm_invoice_number,
    normalize_currency,
    parse_amount,
    parse_date,
)
from app.extraction.schema import InvoiceData, LineItemData
from app.processing.types import TableData

STRUCTURED_CONFIDENCE = 0.95


def _parse_field(field: str, value: Any, day_first: bool):
    if value is None:
        return None
    if field == "invoice_number":
        s = str(value).strip()
        if s.endswith(".0") and s[:-2].isdigit():
            s = s[:-2]  # numeric cell read as float
        return s or None
    if field == "invoice_date":
        return parse_date(value, day_first)
    if field in ("supplier_name", "customer_name", "description"):
        return clean_name(str(value))
    if field in ("subtotal", "tax", "total", "amount"):
        return money(parse_amount(value))
    if field in ("quantity", "unit_price"):
        return parse_amount(value)
    if field == "currency":
        return normalize_currency(value)
    return value


def map_tables(tables: list[TableData], day_first: bool = True) -> tuple[list[InvoiceData], list[str]]:
    warnings: list[str] = []
    invoices: OrderedDict[str, InvoiceData] = OrderedDict()
    row_refs: dict[str, list[str]] = {}
    unkeyed: list[InvoiceData] = []

    for table in tables:
        mapping = map_columns(table.columns)
        fields = set(mapping.values())
        if not fields & (HEADER_FIELDS | LINE_ITEM_FIELDS):
            warnings.append(f"sheet '{table.sheet_name}': no invoice columns recognised")
            continue
        has_items = bool(fields & {"description", "quantity", "unit_price"})
        has_amount_col = "amount" in fields
        for r_index, row in enumerate(table.rows):
            excel_row = table.row_numbers[r_index] if table.row_numbers else table.header_row_index + 2 + r_index
            values = {mapping[c]: _parse_field(mapping[c], v, day_first) for c, v in row.items() if c in mapping}
            if all(v is None for v in values.values()):
                continue
            number = values.get("invoice_number")
            key = norm_invoice_number(number) if number else None
            if key:
                inv = invoices.get(key)
                if inv is None:
                    inv = InvoiceData(method="spreadsheet")
                    invoices[key] = inv
                    row_refs[key] = []
            else:
                # Rows without an invoice number: a standalone invoice if it carries header data,
                # otherwise a line item of the previous invoice in this sheet.
                if any(values.get(f) is not None for f in ("total", "supplier_name", "invoice_date")) or not invoices:
                    inv = InvoiceData(method="spreadsheet")
                    unkeyed.append(inv)
                    key = f"__row{len(unkeyed)}"
                    row_refs[key] = []
                else:
                    key = next(reversed(invoices))
                    inv = invoices[key]
            row_refs.setdefault(key, []).append(f"{table.sheet_name}!{excel_row}")
            for f in HEADER_FIELDS:
                v = values.get(f)
                if v is not None and getattr(inv, f) is None:
                    inv.set(f, v, STRUCTURED_CONFIDENCE, f"{table.sheet_name} row {excel_row}")
                elif v is not None and getattr(inv, f) != v and f not in ("invoice_number",):
                    inv.warnings.append(f"{f} differs between rows ({getattr(inv, f)} vs {v})")
            if has_items:
                item = LineItemData(
                    description=values.get("description"),
                    quantity=values.get("quantity"),
                    unit_price=values.get("unit_price"),
                    amount=values.get("amount") if has_amount_col else None,
                )
                if any(x is not None for x in item.model_dump().values()):
                    inv.line_items.append(item)

    result: list[InvoiceData] = []
    for key, inv in list(invoices.items()) + [(f"__row{i + 1}", inv) for i, inv in enumerate(unkeyed)]:
        refs = row_refs.get(key, [])
        if refs:
            sheet = refs[0].split("!")[0]
            rows = [int(r.split("!")[1]) for r in refs if r.startswith(sheet + "!")]
            inv.source_ref = f"{sheet} rows {min(rows)}-{max(rows)}" if rows else refs[0]
            if len({r.split('!')[0] for r in refs}) > 1:
                inv.source_ref += f" (+{len({r.split('!')[0] for r in refs}) - 1} sheet)"
        if inv.line_items:
            inv.field_confidence["line_items"] = STRUCTURED_CONFIDENCE
            # Line-level totals only: if no subtotal column exists we do NOT invent one.
        result.append(inv)
    return result, warnings


def line_items_sum(items: list[LineItemData]) -> Decimal | None:
    if not items or any(i.amount is None for i in items):
        return None
    return sum((i.amount for i in items), Decimal("0"))
