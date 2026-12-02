# Walkthrough

**Video:** [`walkthrough/walkthrough.mp4`](walkthrough/walkthrough.mp4) is a 99-second captioned, silent recording
(1440×900) of the running application. The UI is Next.js; it talks to FastAPI, which hands work to a Celery
worker and stores results in PostgreSQL + pgvector and Redis. The recording was captured with a headless browser
by [`scripts/record_walkthrough.py`](../scripts/record_walkthrough.py). Re-record it any time with the stack
running:

```bash
pip install playwright        # uses your installed Chrome, no browser download needed
python scripts/record_walkthrough.py --chrome "/path/to/chrome" --api-key <your key>
```

## What the recording shows

| # | Screen | What to notice |
|---|---|---|
| 1 | Overview (empty) | Starting state |
| 2 | Upload | 15 files at once: digital, scanned and 1,000-page PDFs, a JPG photo, a multi-page TIFF, XLSX, XLS, CSV, a multi-invoice batch, a PDF + Excel ledger pair, a duplicate scan and a corrupted PDF. They are checked in the browser, then uploaded three at a time with per-file progress |
| 3 | Upload, processing | Live status and progress from the background workers. Every job ends as completed, needs review, or failed with a reason |
| 4 | Documents | Status filters with counts, OCR pages, invoices found, items to review, errors and processing time |
| 5 | Review queue | Only documents that need a human decision |
| 6 | Invoice review | The **real source page** rendered beside the extracted fields, each with a confidence score. Shows `TOTAL_MISMATCH`: subtotal + tax ≠ printed total. The failing field shows the exact text it was read from |
| 7 | Correction | The reviewer fixes the total and gives a reason. Re-validation passes, so the invoice becomes valid and the document completed |
| 8 | History | Correction audit log (who, when, old → new, why) and every processing stage with its duration |
| 9 | Batch PDF | One PDF split into 15 invoices; the source preview follows the selected invoice to its page |
| 10–11 | Scanned PDF | OCR-extracted fields, then the extracted text with OCR confidence and the evidence lines highlighted |
| 12 | 1,000-page PDF | Processed in about 9 s, yielding 500 invoices |
| 13 | Corrupted file | `CORRUPTED_FILE` with an explanation; no partial data is kept |
| 14 | Search | Combined keyword + semantic ranking with highlighted snippets, then a minimum-total filter |
| 15 | Cross-verify | PDF vs Excel ledger: 7 matched, 2 with different totals, 1 missing on each side |
| 16 | Overview | Success rate, review queue, processing time per format, most frequent validation issues |

## Screenshots

| | |
|---|---|
| ![](screenshots/06_review_error.png) Side-by-side review with a validation error | ![](screenshots/07_corrected.png) After correction and re-validation |
| ![](screenshots/04_documents.png) Documents | ![](screenshots/09_batch_pdf.png) Multi-invoice PDF, preview follows the invoice |
| ![](screenshots/11_ocr_text.png) OCR text with evidence highlighted | ![](screenshots/14_search.png) Search |
| ![](screenshots/15_cross_verify.png) PDF vs Excel cross-verification | ![](screenshots/16_overview.png) Overview |
| ![](screenshots/02_upload_progress.png) Upload and live progress | ![](screenshots/08_history.png) History and audit log |

## Narration script (for recording your own voice-over walkthrough, about 6–8 minutes)

1. **Problem (30 s).** Thousands of invoices arrive every day as PDFs, scans, photos and spreadsheets. Manual entry
   is slow and error-prone, and cross-checking PDFs against PDFs and Excel happens by hand.
2. **Architecture (60 s).** Show `docs/diagrams/architecture.png`. The Next.js UI calls a server-side proxy, so
   the API key never reaches the browser. Requests go to FastAPI, which uses Redis/Celery workers and
   PostgreSQL + pgvector. Then walk the six pipeline stages.
3. **Upload (60 s).** Drop mixed files, including the 1,000-page PDF and a corrupted file. Point out the
   streaming upload, content-based type checks, background processing and live progress.
4. **Review (90 s).** Open the review queue and the `TOTAL_MISMATCH` invoice: the source page sits beside the
   fields, with a confidence score and evidence per field. Correct the total and show re-validation and the
   audit log. Mention the rules + LLM hybrid and that values not found in the document are discarded (0
   hallucinated values in the evaluation).
5. **Scale (30 s).** The batch PDF splits into invoices, and the 1,000-page PDF finishes in about 9 seconds.
6. **Cross-verification (45 s).** Run PDF vs Excel and show the mismatches and missing rows.
7. **Search (45 s).** Show combined ranking, exact-words mode and filters.
8. **Reliability (45 s).** A corrupted file gets a clear error code. Cover retries, the stale-job sweeper and
   retrying failed jobs.
9. **Results (60 s).** Open `docs/EVALUATION_REPORT.md`: 99.46% field accuracy on known layouts, **87.5% on the
   held-out layout** (and why that motivates the LLM path), 100% success rate, the 1,000-page PDF in about 8 s,
   and the limitations.
10. **Tests (20 s).** `pytest`: 126 tests on SQLite and PostgreSQL, 90% coverage.
