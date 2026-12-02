"""REST API: uploads, status, results, corrections, search, reconciliation, jobs, security."""
from __future__ import annotations

import copy
import csv
import io
import random
from decimal import Decimal

from evaluation import synth


def upload(client, *paths_or_tuples):
    files = []
    for item in paths_or_tuples:
        if isinstance(item, tuple):
            files.append(("files", item))
        else:
            files.append(("files", (item.name, item.read_bytes(), "application/octet-stream")))
    return client.post("/api/v1/documents", files=files)


def doc(client, doc_id):
    r = client.get(f"/api/v1/documents/{doc_id}")
    assert r.status_code == 200
    return r.json()


# ----------------------------------------------------------------------------- security
def test_requires_api_key(client):
    client.headers.pop("X-API-Key")
    assert client.get("/api/v1/documents").status_code == 401
    r = client.get("/api/v1/documents", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    assert client.get("/api/v1/documents", headers={"X-API-Key": "second-key"}).status_code == 200


def test_health_and_security_headers(client):
    r = client.get("/health")
    assert r.json() == {"status": "ok"}
    r = client.get("/api/v1/documents")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Request-ID"]
    assert client.get("/ready").status_code == 200


def test_rate_limit(monkeypatch, settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    monkeypatch.setattr(settings, "rate_limit_per_minute", 3)
    with TestClient(create_app()) as c:
        c.headers["X-API-Key"] = "test-key"
        statuses = [c.get("/api/v1/documents").status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]


# ----------------------------------------------------------------------------- upload + processing
def test_upload_multiple_formats_end_to_end(client, files):
    r = upload(client, files.digital_pdf, files.png, files.xlsx_flat, files.csv_semicolon_latin1)
    assert r.status_code == 202
    body = r.json()
    assert len(body["accepted"]) == 4 and body["rejected"] == []
    by_name = {a["filename"]: a for a in body["accepted"]}
    assert {a["status"] for a in body["accepted"]} <= {"completed", "needs_review"}

    pdf = doc(client, by_name["classic.pdf"]["id"])
    inv = pdf["invoices"][0]
    t = files.classic
    assert inv["invoice_number"] == t.invoice_number and Decimal(inv["total"]) == t.total
    assert inv["supplier_name"] == "Acme Supplies Ltd" and len(inv["line_items"]) == 4
    assert pdf["page_count"] == 1 and pdf["processing_ms"] > 0

    sheet = doc(client, by_name["register.xlsx"]["id"])
    assert sheet["invoice_count"] == 3 and sheet["file_type"] == "xlsx"


def test_upload_rejections(client, files, tmp_path):
    r = upload(client, ("malware.exe", b"MZ\x90\x00", "application/octet-stream"),
               ("fake.pdf", b"<html>not a pdf</html>", "application/pdf"),
               ("empty.png", b"", "image/png"))
    assert r.status_code == 400
    codes = {x["filename"]: x["code"] for x in r.json()["rejected"]}
    assert codes == {"malware.exe": "UNSUPPORTED_FILE_TYPE", "fake.pdf": "UNSUPPORTED_FILE_TYPE",
                     "empty.png": "EMPTY_FILE"}


def test_upload_size_and_count_limits(client, files, settings, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_mb", 0)
    r = upload(client, files.digital_pdf)
    assert r.status_code == 400 and r.json()["rejected"][0]["code"] == "FILE_TOO_LARGE"
    monkeypatch.setattr(settings, "max_upload_mb", 200)
    monkeypatch.setattr(settings, "max_files_per_request", 1)
    assert upload(client, files.digital_pdf, files.png).status_code == 413


def test_filename_is_sanitised(client, files):
    r = upload(client, ("../../etc/passwd.pdf", files.digital_pdf.read_bytes(), "application/pdf"))
    assert r.json()["accepted"][0]["filename"] == "passwd.pdf"


def test_status_pages_history_and_download(client, files):
    doc_id = upload(client, files.batch_pdf).json()["accepted"][0]["id"]
    st = client.get(f"/api/v1/documents/{doc_id}/status").json()
    assert st["status"] in ("completed", "needs_review") and st["progress"] == 100
    batch = client.get("/api/v1/documents/status", params={"ids": doc_id}).json()
    assert batch[0]["id"] == doc_id
    results = client.get(f"/api/v1/documents/{doc_id}/results").json()
    assert [r["invoice_number"] for r in results] == ["INV-2025-20001", "INV-2025-20002", "INV-2025-20003"]
    assert results[1]["page_start"] == 2 and results[1]["page_end"] == 3
    pages = client.get(f"/api/v1/documents/{doc_id}/pages", params={"limit": 2, "offset": 1}).json()
    assert pages["total"] == 4 and [p["page_number"] for p in pages["items"]] == [2, 3]
    stages = [e["stage"] for e in client.get(f"/api/v1/documents/{doc_id}/history").json()["events"]]
    assert stages[0] == "upload" and {"parse", "extract", "validate", "index"} <= set(stages)
    f = client.get(f"/api/v1/documents/{doc_id}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF") and "attachment" in f.headers["content-disposition"]


def test_list_documents_filters_and_404(client, files):
    upload(client, files.digital_pdf, files.xlsx_flat)
    assert client.get("/api/v1/documents", params={"file_type": "xlsx"}).json()["total"] == 1
    assert client.get("/api/v1/documents", params={"q": "classic"}).json()["total"] == 1
    assert client.get("/api/v1/documents/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/api/v1/documents/not-a-uuid").status_code == 422


# ----------------------------------------------------------------------------- validation + review
def test_error_invoice_flagged_then_corrected(client, files):
    inv_truth = synth.random_invoice(random.Random(9), layout="classic", n_items=2, inject_error="TOTAL_MISMATCH",
                                     number="INV-2025-90009")
    doc_id = upload(client, ("bad_total.pdf", synth.render_pdf([inv_truth]), "application/pdf")).json()["accepted"][0]["id"]
    d = doc(client, doc_id)
    assert d["status"] == "needs_review"
    inv = d["invoices"][0]
    assert inv["needs_review"] and "TOTAL_MISMATCH" in {i["code"] for i in inv["issues"]}

    correct_total = inv_truth.subtotal + inv_truth.tax
    r = client.patch(f"/api/v1/invoices/{inv['id']}", json={"total": str(correct_total), "reason": "typo on invoice",
                                                             "corrected_by": "reviewer@acme"})
    assert r.status_code == 200, r.text
    fixed = r.json()
    assert Decimal(fixed["total"]) == correct_total and fixed["is_corrected"] and not fixed["needs_review"]
    assert fixed["field_confidence"]["total"] == 1.0
    assert "TOTAL_MISMATCH" not in {i["code"] for i in fixed["issues"]}
    assert doc(client, doc_id)["status"] == "completed"
    corr = client.get(f"/api/v1/documents/{doc_id}/history").json()["corrections"]
    assert corr[0]["field"] == "total" and corr[0]["corrected_by"] == "reviewer@acme"


def test_correction_validation_errors(client, files):
    doc_id = upload(client, files.digital_pdf).json()["accepted"][0]["id"]
    inv_id = doc(client, doc_id)["invoices"][0]["id"]
    assert client.patch(f"/api/v1/invoices/{inv_id}", json={"currency": "XYZ"}).status_code == 422
    assert client.patch(f"/api/v1/invoices/{inv_id}", json={"unknown": 1}).status_code == 422
    assert client.patch(f"/api/v1/invoices/{inv_id}", json={"total": "abc"}).status_code == 422
    r = client.patch(f"/api/v1/invoices/{inv_id}", json={"line_items": [
        {"description": "Corrected item", "quantity": "1", "unit_price": "10.00", "amount": "10.00"}]})
    assert r.status_code == 200 and len(r.json()["line_items"]) == 1
    assert "LINE_ITEMS_SUM_MISMATCH" in {i["code"] for i in r.json()["issues"]}


def test_approve_invoice(client):
    inv_truth = synth.random_invoice(random.Random(3), layout="minimal", missing=["customer_name"],
                                     inject_error="TOTAL_MISMATCH")
    doc_id = upload(client, ("x.pdf", synth.render_pdf([inv_truth]), "application/pdf")).json()["accepted"][0]["id"]
    inv_id = doc(client, doc_id)["invoices"][0]["id"]
    r = client.post(f"/api/v1/invoices/{inv_id}/approve", json={"note": "confirmed with supplier"})
    assert r.json()["review_status"] == "approved" and not r.json()["needs_review"]
    assert doc(client, doc_id)["status"] == "completed"


def test_duplicate_and_cross_source_detection(client, files):
    upload(client, files.digital_pdf)
    # same invoice as a scan (different bytes) -> duplicate invoice (double-payment risk)
    scan = files.scan(files.classic, "png", "light")
    d2 = doc(client, upload(client, ("dup_scan.png", scan, "image/png")).json()["accepted"][0]["id"])
    assert "DUPLICATE_INVOICE" in {i["code"] for i in d2["invoices"][0]["issues"]}
    # byte-identical re-upload -> DUPLICATE_FILE on the document
    r = upload(client, ("again.pdf", files.digital_pdf.read_bytes(), "application/pdf")).json()["accepted"][0]
    assert r["duplicate_of_id"]
    assert "DUPLICATE_FILE" in {i["code"] for i in doc(client, r["id"])["document_issues"]}
    # the same invoice listed in an ERP export -> cross-source match (warning)
    cols, rows = synth.flat_rows([files.classic])
    x = synth.write_xlsx({"Ledger": (cols, rows)})
    d4 = doc(client, upload(client, ("ledger.xlsx", x, "application/octet-stream")).json()["accepted"][0]["id"])
    issue = next(i for i in d4["invoices"][0]["issues"] if i["code"] == "CROSS_SOURCE_MATCH")
    assert issue["severity"] == "warning"


def test_invoice_filtering_and_csv_export_is_injection_safe(client, files):
    doc_id = upload(client, files.xlsx_flat).json()["accepted"][0]["id"]
    inv_id = doc(client, doc_id)["invoices"][0]["id"]
    client.patch(f"/api/v1/invoices/{inv_id}", json={"supplier_name": "=HYPERLINK(\"http://evil\")"})
    t0 = files.sheet_truths[0]
    lst = client.get("/api/v1/invoices", params={"min_total": str(t0.total), "max_total": str(t0.total)}).json()
    assert lst["total"] >= 1 and any(i["invoice_number"] == t0.invoice_number for i in lst["items"])
    assert client.get("/api/v1/invoices", params={"invoice_number": "NOPE"}).json()["total"] == 0
    r = client.get("/api/v1/invoices/export.csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 3
    assert any(row["supplier_name"].startswith("'=HYPERLINK") for row in rows)


# ----------------------------------------------------------------------------- search
def test_keyword_semantic_hybrid_search(client, files):
    upload(client, files.digital_pdf, files.xlsx_flat, files.png)
    kw = client.get("/api/v1/search", params={"q": "INV-2025-00042", "mode": "keyword"}).json()
    assert kw["results"][0]["filename"] == "classic.pdf" and kw["results"][0]["match"] == "invoice_field"
    item = files.classic.line_items[0].description.split()[0]
    sem = client.get("/api/v1/search", params={"q": f"{item} bill from Acme", "mode": "semantic"}).json()
    assert sem["results"] and sem["embedding_model"].startswith("hashing")
    hyb = client.get("/api/v1/search", params={"q": "Acme Supplies", "mode": "hybrid"}).json()
    assert hyb["results"][0]["filename"] == "classic.pdf" and "<<" in (hyb["results"][0]["snippet"] or "<<")
    flt = client.get("/api/v1/search", params={"file_type": "xlsx"}).json()
    assert [r["filename"] for r in flt["results"]] == ["register.xlsx"]
    sup = client.get("/api/v1/search", params={"supplier": "acme", "q": "invoice"}).json()
    assert {r["filename"] for r in sup["results"]} == {"classic.pdf"}


# ----------------------------------------------------------------------------- reconciliation
def test_pdf_vs_excel_cross_verification(client):
    rng = random.Random(77)
    truths = [synth.random_invoice(rng, layout="classic", n_items=2, number=f"INV-2025-7000{i}") for i in range(1, 5)]
    pdf_id = upload(client, ("batch.pdf", synth.render_pdf(truths), "application/pdf")).json()["accepted"][0]["id"]
    ledger = copy.deepcopy(truths[:3])
    ledger[1].total = ledger[1].total + Decimal("100.00")  # mismatch
    extra = synth.random_invoice(rng, number="INV-2025-79999")
    cols, rows = synth.header_rows(ledger + [extra])
    xlsx_id = upload(client, ("ledger.xlsx", synth.write_xlsx({"Ledger": (cols, rows)}), "x")).json()["accepted"][0]["id"]
    r = client.post("/api/v1/reconciliations", json={"source_document_id": pdf_id, "target_document_id": xlsx_id})
    assert r.status_code == 201, r.text
    rec = r.json()
    s = rec["summary"]
    assert (s["matched"], s["mismatch"], s["missing_in_target"], s["missing_in_source"]) == (2, 1, 1, 1)
    mism = next(x for x in rec["results"] if x["status"] == "mismatch")
    assert mism["source"]["invoice_number"] == "INV-2025-70002"
    assert [d["field"] for d in mism["differences"]] == ["total"]
    assert rec["kind"] == "document_spreadsheet"
    assert client.get(f"/api/v1/reconciliations/{rec['id']}").status_code == 200
    assert client.post("/api/v1/reconciliations",
                       json={"source_document_id": pdf_id, "target_document_id": pdf_id}).status_code == 422


def test_pdf_vs_pdf_cross_verification(client, files):
    a = upload(client, files.digital_pdf).json()["accepted"][0]["id"]
    b = upload(client, ("copy.png", files.scan(files.classic, "png", "light"), "image/png")).json()["accepted"][0]["id"]
    rec = client.post("/api/v1/reconciliations", json={"source_document_id": a, "target_document_id": b}).json()
    assert rec["summary"]["matched"] == 1


# ----------------------------------------------------------------------------- jobs / stats
def test_reprocess_and_stats(client, files):
    doc_id = upload(client, files.digital_pdf).json()["accepted"][0]["id"]
    r = client.post(f"/api/v1/documents/{doc_id}/reprocess")
    assert r.status_code == 202 and r.json()["status"] == "completed" and r.json()["attempts"] == 1
    assert doc(client, doc_id)["invoice_count"] == 1  # idempotent: no duplicated results
    s = client.get("/api/v1/stats").json()
    assert s["documents"]["total"] == 1 and s["invoices"]["total"] == 1 and s["documents"]["success_rate"] == 1.0
    assert client.get("/api/v1/jobs/summary").json()["by_status"]["completed"] == 1
    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 204
    assert client.get(f"/api/v1/documents/{doc_id}").status_code == 404


def test_semantic_search_is_not_monopolised_by_one_large_document(client, files, monkeypatch):
    import app.services.search as search_mod

    monkeypatch.setattr(search_mod, "CANDIDATES", 5)  # force the large doc to fill every ANN page
    rng = random.Random(11)
    big = [synth.random_invoice(rng, layout="classic", n_items=30) for _ in range(6)]
    upload(client, ("big.pdf", synth.render_pdf(big), "application/pdf"), files.digital_pdf, files.xlsx_flat)
    res = client.get("/api/v1/search", params={"q": "invoice total supplier", "mode": "semantic"}).json()
    assert {r["filename"] for r in res["results"]} == {"big.pdf", "classic.pdf", "register.xlsx"}


def test_page_preview_rendering(client, files):
    pdf_id = upload(client, files.batch_pdf).json()["accepted"][0]["id"]
    r = client.get(f"/api/v1/documents/{pdf_id}/pages/2/preview", params={"width": 600})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    from PIL import Image

    assert Image.open(io.BytesIO(r.content)).width == 600
    assert client.get(f"/api/v1/documents/{pdf_id}/pages/99/preview").status_code == 404
    tif_id = upload(client, files.tiff_multipage).json()["accepted"][0]["id"]
    assert client.get(f"/api/v1/documents/{tif_id}/pages/2/preview").status_code == 200
    xls_id = upload(client, files.xlsx_flat).json()["accepted"][0]["id"]
    assert client.get(f"/api/v1/documents/{xls_id}/pages/1/preview").status_code == 415
    cfg = client.get("/api/v1/stats").json()["config"]
    assert cfg["extractor"] == "rules" and cfg["embedding_model"].startswith("hashing")
