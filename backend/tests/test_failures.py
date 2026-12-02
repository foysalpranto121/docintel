"""Failure scenarios: corrupted/encrypted/empty files, retries, partial OCR failures, reprocessing."""
from __future__ import annotations

from app.processing.types import OCRError
from tests.test_api import doc, upload


def test_corrupted_pdf_fails_with_reason(client, files):
    r = upload(client, files.truncated_pdf).json()["accepted"][0]
    d = doc(client, r["id"])
    assert d["status"] == "failed" and d["error_code"] in {"CORRUPTED_FILE", "EMPTY_DOCUMENT"}
    assert d["attempts"] == 1  # permanent error: not retried
    events = client.get(f"/api/v1/documents/{r['id']}/history").json()["events"]
    assert events[-1]["status"] == "failed" and events[-1]["details"]["retryable"] is False


def test_encrypted_pdf_and_corrupt_xlsx(client, files):
    ids = [a["id"] for a in upload(client, files.encrypted_pdf, files.corrupt_xlsx).json()["accepted"]]
    assert [doc(client, i)["error_code"] for i in ids] == ["ENCRYPTED_FILE", "CORRUPTED_FILE"]


def test_blank_scan_fails_as_empty(client, files):
    d = doc(client, upload(client, files.blank_png).json()["accepted"][0]["id"])
    assert d["status"] == "failed" and d["error_code"] == "EMPTY_DOCUMENT"


def test_non_invoice_document_needs_review(client, tmp_path):
    p = tmp_path / "people.csv"
    p.write_text("Name,Age\nAlice,30\n")
    d = doc(client, upload(client, p).json()["accepted"][0]["id"])
    assert d["status"] == "needs_review" and d["invoice_count"] == 0
    assert d["document_issues"][0]["code"] == "NO_INVOICE_FOUND"


def test_extension_mismatch_is_processed_by_content(client, files):
    d = doc(client, upload(client, ("scan.pdf", files.png.read_bytes(), "application/pdf")).json()["accepted"][0]["id"])
    assert d["file_type"] == "png" and d["status"] in ("completed", "needs_review")
    assert "EXTENSION_MISMATCH" in {i["code"] for i in d["document_issues"]}


def test_transient_error_is_retried_then_succeeds(client, files, monkeypatch):
    import app.services.pipeline as pipeline

    real = pipeline.parse_file
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OCRError("tesseract crashed")
        return real(*a, **kw)

    monkeypatch.setattr(pipeline, "parse_file", flaky)
    d = doc(client, upload(client, files.digital_pdf).json()["accepted"][0]["id"])
    assert d["status"] == "completed" and d["attempts"] == 2
    statuses = [(e["stage"], e["status"]) for e in client.get(f"/api/v1/documents/{d['id']}/history").json()["events"]]
    assert ("parse", "failed") in statuses and ("pipeline", "succeeded") in statuses


def test_unexpected_crash_fails_after_max_attempts(client, files, monkeypatch, settings):
    import app.services.pipeline as pipeline

    def boom(*a, **kw):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(pipeline, "segment_pages", boom)
    d = doc(client, upload(client, files.digital_pdf).json()["accepted"][0]["id"])
    assert d["status"] == "failed" and d["error_code"] == "INTERNAL_ERROR"
    assert d["attempts"] == settings.job_max_attempts and "disk on fire" in d["error_message"]
    assert d["invoices"] == []  # no partial results left behind


def test_single_page_ocr_failure_does_not_fail_document(client, files, monkeypatch):
    import app.processing.pdf as pdfmod

    real = pdfmod.ocr_image
    calls = {"n": 0}

    def sometimes(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OCRError("page timeout")
        return real(*a, **kw)

    monkeypatch.setattr(pdfmod, "ocr_image", sometimes)
    import pymupdf

    merged = pymupdf.open(str(files.scanned_pdf))
    merged.insert_pdf(pymupdf.open(str(files.scanned_pdf)))
    d = doc(client, upload(client, ("two_scans.pdf", merged.tobytes(), "application/pdf")).json()["accepted"][0]["id"])
    assert d["status"] in ("completed", "needs_review") and d["page_count"] == 2
    pages = client.get(f"/api/v1/documents/{d['id']}/pages").json()["items"]
    assert sorted(p["method"] for p in pages) == ["failed", "ocr"]


def test_reprocess_failed_endpoint(client, files, monkeypatch):
    import app.services.pipeline as pipeline

    corrupt = upload(client, files.truncated_pdf).json()["accepted"][0]["id"]
    monkeypatch.setattr(pipeline, "segment_pages", lambda *a: (_ for _ in ()).throw(RuntimeError("bug")))
    transient = upload(client, files.digital_pdf).json()["accepted"][0]["id"]
    assert doc(client, transient)["status"] == "failed"
    monkeypatch.undo()  # "deploy the fix"

    r = client.post("/api/v1/jobs/reprocess-failed").json()
    assert r["requeued"] == 1 and r["document_ids"] == [transient]  # corrupted file skipped by default
    assert doc(client, transient)["status"] == "completed"
    r = client.post("/api/v1/jobs/reprocess-failed", params={"include_permanent": True}).json()
    assert r["document_ids"] == [corrupt] and doc(client, corrupt)["status"] == "failed"


def test_reprocess_conflict_while_processing(client, files):
    from app.db import get_sessionmaker
    from app.models import Document

    doc_id = upload(client, files.digital_pdf).json()["accepted"][0]["id"]
    with get_sessionmaker()() as s:
        d = s.get(Document, __import__("uuid").UUID(doc_id))
        d.status = "processing"
        s.commit()
    assert client.post(f"/api/v1/documents/{doc_id}/reprocess").status_code == 409
    assert client.post(f"/api/v1/documents/{doc_id}/reprocess", params={"force": True}).status_code == 202
