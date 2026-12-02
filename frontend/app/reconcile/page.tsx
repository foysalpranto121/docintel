"use client";

import { useEffect, useState } from "react";
import { apiGet, apiSend, type DocumentInfo, type Paged, type Reconciliation } from "@/lib/api";
import { formatDate, formatMoney } from "@/lib/format";
import { ErrorBox } from "@/components/ui";

const STATUS_CLASS: Record<string, string> = { matched: "s-completed", mismatch: "s-failed", missing_in_target: "s-needs_review", missing_in_source: "s-needs_review" };
const STATUS_TEXT: Record<string, string> = { matched: "Matched", mismatch: "Mismatch", missing_in_target: "Missing in target", missing_in_source: "Missing in source" };

export default function ReconcilePage() {
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [rec, setRec] = useState<Reconciliation | null>(null);
  const [history, setHistory] = useState<Reconciliation[]>([]);
  const [filter, setFilter] = useState<string>("");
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
      setHistory((h) => [r, ...h].slice(0, 10));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const name = (id: string) => docs.find((d) => d.id === id)?.original_filename ?? id.slice(0, 8);
  const rows = rec?.results.filter((r) => !filter || r.status === filter) ?? [];
  const s = rec?.summary;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Cross-verification</h1>
          <div className="muted">Compare invoices between two documents — PDF ↔ PDF or PDF/scan ↔ Excel/CSV ledger. Matching by invoice number (OCR-tolerant), then supplier + date + total.</div>
        </div>
      </div>
      <ErrorBox error={error} />
      <div className="card row" style={{ marginBottom: 14 }}>
        <label className="field" style={{ flex: 1 }}>Source document
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Select…</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{d.original_filename} ({d.file_type}, {d.invoice_count} inv.)</option>)}
          </select>
        </label>
        <label className="field" style={{ flex: 1 }}>Target document
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">Select…</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{d.original_filename} ({d.file_type}, {d.invoice_count} inv.)</option>)}
          </select>
        </label>
        <button className="btn-primary" style={{ alignSelf: "flex-end" }} disabled={!source || !target || source === target || busy} onClick={run}>{busy ? "Comparing…" : "Run cross-verification"}</button>
      </div>

      {rec && s && (
        <>
          <div className="grid grid-4" style={{ marginBottom: 14 }}>
            <div className="card stat"><span className="label">Matched</span><span className="value" style={{ color: "var(--ok)" }}>{String(s.matched)}</span><span className="muted">match rate {s.match_rate === null ? "—" : `${((s.match_rate as number) * 100).toFixed(1)}%`}</span></div>
            <div className="card stat"><span className="label">Mismatched</span><span className="value" style={{ color: "var(--err)" }}>{String(s.mismatch)}</span><span className="muted">{(s.fields_with_differences as string[]).join(", ") || "—"}</span></div>
            <div className="card stat"><span className="label">Missing in target</span><span className="value" style={{ color: "var(--warn)" }}>{String(s.missing_in_target)}</span><span className="muted">of {String(s.source_invoices)} in source</span></div>
            <div className="card stat"><span className="label">Missing in source</span><span className="value" style={{ color: "var(--warn)" }}>{String(s.missing_in_source)}</span><span className="muted">of {String(s.target_invoices)} in target</span></div>
          </div>
          <div className="row" style={{ marginBottom: 8 }}>
            <b>{name(rec.source_document_id)}</b> ↔ <b>{name(rec.target_document_id)}</b> <span className="chip">{rec.kind}</span>
            <span className="spacer" />
            <select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="">All rows</option>
              {Object.entries(STATUS_TEXT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Status</th><th>Source invoice</th><th className="num">Source total</th><th>Target invoice</th><th className="num">Target total</th><th>Differences</th></tr></thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td><span className={`badge ${STATUS_CLASS[r.status]}`}>{STATUS_TEXT[r.status]}</span></td>
                    <td className="mono">{r.source?.invoice_number ?? "—"}<div className="muted" style={{ fontSize: 12 }}>{r.source?.supplier_name}</div></td>
                    <td className="num">{formatMoney(r.source?.total, r.source?.currency)}</td>
                    <td className="mono">{r.target?.invoice_number ?? "—"}<div className="muted" style={{ fontSize: 12 }}>{r.match_method}</div></td>
                    <td className="num">{formatMoney(r.target?.total, r.target?.currency)}</td>
                    <td>{r.differences.map((d, j) => <div key={j}><span className="chip">{d.field}</span> {String(d.source)} ≠ {String(d.target)}</div>)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {history.length > 0 && (
        <div className="card" style={{ marginTop: 14 }}>
          <h3>Recent runs</h3>
          <table>
            <tbody>
              {history.map((h) => (
                <tr key={h.id} style={{ cursor: "pointer" }} onClick={() => setRec(h)}>
                  <td className="muted">{formatDate(h.created_at)}</td>
                  <td>{name(h.source_document_id)} ↔ {name(h.target_document_id)}</td>
                  <td className="num">{String(h.summary.matched)} matched · {String(h.summary.mismatch)} mismatched · {Number(h.summary.missing_in_target) + Number(h.summary.missing_in_source)} missing</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
