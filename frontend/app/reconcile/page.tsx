"use client";

import { useEffect, useState } from "react";
import { apiGet, apiSend, type DocumentInfo, type Paged, type Reconciliation } from "@/lib/api";
import { formatDate, formatMoney } from "@/lib/format";
import Icon from "@/components/Icon";
import { EmptyState, ErrorBox } from "@/components/ui";

const STATUS_CLASS: Record<string, string> = { matched: "s-completed", mismatch: "s-failed", missing_in_target: "s-needs_review", missing_in_source: "s-needs_review" };
const STATUS_TEXT: Record<string, string> = { matched: "Matched", mismatch: "Different values", missing_in_target: "Missing in target", missing_in_source: "Missing in source" };
const FIELD_TEXT: Record<string, string> = { total: "Total", subtotal: "Subtotal", tax: "Tax", invoice_date: "Date", supplier_name: "Supplier", customer_name: "Customer", currency: "Currency", line_item_count: "Number of lines", line_items_sum: "Line items sum" };

export default function ReconcilePage() {
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [rec, setRec] = useState<Reconciliation | null>(null);
  const [history, setHistory] = useState<Reconciliation[]>([]);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    apiGet<Paged<DocumentInfo>>("/documents", { status: "completed,needs_review", limit: 100 }).then((r) => setDocs(r.items)).catch((e) => setError(e.message));
    apiGet<Reconciliation[]>("/reconciliations", { limit: 10 }).then(setHistory).catch(() => undefined);
  }, []);

  const run = async () => {
    setBusy(true);
    try {
      const r = await apiSend<Reconciliation>("POST", "/reconciliations", { source_document_id: source, target_document_id: target });
      setRec(r);
      setFilter("");
      setHistory((h) => [r, ...h].slice(0, 10));
      setError(null);
    } catch (e) {
      setError(`Comparison failed: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const name = (id: string) => docs.find((d) => d.id === id)?.original_filename ?? id.slice(0, 8);
  const rows = rec?.results.filter((r) => !filter || r.status === filter) ?? [];
  const s = rec?.summary;
  const n = (k: string) => Number(s?.[k] ?? 0);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Cross-verify documents</h1>
          <p>Compare the invoices in two documents, such as a PDF batch against the ledger exported from your ERP. Invoices are matched by number first, then by supplier, date and total.</p>
        </div>
      </div>
      <ErrorBox error={error} />
      <section className="panel panel-pad row" style={{ alignItems: "flex-end", gap: 12 }}>
        <label className="field" style={{ flex: "1 1 260px" }}>Source document
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Choose a processed document</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{d.original_filename} ({d.invoice_count} invoices)</option>)}
          </select>
        </label>
        <span className="muted" style={{ paddingBottom: 9 }} aria-hidden="true"><Icon name="verify" /></span>
        <label className="field" style={{ flex: "1 1 260px" }}>Compare with
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">Choose a processed document</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{d.original_filename} ({d.invoice_count} invoices)</option>)}
          </select>
        </label>
        <button className="btn-primary" disabled={!source || !target || source === target || busy} onClick={run}>{busy ? "Comparing" : "Compare documents"}</button>
      </section>

      {rec && s && (
        <>
          <section className="panel kpis" aria-label="Comparison summary">
            <div className="kpi"><span className="label">Matched</span><span className="value" style={{ color: "var(--ok)" }}>{n("matched")}</span><span className="sub">{s.match_rate === null ? "Nothing to compare" : `${(Number(s.match_rate) * 100).toFixed(1)}% of compared invoices agree`}</span></div>
            <div className="kpi"><span className="label">Different values</span><span className="value" style={{ color: n("mismatch") ? "var(--err)" : undefined }}>{n("mismatch")}</span><span className="sub">{(s.fields_with_differences as string[]).map((f) => FIELD_TEXT[f] ?? f).join(", ") || "No differences"}</span></div>
            <div className="kpi"><span className="label">Missing in target</span><span className="value" style={{ color: n("missing_in_target") ? "var(--warn)" : undefined }}>{n("missing_in_target")}</span><span className="sub">of {n("source_invoices")} source invoices</span></div>
            <div className="kpi"><span className="label">Missing in source</span><span className="value" style={{ color: n("missing_in_source") ? "var(--warn)" : undefined }}>{n("missing_in_source")}</span><span className="sub">of {n("target_invoices")} target invoices</span></div>
          </section>
          <section className="panel">
            <div className="panel-head">
              <h2>{name(rec.source_document_id)} compared with {name(rec.target_document_id)}</h2>
              <label className="row" style={{ gap: 6, fontSize: 13 }}>Show
                <select value={filter} onChange={(e) => setFilter(e.target.value)}>
                  <option value="">All {rec.results.length} rows</option>
                  {Object.entries(STATUS_TEXT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
            </div>
            <div className="table-wrap">
              <table style={{ minWidth: 820 }}>
                <thead><tr><th>Result</th><th>Source invoice</th><th className="num">Source total</th><th>Target invoice</th><th className="num">Target total</th><th>What differs</th></tr></thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i}>
                      <td><span className={`status ${STATUS_CLASS[r.status]}`}>{STATUS_TEXT[r.status]}</span></td>
                      <td><div className="mono">{r.source?.invoice_number ?? "—"}</div><div className="cell-sub">{r.source?.supplier_name}</div></td>
                      <td className="num">{formatMoney(r.source?.total, r.source?.currency)}</td>
                      <td><div className="mono">{r.target?.invoice_number ?? "—"}</div>{r.match_method && r.match_method !== "invoice_number" && <div className="cell-sub">matched by {r.match_method.replaceAll("_", " ")}</div>}</td>
                      <td className="num">{formatMoney(r.target?.total, r.target?.currency)}</td>
                      <td>{r.differences.length === 0 ? <span className="muted">—</span> : r.differences.map((d, j) => (
                        <div key={j}>{FIELD_TEXT[d.field] ?? d.field}: <span className="mono">{String(d.source)}</span> vs <span className="mono">{String(d.target)}</span></div>
                      ))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}

      <section className="panel">
        <div className="panel-head"><h2>Recent comparisons</h2></div>
        {history.length === 0 ? <EmptyState title="No comparisons yet">Pick two processed documents above to compare them.</EmptyState> : (
          <div className="table-wrap">
            <table>
              <tbody>
                {history.map((h) => (
                  <tr key={h.id}>
                    <td className="muted" style={{ width: 200 }}>{formatDate(h.created_at)}</td>
                    <td><button className="btn-ghost btn-sm" style={{ color: "var(--accent)", padding: 0 }} onClick={() => setRec(h)}>{name(h.source_document_id)} compared with {name(h.target_document_id)}</button></td>
                    <td className="num muted">{String(h.summary.matched)} matched, {String(h.summary.mismatch)} different, {Number(h.summary.missing_in_target) + Number(h.summary.missing_in_source)} missing</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
