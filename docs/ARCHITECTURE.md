# Architecture & Design Decisions

![Architecture diagram](diagrams/architecture.png)

(Source: [`diagrams/architecture.dot`](diagrams/architecture.dot); SVG: [`diagrams/architecture.svg`](diagrams/architecture.svg))

## Components

| Component | Technology | Responsibility |
|---|---|---|
| Web UI | Next.js 16 / React 19 | Upload with per-file progress, live processing status, review & correction editor, search, cross-verification, dashboard |
| BFF proxy | Next.js route handler `/api/backend/*` | Adds the API key **server-side** (it never reaches the browser), streams request/response bodies |
| API | FastAPI (Python 3.12), Pydantic v2 | REST endpoints, auth, rate limiting, request validation, OpenAPI docs. Stateless, so it scales horizontally |
| Queue | Celery + Redis | Durable background jobs for OCR/LLM work, retries with exponential back-off, beat scheduler |
| Workers | Celery prefork workers | Run the processing pipeline; scale by replicas × concurrency × `OCR_WORKERS` threads |
| Database | PostgreSQL 16 + pgvector | Metadata, extracted text, structured results, validation issues, history, corrections, reconciliations, vectors |
| Search | PostgreSQL FTS (GIN) + pgvector (HNSW) | Keyword, semantic and hybrid (reciprocal-rank fusion) search |
| File storage | Volume (S3-compatible in production) | Original uploads, stored under random UUID names |
| OCR | Tesseract 5 + OpenCV | Text recognition with image pre-processing |
| LLM | Claude via tool use, or any OpenAI-compatible endpoint | Schema-constrained field extraction |

## Processing pipeline

`backend/app/services/pipeline.py`. Each stage writes a `processing_events` row (stage, status, duration) and
updates `documents.progress`/`stage`, so the UI can show live progress and the full history.

1. **Detect.** The file type is decided by content (magic bytes), never by extension. An extension mismatch is
   processed by its real type and flagged.
2. **Parse.**
   * *PDF*: pages are streamed one at a time (constant memory). The text layer is used when it is present and of
     good quality. Otherwise the page is rendered at 300 DPI and OCR'd, so the decision is per page and hybrid
     PDFs work. Pages with garbage text layers (broken font encodings) are detected by a character-quality check.
     OCR runs in a bounded thread pool (Tesseract is a subprocess, so threads give real parallelism inside Celery
     prefork workers, where child processes are not allowed). A failing page is marked `failed`, and the rest of
     the document still processes.
   * *Images*: EXIF orientation, multi-page TIFF, 16-bit TIFF, decompression-bomb guard.
   * *OCR pre-processing*: upscale low-resolution captures → median denoise → contrast normalisation →
     projection-profile deskew → **removal of table rule lines**. The line above the totals block caused most digit
     errors. In a development spot check on degraded scans, removing it (together with two OCR-tolerant
     amount/currency parsing fixes) moved field accuracy from 42/48 to 143/144 fields. If
     confidence stays low, the page is retried with orientation detection (90/180/270°) and with adaptive
     binarisation, and the best result is kept.
   * *Layout reconstruction*: word boxes from both PyMuPDF and Tesseract go through the same
     `words_to_text()`. It groups words into visual lines, turns wide gaps into column separators and tall gaps
     into blank lines, so extraction sees one consistent representation whether or not a page was scanned.
   * *Spreadsheets*: every sheet, header-row detection (title rows above the header are common), duplicate
     column names, Excel serial dates, CSV encoding (BOM → UTF-8 → Windows-1252 → statistical) and delimiter
     sniffing, malformed-row skipping with a warning, zip-bomb guard.
3. **Segment.** Batch PDFs (for example, 500 invoices in 1,000 pages) are split into invoices using cheap per-page
   signals: `Page 1 of N`, `continued` markers, and changes of invoice number. No LLM calls are needed for this
   step.
4. **Extract.** See below. Spreadsheets bypass OCR/LLM: columns are mapped to canonical fields with a synonym
   table plus fuzzy matching, and rows are grouped by invoice number. Header sheets and line-item sheets are
   joined.
5. **Validate.** Rule engine (`services/validation.py`) and DB-backed duplicate detection. Errors, and selected
   warnings such as low confidence, set `needs_review`.
6. **Index.** Page text is chunked (~900 characters with overlap), embedded, and stored with the model name.

The document ends as `completed`, `needs_review` (some invoice needs a human, or no invoice was found) or `failed`
(with `error_code`).

## Extraction design: preventing invented values

* **Rules engine** (`extraction/rules.py`): layout-aware label matching with OCR-tolerant patterns
  (`lnvoice`, `Tota1`, `N0`), value-on-same-line / next-column / aligned-line-below resolution, prioritised total
  labels, exclusion of look-alikes (`VAT Reg No` is not a tax amount, a `Tax consulting` line item is not a tax
  line), item-table parsing across page breaks, and confidence scaled by OCR confidence. Arithmetic agreement
  (`subtotal + tax = total`, item sum = subtotal) **raises** confidence, because it is strong evidence that the OCR
  digits are right.
* **LLM** (`extraction/llm.py`): a forced tool call with a strict JSON schema (temperature 0), and a system prompt
  ([`prompts/invoice_extraction_system.md`](../backend/app/extraction/prompts/invoice_extraction_system.md)) that
  requires `null` for anything not explicitly printed and forbids computing values. Long documents are truncated
  as head + tail (totals live at the end). Calls share a process-wide semaphore and are retried on 429/5xx with
  jittered back-off.
* **Grounding** (`extraction/grounding.py`): every LLM value must be found in the source text. Strings must match
  exactly or OCR-tolerantly (≥ 0.82 similarity); amounts must appear among the parsed amounts; dates among the
  parsed dates (either reading of an ambiguous date); the currency code or symbol must be present. Ungrounded
  values are **dropped** and recorded as a warning, so the answer is `null`, never invented. This also blunts
  prompt injection: an instruction in the document cannot make the model emit a value that isn't there.
* **Hybrid merge** (`extraction/extractor.py`): field-by-field. Agreement raises confidence, a value from only one
  engine is kept at that engine's confidence, and a disagreement keeps the LLM value at ≤ 0.55 confidence with an
  `EXTRACTION_CONFLICT`, which forces review. For line items, the set that reconciles with the subtotal wins.
  Without an API key the system degrades to rules automatically, and the same happens if the LLM fails at
  runtime.

## Why these technology choices

| Decision | Rationale | Alternatives considered |
|---|---|---|
| **Python/FastAPI for the whole backend** instead of NestJS + Python OCR service | OCR, PDF, pandas and LLM SDKs are Python-native. A single language removes an inter-service hop and keeps one data model (Pydantic) from pipeline to API. FastAPI provides async I/O for uploads and OpenAPI for free. | NestJS API + Python worker: two runtimes and duplicated schemas for no functional gain |
| **Celery + Redis** (the Python equivalent of BullMQ) | Mature retries, `acks_late` + `reject_on_worker_lost` for crash safety, routing, beat scheduler. Job *state* lives in PostgreSQL, so the broker can be flushed without losing history. | RQ/arq (fewer reliability features), BullMQ (Node only) |
| **PostgreSQL + pgvector** for both data and vectors | One transactional store, so there is no dual-write consistency problem between a DB and a separate vector DB. Filters and vectors work in one SQL query. HNSW gives sub-100 ms queries at this scale. | Qdrant/Weaviate: worth it beyond ~10M+ chunks; the embedding layer is isolated to make that swap easy |
| **PostgreSQL full-text** for keywords | GIN expression index, `websearch_to_tsquery` syntax (quotes, `-exclude`, `OR`), no extra infrastructure | Elasticsearch/OpenSearch: operational cost not justified |
| **Tesseract + OpenCV** | Free, local (no document data leaves the network for OCR), good on printed text with pre-processing | Cloud OCR (Textract, Azure DI): better on handwriting, but adds cost and data residency concerns. Could be added as another `parse` backend |
| **Hybrid rules + LLM** instead of LLM-only | Rules are free, instant and deterministic on known templates. The LLM covers unseen layouts. The cross-check yields calibrated confidence and catches LLM mistakes. Measured: rules alone reach 99.5% on known layouts and 87.5% on an unseen one. | LLM-only: cost per page, latency, nondeterminism and no independent check |
| **fastembed (bge-small, ONNX)** for embeddings | 384-d, CPU-only, no PyTorch (small image), good retrieval quality. A deterministic hashing embedder serves as offline fallback for tests. | OpenAI/Voyage embeddings: external dependency per chunk |
| **Next.js with a BFF proxy** | Keeps the API key off the client, gives same-origin requests (no CORS in the browser), and streams uploads | Exposing the key via `NEXT_PUBLIC_*`: insecure |
| **SQLite support** for dev/tests | `pytest` runs anywhere in about 20 s. The same suite also runs against PostgreSQL (`make test-pg`), so PG-specific paths (FTS, pgvector) are tested too. | PG-only tests: slower onboarding |

## Scalability

* **Large files**: uploads stream to disk in 1 MB chunks with a running size check and SHA-256. PDFs are read page
  by page. Rendered OCR images are bounded by back-pressure (`2 × OCR_WORKERS` in flight). Chunks are inserted in
  batches of 256 with a commit per batch. Measured: a 1,000-page PDF in about 8 s, and 100 scanned pages in 59 s
  on 2 vCPUs.
* **Throughput**: the API is stateless (N replicas behind a load balancer). Workers scale horizontally
  (`WORKER_REPLICAS`) and vertically (`--concurrency`, `OCR_WORKERS`). `worker_prefetch_multiplier=1` prevents one
  worker from hoarding long jobs. LLM concurrency is capped per process to respect provider rate limits.
* **Database**: indexes on status/created_at, sha256, duplicate_key, invoice number/date/supplier/total, a GIN
  full-text index and an HNSW vector index. Listing endpoints are paginated (max 100–200 per page). Page text is
  served paginated, which matters for 1,000-page documents.
* **Next steps at higher scale**: S3 storage with pre-signed direct uploads; page-range fan-out of a single huge
  scanned PDF across workers (Celery chord); read replicas for search; partitioning `document_chunks` by month;
  a dedicated vector DB beyond tens of millions of chunks.

## Reliability

* **Idempotent jobs**: a run first deletes previous results for the document, so retries and reprocessing never
  duplicate data.
* **Error taxonomy**: `ProcessingError.retryable`. Permanent errors (corrupted, encrypted, unsupported, empty, too
  large) fail immediately with a code. Transient ones (OCR crash, DB/LLM outage, unexpected exceptions) retry with
  back-off up to `JOB_MAX_ATTEMPTS`, and the document shows `queued / retry_scheduled` in between.
* **Crash safety**: `acks_late` + `reject_on_worker_lost` redeliver jobs from dead workers. A **beat sweeper**
  re-queues documents stuck in `queued`/`processing` (lost broker message, killed container). If Redis is down at
  upload time, the upload still succeeds and the sweeper enqueues it later.
* **Graceful degradation**: no LLM key or an LLM outage falls back to rules; fastembed unavailable falls back to
  the hashing embedder; a failed OCR page doesn't fail the document.
* **Observability**: JSON logs with request IDs, per-stage durations in `processing_events`, `/health`
  (liveness), `/ready` (DB + broker), `/api/v1/jobs/summary`, `/api/v1/stats`.

## Security

| Threat | Control |
|---|---|
| Unauthenticated access | `X-API-Key` on every `/api/v1` route, constant-time comparison, multiple keys for rotation. Principals are logged as key fingerprints, never the key itself |
| Key leakage to browsers | The UI calls its own server, which attaches the key (BFF proxy) |
| Abuse / DoS | Per-key rate limit (Redis-backed across replicas), max files per request, max upload size enforced while streaming, max PDF pages, Pillow decompression-bomb limit, XLSX zip-bomb guard, OCR per-page timeout, Celery task time limits |
| Malicious files | Content sniffing (magic bytes) with an allow-list; nothing is executed. PDFs are parsed by MuPDF with encrypted files rejected. Spreadsheets are read as data only (no formulas evaluated, no macros) |
| Path traversal | Original filenames are sanitised and stored only as metadata. Files are saved under random UUID paths, and deletion is constrained to the storage root |
| Injection | SQLAlchemy parameterised queries and escaped `LIKE` patterns. Search snippets render without `innerHTML`. CSV export neutralises formula injection (`=`, `+`, `-`, `@`) |
| Prompt injection | Document text is wrapped in tags and declared untrusted in the system prompt, output goes through a forced tool schema, every value must be grounded in the source, and the LLM has no tools with side effects |
| Transport / browser | Security headers on API and UI (`nosniff`, `DENY` framing, CSP on the API, `no-referrer`), strict CORS allow-list |
| Secrets | Environment variables only; `.env` is git-ignored |
| Containers | Non-root users, minimal slim/alpine images, health checks |
| Auditability | Append-only processing events, a correction log with who/when/why/old→new, and an approval record |

For production I would add: TLS at the ingress, OIDC/SSO with role-based access (viewer / reviewer / admin) in
place of shared API keys, malware scanning (ClamAV) at upload, encryption at rest for the storage bucket, and
retention policies.
