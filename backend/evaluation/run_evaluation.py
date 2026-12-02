"""Run the full system on the labeled dataset and measure real metrics.

    DATABASE_URL=postgresql+psycopg://... python -m evaluation.run_evaluation \
        --dataset evaluation/dataset --extractor rules --out evaluation/results

Every document goes through the real API (upload -> background pipeline in
eager mode -> results endpoint), so measured times include detection, OCR,
extraction, validation, duplicate checks, persistence and indexing.
Set ANTHROPIC_API_KEY and --extractor hybrid (or llm) to evaluate the LLM path.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]
AMOUNT_FIELDS = {"subtotal", "tax", "total"}
ERROR_CODES_FOR_INJECTION = {"TOTAL_MISMATCH": {"TOTAL_MISMATCH"},
                             "LINE_ITEM_MISMATCH": {"LINE_ITEM_MISMATCH", "LINE_ITEMS_SUM_MISMATCH"}}


def norm_str(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip(" .,;:").casefold()


def same(field: str, pred, truth) -> bool:
    if truth is None or pred is None:
        return truth is None and pred is None
    if field in AMOUNT_FIELDS:
        return Decimal(str(pred)) == Decimal(str(truth))
    return norm_str(pred) == norm_str(truth)


def pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 2) if d else None


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def match_invoices(preds: list[dict], truths: list[dict]) -> list[tuple[dict | None, dict]]:
    """Pair each truth invoice with a prediction: exact number, then fuzzy number, then position."""
    remaining = list(preds)
    pairs: list[tuple[dict | None, dict]] = []
    unmatched: list[dict] = []
    for t in truths:
        hit = next((p for p in remaining if norm_str(p["invoice_number"]) == norm_str(t["invoice_number"])), None)
        if hit:
            remaining.remove(hit)
            pairs.append((hit, t))
        else:
            unmatched.append(t)
    for t in unmatched:
        best, score = None, 0.0
        for p in remaining:
            r = SequenceMatcher(None, norm_str(p["invoice_number"]), norm_str(t["invoice_number"])).ratio()
            if p["invoice_number"] and r > score:
                best, score = p, r
        if best is not None and score >= 0.7:
            remaining.remove(best)
            pairs.append((best, t))
        elif remaining and len(truths) == 1:
            pairs.append((remaining.pop(0), t))
        else:
            pairs.append((None, t))
    return pairs


def line_item_scores(pred_items: list[dict], truth_items: list[dict]) -> tuple[int, int, int]:
    """(true positives, predicted, truth) — an item is correct if amount, qty, price match and description ~ same."""
    used = set()
    tp = 0
    for t in truth_items:
        for j, p in enumerate(pred_items):
            if j in used:
                continue
            ok = (p.get("amount") is not None and Decimal(str(p["amount"])) == Decimal(t["amount"])
                  and p.get("quantity") is not None and Decimal(str(p["quantity"])) == Decimal(t["quantity"])
                  and p.get("unit_price") is not None and Decimal(str(p["unit_price"])) == Decimal(t["unit_price"])
                  and SequenceMatcher(None, norm_str(p.get("description")), norm_str(t["description"])).ratio() >= 0.85)
            if ok:
                used.add(j)
                tp += 1
                break
    return tp, len(pred_items), len(truth_items)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="evaluation/dataset")
    ap.add_argument("--extractor", default=os.environ.get("EXTRACTOR", "rules"))
    ap.add_argument("--out", default="evaluation/results")
    ap.add_argument("--skip-large", action="store_true")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="docintel-eval-")
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{tmp}/eval.db")
    os.environ.update({"QUEUE_MODE": "eager", "STORAGE_DIR": f"{tmp}/storage", "API_KEYS": "eval-key",
                       "ENVIRONMENT": "test", "EXTRACTOR": args.extractor, "LOG_LEVEL": "WARNING",
                       "RATE_LIMIT_PER_MINUTE": "1000000"})
    os.environ.setdefault("EMBEDDING_PROVIDER", "hashing")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.config import get_settings
    from app.db import Base, create_all, get_engine
    from app.extraction.extractor import Extractor
    from app.main import create_app
    from app.services.embeddings import get_embedder

    engine = get_engine()
    if engine.dialect.name == "postgresql":
        with engine.begin() as c:
            c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    create_all()
    settings = get_settings()
    effective_extractor = Extractor(settings).mode

    dataset = Path(args.dataset)
    labels = json.loads((dataset / "labels.json").read_text())
    client = TestClient(create_app())
    client.headers["X-API-Key"] = "eval-key"

    per_file: list[dict] = []
    doc_ids: dict[str, str] = {}
    t_all = time.perf_counter()
    for entry in labels["files"]:
        if args.skip_large and entry["format"].startswith("large"):
            continue
        path = dataset / entry["file"]
        t0 = time.perf_counter()
        r = client.post("/api/v1/documents", files=[("files", (entry["file"], path.read_bytes(), "application/octet-stream"))])
        wall_ms = (time.perf_counter() - t0) * 1000
        rec = {"file": entry["file"], "format": entry["format"], "expect": entry["expect"], "wall_ms": round(wall_ms),
               "size_bytes": path.stat().st_size}
        if r.status_code == 400:
            rec.update(status="rejected_at_upload", error_code=r.json()["rejected"][0]["code"], invoices=[])
        else:
            doc_id = r.json()["accepted"][0]["id"]
            doc_ids[entry["file"]] = doc_id
            d = client.get(f"/api/v1/documents/{doc_id}").json()
            rec.update(status=d["status"], error_code=d["error_code"], processing_ms=d["processing_ms"],
                       pages=d["page_count"], ocr_pages=d["ocr_page_count"], invoices=d["invoices"],
                       document_issues=[i["code"] for i in d["document_issues"]])
        per_file.append(rec)
        print(f"{entry['file']:<32} {rec['status']:<18} {rec.get('processing_ms') or 0:>7} ms", flush=True)
    total_wall_s = time.perf_counter() - t_all

    # ------------------------------------------------------------------ metrics
    by_file = {f["file"]: f for f in per_file}
    field_hits: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    fmt_hits: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    null_truth = [0, 0]  # [abstained correctly, total null-truth fields]
    hallucinated = 0
    inv_exact = [0, 0]
    detected = [0, 0]
    items = [0, 0, 0]
    items_fmt: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    injected = [0, 0]
    clean_flagged = [0, 0]
    dup = [0, 0]
    errors_examples: list[dict] = []

    holdout_hits = [0, 0]
    holdout_exact = [0, 0]
    holdout_items = [0, 0, 0]
    holdout_field: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    holdout_review = [0, 0]
    for entry in labels["files"]:
        f = by_file.get(entry["file"])
        if not f or not entry.get("holdout"):
            continue
        for pred, truth in match_invoices(f["invoices"], entry["invoices"]):
            ok_all = True
            for fld in FIELDS:
                ok = pred is not None and same(fld, pred[fld], truth[fld])
                holdout_hits[0] += ok
                holdout_hits[1] += 1
                holdout_field[fld][0] += ok
                holdout_field[fld][1] += 1
                ok_all &= ok
            holdout_exact[0] += ok_all
            holdout_exact[1] += 1
            if pred is not None:
                tp, np_, nt = line_item_scores(pred["line_items"], truth["line_items"])
                holdout_items[0] += tp
                holdout_items[1] += np_
                holdout_items[2] += nt
                holdout_review[0] += pred["needs_review"]
                holdout_review[1] += 1

    for entry in labels["files"]:
        f = by_file.get(entry["file"])
        if not f or entry["expect"] != "success" or entry.get("exclude_from_accuracy") or entry.get("holdout"):
            continue
        pairs = match_invoices(f["invoices"], entry["invoices"])
        for pred, truth in pairs:
            detected[1] += 1
            if pred is None:
                for fld in FIELDS:
                    field_hits[fld][1] += 1
                    fmt_hits[entry["format"]][1] += 1
                inv_exact[1] += 1
                continue
            detected[0] += 1
            all_ok = True
            for fld in FIELDS:
                ok = same(fld, pred[fld], truth[fld])
                field_hits[fld][0] += ok
                field_hits[fld][1] += 1
                fmt_hits[entry["format"]][0] += ok
                fmt_hits[entry["format"]][1] += 1
                if truth[fld] is None:
                    null_truth[1] += 1
                    null_truth[0] += pred[fld] is None
                    hallucinated += pred[fld] is not None
                if not ok:
                    all_ok = False
                    if len(errors_examples) < 40:
                        errors_examples.append({"file": entry["file"], "field": fld, "predicted": pred[fld],
                                                "truth": truth[fld]})
            inv_exact[0] += all_ok
            inv_exact[1] += 1
            if entry.get("line_items_in_document", True):
                tp, np_, nt = line_item_scores(pred["line_items"], truth["line_items"])
                items[0] += tp
                items[1] += np_
                items[2] += nt
                for k, v in zip(range(3), (tp, np_, nt)):
                    items_fmt[entry["format"]][k] += v
            codes = {i["code"] for i in pred["issues"]}
            if truth["injected_error"]:
                injected[1] += 1
                injected[0] += bool(codes & ERROR_CODES_FOR_INJECTION[truth["injected_error"]]) and pred["needs_review"]
            elif not truth["missing"] and not entry.get("expect_duplicate_of"):
                clean_flagged[1] += 1
                clean_flagged[0] += pred["needs_review"]
            if entry.get("expect_duplicate_of"):
                dup[1] += 1
                dup[0] += "DUPLICATE_INVOICE" in codes

    valid = [f for f in per_file if f["expect"] == "success"]
    corrupt = [f for f in per_file if f["expect"] == "failure"]
    succeeded = [f for f in valid if f["status"] in ("completed", "needs_review")]
    failed_valid = [f for f in valid if f["status"] not in ("completed", "needs_review")]
    corrupt_ok = [f for f in corrupt if f["status"] in ("failed", "rejected_at_upload")]

    timing: dict[str, dict] = {}
    groups: dict[str, list[dict]] = defaultdict(list)
    for f in succeeded:
        groups[f["format"]].append(f)
    for fmt, fs in sorted(groups.items()):
        ms = [f["processing_ms"] for f in fs]
        pages = sum(f["pages"] or 0 for f in fs)
        timing[fmt] = {"documents": len(fs), "pages": pages, "mean_ms": round(statistics.mean(ms)),
                       "p50_ms": percentile(ms, 0.5), "p95_ms": percentile(ms, 0.95), "max_ms": max(ms),
                       "ms_per_page": round(sum(ms) / max(pages, 1), 1)}

    rec_result = None
    if "recon_invoices.pdf" in doc_ids and "recon_ledger.xlsx" in doc_ids:
        rr = client.post("/api/v1/reconciliations", json={"source_document_id": doc_ids["recon_invoices.pdf"],
                                                           "target_document_id": doc_ids["recon_ledger.xlsx"]}).json()
        rec_result = {"expected": {"matched": 7, "mismatch": 2, "missing_in_target": 1, "missing_in_source": 1},
                      "actual": {k: rr["summary"][k] for k in ("matched", "mismatch", "missing_in_target",
                                                                "missing_in_source")}}

    search_latency = {}
    for mode in ("keyword", "semantic", "hybrid"):
        lat = []
        for q in ("laptop", "steel rod supplier", "INV-2025", "printing brochures invoice", "cement construction"):
            t0 = time.perf_counter()
            client.get("/api/v1/search", params={"q": q, "mode": mode})
            lat.append((time.perf_counter() - t0) * 1000)
        search_latency[mode] = {"p50_ms": percentile(lat, 0.5), "max_ms": round(max(lat), 1)}

    large = {}
    for f in per_file:
        if f["format"].startswith("large"):
            entry = next(e for e in labels["files"] if e["file"] == f["file"])
            pairs = match_invoices(f["invoices"], entry["invoices"])
            ok = sum(1 for p, t in pairs for fld in FIELDS if p and same(fld, p[fld], t[fld]))
            large[f["file"]] = {"status": f["status"], "pages": f["pages"], "ocr_pages": f["ocr_pages"],
                                "processing_ms": f["processing_ms"],
                                "pages_per_second": round(f["pages"] / (f["processing_ms"] / 1000), 2) if f["processing_ms"] else None,
                                "invoices_expected": len(entry["invoices"]), "invoices_found": len(f["invoices"]),
                                "field_accuracy_pct": pct(ok, len(pairs) * len(FIELDS))}

    metrics = {
        "extractor": effective_extractor,
        "embedding_model": get_embedder().name,
        "database": engine.dialect.name,
        "dataset": {"files": len(per_file), "valid_files": len(valid), "corrupt_files": len(corrupt),
                    "labeled_invoices_scored": detected[1]},
        "extraction": {
            "field_accuracy_pct": pct(sum(v[0] for v in field_hits.values()), sum(v[1] for v in field_hits.values())),
            "per_field_accuracy_pct": {k: pct(*v) for k, v in field_hits.items()},
            "per_format_accuracy_pct": {k: pct(*v) for k, v in sorted(fmt_hits.items())},
            "invoice_exact_match_pct": pct(*inv_exact),
            "invoice_detection_pct": pct(*detected),
            "line_items": {"precision_pct": pct(items[0], items[1]), "recall_pct": pct(items[0], items[2]),
                           "f1_pct": round(2 * items[0] / (items[1] + items[2]) * 100, 2) if items[1] + items[2] else None,
                           "truth_items": items[2],
                           "recall_by_format_pct": {k: pct(v[0], v[2]) for k, v in sorted(items_fmt.items())}},
            "missing_fields": {"null_truth_fields": null_truth[1], "correctly_null_pct": pct(*null_truth),
                               "hallucinated_values": hallucinated},
        },
        "holdout_layout": {
            "invoices": holdout_exact[1],
            "field_accuracy_pct": pct(*holdout_hits),
            "per_field_accuracy_pct": {k: pct(*v) for k, v in holdout_field.items()},
            "invoice_exact_match_pct": pct(*holdout_exact),
            "line_items_recall_pct": pct(holdout_items[0], holdout_items[2]),
            "line_items_precision_pct": pct(holdout_items[0], holdout_items[1]),
            "routed_to_review_pct": pct(*holdout_review),
        },
        "validation": {
            "injected_errors_detected_pct": pct(*injected), "injected_errors": injected[1],
            "clean_invoices_flagged_pct": pct(*clean_flagged), "clean_invoices": clean_flagged[1],
            "duplicates_detected_pct": pct(*dup), "duplicates": dup[1],
        },
        "reliability": {
            "document_success_rate_pct": pct(len(succeeded), len(valid)),
            "document_failure_rate_pct": pct(len(failed_valid), len(valid)),
            "failed_valid_documents": [{"file": f["file"], "error": f["error_code"]} for f in failed_valid],
            "corrupt_files_rejected_cleanly_pct": pct(len(corrupt_ok), len(corrupt)),
            "corrupt_outcomes": {f["file"]: f["error_code"] for f in corrupt},
        },
        "processing_time_by_format": timing,
        "large_documents": large,
        "reconciliation": rec_result,
        "search_latency": search_latency,
        "total_wall_time_s": round(total_wall_s, 1),
        "error_examples": errors_examples,
        "hardware": {"cpus": os.cpu_count(), "ocr_workers": settings.ocr_workers},
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"metrics_{args.extractor}.json").write_text(json.dumps(metrics, indent=1, default=str))
    (out / f"per_file_{args.extractor}.json").write_text(json.dumps(
        [{k: v for k, v in f.items() if k != "invoices"} | {"invoices_found": len(f["invoices"])} for f in per_file],
        indent=1, default=str))
    print(json.dumps({k: metrics[k] for k in ("extraction", "holdout_layout", "validation", "reliability")}, indent=1, default=str))


if __name__ == "__main__":
    main()
