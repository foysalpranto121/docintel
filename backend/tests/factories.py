"""Builds sample documents with known ground truth for tests."""
from __future__ import annotations

import random
from decimal import Decimal
from functools import cached_property
from pathlib import Path

from evaluation import synth
from evaluation.synth import InvoiceTruth


class SampleFiles:
    def __init__(self, root: Path):
        self.root = root
        self.rng = random.Random(1234)

    def _write(self, name: str, data: bytes) -> Path:
        p = self.root / name
        p.write_bytes(data)
        return p

    def invoice(self, **kw) -> InvoiceTruth:
        return synth.random_invoice(self.rng, **kw)

    # ------------------------------------------------------------------ PDFs
    @cached_property
    def classic(self) -> InvoiceTruth:
        return self.invoice(layout="classic", n_items=4, number="INV-2025-00042", supplier="Acme Supplies Ltd")

    @cached_property
    def digital_pdf(self) -> Path:
        return self._write("classic.pdf", synth.render_pdf([self.classic]))

    def pdf_for(self, inv: InvoiceTruth, name: str) -> Path:
        return self._write(name, synth.render_pdf([inv]))

    @cached_property
    def scanned_pdf_truth(self) -> InvoiceTruth:
        return self.invoice(layout="modern", n_items=3, number="SI-2025-77001")

    @cached_property
    def scanned_pdf(self) -> Path:
        pages = synth.rasterize_pdf(synth.render_pdf([self.scanned_pdf_truth]), dpi=200)
        img = synth.degrade(pages[0], random.Random(5), "medium")
        return self._write("scanned.pdf", synth.images_to_pdf([img]))

    @cached_property
    def hybrid_pdf(self) -> Path:
        """Page 1 digital text, page 2 a scanned image."""
        import pymupdf

        inv_a = self.invoice(layout="classic", n_items=2, number="INV-2025-10001")
        inv_b = self.invoice(layout="minimal", n_items=2, number="INV-2025-10002")
        digital = pymupdf.open(stream=synth.render_pdf([inv_a]), filetype="pdf")
        scan_img = synth.degrade(synth.rasterize_pdf(synth.render_pdf([inv_b]))[0], random.Random(2), "light")
        scanned = pymupdf.open(stream=synth.images_to_pdf([scan_img]), filetype="pdf")
        digital.insert_pdf(scanned)
        data = digital.tobytes()
        return self._write("hybrid.pdf", data)

    @cached_property
    def batch_truths(self) -> list[InvoiceTruth]:
        return [
            self.invoice(layout="classic", n_items=3, number="INV-2025-20001"),
            self.invoice(layout="modern", n_items=40, number="INV-2025-20002"),  # spans 2 pages
            self.invoice(layout="minimal", n_items=5, number="INV-2025-20003"),
        ]

    @cached_property
    def batch_pdf(self) -> Path:
        return self._write("batch.pdf", synth.render_pdf(self.batch_truths, items_per_page=24))

    @cached_property
    def encrypted_pdf(self) -> Path:
        import pymupdf

        doc = pymupdf.open(stream=synth.render_pdf([self.classic]), filetype="pdf")
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
        return self._write("encrypted.pdf", data)

    @cached_property
    def truncated_pdf(self) -> Path:
        data = synth.render_pdf([self.classic])
        return self._write("truncated.pdf", data[: len(data) // 3])

    # ------------------------------------------------------------------ images
    @cached_property
    def png_truth(self) -> InvoiceTruth:
        return self.invoice(layout="classic", n_items=3, number="INV-2025-30003", supplier="Delta Office Solutions")

    def scan(self, inv: InvoiceTruth, fmt: str, level: str = "medium", seed: int = 3) -> bytes:
        page = synth.rasterize_pdf(synth.render_pdf([inv]), dpi=200)[0]
        return synth.encode_image(synth.degrade(page, random.Random(seed), level), fmt)

    @cached_property
    def png(self) -> Path:
        return self._write("scan.png", self.scan(self.png_truth, "png"))

    @cached_property
    def jpg(self) -> Path:
        return self._write("photo.jpg", self.scan(self.png_truth, "jpg", "heavy"))

    @cached_property
    def tiff_multipage(self) -> Path:
        inv = self.invoice(layout="minimal", n_items=40, number="INV-2025-40004")
        pages = synth.rasterize_pdf(synth.render_pdf([inv], items_per_page=24), dpi=200)
        return self._write("multi.tiff", synth.encode_multipage_tiff(
            [synth.degrade(p, random.Random(i), "light") for i, p in enumerate(pages)]))

    @cached_property
    def rotated_png(self) -> Path:
        import numpy as np

        page = synth.rasterize_pdf(synth.render_pdf([self.png_truth]), dpi=200)[0]
        return self._write("rotated.png", synth.encode_image(np.ascontiguousarray(np.rot90(page)), "png"))

    @cached_property
    def blank_png(self) -> Path:
        import numpy as np

        return self._write("blank.png", synth.encode_image(np.full((1100, 850), 255, dtype=np.uint8), "png"))

    # ------------------------------------------------------------------ spreadsheets
    @cached_property
    def sheet_truths(self) -> list[InvoiceTruth]:
        return [self.invoice(layout="classic", n_items=n, number=f"INV-2025-5000{i}") for i, n in enumerate((2, 3, 1), 1)]

    @cached_property
    def xlsx_flat(self) -> Path:
        cols, rows = synth.flat_rows(self.sheet_truths)
        return self._write("register.xlsx", synth.write_xlsx({"Register": (cols, rows)}, title_rows=2))

    @cached_property
    def xlsx_two_sheets(self) -> Path:
        return self._write("workbook.xlsx", synth.write_xlsx({
            "Invoices": synth.header_rows(self.sheet_truths), "Line Items": synth.item_rows(self.sheet_truths)}))

    @cached_property
    def xls(self) -> Path:
        return self._write("legacy.xls", synth.write_xls(*synth.flat_rows(self.sheet_truths)))

    @cached_property
    def csv_semicolon_latin1(self) -> Path:
        truths = [self.invoice(layout="classic", n_items=1, number="INV-2025-60001", supplier="Café Müller GmbH")]
        cols, rows = synth.header_rows(truths, date_style="dmy")
        return self._write("ledger.csv", synth.write_csv(cols, rows, delimiter=";", encoding="latin-1"))

    @cached_property
    def corrupt_xlsx(self) -> Path:
        return self._write("broken.xlsx", b"PK\x03\x04" + b"\x00garbage" * 200)


def money(s: str | Decimal | None) -> Decimal | None:
    return None if s is None else Decimal(str(s))
