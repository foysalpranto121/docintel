"""Generate the labeled evaluation dataset.

    python -m evaluation.generate_dataset --out evaluation/dataset --seed 42 [--large]

Writes the documents plus `labels.json` (ground truth for every invoice, the
expected outcome per file, injected errors, expected duplicates and the
expected reconciliation result).
"""
from __future__ import annotations

import argparse
import copy
import json
import random
from decimal import Decimal
from pathlib import Path

from evaluation import synth

MISSING_OPTIONS = [["customer_name"], ["tax"], ["invoice_date"], ["customer_name", "tax"]]


def _maybe_variant(rng: random.Random) -> dict:
    r = rng.random()
    if r < 0.15:
        return {"missing": rng.choice(MISSING_OPTIONS)}
    if r < 0.25:
        return {"inject_error": rng.choice(["TOTAL_MISMATCH", "LINE_ITEM_MISMATCH"])}
    return {}


def build(out: Path, seed: int, large: bool) -> dict:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    files: list[dict] = []
    used_numbers: set[str] = set()

    def inv(**kw) -> synth.InvoiceTruth:
        while True:
            t = synth.random_invoice(rng, **kw)
            if t.invoice_number not in used_numbers:
                used_numbers.add(t.invoice_number)
                return t

    def add(name: str, data: bytes, fmt: str, invoices: list[synth.InvoiceTruth], **extra) -> None:
        (out / name).write_bytes(data)
        files.append({"file": name, "format": fmt, "expect": "success",
                      "invoices": [i.label() for i in invoices], **extra})

    # 1) digital PDFs, three layouts
    for i in range(30):
        t = inv(layout=synth.LAYOUTS[i % 3], **_maybe_variant(rng))
        add(f"digital_{i:03d}.pdf", synth.render_pdf([t], seed=i), "digital_pdf", [t])

    # 2) scanned PDFs (image-only)
    for i in range(12):
        t = inv(layout=synth.LAYOUTS[i % 3], **_maybe_variant(rng))
        pages = synth.rasterize_pdf(synth.render_pdf([t], seed=i), dpi=200)
        level = "heavy" if i % 3 == 0 else "medium"
        imgs = [synth.degrade(p, rng, level) for p in pages]
        add(f"scanned_{i:03d}.pdf", synth.images_to_pdf(imgs, jpeg_quality=60), "scanned_pdf", [t], quality=level)

    # 3) photos / scans as images
    for fmt, n in (("png", 10), ("jpg", 10), ("tiff", 6)):
        for i in range(n):
            multi = fmt == "tiff" and i < 2
            t = inv(layout=synth.LAYOUTS[i % 3], n_items=rng.randint(30, 40) if multi else None, **_maybe_variant(rng))
            dpi = 150 if (fmt == "jpg" and i % 2 == 0) else 200
            pages = synth.rasterize_pdf(synth.render_pdf([t], seed=i), dpi=dpi)
            level = "heavy" if (fmt == "jpg" and i % 3 == 0) else rng.choice(["light", "medium"])
            imgs = [synth.degrade(p, rng, level) for p in pages]
            if fmt == "tiff":
                data = synth.encode_multipage_tiff(imgs)
            else:
                data = synth.encode_image(imgs[0], fmt, jpeg_quality=45 if level == "heavy" else 70)
            add(f"image_{i:03d}.{fmt}", data, fmt, [t], quality=level, dpi=dpi, pages=len(imgs))

    # 4) multi-invoice batch PDFs (boundary detection)
    for b in range(2):
        batch = [inv(n_items=rng.choice([3, 5, 8, 30, 36]), **_maybe_variant(rng)) for _ in range(15)]
        add(f"batch_{b}.pdf", synth.render_pdf(batch, seed=100 + b), "batch_pdf", batch)

    # 5) spreadsheets
    for i in range(4):
        sheet_inv = [inv(layout="classic", **_maybe_variant(rng)) for _ in range(5)]
        if i % 2 == 0:
            data = synth.write_xlsx({"Register": synth.flat_rows(sheet_inv)}, title_rows=2)
        else:
            data = synth.write_xlsx({"Invoices": synth.header_rows(sheet_inv), "Lines": synth.item_rows(sheet_inv)})
        add(f"sheet_{i:03d}.xlsx", data, "xlsx", sheet_inv)
    for i in range(2):
        sheet_inv = [inv(layout="classic", **_maybe_variant(rng)) for _ in range(5)]
        add(f"legacy_{i:03d}.xls", synth.write_xls(*synth.flat_rows(sheet_inv)), "xls", sheet_inv)
    for i in range(4):
        # header-level ledgers carry no line items, so only header-level errors are observable
        variants = [_maybe_variant(rng) for _ in range(5)]
        variants = [{"inject_error": "TOTAL_MISMATCH"} if v.get("inject_error") else v for v in variants]
        sheet_inv = [inv(layout="classic", **v) for v in variants]
        cols, rows = synth.header_rows(sheet_inv, date_style="dmy" if i % 2 else "iso")
        data = synth.write_csv(cols, rows, delimiter=";" if i % 2 else ",", encoding="cp1252" if i % 2 else "utf-8")
        add(f"ledger_{i:03d}.csv", data, "csv", sheet_inv, line_items_in_document=False)

    # 6) duplicates of already-seen invoices in another format
    dup_sources = [f for f in files if f["format"] == "digital_pdf"][:3]
    for k, src in enumerate(dup_sources):
        t = _truth_from_label(src["invoices"][0])
        page = synth.rasterize_pdf(synth.render_pdf([t], seed=k), dpi=200)[0]
        add(f"duplicate_{k}.png", synth.encode_image(synth.degrade(page, rng, "light"), "png"), "png", [t],
            expect_duplicate_of=src["file"])

    # 7) PDF <-> Excel cross-verification pair
    recon = [inv(layout="classic") for _ in range(10)]
    add("recon_invoices.pdf", synth.render_pdf(recon, seed=7), "batch_pdf", recon, recon_role="source")
    ledger = copy.deepcopy(recon[:9])  # one invoice missing from the ledger
    ledger[2].total += Decimal("150.00")  # two posting errors in the ledger
    ledger[5].total -= Decimal("20.00")
    extra = inv(layout="classic")  # one ledger entry without an invoice
    cols, rows = synth.header_rows(ledger + [extra])
    (out / "recon_ledger.xlsx").write_bytes(synth.write_xlsx({"AP Ledger": (cols, rows)}))
    files.append({"file": "recon_ledger.xlsx", "format": "xlsx", "expect": "success", "recon_role": "target",
                  "invoices": [i.label() for i in ledger + [extra]], "exclude_from_accuracy": True})

    # 8) corrupted / invalid files -> must fail cleanly (never crash, never fabricate data)
    good_pdf = synth.render_pdf([recon[0]])
    corrupt = {
        "corrupt_truncated.pdf": good_pdf[: len(good_pdf) // 3],
        "corrupt_random.pdf": b"%PDF-1.4\n" + bytes(rng.getrandbits(8) for _ in range(4000)),
        "corrupt_empty.png": b"",
        "corrupt_truncated.png": synth.encode_image(synth.rasterize_pdf(good_pdf, 100)[0], "png")[:3000],
        "corrupt_zip.xlsx": b"PK\x03\x04" + b"\x00junk" * 500,
        "corrupt_html_as.pdf": b"<html><body>not a pdf</body></html>",
        "corrupt_blank_scan.png": synth.encode_image(__import__("numpy").full((1100, 850), 255, "uint8"), "png"),
    }
    import pymupdf

    enc = pymupdf.open(stream=good_pdf, filetype="pdf").tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="ow")
    corrupt["corrupt_encrypted.pdf"] = enc
    for name, data in corrupt.items():
        (out / name).write_bytes(data)
        files.append({"file": name, "format": "corrupt", "expect": "failure", "invoices": []})

    # 9) held-out layout (generalisation check; never used to tune the extractor)
    for i in range(10):
        t = inv(layout=synth.HOLDOUT_LAYOUT, **_maybe_variant(rng))
        add(f"holdout_{i:03d}.pdf", synth.render_pdf([t], seed=i), "holdout_digital_pdf", [t], holdout=True)
    for i in range(5):
        t = inv(layout=synth.HOLDOUT_LAYOUT, **_maybe_variant(rng))
        page = synth.rasterize_pdf(synth.render_pdf([t], seed=i), dpi=200)[0]
        add(f"holdout_scan_{i:03d}.png", synth.encode_image(synth.degrade(page, rng, "medium"), "png"),
            "holdout_scan_png", [t], holdout=True)

    # 10) large documents for throughput
    if large:
        big = [inv(layout=synth.LAYOUTS[i % 3], n_items=rng.randint(30, 44)) for i in range(500)]
        data = synth.render_pdf(big, seed=999)
        add("large_1000_pages.pdf", data, "large_pdf", big, exclude_from_accuracy=True)
        scans = [inv(layout=synth.LAYOUTS[i % 3], n_items=rng.randint(3, 10)) for i in range(100)]
        imgs = [synth.degrade(p, rng, "medium") for p in synth.rasterize_pdf(synth.render_pdf(scans, seed=5), 200)]
        add("large_100_scanned_pages.pdf", synth.images_to_pdf(imgs, jpeg_quality=60), "large_scanned_pdf", scans,
            exclude_from_accuracy=True)

    labels = {"seed": seed, "files": files}
    (out / "labels.json").write_text(json.dumps(labels, indent=1))
    return labels


def _truth_from_label(d: dict) -> synth.InvoiceTruth:
    import datetime as dt

    return synth.InvoiceTruth(
        invoice_number=d["invoice_number"],
        invoice_date=dt.date.fromisoformat(d["invoice_date"]) if d["invoice_date"] else None,
        supplier_name=d["supplier_name"], customer_name=d["customer_name"],
        subtotal=Decimal(d["subtotal"]), tax=Decimal(d["tax"]) if d["tax"] else None, total=Decimal(d["total"]),
        currency=d["currency"], tax_rate=Decimal(d["tax_rate"]) if d["tax_rate"] else None,
        line_items=[synth.LineItemTruth(li["description"], Decimal(li["quantity"]), Decimal(li["unit_price"]),
                                        Decimal(li["amount"])) for li in d["line_items"]],
        layout=d["layout"], injected_error=d["injected_error"], missing=d["missing"],
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="evaluation/dataset")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--large", action="store_true", help="also build 1,000-page and 100-page scanned PDFs")
    a = ap.parse_args()
    lab = build(Path(a.out), a.seed, a.large)
    n_inv = sum(len(f["invoices"]) for f in lab["files"])
    print(f"wrote {len(lab['files'])} files / {n_inv} labeled invoices to {a.out}")
