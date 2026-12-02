"use client";

import Link from "next/link";
import { useState } from "react";
import { apiGet, type SearchResult } from "@/lib/api";
import { formatMoney, splitHighlights } from "@/lib/format";
import { ErrorBox, StatusBadge } from "@/components/ui";

type Mode = "hybrid" | "keyword" | "semantic";
const EMPTY = { supplier: "", invoice_number: "", currency: "", date_from: "", date_to: "", min_total: "", max_total: "", status: "", file_type: "", needs_review: "" };

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<Mode>("hybrid");
  const [filters, setFilters] = useState(EMPTY);
  const [res, setRes] = useState<{ total: number; results: SearchResult[]; mode: string; embedding_model: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const run = async (e?: React.FormEvent) => {
    e?.preventDefault();
    setLoading(true);
    try {
      setRes(await apiGet("/search", { q, mode, ...filters, limit: 50 }));
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };
  const f = (k: keyof typeof EMPTY) => ({ value: filters[k], onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setFilters({ ...filters, [k]: e.target.value }) });

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Search</h1>
          <div className="muted">Full-text keywords, semantic similarity, or both (hybrid, reciprocal-rank fusion) — combined with structured filters</div>
        </div>
      </div>
      <form className="card" onSubmit={run} style={{ marginBottom: 14 }}>
        <div className="row" style={{ marginBottom: 12 }}>
          <input autoFocus placeholder='e.g. "laptop purchases from Orion" or INV-2025-00042' value={q} onChange={(e) => setQ(e.target.value)} style={{ flex: 1, minWidth: 260, fontSize: 15 }} />
          <div className="segmented">
            {(["hybrid", "keyword", "semantic"] as Mode[]).map((m) => (
              <button type="button" key={m} className={mode === m ? "on" : ""} onClick={() => setMode(m)}>{m}</button>
            ))}
          </div>
          <button className="btn-primary" type="submit" disabled={loading}>{loading ? "Searching…" : "Search"}</button>
        </div>
        <div className="grid grid-4">
          <label className="field">Supplier contains<input {...f("supplier")} /></label>
          <label className="field">Invoice number<input {...f("invoice_number")} /></label>
          <label className="field">Date from<input type="date" {...f("date_from")} /></label>
          <label className="field">Date to<input type="date" {...f("date_to")} /></label>
          <label className="field">Min total<input inputMode="decimal" {...f("min_total")} /></label>
          <label className="field">Max total<input inputMode="decimal" {...f("max_total")} /></label>
          <label className="field">Currency<input maxLength={3} {...f("currency")} /></label>
          <label className="field">Needs review
            <select {...f("needs_review")}><option value="">Any</option><option value="true">Yes</option><option value="false">No</option></select>
          </label>
          <label className="field">Document status
            <select {...f("status")}><option value="">Any</option><option value="completed">Completed</option><option value="needs_review">Needs review</option><option value="failed">Failed</option></select>
          </label>
          <label className="field">File type
            <select {...f("file_type")}><option value="">Any</option>{["pdf", "png", "jpg", "tiff", "xlsx", "xls", "csv"].map((t) => <option key={t}>{t}</option>)}</select>
          </label>
          <div className="field" style={{ justifyContent: "flex-end" }}><button type="button" onClick={() => setFilters(EMPTY)}>Clear filters</button></div>
        </div>
      </form>
      <ErrorBox error={error} />
      {res && (
        <div className="stack">
          <div className="muted">{res.total} matching document(s) · mode <b>{res.mode}</b>{res.embedding_model ? ` · embeddings: ${res.embedding_model}` : ""}</div>
          {res.results.map((r) => (
            <div className="card" key={r.document_id}>
              <div className="row">
                <Link href={`/documents/${r.document_id}`}><b>{r.filename}</b></Link>
                <span className="chip">{r.file_type}</span>
                <StatusBadge status={r.status} />
                <span className="spacer" />
                <span className="chip">{r.match}</span>
                <span className="mono muted">score {r.score.toFixed(4)}</span>
              </div>
              {r.snippet && (
                <p className="mono" style={{ margin: "8px 0", color: "var(--ink-2)" }}>
                  <span className="muted">p.{r.page_number}: </span>
                  {splitHighlights(r.snippet).map((s, i) => (s.hit ? <mark key={i}>{s.text}</mark> : <span key={i}>{s.text}</span>))}
                </p>
              )}
              <div className="row">
                {r.invoices.map((i) => (
                  <span key={i.id} className="chip" title={i.supplier_name ?? ""}>
                    {i.invoice_number ?? "—"} · {i.supplier_name ?? "?"} · {formatMoney(i.total, i.currency)}{i.needs_review ? " ⚠" : ""}
                  </span>
                ))}
                {r.invoice_count > r.invoices.length && <span className="muted">+{r.invoice_count - r.invoices.length} more</span>}
              </div>
            </div>
          ))}
          {res.results.length === 0 && <div className="card empty">No results.</div>}
        </div>
      )}
    </>
  );
}
