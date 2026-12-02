"""Document processing: type detection, digital PDF, OCR, images, spreadsheets, layout."""
from __future__ import annotations

import numpy as np
import pytest

from app.processing import parse_file
from app.processing.file_detection import detect_file_type, sniff_bytes
from app.processing.layout import Word, words_to_text
from app.processing.ocr import estimate_skew, ocr_image, rotate_bound
from app.processing.pdf import parse_pdf, text_quality
from app.processing.spreadsheet import detect_header_row, parse_spreadsheet
from app.processing.types import CorruptedFileError, EmptyDocumentError, EncryptedFileError, UnsupportedFileError


# ----------------------------------------------------------------------------- detection
@pytest.mark.parametrize("head,name,expected", [
    (b"%PDF-1.7\n", "a.pdf", "pdf"),
    (b"\x89PNG\r\n\x1a\nxxxx", "a.png", "png"),
    (b"\xff\xd8\xff\xe0", "a.jpg", "jpg"),
    (b"II*\x00", "a.tif", "tiff"),
    (b"MM\x00*", "a.tiff", "tiff"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a.xls", "xls"),
    (b"PK\x03\x04", "a.xlsx", "zip"),
    (b"Invoice,Total\n1,2\n", "a.csv", "csv"),
    (b"MZ\x90\x00", "a.exe", None),
    (b"<html><script>", "a.pdf", None),
    (b"col\x00umn", "a.csv", None),  # binary content disguised as CSV
])
def test_sniff_bytes(head, name, expected):
    assert sniff_bytes(head, name) == expected


def test_detect_extension_mismatch(files, tmp_path):
    p = tmp_path / "actually_png.pdf"
    p.write_bytes(files.png.read_bytes())
    det = detect_file_type(str(p), p.name)
    assert det.file_type == "png" and det.extension_mismatch


def test_detect_xlsx_and_corrupt_zip(files):
    assert detect_file_type(str(files.xlsx_flat), "x.xlsx").file_type == "xlsx"
    with pytest.raises(CorruptedFileError):
        detect_file_type(str(files.corrupt_xlsx), "broken.xlsx")


def test_detect_unsupported(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    with pytest.raises(UnsupportedFileError):
        detect_file_type(str(p), p.name)


# ----------------------------------------------------------------------------- PDF
def test_digital_pdf_uses_text_layer(files, settings):
    parsed = parse_pdf(str(files.digital_pdf), settings)
    assert parsed.page_count == 1 and parsed.ocr_page_count == 0
    page = parsed.pages[0]
    assert page.method == "digital"
    assert "INV-2025-00042" in page.text and "Acme Supplies Ltd" in page.text


def test_scanned_pdf_falls_back_to_ocr(files, settings):
    parsed = parse_pdf(str(files.scanned_pdf), settings)
    page = parsed.pages[0]
    assert page.method == "ocr" and page.ocr_confidence and page.ocr_confidence > 60
    assert "SI-2025-77001" in page.text


def test_hybrid_pdf_per_page_decision(files, settings):
    parsed = parse_pdf(str(files.hybrid_pdf), settings)
    assert [p.method for p in parsed.pages] == ["digital", "ocr"]
    assert "INV-2025-10001" in parsed.pages[0].text and "INV-2025-10002" in parsed.pages[1].text


def test_progress_callback_reports_pages(files, settings):
    calls = []
    parse_pdf(str(files.batch_pdf), settings, progress=lambda d, t, s: calls.append((d, t)))
    assert calls and calls[-1][0] == calls[-1][1]


def test_encrypted_pdf(files, settings):
    with pytest.raises(EncryptedFileError):
        parse_pdf(str(files.encrypted_pdf), settings)


def test_truncated_pdf_is_corrupted(files, settings):
    with pytest.raises((CorruptedFileError, EmptyDocumentError)):
        parse_pdf(str(files.truncated_pdf), settings)


def test_text_quality_detects_garbage_layer():
    assert text_quality("Invoice No: INV-1 Total 100.00") > 0.9
    assert text_quality("  ▯▯▯") < 0.5


# ----------------------------------------------------------------------------- OCR / images
def test_layout_reconstruction_keeps_columns():
    words = [Word(10, 10, 60, 20, "Subtotal"), Word(300, 11, 360, 21, "1,000.00"),
             Word(10, 30, 40, 40, "Tax"), Word(300, 30, 350, 40, "150.00")]
    assert words_to_text(words) == "Subtotal   1,000.00\nTax   150.00"


def test_skew_estimation(files):
    from evaluation import synth

    page = synth.rasterize_pdf(files.digital_pdf.read_bytes(), dpi=100)[0]
    skewed = rotate_bound(page, 3.0)
    assert abs(estimate_skew(skewed) + 3.0) < 0.6  # correction angle is the negative


def test_png_ocr(files, settings):
    parsed = parse_file(str(files.png), "png", settings)
    assert parsed.pages[0].method == "ocr"
    assert "INV-2025-30003" in parsed.pages[0].text


def test_poor_quality_jpeg_ocr(files, settings):
    parsed = parse_file(str(files.jpg), "jpg", settings)
    assert "Delta Office Solutions" in parsed.pages[0].text


def test_multipage_tiff(files, settings):
    parsed = parse_file(str(files.tiff_multipage), "tiff", settings)
    assert parsed.page_count == 2 and all(p.method == "ocr" for p in parsed.pages)
    assert "Page 2 of 2" in parsed.pages[1].text


def test_rotated_scan_is_recovered(files, settings):
    parsed = parse_file(str(files.rotated_png), "png", settings)
    assert "INV-2025-30003" in parsed.pages[0].text


def test_blank_image_is_empty_document(files, settings):
    with pytest.raises(EmptyDocumentError):
        parse_file(str(files.blank_png), "png", settings)


def test_truncated_image_is_corrupted(files, settings, tmp_path):
    p = tmp_path / "cut.png"
    p.write_bytes(files.png.read_bytes()[:5000])
    with pytest.raises(CorruptedFileError):
        parse_file(str(p), "png", settings)


def test_ocr_image_on_numpy_array():
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("L", (1400, 300), 255)
    ImageDraw.Draw(im).text((40, 110), "Invoice No: INV-777", fill=0, font=ImageFont.load_default(size=56))
    res = ocr_image(np.asarray(im))
    assert "INV-777" in res.text.replace(" ", "")


# ----------------------------------------------------------------------------- spreadsheets
def test_xlsx_header_detection_with_title_rows(files, settings):
    parsed = parse_spreadsheet(str(files.xlsx_flat), "xlsx", settings)
    table = parsed.tables[0]
    assert table.header_row_index == 2  # two title rows above the header
    assert "Invoice No" in table.columns and len(table.rows) == 6


def test_xlsx_multiple_sheets(files, settings):
    parsed = parse_spreadsheet(str(files.xlsx_two_sheets), "xlsx", settings)
    assert [p.sheet_name for p in parsed.pages] == ["Invoices", "Line Items"]
    assert len(parsed.tables) == 2


def test_legacy_xls(files, settings):
    parsed = parse_spreadsheet(str(files.xls), "xls", settings)
    assert len(parsed.tables[0].rows) == 6


def test_csv_semicolon_latin1(files, settings):
    parsed = parse_spreadsheet(str(files.csv_semicolon_latin1), "csv", settings)
    row = parsed.tables[0].rows[0]
    assert row["Vendor"] == "Café Müller GmbH"


def test_csv_with_malformed_lines(tmp_path, settings):
    p = tmp_path / "bad.csv"
    p.write_text("Invoice No,Total\nA-1,100.00\nA-2,200.00,EXTRA,COLS\nA-3,300.00\n")
    parsed = parse_spreadsheet(str(p), "csv", settings)
    assert len(parsed.tables[0].rows) == 2
    assert any("malformed" in w for w in parsed.warnings)


def test_empty_csv(tmp_path, settings):
    p = tmp_path / "empty.csv"
    p.write_text("\n\n")
    with pytest.raises(EmptyDocumentError):
        parse_spreadsheet(str(p), "csv", settings)


def test_corrupt_xlsx(files, settings):
    with pytest.raises(CorruptedFileError):
        parse_spreadsheet(str(files.corrupt_xlsx), "xlsx", settings)


def test_header_row_scoring():
    import pandas as pd

    df = pd.DataFrame([["Report", None], [None, None], ["Invoice Number", "Total"], ["A1", 10]])
    assert detect_header_row(df) == 2
