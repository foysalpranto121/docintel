# Sample documents

A subset of the labeled evaluation dataset (`backend/evaluation/dataset`, regenerate with `make dataset`), for
trying the system by hand. Ground truth for every file is in the full dataset's `labels.json`.

| File | What it demonstrates |
|---|---|
| `digital_001.pdf` | Digital invoice ("modern" layout: symbols, `Mar 14, 2025` dates, side-by-side From / Bill To) |
| `digital_007.pdf` | Invoice whose printed total is wrong → `TOTAL_MISMATCH`, needs review; fix it in the UI |
| `scanned_000.pdf` | Heavily degraded image-only PDF → OCR |
| `image_000.jpg` | Low-quality photo (150 DPI, heavy noise, JPEG q45) |
| `image_001.png` | Scanned PNG |
| `image_000.tiff` | Multi-page TIFF (invoice spanning 2 pages) |
| `sheet_000.xlsx` | Purchase register with title rows, one row per line item |
| `sheet_001.xlsx` | Workbook with an Invoices sheet + a Lines sheet joined by invoice number |
| `legacy_000.xls` | Legacy Excel 97 file |
| `ledger_001.csv` | `;`-delimited, Windows-1252 encoded, day-first dates |
| `batch_0.pdf` | 15 invoices in one PDF (some span 2 pages) → split automatically |
| `recon_invoices.pdf` + `recon_ledger.xlsx` | Cross-verification pair: 2 posting errors, 1 missing, 1 extra |
| `corrupt_truncated.pdf`, `corrupt_encrypted.pdf` | Fail cleanly with `CORRUPTED_FILE` / `ENCRYPTED_FILE` |
| `holdout_000.pdf` | Unseen layout (generalisation check; see the evaluation report §4) |
| `large_1000_pages.pdf` | 1,000 pages / 500 invoices (throughput) |
