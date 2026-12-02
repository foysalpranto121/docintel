# Walkthrough

**Video:** [`walkthrough/walkthrough.mp4`](walkthrough/walkthrough.mp4), 83 s, 1440×900, captioned and silent.
It is a real recording of the running application (Next.js UI → FastAPI → Celery worker → PostgreSQL + pgvector
→ Redis), captured with a headless browser by [`scripts/record_walkthrough.py`](../scripts/record_walkthrough.py).
Re-record any time with the stack running:

```bash
pip install playwright        # uses your installed Chrome; no browser download needed
python scripts/record_walkthrough.py --chrome "/path/to/chrome" --api-key <your key>
```

## What the recording shows

| # | Screen | What to notice |
|---|---|---|
| 1 | Dashboard (empty) | Starting state |
| 2 | Upload | 15 files selected at once: digital, scanned and 1,000-page PDFs, JPG, multi-page TIFF, XLSX, XLS, CSV, a multi-invoice batch, a PDF + Excel ledger pair, a duplicate scan, and a corrupted PDF. Client-side checks, then per-file upload progress (3 parallel uploads) |
| 3 | Upload — processing | Live status and progress from the Celery workers; every job ends as completed, needs review, or failed with a reason |
| 4 | Documents | Pages (with OCR count), invoices found, review queue size, error/warning counts, processing time |
| 5 | Invoice with an arithmetic error | `TOTAL_MISMATCH`: *Subtotal 2,675.44 + tax 200.66 = 2,876.10, but total is 2,886.10*. Per-field confidence badges, ⓘ shows the source evidence |
| 6 | Correction | The reviewer fixes the total and adds a reason → re-validation passes → invoice valid, document completed, confidence 100% |
| 7 | History | Pipeline stages with timings, and the correction audit log (who / when / old → new / why) |
| 8 | Batch PDF | One PDF split into 15 invoices; navigate between them |
| 9–10 | Scanned PDF | OCR-extracted fields, then the extracted text with OCR confidence |
| 11 | 1,000-page PDF | Processed in ~8–10 s → 500 invoices |
| 12 | Corrupted file | `CORRUPTED_FILE` reason, no partial data |
| 13 | Search | Hybrid search with highlighted snippets and invoice chips, then structured filters (min total) |
| 14 | Cross-verification | PDF ↔ Excel ledger: 7 matched, 2 total mismatches, 1 missing on each side |
| 15 | Dashboard | Success / failure rate, review queue, processing time per format, top validation issues |

## Screenshots

| | |
|---|---|
| ![](screenshots/02_upload_progress.png) Upload & live progress | ![](screenshots/04_documents.png) Documents |
| ![](screenshots/05_validation_error.png) Validation error flagged | ![](screenshots/06_corrected.png) After correction |
| ![](screenshots/08_batch_pdf.png) Multi-invoice PDF | ![](screenshots/10_ocr_text.png) OCR text |
| ![](screenshots/13_search.png) Hybrid search | ![](screenshots/14_cross_verify.png) PDF ↔ Excel cross-verification |
| ![](screenshots/07_history.png) History & audit log | ![](screenshots/15_dashboard.png) Dashboard |

## Narration script (for recording your own voice-over walkthrough, about 6–8 minutes)

1. **Problem (30 s).** Thousands of invoices a day arrive as PDFs, scans, photos and spreadsheets. Manual entry is
   slow and error-prone, and teams cross-check PDFs against PDFs and against Excel by hand.
2. **Architecture (60 s).** Show `docs/diagrams/architecture.png`: Next.js UI with a server-side proxy (the API
   key never reaches the browser) → FastAPI → Redis/Celery workers → PostgreSQL + pgvector. Then walk the six
   pipeline stages.
3. **Upload (60 s).** Drop mixed files, including the 1,000-page PDF and a corrupted file. Point out the
   streaming upload, content-based type checks, background processing and live progress.
4. **Extraction (60 s).** Open a scanned invoice: confidence per field, evidence, OCR text. Explain the
   rules + LLM hybrid and the grounding step that discards any value not present in the document (0
   hallucinated values in the evaluation).
5. **Validation & review (60 s).** Open the `TOTAL_MISMATCH` invoice, correct it, show re-validation and the
   audit log. Mention duplicate detection and the review-routing rules.
6. **Cross-verification (45 s).** Run PDF ↔ Excel and show the mismatches and missing rows.
7. **Search (45 s).** Keyword vs semantic vs hybrid, plus filters.
8. **Reliability (45 s).** Corrupted file → clear error code; retries; the stale-job sweeper; reprocessing failed
   jobs.
9. **Results (60 s).** Open `docs/EVALUATION_REPORT.md`: 99.46% field accuracy on known layouts, **87.5% on the
   held-out layout** (and why that motivates the LLM path), 100% success rate, the 1,000-page PDF in about 8 s,
   OCR throughput, and the limitations.
10. **Tests (20 s).** `pytest`: 125 tests on SQLite and PostgreSQL, 90% coverage.
