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
  type DocumentInfo,
  type HistoryEvent,
  type Invoice,
  type Paged,
  type PageText,
} from "@/lib/api";
import { formatBytes, formatDate, formatMoney, formatMs } from "@/lib/format";
import Icon from "@/components/Icon";
import InvoiceEditor from "@/components/InvoiceEditor";
import { ErrorBox, IssueList, ProgressBar, Skeleton, StatusBadge, useInterval } from "@/components/ui";

type Tab = "data" | "text" | "history";
const SHEETS = ["xlsx", "xls", "csv"];

export default function DocumentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [selected, setSelected] = useState(0);
  const [page, setPage] = useState(1);
  const [tab, setTab] = useState<Tab>("data");
  const [queue, setQueue] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDoc(await apiGet<DocumentDetail>(`/documents/${id}`));
      setError(null);
    } catch (e) {
      setError(`Couldn't load this document: ${(e as Error).message}`);
    }
  }, [id]);
  useEffect(() => void load(), [load]);
  useInterval(load, doc && !TERMINAL.includes(doc.status) ? 1500 : null);
  useEffect(() => {
    apiGet<Paged<DocumentInfo>>("/documents", { status: "needs_review", limit: 100 })
      .then((r) => setQueue(r.items.map((d) => d.id)))
      .catch(() => setQueue([]));
  }, [doc?.status]);

  const inv = doc?.invoices[selected] ?? doc?.invoices[0];
  useEffect(() => {
    if (inv?.page_start) setPage(inv.page_start);
  }, [inv?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const reprocess = async () => {
    try {
      await apiSend("POST", `/documents/${id}/reprocess`);
      setNotice("Reprocessing started.");
      void load();
    } catch (e) {
      setError(`Couldn't reprocess: ${(e as Error).message}`);
    }
  };

  const onSaved = (updated: Invoice) => {
    setDoc((d) => (d ? { ...d, invoices: d.invoices.map((x) => (x.id === updated.id ? updated : x)) } : d));
    void load();
  };

  if (!doc) {
    return <div className="page"><ErrorBox error={error} />{!error && <><Skeleton h={28} w={320} /><Skeleton h={420} /></>}</div>;
  }
  const processing = !TERMINAL.includes(doc.status);
  const pos = queue.indexOf(id);
  const prev = pos > 0 ? queue[pos - 1] : null;
  const next = pos >= 0 ? queue[pos + 1] ?? null : queue[0] ?? null;
  const isSheet = SHEETS.includes(doc.file_type);

  return (
    <div className="page" style={{ maxWidth: 1480 }}>
      <div className="page-head">
        <div style={{ minWidth: 0 }}>
          <div className="crumbs"><Link href="/documents">Documents</Link> / {doc.original_filename}</div>
          <div className="row" style={{ gap: 10 }}>
            <h1 className={inv?.invoice_number ? "mono" : undefined} style={{ fontWeight: inv?.invoice_number ? 500 : 600 }}>
              {doc.invoices.length > 1 ? doc.original_filename : inv?.invoice_number ?? doc.original_filename}
            </h1>
            <StatusBadge status={doc.status} />
          </div>
          <p>
            {doc.file_type.toUpperCase()}, {formatBytes(doc.size_bytes)}, {doc.page_count ?? "?"} {doc.page_count === 1 ? "page" : "pages"}
            {doc.ocr_page_count ? ` (${doc.ocr_page_count} read with OCR)` : ""}, {doc.invoice_count} {doc.invoice_count === 1 ? "invoice" : "invoices"}
            {doc.processing_ms ? `, processed in ${formatMs(doc.processing_ms)}` : ""}
          </p>
        </div>
        {(prev || next) && (
          <div className="row" style={{ gap: 6 }} aria-label="Review queue navigation">
            {prev ? <Link className="btn btn-icon" href={`/documents/${prev}`} aria-label="Previous document in review queue"><Icon name="left" size={16} /></Link>
              : <button className="btn-icon" disabled aria-label="No previous document"><Icon name="left" size={16} /></button>}
            <span className="mono muted" style={{ fontSize: 13 }}>{pos >= 0 ? `${pos + 1} of ${queue.length} to review` : `${queue.length} to review`}</span>
            {next ? <Link className="btn btn-icon" href={`/documents/${next}`} aria-label="Next document in review queue"><Icon name="right" size={16} /></Link>
              : <button className="btn-icon" disabled aria-label="No next document"><Icon name="right" size={16} /></button>}
          </div>
        )}
        <a className="btn" href={`${API}/documents/${id}/file`}><Icon name="download" size={16} />Download original</a>
        <button onClick={reprocess} disabled={doc.status === "processing"}><Icon name="retry" size={16} />Reprocess</button>
      </div>

      <ErrorBox error={error} />
      {notice && <div className="alert info" role="status">{notice}</div>}
      {processing && (
        <div className="panel panel-pad stack" style={{ gap: 8 }}>
          <div className="row"><b>Processing</b><span className="muted">{doc.stage}</span><span className="spacer" /><span className="mono">{doc.progress}%</span></div>
          <ProgressBar value={doc.progress} />
        </div>
      )}
      {doc.status === "failed" && (
        <div className="alert error" role="alert"><Icon name="alert" />
          <div><div className="code">{doc.error_code}</div><div>{doc.error_message}</div><div className="muted" style={{ marginTop: 4 }}>Attempt {doc.attempts}. Fix the file and upload it again, or use Reprocess if the cause was temporary.</div></div>
        </div>
      )}
      {doc.document_issues.length > 0 && <IssueList issues={doc.document_issues} />}

      <div className="review">
        <section className="source" aria-label="Source document">
          {isSheet ? <SheetPreview id={id} /> : (
            <>
              <div className="source-toolbar">
                <b>Source page</b>
                <span className="spacer" />
                <button className="btn-sm btn-icon" onClick={() => setPage(Math.max(1, page - 1))} disabled={page <= 1} aria-label="Previous page"><Icon name="left" size={16} /></button>
                <span className="mono">{page} / {doc.page_count ?? "?"}</span>
                <button className="btn-sm btn-icon" onClick={() => setPage(Math.min(doc.page_count ?? page, page + 1))} disabled={!doc.page_count || page >= doc.page_count} aria-label="Next page"><Icon name="right" size={16} /></button>
              </div>
              <div className="source-canvas">
                {doc.status === "failed" ? <div className="empty">This file could not be rendered.</div> : (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img key={page} src={`${API}/documents/${id}/pages/${page}/preview?width=1100`} alt={`Page ${page} of ${doc.original_filename}`} style={{ width: "100%", height: "auto" }} />
                )}
              </div>
            </>
          )}
        </section>

        <section className="extracted" aria-label="Extracted data">
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "data"} className={tab === "data" ? "on" : ""} onClick={() => setTab("data")}>Extracted data</button>
            <button role="tab" aria-selected={tab === "text"} className={tab === "text" ? "on" : ""} onClick={() => setTab("text")}>Text</button>
            <button role="tab" aria-selected={tab === "history"} className={tab === "history" ? "on" : ""} onClick={() => setTab("history")}>History</button>
          </div>
          {tab === "data" && (
            doc.invoices.length === 0 ? (
              <div className="panel empty"><strong>{processing ? "Extraction in progress" : "No invoices found"}</strong>{!processing && <span>Check the Text tab to see what was read from this document.</span>}</div>
            ) : (
              <>
                {doc.invoices.length > 1 && (
                  <label className="field" style={{ maxWidth: 520 }}>
                    Invoice {selected + 1} of {doc.invoices.length}
                    <select value={selected} onChange={(e) => setSelected(Number(e.target.value))}>
                      {doc.invoices.map((x, i) => (
                        <option key={x.id} value={i}>
                          {x.invoice_number ?? "No number"}, {formatMoney(x.total, x.currency)}, page {x.page_start}{x.needs_review ? " (needs review)" : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {inv && <InvoiceEditor invoice={inv} onSaved={onSaved} />}
              </>
            )
          )}
          {tab === "text" && <PagesView id={id} evidence={inv?.evidence} />}
          {tab === "history" && <HistoryView id={id} />}
        </section>
      </div>
    </div>
  );
}

function SheetPreview({ id }: { id: string }) {
  const [pages, setPages] = useState<PageText[] | null>(null);
  useEffect(() => {
    apiGet<Paged<PageText>>(`/documents/${id}/pages`, { limit: 10 }).then((r) => setPages(r.items)).catch(() => setPages([]));
  }, [id]);
  if (!pages) return <Skeleton h={300} />;
  return (
    <div className="stack" style={{ gap: 10 }}>
      {pages.map((p) => {
        const lines = p.text.split("\n").slice(1, 40).map((l) => l.split(" | "));
        return (
          <div key={p.page_number} className="panel" style={{ overflow: "hidden" }}>
            <div className="panel-head"><h2>Sheet {p.sheet_name}</h2></div>
            <div className="table-wrap" style={{ maxHeight: 520 }}>
              <table style={{ fontSize: 12.5 }}>
                <thead><tr>{(lines[0] ?? []).map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
                <tbody>{lines.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={/^-?[\d.,]+$/.test(c) ? "num" : undefined}>{c}</td>)}</tr>)}</tbody>
              </table>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function PagesView({ id, evidence }: { id: string; evidence?: Record<string, string> }) {
  const [pages, setPages] = useState<PageText[]>([]);
  const [total, setTotal] = useState(0);
  const load = useCallback(async (offset: number) => {
    const r = await apiGet<Paged<PageText>>(`/documents/${id}/pages`, { limit: 10, offset });
    setTotal(r.total);
    setPages((p) => (offset === 0 ? r.items : [...p, ...r.items]));
  }, [id]);
  useEffect(() => void load(0), [load]);
  const marks = Object.values(evidence ?? {}).map((e) => e.split(" / ")[0].trim()).filter((e) => e.length > 3);
  const highlight = (text: string) => {
    if (!marks.length) return text;
    const re = new RegExp(`(${marks.map((m) => m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
    return text.split(re).map((part, i) => (marks.includes(part) ? <mark key={i}>{part}</mark> : <span key={i}>{part}</span>));
  };
  return (
    <div className="stack">
      <p className="muted" style={{ fontSize: 13 }}>Highlighted lines are the evidence each extracted value was read from.</p>
      {pages.map((p) => (
        <div key={p.page_number} className="stack" style={{ gap: 6 }}>
          <div className="row" style={{ fontSize: 13 }}>
            <b>{p.sheet_name ? `Sheet ${p.sheet_name}` : `Page ${p.page_number}`}</b>
            <span className="ftype ft-img">{p.method}</span>
            {p.ocr_confidence !== null && <span className="muted">OCR confidence {p.ocr_confidence.toFixed(0)}%</span>}
            <span className="spacer" /><span className="muted mono">{p.char_count.toLocaleString()} characters</span>
          </div>
          <pre className="text-page">{p.text ? highlight(p.text) : "No text on this page."}</pre>
        </div>
      ))}
      {pages.length < total && <button onClick={() => load(pages.length)}>Load 10 more pages ({total - pages.length} remaining)</button>}
    </div>
  );
}

function HistoryView({ id }: { id: string }) {
  const [data, setData] = useState<{ events: HistoryEvent[]; corrections: CorrectionEntry[] } | null>(null);
  useEffect(() => {
    apiGet<{ events: HistoryEvent[]; corrections: CorrectionEntry[] }>(`/documents/${id}/history`).then(setData).catch(() => setData(null));
  }, [id]);
  if (!data) return <Skeleton h={200} />;
  return (
    <div className="stack">
      <section className="panel">
        <div className="panel-head"><h2>Corrections and approvals</h2></div>
        {data.corrections.length === 0 ? <p className="panel-pad muted">No manual changes yet.</p> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>When</th><th>Field</th><th>Change</th><th>By</th></tr></thead>
              <tbody>
                {data.corrections.map((c) => (
                  <tr key={c.id}>
                    <td className="muted">{formatDate(c.created_at)}</td>
                    <td className="code">{c.field}</td>
                    <td><span className="muted mono">{c.old_value ?? "empty"}</span> to <b className="mono">{c.new_value ?? "empty"}</b>{c.reason && <div className="cell-sub">{c.reason}</div>}</td>
                    <td className="muted">{c.corrected_by}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="panel panel-pad">
        <h2 style={{ marginBottom: 8 }}>Processing events</h2>
        <ul className="timeline">
          {data.events.map((e) => (
            <li key={e.id}>
              <span className="muted">{formatDate(e.created_at)}</span>
              <span className="code">{e.stage}</span>
              <span><span className={`status s-${e.status === "failed" ? "failed" : e.status === "succeeded" ? "completed" : "queued"}`}>{e.status}</span> {e.message}</span>
              <span className="mono muted" style={{ textAlign: "right" }}>{formatMs(e.duration_ms)}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
