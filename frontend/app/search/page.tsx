"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { apiGet, type SearchResult } from "@/lib/api";
import { formatMoney, splitHighlights } from "@/lib/format";
import Icon from "@/components/Icon";
import { EmptyState, ErrorBox, FileType, Skeleton, StatusBadge } from "@/components/ui";

type Mode = "hybrid" | "keyword" | "semantic";
const MODES: Array<{ value: Mode; label: string; hint: string }> = [
  { value: "hybrid", label: "Best match", hint: "Words and meaning combined" },
  { value: "keyword", label: "Exact words", hint: "Supports \"quoted phrases\", OR and -exclude" },
  { value: "semantic", label: "Similar meaning", hint: "Finds related wording, such as bill for invoice" },
];
const EMPTY = { supplier: "", invoice_number: "", currency: "", date_from: "", date_to: "", min_total: "", max_total: "", needs_review: "", file_type: "" };
type Res = { total: number; results: SearchResult[]; mode: string; embedding_model: string | null };

function SearchInner() {
  const params = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const [mode, setMode] = useState<Mode>("hybrid");
  const [filters, setFilters] = useState(EMPTY);
  const [showFilters, setShowFilters] = useState(false);
  const [res, setRes] = useState<Res | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const run = useCallback(async (query: string, m: Mode, f: typeof EMPTY) => {
    setLoading(true);
    try {
      setRes(await apiGet<Res>("/search", { q: query, mode: m, ...f, limit: 50 }));
      setError(null);
    } catch (err) {
      setError(`Search failed: ${(err as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const initial = params.get("q") ?? "";
    setQ(initial);
    if (initial) void run(initial, mode, filters);
  }, [params]); // eslint-disable-line react-hooks/exhaustive-deps

  const f = (k: keyof typeof EMPTY) => ({ value: filters[k], onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setFilters({ ...filters, [k]: e.target.value }) });
  const activeFilters = Object.values(filters).filter(Boolean).length;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Search</h1>
          <p>Find documents by what they say, combined with filters on the extracted invoice fields.</p>
        </div>
      </div>
      <form className="panel panel-pad stack" onSubmit={(e) => { e.preventDefault(); void run(q, mode, filters); }}>
        <div className="row" style={{ gap: 10 }}>
          <label className="search-box" style={{ flex: "1 1 360px" }}>
            <Icon name="search" size={16} />
            <span className="sr-only">Search query</span>
            <input autoFocus placeholder="For example: laptops bought from Orion, or INV-2025-00042" value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
          <div className="segmented" role="group" aria-label="Search method">
            {MODES.map((m) => (
              <button type="button" key={m.value} title={m.hint} className={mode === m.value ? "on" : ""} aria-pressed={mode === m.value} onClick={() => setMode(m.value)}>{m.label}</button>
            ))}
          </div>
          <button type="button" onClick={() => setShowFilters(!showFilters)} aria-expanded={showFilters}>Filters{activeFilters ? ` (${activeFilters})` : ""}</button>
          <button className="btn-primary" type="submit" disabled={loading}>{loading ? "Searching" : "Search"}</button>
        </div>
        <p className="muted" style={{ fontSize: 12.5 }}>{MODES.find((m) => m.value === mode)?.hint}.</p>
        {showFilters && (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 12 }}>
            <label className="field">Supplier contains<input {...f("supplier")} /></label>
            <label className="field">Invoice number<input className="mono" {...f("invoice_number")} /></label>
            <label className="field">Invoice date from<input type="date" {...f("date_from")} /></label>
            <label className="field">Invoice date to<input type="date" {...f("date_to")} /></label>
            <label className="field">Minimum total<input inputMode="decimal" className="mono" {...f("min_total")} /></label>
            <label className="field">Maximum total<input inputMode="decimal" className="mono" {...f("max_total")} /></label>
            <label className="field">Currency<input maxLength={3} placeholder="USD" {...f("currency")} /></label>
            <label className="field">Review state
              <select {...f("needs_review")}><option value="">Any</option><option value="true">Needs review</option><option value="false">Valid</option></select>
            </label>
            <label className="field">File type
              <select {...f("file_type")}><option value="">Any</option><option value="pdf">PDF</option><option value="png,jpg,tiff">Images</option><option value="xlsx,xls,csv">Spreadsheets</option></select>
            </label>
            <div className="field" style={{ justifyContent: "flex-end" }}><button type="button" onClick={() => setFilters(EMPTY)} disabled={!activeFilters}>Clear filters</button></div>
          </div>
        )}
      </form>
      <ErrorBox error={error} />
      {loading && !res && <div className="stack"><Skeleton h={90} /><Skeleton h={90} /></div>}
      {res && (
        <div className="stack">
          <div className="muted" style={{ fontSize: 13 }}>
            {res.total} matching {res.total === 1 ? "document" : "documents"}{res.embedding_model ? `, ranked with the ${res.embedding_model} embedding model` : ""}
          </div>
          {res.results.length === 0 ? (
            <div className="panel"><EmptyState title="No documents match">Try fewer words, the Similar meaning method, or clear the filters.</EmptyState></div>
          ) : res.results.map((r) => (
            <article className="panel panel-pad stack" style={{ gap: 8 }} key={r.document_id}>
              <div className="row">
                <FileType type={r.file_type} />
                <Link href={`/documents/${r.document_id}`} className="cell-title" style={{ fontSize: 15 }}>{r.filename}</Link>
                <StatusBadge status={r.status} />
                <span className="spacer" />
                <span className="muted" style={{ fontSize: 12.5 }}>{r.match === "invoice_field" ? "Matched an invoice field" : r.match === "semantic" ? "Similar meaning" : r.match === "text" ? "Matched text" : r.match === "hybrid" ? "Words and meaning" : "Filter"}</span>
              </div>
              {r.snippet && (
                <p className="mono" style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.6 }}>
                  <span className="muted">Page {r.page_number}: </span>
                  {splitHighlights(r.snippet).map((s, i) => (s.hit ? <mark key={i}>{s.text}</mark> : <span key={i}>{s.text}</span>))}
                </p>
              )}
              {r.invoices.length > 0 && (
                <div className="table-wrap">
                  <table className="bare" style={{ fontSize: 13 }}>
                    <tbody>
                      {r.invoices.map((i) => (
                        <tr key={i.id}>
                          <td className="mono" style={{ paddingLeft: 0 }}>{i.invoice_number ?? "No number"}</td>
                          <td>{i.supplier_name ?? "Unknown supplier"}</td>
                          <td className="muted">{i.invoice_date ?? ""}</td>
                          <td className="num">{formatMoney(i.total, i.currency)}</td>
                          <td style={{ paddingRight: 0, width: 120 }}>{i.needs_review ? <span className="status s-needs_review">Needs review</span> : null}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {r.invoice_count > r.invoices.length && <p className="muted" style={{ fontSize: 12.5, marginTop: 4 }}>and {r.invoice_count - r.invoices.length} more invoices in this document</p>}
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

export default function SearchPage() {
  return (
    <Suspense fallback={<div className="page"><Skeleton h={28} w={160} /></div>}>
      <SearchInner />
    </Suspense>
  );
}
