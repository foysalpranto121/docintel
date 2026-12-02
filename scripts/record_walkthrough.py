"""Record a captioned walkthrough video + screenshots of the running application.

Prerequisites: the stack is running (UI on :3000, API on :8000), the evaluation
dataset exists (make dataset) and `pip install playwright` (uses a local Chrome).

    python scripts/record_walkthrough.py --chrome /usr/bin/google-chrome --out docs/walkthrough
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "backend" / "evaluation" / "dataset"
UPLOADS = ["digital_001.pdf", "digital_007.pdf", "scanned_000.pdf", "image_000.jpg", "image_000.tiff",
           "sheet_000.xlsx", "ledger_001.csv", "legacy_000.xls", "batch_0.pdf", "recon_invoices.pdf",
           "recon_ledger.xlsx", "duplicate_0.png", "digital_029.pdf", "corrupt_truncated.pdf",
           "large_1000_pages.pdf"]


def caption(page: Page, text: str, hold: float = 2.2) -> None:
    page.evaluate(
        """(t) => {
            let el = document.getElementById('__caption');
            if (!el) {
              el = document.createElement('div'); el.id = '__caption';
              Object.assign(el.style, {position: 'fixed', left: '50%', bottom: '22px', transform: 'translateX(-50%)',
                background: 'rgba(16,21,28,0.92)', color: '#fff', padding: '10px 18px', borderRadius: '8px',
                font: '600 15px -apple-system, Segoe UI, sans-serif', zIndex: 99999, maxWidth: '80%',
                textAlign: 'center', boxShadow: '0 6px 24px rgba(0,0,0,.25)'});
              document.body.appendChild(el);
            }
            el.textContent = t;
        }""",
        text,
    )
    time.sleep(hold)


def shot(page: Page, out: Path, name: str) -> None:
    page.evaluate("() => { const c = document.getElementById('__caption'); if (c) c.style.visibility='hidden'; }")
    page.screenshot(path=str(out / f"{name}.png"), full_page=False)
    page.evaluate("() => { const c = document.getElementById('__caption'); if (c) c.style.visibility='visible'; }")


def wait_all_done(api: httpx.Client, timeout: float = 300) -> list[dict]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        docs = api.get("/api/v1/documents", params={"limit": 100}).json()["items"]
        if docs and all(d["status"] in ("completed", "needs_review", "failed") for d in docs):
            return docs
        time.sleep(1)
    raise TimeoutError("documents did not finish")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--out", default=str(ROOT / "docs" / "walkthrough"))
    ap.add_argument("--ui", default="http://localhost:3000")
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--api-key", default="demo-key")
    a = ap.parse_args()
    out = Path(a.out)
    shots = ROOT / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    shots.mkdir(parents=True, exist_ok=True)
    api = httpx.Client(base_url=a.api, headers={"X-API-Key": a.api_key}, timeout=60)
    labels = {f["file"]: f for f in json.loads((DATASET / "labels.json").read_text())["files"]}

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=a.chrome, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, record_video_dir=str(out),
                                  record_video_size={"width": 1440, "height": 900})
        page = ctx.new_page()
        ui = a.ui

        page.goto(ui + "/")
        caption(page, "DocIntel — AI document intelligence: OCR, extraction, validation, review and search", 3)

        page.goto(ui + "/upload")
        caption(page, "Upload: multiple PDFs (digital, scanned, 1,000 pages), images, Excel, CSV — and a corrupted file")
        page.set_input_files("input[type=file]", [str(DATASET / f) for f in UPLOADS])
        time.sleep(1)
        shot(page, shots, "01_upload_selected")
        page.get_by_role("button", name="Upload & process").click()
        caption(page, "Each file streams to the API; OCR + extraction run in Celery background workers", 3)
        shot(page, shots, "02_upload_progress")
        wait_all_done(api)
        time.sleep(2)
        caption(page, "All jobs finished: completed, needs review, or failed with a clear reason (never a crash)", 3)
        shot(page, shots, "03_upload_done")

        page.goto(ui + "/documents")
        caption(page, "Documents: status, pages (incl. OCR pages), invoices found, review queue, errors / warnings")
        shot(page, shots, "04_documents")

        docs = {d["original_filename"]: d for d in api.get("/api/v1/documents", params={"limit": 100}).json()["items"]}
        bad = docs["digital_007.pdf"]
        page.goto(f"{ui}/documents/{bad['id']}")
        caption(page, "Validation caught an arithmetic error: subtotal + tax ≠ total → flagged for manual review", 3)
        shot(page, shots, "05_validation_error")
        truth = labels["digital_007.pdf"]["invoices"][0]
        correct_total = f"{float(truth['subtotal']) + float(truth['tax']):.2f}"
        page.locator(".fields .f").nth(6).locator("input").fill(correct_total)
        page.get_by_placeholder("Reason / note for the audit log (optional)").fill("Supplier confirmed total by email")
        caption(page, f"Reviewer corrects the total to {correct_total}; the change is audited and re-validated")
        page.get_by_role("button", name="Save corrections").click()
        time.sleep(1.5)
        caption(page, "Re-validation passes → invoice valid, document completed", 2.5)
        shot(page, shots, "06_corrected")
        page.get_by_role("button", name="History").click()
        caption(page, "History: every processing stage with timings, plus the correction audit log", 2.5)
        shot(page, shots, "07_history")

        batch = docs["batch_0.pdf"]
        page.goto(f"{ui}/documents/{batch['id']}")
        caption(page, "A multi-invoice PDF is split into separate invoices (page-boundary detection)", 2.5)
        page.locator(".inv-list button").nth(3).click()
        time.sleep(1)
        shot(page, shots, "08_batch_pdf")

        scan = docs["scanned_000.pdf"]
        page.goto(f"{ui}/documents/{scan['id']}")
        caption(page, "Scanned PDF: per-field confidence + source evidence; low confidence routes to review", 2.5)
        shot(page, shots, "09_scanned")
        page.get_by_role("button", name="Extracted text").click()
        caption(page, "Extracted text via OCR (deskew, denoise, rule-line removal), with OCR confidence", 2.5)
        shot(page, shots, "10_ocr_text")

        large = docs["large_1000_pages.pdf"]
        page.goto(f"{ui}/documents/{large['id']}")
        caption(page, f"1,000-page PDF processed in {large['processing_ms'] / 1000:.1f}s → {large['invoice_count']} invoices", 3)
        shot(page, shots, "11_large_pdf")

        failed = docs["corrupt_truncated.pdf"]
        page.goto(f"{ui}/documents/{failed['id']}")
        caption(page, "Corrupted file: fails fast with a machine-readable error code; no partial data", 2.5)
        shot(page, shots, "12_failed")

        page.goto(ui + "/search")
        page.get_by_placeholder('e.g. "laptop purchases from Orion" or INV-2025-00042').fill("steel rod construction supplies")
        page.get_by_role("button", name="Search", exact=True).click()
        time.sleep(1.5)
        caption(page, "Hybrid search: full-text keywords + vector similarity, fused with reciprocal-rank fusion", 3)
        shot(page, shots, "13_search")
        page.get_by_label("Min total").fill("50000")
        page.get_by_role("button", name="Search", exact=True).click()
        time.sleep(1.5)
        caption(page, "…combined with structured filters (amount, supplier, dates, currency, review state)", 2.5)

        page.goto(ui + "/reconcile")
        time.sleep(1)
        for i, name in enumerate(["recon_invoices.pdf", "recon_ledger.xlsx"]):
            value = page.evaluate(
                "([i, n]) => [...document.querySelectorAll('select')[i].options].find(o => o.text.startsWith(n)).value",
                [i, name])
            page.locator("select").nth(i).select_option(value)
        page.get_by_role("button", name="Run cross-verification").click()
        time.sleep(1.5)
        caption(page, "PDF ↔ Excel cross-verification: matched, mismatched totals, and missing entries on either side", 3.5)
        shot(page, shots, "14_cross_verify")

        page.goto(ui + "/")
        time.sleep(1.5)
        caption(page, "Dashboard: success / failure rate, review queue, processing time per format, top issues", 3.5)
        shot(page, shots, "15_dashboard")
        video_path = page.video.path()
        ctx.close()
        browser.close()

    webm = Path(video_path)
    mp4 = out / "walkthrough.mp4"
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)], check=True)
        webm.unlink()
        print("video:", mp4)
    else:
        print("video:", webm)


if __name__ == "__main__":
    main()
