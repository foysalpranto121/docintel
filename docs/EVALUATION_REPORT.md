# Evaluation Report — DocIntel

All numbers below were **measured** by `backend/evaluation/run_evaluation.py` on the labeled dataset produced by `generate_dataset.py` (seed 42), running the real system end-to-end through the REST API (upload → background pipeline → results endpoint) on **postgresql** with the **`rules`** extractor and the `hashing-v1-384` embedder, on a 2-vCPU cloud VM (OCR_WORKERS=2). Raw output: `backend/evaluation/results/metrics_rules.json` and `per_file_rules.json`. Total evaluation wall time: 110.3 s.

## 1. Headline results

| Metric | Result |
|---|---|
| Field-level extraction accuracy (8 fields, development layouts) | **99.46%** |
| Invoices with all 8 fields exactly right | 97.52% |
| Invoice detection (incl. splitting multi-invoice PDFs) | 100.0% |
| Line items — precision / recall / F1 | 99.12% / 98.92% / 99.02% |
| Missing fields returned as null (not invented) | 100.0% of 26 — **0 hallucinated values** |
| Held-out layout (never used in development) — field accuracy | **87.5%** (see §4) |
| Document success rate (valid files) | **100.0%** |
| Document failure rate (valid files) | **0.0%** |
| Corrupted/invalid files rejected cleanly with an error code | 100.0% |
| Injected arithmetic errors detected & routed to review | 100.0% (11 cases) |
| Clean invoices wrongly sent to review (false-positive rate) | 2.34% of 128 |
| Duplicate invoices detected (same invoice re-submitted as a scan) | 100.0% (3 cases) |
| 1,000-page digital PDF | **8.11 s** (123.35 pages/s), 500/500 invoices, 100.0% field accuracy |
| 100-page scanned PDF (OCR every page) | 59.03 s (1.69 pages/s), 100/100 invoices, 98.88% field accuracy |
| Throughput via real Celery workers (60 mixed docs) | 249.5 docs/min · 428.4 pages/min (1 celery worker x concurrency 2, OCR_WORKERS=2, 2 vCPU) |

## 2. Dataset

110 files, 102 valid + 8 deliberately corrupted; 161 labeled invoices scored for accuracy (plus 600 more inside the two large PDFs, reported separately). Every document is rendered from a ground-truth record, so labels are exact.

| Group | What it tests |
|---|---|
| 30 digital PDFs, 3 layouts | different label wording, column layouts, date formats (`14/03/2025`, `Mar 14, 2025`, `14 March 2025`), currency as code / symbol / label |
| 12 scanned PDFs (image-only) | OCR path; medium and heavy degradation (skew ±3°, blur, noise, washed-out ink, speckles, JPEG q60) |
| 10 PNG, 10 JPG, 6 TIFF (2 multi-page) | poor capture quality incl. 150-DPI JPEGs at quality 45 |
| 2 batch PDFs × 15 invoices | invoice-boundary detection, invoices spanning 2 pages with repeated table header |
| 4 XLSX, 2 XLS, 4 CSV | title rows above headers, flat line-item registers, header + line-item sheets joined by invoice number, `;` delimiter + Windows-1252 encoding, legacy .xls |
| ~15% of invoices with missing fields | customer / tax / date absent → system must return null |
| ~10% with injected errors | total ≠ subtotal + tax, or qty × price ≠ line amount |
| 3 duplicates | an invoice re-submitted as a scan after its PDF |
| PDF + Excel ledger pair | cross-verification with 2 posting errors, 1 missing and 1 extra ledger row |
| 8 corrupted files | truncated PDF/PNG, random bytes, HTML renamed to .pdf, broken XLSX zip, empty file, blank scan, password-protected PDF |
| 15 held-out layout invoices | unseen wording (`Seller`, `Bill No.`, `Issued`, `Buyer`, `Net`, `Sales Tax`, `Amount Payable`), quantity-first table |
| 1,000-page PDF (500 invoices) + 100-page scanned PDF | throughput / scalability |

## 3. Extraction accuracy (development layouts)

| Field | Accuracy |
|---|---|
| `invoice_number` | 99.38% |
| `invoice_date` | 100.0% |
| `supplier_name` | 100.0% |
| `customer_name` | 98.76% |
| `subtotal` | 99.38% |
| `tax` | 98.76% |
| `total` | 99.38% |
| `currency` | 100.0% |

| Format | Field accuracy | Line-item recall |
|---|---|---|
| batch_pdf | 100.0% | 100.0% |
| csv | 100.0% | — |
| digital_pdf | 100.0% | 100.0% |
| jpg | 93.75% | 83.67% |
| png | 100.0% | 100.0% |
| scanned_pdf | 97.92% | 97.87% |
| tiff | 100.0% | 97.22% |
| xls | 100.0% | 100.0% |
| xlsx | 100.0% | 100.0% |

Scoring: exact match after normalisation (case/whitespace for text, exact decimal for amounts, ISO date). A null prediction for a null ground truth counts as correct; any value where the truth is null counts as a hallucination. A line item is correct only if description (≥0.85 similarity), quantity, unit price and amount all match.

Remaining errors (all on OCR-processed scans and photos; none on digital PDFs or spreadsheets):

| File | Field | Predicted | Truth |
|---|---|---|---|
| scanned_008.pdf | invoice_number | `Sl-2025-02012` | `SI-2025-02012` |
| scanned_010.pdf | tax | `277.15` | `1277.15` |
| image_000.jpg | customer_name | `None` | `Pioneer Construction Co.` |
| image_000.jpg | subtotal | `87592.77` | `57592.77` |
| image_000.jpg | tax | `None` | `4319.46` |
| image_000.jpg | total | `None` | `61912.23` |
| image_006.jpg | customer_name | `Sat` | `Beta Retail Group` |

## 4. Generalisation: held-out layout

The rule-based extractor was developed against the three layouts above, so §3 is an optimistic upper bound for those templates. To measure generalisation honestly, a fourth layout was added **after** development and the extractor was **not** tuned to it:

| Metric | Result |
|---|---|
| Field accuracy | 87.5% |
| — `invoice_number` | 100.0% |
| — `invoice_date` | 100.0% |
| — `supplier_name` | 100.0% |
| — `customer_name` | 100.0% |
| — `subtotal` | 0.0% |
| — `tax` | 100.0% |
| — `total` | 100.0% |
| — `currency` | 100.0% |
| All fields exactly right | 0.0% |
| Line items recall / precision | 0.0% / 0.0% |
| Invoices routed to manual review | 100.0% |

**Findings.** Six of eight header fields transfer to the unseen layout, but two failure modes appear:
`Net` alone is not a known subtotal label (subtotal returned as **null**, not a wrong number), and the
quantity-first item table is mis-parsed (the leading quantity is read as part of the description and the
`Net` row is taken as an item). No value was invented, and every held-out invoice was routed to review
(through `LOW_CONFIDENCE` on the fallback-read date and `LINE_ITEM_MISMATCH`), but that safety net was
partly incidental, so it is not a guarantee.

**Implication.** Rules are fast, free and deterministic on known templates; real supplier diversity needs the
LLM path. In `hybrid` mode the LLM reads layout semantics, the rule engine cross-checks it (agreement raises
confidence, disagreement forces review) and grounding discards any value not present in the document.
Next improvements for the rule path: header-driven column order for item tables, and treating table rows
that match summary labels as totals.

## 5. Validation & review routing

* Injected arithmetic errors detected: **100.0%** of 11 (`TOTAL_MISMATCH`, `LINE_ITEM_MISMATCH`, `LINE_ITEMS_SUM_MISMATCH`).
* Clean, complete invoices sent to review: **2.34%** of 128. In the reported run every such case was a low-resolution or heavily degraded JPEG where OCR misread digits, so the arithmetic checks caught a real extraction error. That is the intended behaviour, not noise.
* Duplicates detected: **100.0%**. A PDF invoice that also appears in an Excel/CSV export is reported as `CROSS_SOURCE_MATCH` (a warning, or an error if the totals differ) rather than as a duplicate.
* PDF ↔ Excel cross-verification: expected {'matched': 7, 'mismatch': 2, 'missing_in_target': 1, 'missing_in_source': 1}, got {'matched': 7, 'mismatch': 2, 'missing_in_target': 1, 'missing_in_source': 1} → **exact match**.

## 6. Reliability

* Valid documents processed successfully: **100.0%**; failure rate **0.0%**.
* Corrupted / invalid inputs never crash the worker and never produce data. Each one gets a machine-readable reason (rejected at upload, or failed during processing without retries because the error is permanent):

| File | Outcome |
|---|---|
| corrupt_truncated.pdf | `CORRUPTED_FILE` |
| corrupt_random.pdf | `CORRUPTED_FILE` |
| corrupt_empty.png | `EMPTY_FILE` |
| corrupt_truncated.png | `CORRUPTED_FILE` |
| corrupt_zip.xlsx | `CORRUPTED_FILE` |
| corrupt_html_as.pdf | `UNSUPPORTED_FILE_TYPE` |
| corrupt_blank_scan.png | `EMPTY_DOCUMENT` |
| corrupt_encrypted.pdf | `ENCRYPTED_FILE` |

## 7. Processing time

Per-document pipeline time (detection → parsing/OCR → extraction → validation → duplicate checks → persistence → embedding index), measured by the pipeline itself:

| Format | Docs | Pages | Mean | p50 | p95 | Max | Per page |
|---|---|---|---|---|---|---|---|
| batch_pdf | 3 | 53 | 160 ms | 169 ms | 206 ms | 210 ms | 9 ms |
| csv | 4 | 4 | 36 ms | 36 ms | 38 ms | 38 ms | 36 ms |
| digital_pdf | 30 | 30 | 50 ms | 35 ms | 49 ms | 457 ms | 50 ms |
| holdout_digital_pdf | 10 | 10 | 32 ms | 30 ms | 43 ms | 51 ms | 32 ms |
| holdout_scan_png | 5 | 5 | 606 ms | 603 ms | 654 ms | 659 ms | 606 ms |
| jpg | 10 | 10 | 901 ms | 680 ms | 1.94 s | 2.85 s | 901 ms |
| large_pdf | 1 | 1000 | 8.11 s | 8.11 s | 8.11 s | 8.11 s | 8 ms |
| large_scanned_pdf | 1 | 100 | 59.03 s | 59.03 s | 59.03 s | 59.03 s | 590 ms |
| png | 13 | 13 | 577 ms | 568 ms | 722 ms | 792 ms | 577 ms |
| scanned_pdf | 12 | 12 | 1.04 s | 1.05 s | 1.18 s | 1.19 s | 1.04 s |
| tiff | 6 | 8 | 682 ms | 588 ms | 973 ms | 990 ms | 512 ms |
| xls | 2 | 2 | 64 ms | 64 ms | 66 ms | 66 ms | 64 ms |
| xlsx | 5 | 7 | 75 ms | 62 ms | 117 ms | 130 ms | 54 ms |

* Digital PDFs never touch OCR. The 1,000-page file is dominated by text extraction and indexing; it ran at
  roughly 100 pages/s.
* OCR costs about 0.6–1.2 s per page on this 2-vCPU VM. Low-confidence pages get extra passes (orientation
  detection, adaptive binarisation), which explains the slow tail on the worst JPEGs. OCR throughput scales
  linearly with CPU cores (`OCR_WORKERS` threads per job) and worker replicas.

**Through real Celery workers:** 60 mixed documents (103 pages) uploaded concurrently were all finished in 14.4 s, i.e. **249.5 docs/min** with 1 celery worker x concurrency 2, OCR_WORKERS=2, 2 vCPU.

Search latency over the evaluation corpus (~1,200 pages):

| Mode | p50 | max |
|---|---|---|
| keyword | 78.6 ms | 109.3 ms |
| semantic | 34.4 ms | 130.6 ms |
| hybrid | 83.6 ms | 117.2 ms |

## 8. Limitations and how to reproduce

* **Synthetic data.** The documents are generated, so labels are exact and the run is reproducible, but they
  are cleaner and more uniform than real supplier invoices (no handwriting, stamps, logos, or rotated tables).
  The held-out layout in §4 is the more realistic estimate for unseen suppliers.
* **LLM path not measured here.** No LLM API key was available in the build environment, so these numbers are
  for the deterministic `rules` extractor. The LLM/hybrid code path is covered by unit tests with
  mocked providers. To measure it, run:
  ```bash
  cd backend
  export ANTHROPIC_API_KEY=sk-ant-...
  python -m evaluation.run_evaluation --dataset evaluation/dataset --extractor hybrid
  python -m evaluation.make_report --extractor hybrid --out ../docs/EVALUATION_REPORT_hybrid.md
  ```
* **Embeddings.** Hugging Face was unreachable from the build VM, so semantic search ran on the offline
  `hashing` embedder. The Docker image uses `fastembed` with `BAAI/bge-small-en-v1.5` (neural, 384-d).
* **Hardware.** Timings come from a 2-vCPU VM. Expect them to scale roughly linearly with cores for OCR.
* Regenerate everything with `make dataset && make eval`.
