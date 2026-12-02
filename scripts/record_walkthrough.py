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
import re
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
        caption(page, "DocIntel: OCR, AI extraction, validation, review and search for accounts payable", 3)

        page.goto(ui + "/upload")
        caption(page, "Upload a mixed batch: digital, scanned and 1,000-page PDFs, photos, TIFF, Excel, CSV and a corrupted file")
        page.set_input_files("input[type=file]", [str(DATASET / f) for f in UPLOADS])
        time.sleep(1)
        shot(page, shots, "01_upload_selected")
        page.get_by_role("button", name=re.compile("Upload and process")).click()
        caption(page, "Files stream to the API and are processed in the background by Celery workers", 3)
        shot(page, shots, "02_upload_progress")
        wait_all_done(api)
        time.sleep(2)
        caption(page, "Every job ends as completed, needs review, or failed with a clear reason", 3)
        shot(page, shots, "03_upload_done")

        page.goto(ui + "/documents")
        time.sleep(1)
        caption(page, "Documents: status, OCR pages, invoices found, items to review and errors")
        shot(page, shots, "04_documents")
        page.get_by_role("link", name=re.compile("Review queue")).click()
        time.sleep(1.5)
        caption(page, "The review queue lists only documents that need a human decision", 2.5)
        shot(page, shots, "05_review_queue")

        docs = {d["original_filename"]: d for d in api.get("/api/v1/documents", params={"limit": 100}).json()["items"]}
        bad = docs["digital_007.pdf"]
        page.goto(f"{ui}/documents/{bad['id']}")
        time.sleep(1.5)
        caption(page, "Side-by-side review: the real source page next to the extracted fields and their confidence", 3.5)
        shot(page, shots, "06_review_error")
        truth = labels["digital_007.pdf"]["invoices"][0]
        correct_total = f"{float(truth['subtotal']) + float(truth['tax']):.2f}"
        page.locator("#f-total").click()
        caption(page, "Validation caught it: subtotal plus tax does not equal the printed total", 3)
        page.locator("#f-total").fill(correct_total)
        page.get_by_placeholder("For example: supplier confirmed the total by email").fill("Supplier confirmed the total by email")
        caption(page, f"The reviewer corrects the total to {correct_total} and gives a reason for the audit log")
        page.get_by_role("button", name="Save and re-validate").click()
        time.sleep(1.5)
        caption(page, "Re-validation passes: the invoice is valid and the document is completed", 2.5)
        shot(page, shots, "07_corrected")
        page.get_by_role("tab", name="History").click()
        time.sleep(1)
        caption(page, "History: the correction audit log and every processing stage with its duration", 2.5)
        shot(page, shots, "08_history")

        batch = docs["batch_0.pdf"]
        page.goto(f"{ui}/documents/{batch['id']}")
        time.sleep(1.5)
        caption(page, "One PDF holding 15 invoices is split automatically; the preview follows the selected invoice", 2.5)
        page.locator("label.field select").first.select_option(index=3)
        time.sleep(1.5)
        shot(page, shots, "09_batch_pdf")

        scan = docs["scanned_000.pdf"]
        page.goto(f"{ui}/documents/{scan['id']}")
        time.sleep(1.5)
        caption(page, "A degraded scan: read with OCR after deskewing, denoising and removing table lines", 2.5)
        shot(page, shots, "10_scanned")
        page.get_by_role("tab", name="Text").click()
        time.sleep(1)
        caption(page, "Extracted text with OCR confidence; highlighted lines are where each value came from", 2.5)
        shot(page, shots, "11_ocr_text")

        large = docs["large_1000_pages.pdf"]
        page.goto(f"{ui}/documents/{large['id']}")
        time.sleep(1.5)
        caption(page, f"A 1,000-page PDF processed in {large['processing_ms'] / 1000:.1f} s, yielding {large['invoice_count']} invoices", 3)
        shot(page, shots, "12_large_pdf")

        failed = docs["corrupt_truncated.pdf"]
        page.goto(f"{ui}/documents/{failed['id']}")
        time.sleep(1)
        caption(page, "A corrupted file fails fast with a machine-readable reason and leaves no partial data", 2.5)
        shot(page, shots, "13_failed")

        page.goto(ui + "/search?q=" + "steel%20rod%20construction%20supplies")
        time.sleep(2)
        caption(page, "Search combines exact words and similar meaning, with filters on extracted fields", 3)
        shot(page, shots, "14_search")
        page.get_by_role("button", name=re.compile("^Filters")).click()
        page.get_by_label("Minimum total").fill("50000")
        page.get_by_role("button", name="Search", exact=True).click()
        time.sleep(1.5)
        caption(page, "Filtered to invoices with a total of at least 50,000", 2.5)

        page.goto(ui + "/reconcile")
        time.sleep(1)
        for i, name in enumerate(["recon_invoices.pdf", "recon_ledger.xlsx"]):
            value = page.evaluate(
                "([i, n]) => [...document.querySelectorAll('select')[i].options].find(o => o.text.startsWith(n)).value",
                [i, name])
            page.locator("select").nth(i).select_option(value)
        page.get_by_role("button", name="Compare documents").click()
        time.sleep(1.5)
        caption(page, "PDF against the Excel ledger: matches, different totals and missing invoices on each side", 3.5)
        shot(page, shots, "15_cross_verify")

        page.goto(ui + "/")
        time.sleep(2)
        caption(page, "Overview: success rate, review queue, processing time per format and the most common issues", 3.5)
        shot(page, shots, "16_overview")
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
