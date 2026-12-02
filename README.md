# DocIntel — AI-Powered Document Intelligence System

DocIntel automates accounts-payable document processing. It ingests invoices, receipts, scanned PDFs (1,000+
pages), images, Excel workbooks and CSV files. From each it extracts structured invoice data with OCR and an LLM,
validates the arithmetic and completeness, flags duplicates and inconsistencies for human review, and
cross-verifies documents against each other (PDF ↔ PDF, PDF ↔ Excel). Everything is searchable through a REST API
and a web UI.

## Demo

A 99-second walkthrough of the running app: uploading 15 mixed files (digital and scanned PDFs, images, Excel,
CSV), live processing, the review queue, side-by-side invoice review with a total-mismatch error, correcting it,
and the audit history.

https://github.com/user-attachments/assets/2f9fa9b6-4379-4106-bd6e-1d2e08464db8

* [Watch on Google Drive](https://drive.google.com/file/d/1BpufNZrxnK-IHTEOI96jG3aRbWC_bZxn/view)
* Video file in this repo: [`docs/walkthrough/walkthrough.mp4`](docs/walkthrough/walkthrough.mp4)
* Step-by-step notes: [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md)

![Invoice review: source page beside extracted fields](docs/screenshots/06_review_error.png)

![Architecture](docs/diagrams/architecture.png)

## Highlights

| | |
|---|---|
| **Formats** | PDF (digital, scanned, hybrid, multi-invoice batches, 1,000+ pages), JPG, PNG, TIFF (multi-page), XLSX (all sheets), XLS, CSV (any delimiter / encoding) |
| **OCR** | Tesseract with OpenCV pre-processing: deskew, denoise, contrast normalisation, table-rule removal, rotation detection, adaptive binarisation retry. The OCR decision is made per page. |
| **Extraction** | `rules` (deterministic), `llm` (Claude tool-use or any OpenAI-compatible API, schema-constrained) or `hybrid` (LLM ⊕ rules cross-check). Every value carries a confidence score and the evidence text it came from. |
| **No invented values** | Grounding discards any LLM value that is not in the document. Missing data comes back as `null`, and nothing is computed or inferred. |
| **Validation** | Missing fields, invalid numbers / dates / currencies, `subtotal + tax ≠ total`, `qty × price ≠ amount`, line-item sum ≠ subtotal, unusual tax rate, low confidence, duplicate invoices, duplicate files |
| **Review** | Side-by-side view: the rendered source page next to the extracted fields, with per-field confidence and source evidence. Edit any field or line item; every correction is audited and re-validated. Approval workflow included. |
| **Cross-verification** | Matches invoices between two documents (OCR-tolerant number matching, then supplier + date + total) and reports per-field differences |
| **Search** | PostgreSQL full-text (GIN) + pgvector semantic search (HNSW), combined with reciprocal-rank fusion and structured filters |
| **Scale & reliability** | Celery workers with `acks_late`, retries with back-off, idempotent re-runs, crash recovery through a stale-job sweeper, streaming uploads, constant-memory page streaming |
| **Security** | API keys (constant-time compare) kept server-side by the UI's proxy, rate limiting, magic-byte type checks, size, decompression-bomb and zip-bomb guards, path-traversal-proof storage, CSV-injection-safe export, prompt-injection mitigation, non-root containers |

## Measured results

Full report: [`docs/EVALUATION_REPORT.md`](docs/EVALUATION_REPORT.md). The labeled dataset has 110 files and 786
invoices; the system was run end-to-end through the API on PostgreSQL with the `rules` extractor.

| Metric | Result |
|---|---|
| Field accuracy, 8 header fields (3 development layouts) | **99.46%** |
| Line items P / R / F1 | 99.12% / 98.92% / 99.02% |
| Hallucinated values for missing fields | **0** (26/26 returned as null) |
| **Held-out layout** (never used in development) | **87.5%** field accuracy; 100% routed to review |
| Document success / failure rate | **100% / 0%**; 8/8 corrupted files rejected with an error code |
| Injected arithmetic errors caught | 100% (11/11); clean invoices wrongly flagged 2.34% |
| 1,000-page PDF | **8.1 s**, 500/500 invoices, 100% field accuracy |
| 100-page scanned PDF (all OCR) | 59 s on 2 vCPUs, 98.88% field accuracy |
| Celery end-to-end throughput | ≈250 docs/min (60 mixed docs, 1 worker, 2 vCPU) |

> The LLM path is implemented and unit-tested with mocked providers, but it was **not** benchmarked here because
> the build environment had no API key. Run `EXTRACTOR=hybrid make eval` with `ANTHROPIC_API_KEY` set to measure it.
> The held-out result shows why it matters.

## Quick start (Docker)

```bash
cp .env.example .env              # set POSTGRES_PASSWORD, API_KEYS (and ANTHROPIC_API_KEY for LLM extraction)
docker compose up --build -d
open http://localhost:3000        # UI
open http://localhost:8000/docs   # interactive API docs (OpenAPI)
```

The stack runs `postgres` (pgvector), `redis`, `migrate` (Alembic, runs once), `api`, `worker`
(2 replicas × concurrency 2), `beat` and `frontend`. Scale OCR with `WORKER_REPLICAS` and `OCR_WORKERS`.

## Local development (without Docker)

Requirements: Python 3.11+, Node 20+, Tesseract 5 (`apt install tesseract-ocr tesseract-ocr-osd` /
`brew install tesseract`), and optionally PostgreSQL 16 + pgvector and Redis.

```bash
# backend — zero-dependency mode: SQLite + in-process background jobs
cd backend
pip install -r requirements-dev.txt
export DATABASE_URL=sqlite:///./docintel.db AUTO_CREATE_TABLES=true QUEUE_MODE=thread API_KEYS=dev-key-change-me
uvicorn app.main:app --reload --port 8000

# production-like: PostgreSQL + Redis + Celery
export DATABASE_URL=postgresql+psycopg://user:pass@localhost/docintel QUEUE_MODE=celery REDIS_URL=redis://localhost:6379/0
alembic upgrade head
uvicorn app.main:app --port 8000 &
celery -A app.worker.celery_app worker -Q documents -c 2 -l INFO &
celery -A app.worker.celery_app beat -l INFO &

# frontend
cd ../frontend
cp .env.example .env.local        # BACKEND_URL + API_KEY (server-side only)
npm install && npm run dev        # http://localhost:3000
```

## Using the API

All `/api/v1` endpoints require the `X-API-Key` header. Full reference: [`docs/API.md`](docs/API.md) and
`/docs` (Swagger UI).

```bash
KEY=dev-key-change-me
# upload several files at once (202 Accepted; processing happens in the background)
curl -H "X-API-Key: $KEY" -F files=@invoice.pdf -F files=@scan.jpg -F files=@ledger.xlsx \
     http://localhost:8000/api/v1/documents
# poll status, then fetch structured results
curl -H "X-API-Key: $KEY" "http://localhost:8000/api/v1/documents/status?ids=<id1>,<id2>"
curl -H "X-API-Key: $KEY" http://localhost:8000/api/v1/documents/<id>/results
# correct a value (audited + re-validated)
curl -X PATCH -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"total": "2876.10", "reason": "confirmed with supplier"}' http://localhost:8000/api/v1/invoices/<invoice_id>
# hybrid search with filters
curl -H "X-API-Key: $KEY" "http://localhost:8000/api/v1/search?q=laptop%20purchases&mode=hybrid&min_total=1000"
# cross-verify a PDF batch against an ERP export
curl -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"source_document_id":"<pdf_id>","target_document_id":"<xlsx_id>"}' http://localhost:8000/api/v1/reconciliations
# re-queue failed jobs
curl -X POST -H "X-API-Key: $KEY" http://localhost:8000/api/v1/jobs/reprocess-failed
```

## Tests

```bash
cd backend && python -m pytest                     # 126 tests, SQLite, ~20 s
TEST_DATABASE_URL=postgresql+psycopg://...  python -m pytest   # same suite on PostgreSQL + pgvector
cd frontend && npm test                            # unit tests (vitest)
```

The tests cover document processing, OCR, spreadsheet parsing, rule and LLM extraction (with mocked providers),
grounding, validation, every API endpoint, security controls and failure scenarios: corrupted, encrypted and blank
files, transient errors with retry, crashes, partial OCR failure, and reprocessing. Results and coverage (90%) are
in [`docs/TEST_RESULTS.md`](docs/TEST_RESULTS.md).

## Evaluation

```bash
make dataset   # 110 labeled files incl. a 1,000-page PDF (deterministic, seed 42)
make eval      # EXTRACTOR=hybrid + ANTHROPIC_API_KEY to evaluate the LLM path
cd backend && python -m evaluation.make_report     # regenerate docs/EVALUATION_REPORT.md from metrics
```

## Repository layout

```
backend/
  app/
    api/routes/        documents · invoices · search · reconciliation · jobs · stats
    processing/        file detection, PDF, OCR, images, spreadsheets, layout, segmentation
    extraction/        rules, LLM (+ prompt), grounding, hybrid merge, spreadsheet mapping
    services/          pipeline, validation, review, search, embeddings, reconciliation, storage, queue
    worker/            Celery app + tasks (processing, stale-job sweeper)
    models.py · schemas.py · security.py · config.py · main.py
  alembic/             migrations (pgvector, GIN full-text, HNSW)
  tests/               pytest suite
  evaluation/          synthetic labeled data generator, evaluation runner, report generator, results
frontend/              Next.js 16 app (UI + server-side API proxy), IBM Plex type, design tokens in app/globals.css
docs/                  architecture, database schema, API, evaluation, tests, AI disclosure, walkthrough
scripts/               walkthrough recorder (Playwright)
docker-compose.yml · Makefile
```

## Documentation

* [Architecture & design decisions](docs/ARCHITECTURE.md)
* [Database schema](docs/DATABASE_SCHEMA.md) (ERD + [`schema.sql`](docs/schema.sql))
* [API reference](docs/API.md) (+ [`openapi.json`](docs/openapi.json))
* [Evaluation report](docs/EVALUATION_REPORT.md)
* [Test results](docs/TEST_RESULTS.md)
* [UI design](docs/UI_DESIGN.md)
* [Walkthrough](docs/WALKTHROUGH.md) (video: `docs/walkthrough/walkthrough.mp4`, screenshots in `docs/screenshots/`)
* [AI prompts & AI-assisted development disclosure](docs/AI_DISCLOSURE.md)

## Configuration

All settings are environment variables (see [`backend/app/config.py`](backend/app/config.py) and `.env.example`).
The most important ones:

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./docintel.db` | PostgreSQL in production |
| `QUEUE_MODE` | `celery` | `celery`, `thread` (dev), `eager` (tests) |
| `API_KEYS` | `dev-key-change-me` | comma-separated accepted keys |
| `EXTRACTOR` | `hybrid` | `rules`, `llm`, `hybrid` (no key → rules) |
| `LLM_PROVIDER` / `LLM_MODEL` | `anthropic` / `claude-haiku-5-5` | or `openai` + any compatible endpoint |
| `EMBEDDING_PROVIDER` | `hashing` (`fastembed` in Docker) | semantic search model |
| `OCR_WORKERS` / `OCR_DPI` | `2` / `300` | OCR parallelism / render resolution |
| `MAX_UPLOAD_MB` / `MAX_PDF_PAGES` | `200` / `3000` | input limits |
| `RATE_LIMIT_PER_MINUTE` | `300` | per API key |
| `REVIEW_CONFIDENCE_THRESHOLD` | `0.6` | fields below go to review |
| `AMOUNT_ABS_TOLERANCE` | `0.02` | rounding tolerance for arithmetic checks |
| `DATE_DAY_FIRST` | `true` | how ambiguous dates like 03/04/2025 are read |

## License

[MIT](LICENSE) © 2026 foysalpranto121.

Third-party dependencies keep their own licences. Note that PyMuPDF, used for PDF rendering, is licensed under
AGPL-3.0 (or a commercial licence from Artifex): check its terms before distributing DocIntel or running it as a
service.
