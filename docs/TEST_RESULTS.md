# Test Results

Run on 2026-12-02 in the build VM (Python 3.13, PostgreSQL 16.x + pgvector 0.6, Tesseract 5.3, Node 22). Raw outputs: [`test-results/`](test-results/) (JUnit XML + console logs).

| Suite | Tests | Failures | Errors | Time |
|---|---|---|---|---|
| Backend on SQLite (with coverage) | 126 | 0 | 0 | 22.8 s |
| Backend on PostgreSQL + pgvector | 126 | 0 | 0 | 19.5 s |
| Frontend (vitest) | 6 | 0 | 0 | < 1 s |
| Frontend type-check + production build (`tsc`, `next build`) | — | 0 | 0 | — |

**Backend line coverage: 90%** (`pytest --cov=app`; full table in `test-results/backend-sqlite.txt`).

## What is covered

| Area | Test module | Examples |
|---|---|---|
| Document processing | `test_processing.py` | magic-byte detection (11 cases), extension mismatch, digital PDF text layer, scanned PDF → OCR, hybrid PDF per-page decision, progress callbacks, encrypted / truncated PDFs, garbage text-layer detection |
| OCR | `test_processing.py` | layout reconstruction, skew estimation, PNG / poor-quality JPEG / multi-page TIFF / 90°-rotated scans, blank and truncated images |
| Spreadsheet parsing | `test_processing.py`, `test_extraction.py` | title rows above header, multiple sheets, legacy XLS, `;` + Windows-1252 CSV, malformed CSV rows, empty / corrupt files, column synonym + fuzzy mapping, line-item grouping, header/line sheet join |
| AI extraction | `test_extraction.py`, `test_llm_and_validation.py` | all 3 layouts end-to-end, missing fields → null, due date ≠ invoice date, VAT Reg No ≠ tax, item named "Tax consulting", multi-invoice segmentation across page breaks, forced tool call, hybrid agreement, **hallucinated values discarded**, OCR-tolerant grounding, **prompt-injection** routed to review, LLM failure → retry → rules fallback, OpenAI-compatible provider, truncation |
| Validation | `test_llm_and_validation.py`, `test_api.py` | clean invoice, total / line / sum mismatches, rounding tolerance, missing required/optional fields, negative amounts, tax rate, dates, currency, low confidence, duplicates (scan of same invoice), duplicate file, cross-source match |
| API endpoints | `test_api.py` | auth (missing/invalid/rotated key), security headers, rate limiting, multi-format upload, rejections (type / content / empty / size / count), filename sanitising, status/batch status/results/pages/history/download, filters, 404/422, corrections + audit + re-validation, approval, CSV export injection safety, keyword/semantic/hybrid search, PDF↔Excel and PDF↔PDF cross-verification, page-preview rendering (PDF, multi-page TIFF, 415 for spreadsheets), reprocess, stats, delete |
| Failure scenarios | `test_failures.py` | corrupted / encrypted / blank files, non-invoice document, transient error → retry → success, crash → fails after max attempts with no partial data, single OCR page failure doesn't fail the document, bulk reprocess of failed jobs (skipping permanent errors), 409 on reprocess while processing |

## Test inventory

<details><summary><b>test_api</b> (20)</summary>

- `test_requires_api_key`
- `test_health_and_security_headers`
- `test_rate_limit`
- `test_upload_multiple_formats_end_to_end`
- `test_upload_rejections`
- `test_upload_size_and_count_limits`
- `test_filename_is_sanitised`
- `test_status_pages_history_and_download`
- `test_list_documents_filters_and_404`
- `test_error_invoice_flagged_then_corrected`
- `test_correction_validation_errors`
- `test_approve_invoice`
- `test_duplicate_and_cross_source_detection`
- `test_invoice_filtering_and_csv_export_is_injection_safe`
- `test_keyword_semantic_hybrid_search`
- `test_pdf_vs_excel_cross_verification`
- `test_pdf_vs_pdf_cross_verification`
- `test_reprocess_and_stats`
- `test_semantic_search_is_not_monopolised_by_one_large_document`
- `test_page_preview_rendering`
</details>

<details><summary><b>test_extraction</b> (39)</summary>

- `test_parse_amount[1,234.56-1234.56]`
- `test_parse_amount[1.234,56-1234.56]`
- `test_parse_amount[(99.00)--99.00]`
- `test_parse_amount[$ 12-12]`
- `test_parse_amount[USD 1,000.00-1000.00]`
- `test_parse_amount[\u20ac1.234.567,89-1234567.89]`
- `test_parse_amount[12,5-12.5]`
- `test_parse_amount[3,135,57-3135.57]`
- `test_parse_amount[1,2O0.00-1200.00]`
- `test_parse_amount[abc-None]`
- `test_parse_amount[-None]`
- `test_parse_amount[None-None]`
- `test_parse_amount[42-42]`
- `test_parse_amount[-15.00--15.00]`
- `test_find_amounts_skips_dates_percent_and_ids`
- `test_parse_date[2025-03-12-expected0]`
- `test_parse_date[12/03/2025-expected1]`
- `test_parse_date[03/25/2025-expected2]`
- `test_parse_date[Mar 12, 2025-expected3]`
- `test_parse_date[12 March 2025-expected4]`
- `test_parse_date[12-Mar-2025-expected5]`
- `test_parse_date[45731-expected6]`
- `test_parse_date[not a date-None]`
- `test_currency_detection`
- `test_rules_extract_all_layouts[classic]`
- `test_rules_extract_all_layouts[modern]`
- `test_rules_extract_all_layouts[minimal]`
- `test_missing_fields_are_null_not_invented`
- `test_due_date_is_not_invoice_date`
- `test_tax_id_line_is_not_tax_amount`
- `test_item_named_like_total_is_not_a_total`
- `test_ocr_confidence_scales_field_confidence`
- `test_multi_invoice_segmentation`
- `test_column_mapping_synonyms_and_fuzzy`
- `test_spreadsheet_flat_register_groups_line_items`
- `test_spreadsheet_header_and_item_sheets_are_joined`
- `test_csv_mapping_with_day_first_dates`
- `test_unrecognised_sheet_yields_warning`
- `test_money_helper`
</details>

<details><summary><b>test_failures</b> (10)</summary>

- `test_corrupted_pdf_fails_with_reason`
- `test_encrypted_pdf_and_corrupt_xlsx`
- `test_blank_scan_fails_as_empty`
- `test_non_invoice_document_needs_review`
- `test_extension_mismatch_is_processed_by_content`
- `test_transient_error_is_retried_then_succeeds`
- `test_unexpected_crash_fails_after_max_attempts`
- `test_single_page_ocr_failure_does_not_fail_document`
- `test_reprocess_failed_endpoint`
- `test_reprocess_conflict_while_processing`
</details>

<details><summary><b>test_llm_and_validation</b> (19)</summary>

- `test_llm_request_uses_forced_tool_and_wraps_document`
- `test_hybrid_agreement_boosts_confidence`
- `test_hallucinated_values_are_discarded`
- `test_ocr_typo_tolerant_grounding`
- `test_prompt_injection_cannot_silently_change_values`
- `test_llm_failure_falls_back_to_rules`
- `test_no_api_key_means_rules_mode`
- `test_openai_compatible_provider`
- `test_payload_normalisation`
- `test_long_documents_are_truncated_head_and_tail`
- `test_merge_disagreement_flags_conflict`
- `test_clean_invoice_has_no_issues`
- `test_total_mismatch`
- `test_rounding_within_tolerance_is_ok`
- `test_line_item_math_and_sum`
- `test_missing_required_and_optional_fields`
- `test_numeric_sanity_rules`
- `test_date_and_currency_rules`
- `test_low_confidence_requires_review`
</details>

<details><summary><b>test_processing</b> (38)</summary>

- `test_sniff_bytes[%PDF-1.7\n-a.pdf-pdf]`
- `test_sniff_bytes[\x89PNG\r\n\x1a\nxxxx-a.png-png]`
- `test_sniff_bytes[\xff\xd8\xff\xe0-a.jpg-jpg]`
- `test_sniff_bytes[II*\x00-a.tif-tiff]`
- `test_sniff_bytes[MM\x00*-a.tiff-tiff]`
- `test_sniff_bytes[\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1-a.xls-xls]`
- `test_sniff_bytes[PK\x03\x04-a.xlsx-zip]`
- `test_sniff_bytes[Invoice,Total\n1,2\n-a.csv-csv]`
- `test_sniff_bytes[MZ\x90\x00-a.exe-None]`
- `test_sniff_bytes[<html><script>-a.pdf-None]`
- `test_sniff_bytes[col\x00umn-a.csv-None]`
- `test_detect_extension_mismatch`
- `test_detect_xlsx_and_corrupt_zip`
- `test_detect_unsupported`
- `test_digital_pdf_uses_text_layer`
- `test_scanned_pdf_falls_back_to_ocr`
- `test_hybrid_pdf_per_page_decision`
- `test_progress_callback_reports_pages`
- `test_encrypted_pdf`
- `test_truncated_pdf_is_corrupted`
- `test_text_quality_detects_garbage_layer`
- `test_layout_reconstruction_keeps_columns`
- `test_skew_estimation`
- `test_png_ocr`
- `test_poor_quality_jpeg_ocr`
- `test_multipage_tiff`
- `test_rotated_scan_is_recovered`
- `test_blank_image_is_empty_document`
- `test_truncated_image_is_corrupted`
- `test_ocr_image_on_numpy_array`
- `test_xlsx_header_detection_with_title_rows`
- `test_xlsx_multiple_sheets`
- `test_legacy_xls`
- `test_csv_semicolon_latin1`
- `test_csv_with_malformed_lines`
- `test_empty_csv`
- `test_corrupt_xlsx`
- `test_header_row_scoring`
</details>

## Reproduce

```bash
cd backend
python -m pytest --cov=app                                   # SQLite
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost/docintel_test python -m pytest
cd ../frontend && npm test && npm run typecheck && npm run build
```
