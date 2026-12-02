"""Keyword (full-text + structured filters), semantic (vector) and hybrid (RRF) search.

PostgreSQL: `websearch_to_tsquery` over a GIN expression index for keywords and
pgvector HNSW cosine search for semantics. SQLite (dev/tests): portable LIKE
and in-memory cosine fallbacks with identical result shapes.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import numpy as np
from pgvector.sqlalchemy import Vector
from sqlalchemy import Float, Select, and_, bindparam, exists, func, literal_column, or_, select, text
from sqlalchemy.orm import Session

from app.db import is_postgres
from app.models import Document, DocumentChunk, DocumentPage, Invoice
from app.services.embeddings import get_embedder

RRF_K = 60
CANDIDATES = 400


@dataclass
class SearchFilters:
    status: str | None = None
    file_type: str | None = None
    supplier: str | None = None
    customer: str | None = None
    invoice_number: str | None = None
    currency: str | None = None
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    min_total: Decimal | None = None
    max_total: Decimal | None = None
    needs_review: bool | None = None

    def invoice_conditions(self) -> list:
        c = []
        if self.supplier:
            c.append(Invoice.supplier_name.ilike(f"%{_escape_like(self.supplier)}%", escape="\\"))
        if self.customer:
            c.append(Invoice.customer_name.ilike(f"%{_escape_like(self.customer)}%", escape="\\"))
        if self.invoice_number:
            c.append(Invoice.invoice_number.ilike(f"%{_escape_like(self.invoice_number)}%", escape="\\"))
        if self.currency:
            c.append(Invoice.currency == self.currency.upper())
        if self.date_from:
            c.append(Invoice.invoice_date >= self.date_from)
        if self.date_to:
            c.append(Invoice.invoice_date <= self.date_to)
        if self.min_total is not None:
            c.append(Invoice.total >= self.min_total)
        if self.max_total is not None:
            c.append(Invoice.total <= self.max_total)
        if self.needs_review is not None:
            c.append(Invoice.needs_review.is_(self.needs_review))
        return c


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def filtered_document_ids(filters: SearchFilters) -> Select:
    stmt = select(Document.id)
    if filters.status:
        stmt = stmt.where(Document.status == filters.status)
    if filters.file_type:
        stmt = stmt.where(Document.file_type == filters.file_type)
    inv_conds = filters.invoice_conditions()
    if inv_conds:
        stmt = stmt.where(exists().where(and_(Invoice.document_id == Document.id, *inv_conds)))
    return stmt


def _terms(q: str) -> list[str]:
    return [t for t in re.findall(r"[\w.\-/]+", q.lower()) if len(t) > 1][:12]


def make_snippet(text: str, terms: list[str], width: int = 110) -> str:
    low = text.lower()
    pos = min((p for p in (low.find(t) for t in terms) if p >= 0), default=0)
    start = max(0, pos - width)
    end = min(len(text), pos + width)
    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    for t in sorted(terms, key=len, reverse=True):
        snippet = re.sub(f"(?i)({re.escape(t)})", r"<<\1>>", snippet)
    return ("…" if start > 0 else "") + snippet + ("…" if end < len(text) else "")


# --------------------------------------------------------------------------- keyword
def keyword_hits(session: Session, q: str, filters: SearchFilters) -> list[dict[str, Any]]:
    doc_filter = filtered_document_ids(filters)
    hits: dict[uuid.UUID, dict[str, Any]] = {}
    terms = _terms(q)
    if not terms:
        return []
    if is_postgres(session):
        tsq = func.websearch_to_tsquery(literal_column("'english'"), q)
        tsv = func.to_tsvector(literal_column("'english'"), DocumentPage.text)
        rank = func.ts_rank_cd(tsv, tsq)
        stmt = (
            select(DocumentPage.document_id, DocumentPage.page_number, rank.label("rank"))
            .where(tsv.op("@@")(tsq))
            .where(DocumentPage.document_id.in_(doc_filter))
            .order_by(rank.desc())
            .limit(CANDIDATES)
        )
        rows = [(d, p, float(r)) for d, p, r in session.execute(stmt)]
    else:
        conds = [func.lower(DocumentPage.text).like(f"%{_escape_like(t)}%", escape="\\") for t in terms]
        stmt = (
            select(DocumentPage.document_id, DocumentPage.page_number, DocumentPage.text)
            .where(and_(*conds))
            .where(DocumentPage.document_id.in_(doc_filter))
            .limit(CANDIDATES)
        )
        rows = []
        for d, p, text in session.execute(stmt):
            low = text.lower()
            rows.append((d, p, sum(low.count(t) for t in terms) / (1 + len(low) / 2000)))
    for doc_id, page, score in rows:
        h = hits.get(doc_id)
        if h is None or score > h["score"]:
            hits[doc_id] = {"document_id": doc_id, "page_number": page, "score": score, "match": "text"}

    # structured invoice-field matches rank above body-text matches
    like = f"%{_escape_like(q.strip())}%"
    inv_stmt = (
        select(Invoice.document_id, Invoice.page_start)
        .where(or_(Invoice.invoice_number.ilike(like, escape="\\"), Invoice.supplier_name.ilike(like, escape="\\"),
                   Invoice.customer_name.ilike(like, escape="\\")))
        .where(Invoice.document_id.in_(doc_filter))
        .limit(CANDIDATES)
    )
    for doc_id, page in session.execute(inv_stmt):
        h = hits.setdefault(doc_id, {"document_id": doc_id, "page_number": page or 1, "score": 0.0})
        h["score"] += 10.0
        h["match"] = "invoice_field"
    return sorted(hits.values(), key=lambda h: h["score"], reverse=True)


# --------------------------------------------------------------------------- semantic
def semantic_hits(session: Session, q: str, filters: SearchFilters, needed: int = 50) -> list[dict[str, Any]]:
    """Best-matching chunk per document.

    PostgreSQL: HNSW approximate search. A 1,000-page document has thousands of
    chunks and would monopolise a plain top-K, so we run a few ANN rounds that
    exclude documents already found until `needed` distinct documents are
    collected. `hnsw.ef_search` is raised for the query (pgvector's default of
    40 would silently cap the candidate list).
    """
    embedder = get_embedder()
    qvec = embedder.embed([q])[0]
    doc_filter = filtered_document_ids(filters)
    hits: dict[uuid.UUID, dict[str, Any]] = {}
    if is_postgres(session):
        session.execute(text(f"SET LOCAL hnsw.ef_search = {min(1000, CANDIDATES)}"))
        qv = bindparam("qv", qvec, type_=Vector(len(qvec)))
        dist = DocumentChunk.embedding.op("<=>", return_type=Float)(qv)
        for _round in range(4):
            stmt = (
                select(DocumentChunk.document_id, DocumentChunk.page_number, (1 - dist).label("sim"))
                .where(DocumentChunk.embedding_model == embedder.name)
                .where(DocumentChunk.document_id.in_(doc_filter))
            )
            if hits:
                stmt = stmt.where(DocumentChunk.document_id.notin_(list(hits)))
            rows = session.execute(stmt.order_by(dist).limit(CANDIDATES)).all()
            for doc_id, page, sim in rows:
                if doc_id not in hits:
                    hits[doc_id] = {"document_id": doc_id, "page_number": page, "score": round(float(sim), 4),
                                    "match": "semantic"}
            if len(rows) < CANDIDATES or len(hits) >= needed:
                break
    else:
        stmt = (
            select(DocumentChunk.document_id, DocumentChunk.page_number, DocumentChunk.embedding)
            .where(DocumentChunk.embedding_model == embedder.name)
            .where(DocumentChunk.document_id.in_(doc_filter))
        )
        data = session.execute(stmt).all()
        if not data:
            return []
        sims = np.array([r[2] for r in data], dtype=np.float32) @ np.array(qvec, dtype=np.float32)
        for i in np.argsort(-sims):
            doc_id, page = data[i][0], data[i][1]
            if doc_id not in hits:
                hits[doc_id] = {"document_id": doc_id, "page_number": page, "score": round(float(sims[i]), 4),
                                "match": "semantic"}
    return sorted(hits.values(), key=lambda h: h["score"], reverse=True)


def rrf(*rankings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fused: dict[uuid.UUID, dict[str, Any]] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            f = fused.setdefault(hit["document_id"], {**hit, "score": 0.0, "match": "hybrid"})
            f["score"] += 1.0 / (RRF_K + rank)
    return sorted(fused.values(), key=lambda h: h["score"], reverse=True)


# --------------------------------------------------------------------------- facade
def search(session: Session, *, q: str | None, mode: str, filters: SearchFilters,
           limit: int = 20, offset: int = 0) -> dict[str, Any]:
    if q and q.strip():
        if mode == "keyword":
            hits = keyword_hits(session, q, filters)
        elif mode == "semantic":
            hits = semantic_hits(session, q, filters, needed=offset + limit)
        else:
            hits = rrf(keyword_hits(session, q, filters), semantic_hits(session, q, filters, needed=offset + limit))
    else:
        stmt = filtered_document_ids(filters).order_by(Document.created_at.desc()).limit(CANDIDATES)
        hits = [{"document_id": d, "page_number": 1, "score": 0.0, "match": "filter"} for (d,) in session.execute(stmt)]

    total = len(hits)
    page_hits = hits[offset: offset + limit]
    ids = [h["document_id"] for h in page_hits]
    docs = {d.id: d for d in session.scalars(select(Document).where(Document.id.in_(ids)))} if ids else {}
    invoices: dict[uuid.UUID, list[Invoice]] = {}
    if ids:
        for inv in session.scalars(select(Invoice).where(Invoice.document_id.in_(ids)).order_by(Invoice.segment_index)):
            invoices.setdefault(inv.document_id, []).append(inv)
    page_texts: dict[tuple, str] = {}
    if ids and q:
        keys = [(h["document_id"], h["page_number"]) for h in page_hits]
        stmt = select(DocumentPage.document_id, DocumentPage.page_number, DocumentPage.text).where(
            or_(*[and_(DocumentPage.document_id == d, DocumentPage.page_number == p) for d, p in keys]))
        page_texts = {(d, p): t for d, p, t in session.execute(stmt)}
    terms = _terms(q or "")
    results = []
    for h in page_hits:
        doc = docs.get(h["document_id"])
        if doc is None:
            continue
        invs = invoices.get(doc.id, [])
        text = page_texts.get((doc.id, h["page_number"]), "")
        results.append({
            "document_id": str(doc.id),
            "filename": doc.original_filename,
            "file_type": doc.file_type,
            "status": doc.status,
            "created_at": doc.created_at,
            "score": round(h["score"], 5),
            "match": h["match"],
            "page_number": h["page_number"],
            "snippet": make_snippet(text, terms) if text else None,
            "invoice_count": len(invs),
            "invoices": [{
                "id": str(i.id), "invoice_number": i.invoice_number, "supplier_name": i.supplier_name,
                "customer_name": i.customer_name, "invoice_date": i.invoice_date, "total": i.total,
                "currency": i.currency, "needs_review": i.needs_review,
            } for i in invs[:5]],
        })
    return {"total": total, "results": results, "mode": mode if q else "filter",
            "embedding_model": get_embedder().name if q and mode != "keyword" else None}
