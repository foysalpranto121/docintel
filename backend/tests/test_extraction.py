"""Rule extraction, normalisation, segmentation and spreadsheet mapping."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.extraction.columns import map_columns
from app.extraction.normalize import detect_currency, find_amounts, parse_amount, parse_date
from app.extraction.rules import extract_rules
from app.extraction.spreadsheet_mapper import map_tables
from app.processing import parse_file
from app.processing.pdf import parse_pdf
from app.processing.segmentation import segment_pages
from tests.factories import money

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


@pytest.mark.parametrize("raw,expected", [
    ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("(99.00)", "-99.00"), ("$ 12", "12"),
    ("USD 1,000.00", "1000.00"), ("€1.234.567,89", "1234567.89"), ("12,5", "12.5"), ("3,135,57", "3135.57"),
    ("1,2O0.00", "1200.00"), ("abc", None), ("", None), (None, None), (42, "42"), ("-15.00", "-15.00"),
])
def test_parse_amount(raw, expected):
    v = parse_amount(raw)
    assert (v is None and expected is None) or v == Decimal(expected)


def test_find_amounts_skips_dates_percent_and_ids():
    line = "VAT (15%) on INV-2025 dated 12/03/2025   1,150.00"
    assert [str(v) for v, _ in find_amounts(line)] == ["1150.00"]


@pytest.mark.parametrize("raw,expected", [
    ("2025-03-12", dt.date(2025, 3, 12)), ("12/03/2025", dt.date(2025, 3, 12)), ("03/25/2025", dt.date(2025, 3, 25)),
    ("Mar 12, 2025", dt.date(2025, 3, 12)), ("12 March 2025", dt.date(2025, 3, 12)), ("12-Mar-2025", dt.date(2025, 3, 12)),
    (45731, dt.date(2025, 3, 15)), ("not a date", None),
])
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_currency_detection():
    assert detect_currency("Currency: EUR")[0] == "EUR"
    assert detect_currency("Total BDT 1,000.00 and BDT 50.00")[0] == "BDT"
    assert detect_currency("Total £20.00")[0] == "GBP"
    assert detect_currency("Total 20.00")[0] is None  # never assumed
    code, conf, _ = detect_currency("Currency: BOT")  # OCR slip for BDT
    assert code == "BDT" and conf < 0.6


@pytest.mark.parametrize("layout", ["classic", "modern", "minimal"])
def test_rules_extract_all_layouts(files, settings, layout):
    inv = files.invoice(layout=layout, n_items=5)
    text = parse_pdf(str(files.pdf_for(inv, f"layout_{layout}.pdf")), settings).pages[0].text
    got = extract_rules(text)
    truth = inv.label()
    for f in FIELDS:
        assert str(getattr(got, f)) == str(truth[f]), f
    assert len(got.line_items) == 5
    assert got.line_items[0].amount == inv.line_items[0].amount
    assert all(0 < c <= 1 for c in got.field_confidence.values())
    assert got.evidence["total"]


def test_missing_fields_are_null_not_invented(files, settings):
    inv = files.invoice(layout="classic", n_items=2, missing=["customer_name", "tax", "invoice_date"])
    text = parse_pdf(str(files.pdf_for(inv, "missing.pdf")), settings).pages[0].text
    got = extract_rules(text)
    assert got.customer_name is None and got.tax is None and got.invoice_date is None
    assert got.total == inv.total and got.invoice_number == inv.invoice_number


def test_due_date_is_not_invoice_date():
    text = "ACME LTD   INVOICE\nInvoice No: A-1\nDue Date: 30/04/2025\nTotal   10.00"
    assert extract_rules(text).invoice_date is None or extract_rules(text).invoice_date != dt.date(2025, 4, 30)


def test_tax_id_line_is_not_tax_amount():
    text = "Seller: Foo Ltd\nVAT Reg No: 123456789\nInvoice No: X-9\nSubtotal 100.00\nVAT 15% 15.00\nTotal 115.00"
    got = extract_rules(text)
    assert got.tax == Decimal("15.00") and got.total == Decimal("115.00")


def test_item_named_like_total_is_not_a_total():
    text = ("Invoice No: X-1\nDescription   Qty   Price   Amount\nTax consulting   1   200.00   200.00\n"
            "Total Care Plan   2   50.00   100.00\nSubtotal   300.00\nTax   30.00\nTotal   330.00")
    got = extract_rules(text)
    assert got.tax == Decimal("30.00") and got.total == Decimal("330.00") and len(got.line_items) == 2


def test_ocr_confidence_scales_field_confidence():
    text = "From: Foo Ltd\nInvoice No: X-1\nTotal 10.00"
    clean, noisy = extract_rules(text), extract_rules(text, ocr_confidence=50)
    assert noisy.field_confidence["invoice_number"] < clean.field_confidence["invoice_number"]


def test_multi_invoice_segmentation(files, settings):
    parsed = parse_pdf(str(files.batch_pdf), settings)
    assert parsed.page_count == 4
    segs = segment_pages(parsed.pages)
    assert [s.invoice_number for s in segs] == ["INV-2025-20001", "INV-2025-20002", "INV-2025-20003"]
    assert [(s.page_start, s.page_end) for s in segs] == [(1, 1), (2, 3), (4, 4)]
    two_page = extract_rules(segs[1].text)
    assert len(two_page.line_items) == 40  # items continue across the page break
    assert two_page.total == files.batch_truths[1].total


def test_column_mapping_synonyms_and_fuzzy():
    m = map_columns(["Inv #", "Vendor Name", "Bill To", "Net Amount", "VAT", "Grand Total", "Curr", "Qnty", "Rate"])
    assert m == {"Inv #": "invoice_number", "Vendor Name": "supplier_name", "Bill To": "customer_name",
                 "Net Amount": "subtotal", "VAT": "tax", "Grand Total": "total", "Curr": "currency",
                 "Qnty": "quantity", "Rate": "unit_price"}


def test_spreadsheet_flat_register_groups_line_items(files, settings):
    parsed = parse_file(str(files.xlsx_flat), "xlsx", settings)
    invoices, _ = map_tables(parsed.tables)
    assert [i.invoice_number for i in invoices] == [t.invoice_number for t in files.sheet_truths]
    for got, truth in zip(invoices, files.sheet_truths):
        assert got.total == truth.total and got.invoice_date == truth.invoice_date
        assert len(got.line_items) == len(truth.line_items)
        assert got.field_confidence["total"] >= 0.9 and got.source_ref.startswith("Register rows")


def test_spreadsheet_header_and_item_sheets_are_joined(files, settings):
    parsed = parse_file(str(files.xlsx_two_sheets), "xlsx", settings)
    invoices, _ = map_tables(parsed.tables)
    assert len(invoices) == 3
    assert [len(i.line_items) for i in invoices] == [2, 3, 1]
    assert invoices[0].subtotal == files.sheet_truths[0].subtotal


def test_csv_mapping_with_day_first_dates(files, settings):
    parsed = parse_file(str(files.csv_semicolon_latin1), "csv", settings)
    inv = map_tables(parsed.tables)[0][0]
    assert inv.supplier_name == "Café Müller GmbH" and inv.invoice_number == "INV-2025-60001"
    assert inv.invoice_date is not None


def test_unrecognised_sheet_yields_warning(tmp_path, settings):
    p = tmp_path / "other.csv"
    p.write_text("Name,Age\nAlice,30\n")
    parsed = parse_file(str(p), "csv", settings)
    invoices, warnings = map_tables(parsed.tables)
    assert invoices == [] and "no invoice columns" in warnings[0]


def test_money_helper():
    assert money("1.50") == Decimal("1.50")
