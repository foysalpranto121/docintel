"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import {
  API,
  apiGet,
  apiSend,
  TERMINAL,
  type CorrectionEntry,
  type DocumentDetail,
  type HistoryEvent,
  type Invoice,
  type Paged,
  type PageText,
} from "@/lib/api";
import { formatBytes, formatDate, formatMoney, formatMs } from "@/lib/format";
import InvoiceEditor from "@/components/InvoiceEditor";
import { ErrorBox, IssueList, ProgressBar, StatusBadge, useInterval } from "@/components/ui";

type Tab = "invoices" | "text" | "history";

export default function DocumentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [selected, setSelected] = useState(0);
  const [tab, setTab] = useState<Tab>("invoices");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDoc(await apiGet<DocumentDetail>(`/documents/${id}`));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => void load(), [load]);
  useInterval(load, doc && !TERMINAL.includes(doc.status) ? 1500 : null);

  const reprocess = async () => {
    try {
      await apiSend("POST", `/documents/${id}/reprocess`);
      void load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const onSaved = (inv: Invoice) => {
    setDoc((d) => (d ? { ...d, invoices: d.invoices.map((x) => (x.id === inv.id ? inv : x)) } : d));
    void load(); // refresh document status + counts
  };

  if (!doc) return <><ErrorBox error={error} />{!error && <div className="empty">Loading…</div>}</>;
  const inv = doc.invoices[selected] ?? doc.invoices[0];
  const processing = !TERMINAL.includes(doc.status);

  return (
    <>
      <div className="page-head">
        <div>
          <div className="muted"><Link href="/documents">Documents</Link> /</div>
          <h1>{doc.original_filename}</h1>
          <div className="row muted">
            <span className="chip">{doc.file_type}</span>
            <span>{formatBytes(doc.size_bytes)}</span>·
            <span>{doc.page_count ?? "?"} page(s){doc.ocr_page_count ? `, ${doc.ocr_page_count} OCR` : ""}</span>·
            <span>{doc.invoice_count} invoice(s)</span>·
            <span>processed in {formatMs(doc.processing_ms)}</span>·
            <span>uploaded {formatDate(doc.created_at)}</span>
          </div>
        </div>
        <div className="row">
          <StatusBadge status={doc.status} />
          <a className="btn" href={`${API}/documents/${id}/file`}>Download original</a>
          <button onClick={reprocess} disabled={doc.status === "processing"}>Reprocess</button>
        </div>
      </div>
      <ErrorBox error={error} />
      {processing && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="row" style={{ marginBottom: 6 }}><b>Processing</b><span className="muted">{doc.stage}</span><span className="spacer" /><span className="mono">{doc.progress}%</span></div>
          <ProgressBar value={doc.progress} />
        </div>
      )}
      {doc.status === "failed" && <div className="alert error"><b>{doc.error_code}</b>: {doc.error_message} (attempt {doc.attempts})</div>}
      {doc.document_issues.length > 0 && <IssueList issues={doc.document_issues} />}
      {doc.warnings && doc.warnings.length > 0 && <div className="alert info">{doc.warnings.slice(0, 5).join(" · ")}</div>}

      <div className="tabs">
        <button className={tab === "invoices" ? "on" : ""} onClick={() => setTab("invoices")}>Extracted data ({doc.invoices.length})</button>
        <button className={tab === "text" ? "on" : ""} onClick={() => setTab("text")}>Extracted text</button>
        <button className={tab === "history" ? "on" : ""} onClick={() => setTab("history")}>History</button>
      </div>

      {tab === "invoices" && (
        doc.invoices.length === 0 ? <div className="card empty">{processing ? "Extraction in progress…" : "No invoices were found in this document."}</div> : (
          <div className={doc.invoices.length > 1 ? "split" : ""}>
            {doc.invoices.length > 1 && (
              <div className="card inv-list" style={{ maxHeight: "75vh", overflow: "auto" }}>
                <h3>{doc.invoices.length} invoices</h3>
                {doc.invoices.map((x, i) => (
                  <button key={x.id} className={i === selected ? "on" : ""} onClick={() => setSelected(i)}>
                    <span>
                      <span className="mono">{x.invoice_number ?? "—"}</span>
                      <div className="muted" style={{ fontSize: 12 }}>{formatMoney(x.total, x.currency)} · p.{x.page_start}</div>
                    </span>
                    {x.needs_review ? <span className="badge s-needs_review">review</span> : <span className="badge s-completed">ok</span>}
                  </button>
                ))}
              </div>
            )}
            {inv && <InvoiceEditor invoice={inv} onSaved={onSaved} />}
          </div>
        )
      )}
      {tab === "text" && <PagesView id={id} />}
      {tab === "history" && <HistoryView id={id} />}
    </>
  );
}

function PagesView({ id }: { id: string }) {
  const [pages, setPages] = useState<PageText[]>([]);
  const [total, setTotal] = useState(0);
  const load = useCallback(async (offset: number) => {
    const r = await apiGet<Paged<PageText>>(`/documents/${id}/pages`, { limit: 10, offset });
    setTotal(r.total);
    setPages((p) => (offset === 0 ? r.items : [...p, ...r.items]));
  }, [id]);
  useEffect(() => void load(0), [load]);
  return (
    <div className="stack">
      {pages.map((p) => (
        <div className="card" key={p.page_number}>
          <div className="row" style={{ marginBottom: 8 }}>
            <b>{p.sheet_name ? `Sheet “${p.sheet_name}”` : `Page ${p.page_number}`}</b>
            <span className="chip">{p.method}</span>
            {p.ocr_confidence !== null && <span className="muted">OCR confidence {p.ocr_confidence.toFixed(0)}%</span>}
            <span className="spacer" /><span className="muted">{p.char_count.toLocaleString()} chars</span>
          </div>
          <div className="text-page">{p.text || "(no text)"}</div>
        </div>
      ))}
      {pages.length < total && <button onClick={() => load(pages.length)}>Load more pages ({total - pages.length} remaining)</button>}
    </div>
  );
}

function HistoryView({ id }: { id: string }) {
  const [data, setData] = useState<{ events: HistoryEvent[]; corrections: CorrectionEntry[] } | null>(null);
  useEffect(() => {
    apiGet<{ events: HistoryEvent[]; corrections: CorrectionEntry[] }>(`/documents/${id}/history`).then(setData).catch(() => setData(null));
  }, [id]);
  if (!data) return <div className="empty">Loading…</div>;
  return (
    <div className="grid grid-2">
      <div className="card">
        <h3>Processing events</h3>
        <ul className="timeline">
          {data.events.map((e) => (
            <li key={e.id}>
              <span className="muted">{formatDate(e.created_at)}</span>
              <span><span className="chip">{e.stage}</span></span>
              <span><span className={`badge s-${e.status === "failed" ? "failed" : e.status === "succeeded" ? "completed" : "queued"}`}>{e.status}</span> {e.message}</span>
              <span className="num muted">{formatMs(e.duration_ms)}</span>
            </li>
          ))}
        </ul>
      </div>
      <div className="card">
        <h3>Manual corrections (audit log)</h3>
        {data.corrections.length === 0 ? <div className="empty">No corrections yet</div> : (
          <table>
            <thead><tr><th>When</th><th>Invoice</th><th>Field</th><th>Old → new</th><th>By</th></tr></thead>
            <tbody>
              {data.corrections.map((c) => (
                <tr key={c.id}>
                  <td className="muted">{formatDate(c.created_at)}</td>
                  <td className="mono">{c.invoice_number}</td>
                  <td><span className="chip">{c.field}</span></td>
                  <td><span className="muted">{c.old_value ?? "∅"}</span> → <b>{c.new_value ?? "∅"}</b>{c.reason && <div className="muted" style={{ fontSize: 12 }}>{c.reason}</div>}</td>
                  <td className="muted">{c.corrected_by}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
