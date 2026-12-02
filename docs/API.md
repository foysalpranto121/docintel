# API Reference

Base URL `http://localhost:8000`. Interactive docs: `/docs` (Swagger UI), `/redoc`. Machine-readable spec:
[`openapi.json`](openapi.json).

**Auth:** every `/api/v1/*` request needs the header `X-API-Key: <key>` (keys come from `API_KEYS`).
**Errors:** always JSON in the form `{"error": {"code": "NOT_FOUND", "message": "...", "details": [...]}}`.
**Money** fields are decimal strings (`"1234.50"`). **Dates** are ISO-8601. Every response carries an
`X-Request-ID` header.

## Documents

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/documents` | Upload 1–50 files (`multipart/form-data`, field `files`). Returns **202** with `accepted[]` (id, status, duplicate_of_id) and `rejected[]` (code, message). Returns 400 if every file was rejected, 413 if there are too many files. |
| `GET` | `/api/v1/documents` | List with filters `status` (comma-separated), `file_type`, `q` (filename), `limit`, `offset`. Each item includes `needs_review_count` and `issue_counts`. |
| `GET` | `/api/v1/documents/status?ids=a,b,c` | Batch status for polling (≤ 200 ids): `status`, `stage`, `progress`, `error_code`, `invoice_count` |
| `GET` | `/api/v1/documents/{id}` | Full detail: metadata, invoices (with line items and issues), document-level issues |
| `GET` | `/api/v1/documents/{id}/status` | Processing status of one document |
| `GET` | `/api/v1/documents/{id}/results` | Extracted invoices: fields, `field_confidence`, `evidence`, line items, validation issues |
| `GET` | `/api/v1/documents/{id}/pages?limit&offset` | Extracted text per page/sheet (`method`, `ocr_confidence`), paginated |
| `GET` | `/api/v1/documents/{id}/history` | Processing events (stage, status, duration, attempt) and manual corrections |
| `GET` | `/api/v1/documents/{id}/pages/{n}/preview?width=1100` | Rendered page image (PNG) of a PDF page or image frame, for side-by-side review. Spreadsheets return 415 |
| `GET` | `/api/v1/documents/{id}/file` | Download the original file |
| `POST` | `/api/v1/documents/{id}/reprocess?force=false` | Re-run the pipeline (409 while processing unless `force`) |
| `DELETE` | `/api/v1/documents/{id}` | Delete the document, its results and the stored file |

## Invoices (results, filtering, corrections)

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/invoices` | Keyword/structured filtering: `supplier`, `customer`, `invoice_number` (contains), `currency`, `date_from`, `date_to`, `min_total`, `max_total`, `needs_review`, `document_id`, `sort` (`-created_at`, `invoice_date`, `total`, ...), pagination |
| `GET` | `/api/v1/invoices/export.csv` | Same filters, streamed CSV for ERP import (formula-injection safe) |
| `GET` | `/api/v1/invoices/{id}` | One invoice with line items and issues |
| `PATCH` | `/api/v1/invoices/{id}` | **Manual correction.** Send only the fields to change (`null` clears a field). Optional `line_items` replaces all lines, and `reason`/`corrected_by` go to the audit log. Each change is recorded in `corrections`, its confidence is set to 1.0, and the invoice is re-validated (including duplicates) before the document status is recomputed. 422 on invalid values / unknown fields / no-op. |
| `POST` | `/api/v1/invoices/{id}/approve` | Reviewer accepts the invoice as-is (`{"note": "..."}`), clearing `needs_review` |

## Search

`GET /api/v1/search?q=...&mode=hybrid|keyword|semantic` plus the same structured filters as `/invoices`, and
`status`, `file_type`, `limit`, `offset`.

* `keyword`: PostgreSQL `websearch_to_tsquery` (supports `"phrases"`, `OR`, `-exclude`) ranked by `ts_rank_cd`.
  Exact hits on invoice number / supplier / customer rank first.
* `semantic`: pgvector cosine kNN over chunk embeddings, best chunk per document.
* `hybrid` (default): reciprocal-rank fusion of both.
* Without `q`: pure structured filtering.

Each result has `document_id`, `filename`, `score`, `match`, `page_number`, `snippet` (matches wrapped in `<<…>>`)
and up to 5 invoice summaries.

## Cross-verification

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/reconciliations` | `{"source_document_id", "target_document_id", "tolerance": "0.02"}` → summary (`matched`, `mismatch`, `missing_in_target`, `missing_in_source`, `match_rate`, `fields_with_differences`) and per-invoice `results` with field-level `differences`. Both documents must be processed (409 otherwise). |
| `GET` | `/api/v1/reconciliations` | Recent runs |
| `GET` | `/api/v1/reconciliations/{id}` | One run |

## Jobs, stats, health

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/jobs/reprocess-failed?include_permanent=false` | Re-queue failed jobs. The optional body `{"error_code": "...", "document_ids": [...]}` narrows the set. By default deterministic failures (corrupted/encrypted/unsupported/empty/too-large) are skipped. |
| `GET` | `/api/v1/jobs/summary` | Counts by status and failures by error code |
| `GET` | `/api/v1/stats` | Dashboard: documents by status/type, success & failure rate, pages (OCR), invoices (review / corrected), average processing time per type, top issue codes |
| `GET` | `/health` | Liveness (no auth) |
| `GET` | `/ready` | Readiness: database + broker (no auth; 503 when degraded) |

## Validation issue codes

| Code | Severity | Meaning |
|---|---|---|
| `MISSING_FIELD` | error for invoice number, date, supplier, total; warning otherwise | Field not found in the document |
| `TOTAL_MISMATCH` | error | subtotal + tax ≠ total (beyond tolerance) |
| `LINE_ITEM_MISMATCH` | error | quantity × unit price ≠ line amount |
| `LINE_ITEMS_SUM_MISMATCH` | error | sum of line amounts ≠ subtotal (or total when there is no tax) |
| `INVALID_AMOUNT` / `NEGATIVE_AMOUNT` | error / warning | Implausible value / credit note to confirm |
| `UNUSUAL_TAX_RATE` | warning (review) | Tax above `MAX_REASONABLE_TAX_RATE` of subtotal |
| `INVALID_DATE` | warning (review) | Future date or before 1990 |
| `AMBIGUOUS_DATE` | warning | e.g. 03/04/2025, read using `DATE_DAY_FIRST` |
| `INVALID_CURRENCY` | error | Not an ISO-4217 code |
| `LOW_CONFIDENCE` | warning (review) | Field confidence below `REVIEW_CONFIDENCE_THRESHOLD` |
| `EXTRACTION_CONFLICT` | warning (review) | LLM and rules disagree, or spreadsheet rows disagree |
| `UNGROUNDED_VALUE_DISCARDED` | warning (review) | LLM value not found in the document was dropped |
| `DUPLICATE_INVOICE` | error | Same supplier + invoice number already in another document, or repeated within one |
| `CROSS_SOURCE_MATCH` | warning (error if totals differ) | Same invoice in a spreadsheet export and a PDF/scan |
| `DUPLICATE_FILE` | warning | Byte-identical file uploaded before (SHA-256) |
| `EXTENSION_MISMATCH` | warning | Extension disagrees with content |
| `NO_INVOICE_FOUND` | error | Document processed but no invoice data identified |

## Processing error codes (`documents.error_code`)

`UNSUPPORTED_FILE_TYPE`, `EMPTY_FILE`, `FILE_TOO_LARGE`, `CORRUPTED_FILE`, `ENCRYPTED_FILE`, `EMPTY_DOCUMENT`
(permanent, no retry) · `OCR_FAILED`, `INTERNAL_ERROR`, `TIMEOUT` (retried with back-off up to
`JOB_MAX_ATTEMPTS`).
