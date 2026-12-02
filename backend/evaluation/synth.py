"""Synthetic invoice generator with ground-truth labels.

Produces realistic business documents in every supported format, from the
same ground truth, so extraction accuracy can be measured objectively:

* digital PDFs in three distinct layouts (label wording, column layout,
  date/amount/currency formats differ),
* multi-page invoices (item table continues on page 2 with repeated header),
* multi-invoice batch PDFs (e.g. 1,000 pages),
* "scanned" variants: rasterised and degraded (skew, blur, noise, low
  contrast, JPEG artefacts) as image-only PDF, PNG, JPG and (multi-page) TIFF,
* spreadsheets: flat line-item registers, header+lines workbooks, CSV with
  different delimiters/encodings, legacy XLS,
* invoices with missing fields and with injected arithmetic errors.
"""
from __future__ import annotations

import datetime as dt
import io
import random
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import numpy as np

SUPPLIERS = [
    "Acme Supplies Ltd", "Bengal Steel Industries Ltd", "Northwind Traders LLC", "Globex Corporation",
    "Delta Office Solutions", "Meghna Packaging Pvt Ltd", "Blue River Logistics Inc", "Orion Electronics GmbH",
    "Summit Paper Company", "Padma Textiles Limited", "Vertex IT Services", "Greenleaf Agro Enterprises",
    "Harbor Marine Supplies Co.", "Crescent Pharma Ltd", "Atlas Building Materials Inc", "Sunrise Printing Services",
]
CUSTOMERS = [
    "Beta Retail Group", "Dhaka Trading House Ltd", "Contoso Manufacturing", "Initech Holdings",
    "Riverbank Hospital", "Gulshan Foods Ltd", "Pioneer Construction Co.", "Lakeside University",
    "Metro Pharmacy Chain", "Evergreen Hotels Ltd", "Skyline Telecom", "Coastal Fisheries Ltd",
]
ITEMS = [
    "A4 Copy Paper (500 sheets)", "Laser Printer Toner Black", "Steel Rod 12mm", "Cement Bag 50kg",
    "Network Switch 24-port", "Office Chair Ergonomic", "Cotton Fabric Roll", "Cardboard Box Large",
    "Annual Software License", "IT Support (hours)", "Delivery Charges", "Installation Service",
    "LED Panel Light 40W", "Hand Sanitizer 5L", "Safety Helmet", "Copper Cable 2.5mm (100m)",
    "Consulting Services", "Marine Paint 20L", "Fertilizer Urea 50kg", "Surgical Gloves (box)",
    "Printing Brochures (1000)", "Water Pump 1HP", "Ceramic Tiles (box)", "Laptop 14in i5",
    "Wireless Mouse", "Monitor 24in", "Packaging Tape", "Diesel Generator Service",
]
LAYOUTS = ["classic", "modern", "minimal"]
# Held-out layout: NEVER used while developing the rule extractor. Different label wording
# ("Seller", "Bill No.", "Issued", "Buyer", "Net", "Sales Tax", "Amount Payable"),
# ISO dates, quantity-first item table, currency stated only in a footer sentence.
HOLDOUT_LAYOUT = "ledger"
TAX_RATES = [Decimal("0.05"), Decimal("0.075"), Decimal("0.10"), Decimal("0.15"), Decimal("0.20")]
CENT = Decimal("0.01")


def q2(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class LineItemTruth:
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


@dataclass
class InvoiceTruth:
    invoice_number: str
    invoice_date: dt.date | None
    supplier_name: str
    customer_name: str | None
    subtotal: Decimal
    tax: Decimal | None
    total: Decimal
    currency: str
    tax_rate: Decimal | None
    line_items: list[LineItemTruth]
    layout: str = "classic"
    injected_error: str | None = None  # TOTAL_MISMATCH | LINE_ITEM_MISMATCH
    missing: list[str] = field(default_factory=list)

    def label(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("subtotal", "tax", "total", "tax_rate"):
            d[k] = None if d[k] is None else str(d[k])
        d["invoice_date"] = self.invoice_date.isoformat() if self.invoice_date else None
        d["line_items"] = [
            {k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(li).items()} for li in self.line_items
        ]
        return d


def random_invoice(rng: random.Random, *, layout: str | None = None, n_items: int | None = None,
                   missing: list[str] | None = None, inject_error: str | None = None,
                   number: str | None = None, supplier: str | None = None) -> InvoiceTruth:
    layout = layout or rng.choice(LAYOUTS)
    n_items = n_items or rng.randint(1, 8)
    items = []
    for _ in range(n_items):
        qty = Decimal(rng.choice([1, 1, 2, 3, 4, 5, 6, 10, 12, 20, 25, 50]))
        price = q2(Decimal(rng.randint(250, 150000)) / 100)
        items.append(LineItemTruth(rng.choice(ITEMS), qty, price, q2(qty * price)))
    if inject_error == "LINE_ITEM_MISMATCH":
        li = items[0]
        li.amount = q2(li.amount + Decimal(rng.choice([10, 25, 100])))
    subtotal = sum((li.amount for li in items), Decimal(0))
    missing = list(missing or [])
    rate = None if "tax" in missing else rng.choice(TAX_RATES)
    tax = None if rate is None else q2(subtotal * rate)
    total = subtotal + (tax or 0)
    if inject_error == "TOTAL_MISMATCH":
        total = q2(total + Decimal(rng.choice([1, 10, 50, 100, 250])))
    currency = {
        "classic": rng.choice(["USD", "EUR", "GBP", "BDT", "INR"]),
        "modern": rng.choice(["USD", "EUR", "GBP"]),
        "minimal": rng.choice(["BDT", "USD", "AED", "INR"]),
        "ledger": rng.choice(["USD", "EUR", "SGD", "BDT"]),
    }[layout]
    year = rng.choice([2024, 2025, 2026])
    date = dt.date(year, rng.randint(1, 12), rng.randint(1, 28))
    if date > dt.date.today():
        date = date.replace(year=2025)
    prefix = rng.choice(["INV", "INV", "BL", "SI", "TX"])
    number = number or f"{prefix}-{year}-{rng.randint(1, 99999):05d}"
    return InvoiceTruth(
        invoice_number=number,
        invoice_date=None if "invoice_date" in missing else date,
        supplier_name=supplier or rng.choice(SUPPLIERS),
        customer_name=None if "customer_name" in missing else rng.choice(CUSTOMERS),
        subtotal=subtotal, tax=tax, total=total, currency=currency, tax_rate=rate,
        line_items=items, layout=layout, injected_error=inject_error, missing=missing,
    )


# ============================================================================ formatting
SYMBOL = {"USD": "$", "EUR": "€", "GBP": "£"}


def fmt_money(inv: InvoiceTruth, d: Decimal) -> str:
    s = f"{d:,.2f}"
    if inv.layout == "modern":
        return f"{SYMBOL[inv.currency]}{s}"
    if inv.layout == "minimal":
        return f"{inv.currency} {s}"
    return s


def fmt_date(inv: InvoiceTruth) -> str:
    d = inv.invoice_date
    assert d is not None
    return {"classic": d.strftime("%d/%m/%Y"), "modern": d.strftime("%b %d, %Y"),
            "minimal": d.strftime("%d %B %Y"), "ledger": d.isoformat()}[inv.layout]


# ============================================================================ PDF rendering
def _draw_invoice_pages(c, inv: InvoiceTruth, items_per_page: int, rng: random.Random) -> int:
    from reportlab.lib.pagesizes import letter

    W, H = letter
    chunks = [inv.line_items[i:i + items_per_page] for i in range(0, len(inv.line_items), items_per_page)] or [[]]
    n_pages = len(chunks)
    address = f"{rng.randint(1, 250)} {rng.choice(['Market Road', 'Industrial Area', 'Station Street', 'Lake View Ave'])}"
    city = rng.choice(["Dhaka 1212", "Chattogram 4000", "London EC1A 1BB", "Berlin 10115", "New York, NY 10001"])
    for p, chunk in enumerate(chunks, start=1):
        y = H - 60
        if inv.layout == "classic":
            c.setFont("Helvetica-Bold", 18)
            c.drawString(50, y, inv.supplier_name)
            c.setFont("Helvetica", 9)
            c.drawString(50, y - 16, address)
            c.drawString(50, y - 28, city)
            c.drawString(50, y - 40, f"VAT Reg No: {rng.randint(100000000, 999999999)}")
            c.setFont("Helvetica-Bold", 22)
            c.drawRightString(W - 50, y, "INVOICE")
            c.setFont("Helvetica", 10)
            c.drawString(360, y - 28, f"Invoice No: {inv.invoice_number}")
            if inv.invoice_date:
                c.drawString(360, y - 42, f"Invoice Date: {fmt_date(inv)}")
            c.drawString(360, y - 56, f"Currency: {inv.currency}")
            y -= 100
            if inv.customer_name:
                c.setFont("Helvetica-Bold", 10)
                c.drawString(50, y, "Bill To:")
                c.setFont("Helvetica", 10)
                c.drawString(50, y - 14, inv.customer_name)
                c.drawString(50, y - 26, "Accounts Payable Department")
            y -= 60
            cols = [(50, "Description", "l"), (340, "Qty", "r"), (440, "Unit Price", "r"), (560, "Amount", "r")]
        elif inv.layout == "modern":
            c.setFont("Helvetica-Bold", 20)
            c.drawString(50, y, "TAX INVOICE")
            c.setFont("Helvetica", 10)
            c.drawRightString(W - 50, y, f"Invoice #: {inv.invoice_number}")
            if inv.invoice_date:
                c.drawRightString(W - 50, y - 14, f"Date: {fmt_date(inv)}")
            c.drawRightString(W - 50, y - 28, f"Due Date: {(inv.invoice_date or dt.date(2025, 1, 1)) + dt.timedelta(days=30):%b %d, %Y}")
            y -= 60
            c.setFont("Helvetica-Bold", 10)
            c.drawString(50, y, "From:")
            if inv.customer_name:
                c.drawString(320, y, "Bill To:")
            c.setFont("Helvetica", 10)
            c.drawString(50, y - 14, inv.supplier_name)
            c.drawString(50, y - 26, address)
            if inv.customer_name:
                c.drawString(320, y - 14, inv.customer_name)
                c.drawString(320, y - 26, city)
            y -= 70
            cols = [(50, "#", "l"), (75, "Item Description", "l"), (350, "Qty", "r"), (450, "Rate", "r"),
                    (560, "Line Total", "r")]
        elif inv.layout == HOLDOUT_LAYOUT:
            c.setFont("Helvetica-Bold", 12)
            c.drawString(50, y, f"Seller: {inv.supplier_name}")
            c.setFont("Helvetica", 10)
            c.drawRightString(W - 50, y, f"Bill No. {inv.invoice_number}")
            if inv.invoice_date:
                c.drawRightString(W - 50, y - 14, f"Issued: {fmt_date(inv)}")
            c.drawString(50, y - 14, address)
            if inv.customer_name:
                c.drawString(50, y - 40, f"Buyer: {inv.customer_name}")
            y -= 80
            cols = [(70, "Qty", "r"), (90, "Item", "l"), (450, "Rate", "r"), (560, "Amount", "r")]
        else:  # minimal
            c.setFont("Helvetica-Bold", 14)
            c.drawString(50, y, "BILL / INVOICE")
            c.setFont("Helvetica", 10)
            c.drawString(50, y - 22, f"Supplier: {inv.supplier_name}")
            if inv.customer_name:
                c.drawString(50, y - 36, f"Customer: {inv.customer_name}")
            c.drawString(50, y - 50, f"Inv No. {inv.invoice_number}")
            if inv.invoice_date:
                c.drawString(50, y - 64, f"Dated: {fmt_date(inv)}")
            y -= 100
            cols = [(50, "Particulars", "l"), (330, "Quantity", "r"), (440, "Price", "r"), (560, "Amount", "r")]

        if p > 1:
            c.setFont("Helvetica-Oblique", 9)
            c.drawString(50, y + 16, f"(continued) Invoice {inv.invoice_number}")
        c.setFont("Helvetica-Bold", 10)
        for x, title, align in cols:
            (c.drawString if align == "l" else c.drawRightString)(x, y, title)
        c.line(50, y - 4, 560, y - 4)
        y -= 18
        c.setFont("Helvetica", 10)
        start_idx = (p - 1) * items_per_page
        for k, li in enumerate(chunk, start=start_idx + 1):
            row = [li.description, f"{li.quantity:g}", f"{li.unit_price:,.2f}", f"{li.amount:,.2f}"]
            if inv.layout == "modern":
                row = [str(k)] + row
            elif inv.layout == HOLDOUT_LAYOUT:
                row = [row[1], row[0], row[2], row[3]]
            for (x, _, align), val in zip(cols, row):
                (c.drawString if align == "l" else c.drawRightString)(x, y, val)
            y -= 15
        if p == n_pages:
            y -= 10
            c.line(330, y + 8, 560, y + 8)
            labels = {
                "classic": ("Subtotal", f"VAT ({float((inv.tax_rate or 0) * 100):g}%)", "Total"),
                "modern": ("Sub Total", f"Tax {float((inv.tax_rate or 0) * 100):g}%", f"Grand Total ({inv.currency})"),
                "minimal": ("Net Amount", "GST", "Amount Due"),
                "ledger": ("Net", "Sales Tax", "Amount Payable"),
            }[inv.layout]
            rows = [(labels[0], inv.subtotal)]
            if inv.tax is not None:
                rows.append((labels[1], inv.tax))
            rows.append((labels[2], inv.total))
            for i, (lab, val) in enumerate(rows):
                c.setFont("Helvetica-Bold" if i == len(rows) - 1 else "Helvetica", 10)
                c.drawString(340, y, lab)
                c.drawRightString(560, y, fmt_money(inv, val))
                y -= 16
            if inv.layout == HOLDOUT_LAYOUT:
                c.setFont("Helvetica", 9)
                c.drawString(50, 95, f"All amounts in {inv.currency}.")
            c.setFont("Helvetica", 8)
            c.drawString(50, 80, "Payment terms: Net 30. Please quote the invoice number with your payment.")
            c.drawString(50, 68, "Thank you for your business.")
        c.setFont("Helvetica", 8)
        c.drawRightString(W - 50, 40, f"Page {p} of {n_pages}")
        c.showPage()
    return n_pages


def render_pdf(invoices: list[InvoiceTruth], items_per_page: int = 24, seed: int = 0) -> bytes:
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import letter

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setTitle("Invoice")
    rng = random.Random(seed)
    for inv in invoices:
        _draw_invoice_pages(c, inv, items_per_page, rng)
    c.save()
    return buf.getvalue()


# ============================================================================ scanning
def degrade(img: np.ndarray, rng: random.Random, level: str = "medium") -> np.ndarray:
    """Simulate a scanner / phone capture: skew, blur, noise, contrast, speckles."""
    import cv2

    p = {"light": (1.0, 0, 6, 0.95), "medium": (2.0, 1, 12, 0.85), "heavy": (3.0, 1, 20, 0.7)}[level]
    max_angle, blur, noise_sigma, contrast = p
    out = img.astype(np.float32)
    out = 255 - (255 - out) * contrast  # washed-out ink
    out += rng.uniform(-10, 10)  # brightness shift
    h, w = out.shape[:2]
    angle = rng.uniform(-max_angle, max_angle)
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    out = cv2.warpAffine(out, m, (w, h), borderValue=235)
    if blur:
        out = cv2.GaussianBlur(out, (3, 3), 0)
    nrng = np.random.default_rng(rng.randint(0, 2**31))
    out += nrng.normal(0, noise_sigma, out.shape)
    speck = nrng.random(out.shape) < 0.0008
    out[speck] = 0
    return np.clip(out, 0, 255).astype(np.uint8)


def rasterize_pdf(pdf_bytes: bytes, dpi: int = 200) -> list[np.ndarray]:
    import pymupdf

    pages = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
            pages.append(np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy())
    return pages


def images_to_pdf(images: list[np.ndarray], dpi: int = 200, jpeg_quality: int = 70) -> bytes:
    import pymupdf
    from PIL import Image

    doc = pymupdf.open()
    for arr in images:
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="JPEG", quality=jpeg_quality)
        h, w = arr.shape[:2]
        page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
        page.insert_image(page.rect, stream=buf.getvalue())
    out = doc.tobytes(deflate=True)
    doc.close()
    return out


def encode_image(arr: np.ndarray, fmt: str, jpeg_quality: int = 60) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    im = Image.fromarray(arr)
    if fmt == "jpg":
        im.save(buf, format="JPEG", quality=jpeg_quality)
    elif fmt == "png":
        im.save(buf, format="PNG", optimize=True)
    else:
        im.save(buf, format="TIFF", compression="tiff_lzw")
    return buf.getvalue()


def encode_multipage_tiff(arrs: list[np.ndarray]) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    ims = [Image.fromarray(a) for a in arrs]
    ims[0].save(buf, format="TIFF", save_all=True, append_images=ims[1:], compression="tiff_lzw")
    return buf.getvalue()


# ============================================================================ spreadsheets
def _sheet_date(inv: InvoiceTruth, style: str):
    if inv.invoice_date is None:
        return None
    return {"native": inv.invoice_date, "iso": inv.invoice_date.isoformat(),
            "dmy": inv.invoice_date.strftime("%d/%m/%Y")}[style]


def flat_rows(invoices: list[InvoiceTruth], date_style: str = "native") -> tuple[list[str], list[list[Any]]]:
    cols = ["Invoice No", "Invoice Date", "Supplier", "Customer", "Description", "Qty", "Unit Price", "Line Total",
            "Subtotal", "VAT", "Total", "Currency"]
    rows = []
    for inv in invoices:
        for li in inv.line_items:
            rows.append([inv.invoice_number, _sheet_date(inv, date_style), inv.supplier_name, inv.customer_name,
                         li.description, float(li.quantity), float(li.unit_price), float(li.amount),
                         float(inv.subtotal), None if inv.tax is None else float(inv.tax), float(inv.total),
                         inv.currency])
    return cols, rows


def header_rows(invoices: list[InvoiceTruth], date_style: str = "native") -> tuple[list[str], list[list[Any]]]:
    cols = ["Invoice Number", "Date", "Vendor", "Client", "Net Amount", "Tax Amount", "Grand Total", "Currency"]
    rows = [[inv.invoice_number, _sheet_date(inv, date_style), inv.supplier_name, inv.customer_name,
             float(inv.subtotal), None if inv.tax is None else float(inv.tax), float(inv.total), inv.currency]
            for inv in invoices]
    return cols, rows


def item_rows(invoices: list[InvoiceTruth]) -> tuple[list[str], list[list[Any]]]:
    cols = ["Invoice Number", "Item", "Quantity", "Rate", "Amount"]
    rows = [[inv.invoice_number, li.description, float(li.quantity), float(li.unit_price), float(li.amount)]
            for inv in invoices for li in inv.line_items]
    return cols, rows


def write_xlsx(sheets: dict[str, tuple[list[str], list[list[Any]]]], title_rows: int = 0) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for name, (cols, rows) in sheets.items():
        ws = wb.create_sheet(name)
        for t in range(title_rows):
            ws.append(["Purchase Register — Accounts Payable" if t == 0 else None])
        ws.append(cols)
        for r in rows:
            ws.append(r)
        for col_cells in ws.iter_cols(min_row=title_rows + 2):
            for cell in col_cells:
                if isinstance(cell.value, dt.date):
                    cell.number_format = "DD/MM/YYYY"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write_xls(cols: list[str], rows: list[list[Any]]) -> bytes:
    import xlwt

    wb = xlwt.Workbook()
    ws = wb.add_sheet("Register")
    date_style = xlwt.easyxf(num_format_str="DD/MM/YYYY")
    for j, c in enumerate(cols):
        ws.write(0, j, c)
    for i, r in enumerate(rows, start=1):
        for j, v in enumerate(r):
            if isinstance(v, dt.date):
                ws.write(i, j, dt.datetime(v.year, v.month, v.day), date_style)
            elif v is not None:
                ws.write(i, j, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write_csv(cols: list[str], rows: list[list[Any]], delimiter: str = ",", encoding: str = "utf-8") -> bytes:
    import csv

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter)
    w.writerow(cols)
    for r in rows:
        w.writerow(["" if v is None else (f"{v:.2f}" if isinstance(v, float) else v) for v in r])
    return buf.getvalue().encode(encoding)
