"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiGet, type DocumentInfo, type Paged } from "@/lib/api";
import { formatDate, formatMs } from "@/lib/format";
import { EmptyState, ErrorBox, FileType, Skeleton, StatusBadge, useInterval } from "@/components/ui";

interface Stats {
  documents: { total: number; by_status: Record<string, number>; by_type: Record<string, number>; success_rate: number | null; failure_rate: number | null };
  pages: { total: number; ocr: number };
  invoices: { total: number; needs_review: number; corrected: number };
  processing_ms_avg_by_type: Record<string, { avg_ms: number; count: number }>;
  issues_by_code: Record<string, number>;
}

const STATUS_ORDER = ["completed", "needs_review", "failed", "processing", "queued"];
const STATUS_COLOR: Record<string, string> = {
  completed: "var(--ok-solid)", needs_review: "var(--warn-solid)", failed: "var(--err-solid)", processing: "var(--accent)", queued: "#98a2b3",
};
const STATUS_TEXT: Record<string, string> = { completed: "Completed", needs_review: "Needs review", failed: "Failed", processing: "Processing", queued: "Queued" };
// issue codes that send an invoice to review (amber) or are arithmetic errors (red); others are informational
const REVIEW_CODES = new Set(["MISSING_FIELD", "LOW_CONFIDENCE", "EXTRACTION_CONFLICT", "UNGROUNDED_VALUE_DISCARDED", "INVALID_DATE", "UNUSUAL_TAX_RATE", "DUPLICATE_INVOICE", "NO_INVOICE_FOUND"]);
const ERROR_CODES = new Set(["TOTAL_MISMATCH", "LINE_ITEM_MISMATCH", "LINE_ITEMS_SUM_MISMATCH", "INVALID_AMOUNT", "INVALID_CURRENCY"]);
const TYPE_LABEL: Record<string, string> = { pdf: "PDF", png: "PNG scan", jpg: "JPG photo", tiff: "TIFF scan", xlsx: "Excel (XLSX)", xls: "Excel (XLS)", csv: "CSV" };

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);

export default function Overview() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [recent, setRecent] = useState<DocumentInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [s, d] = await Promise.all([apiGet<Stats>("/stats"), apiGet<Paged<DocumentInfo>>("/documents", { limit: 6 })]);
      setStats(s);
      setRecent(d.items);
      setError(null);
    } catch (e) {
      setError(`Couldn't load the overview: ${(e as Error).message}`);
    }
  }, []);
  useEffect(() => void load(), [load]);
  useInterval(load, 5000);

  const total = stats?.documents.total ?? 0;
  const failed = stats?.documents.by_status.failed ?? 0;
  const review = stats?.documents.by_status.needs_review ?? 0;
  const issues = Object.entries(stats?.issues_by_code ?? {});
  const maxIssue = Math.max(1, ...issues.map(([, n]) => n));

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Overview</h1>
          <p>Processing health across every uploaded document. Refreshes every 5 seconds.</p>
        </div>
      </div>
      <ErrorBox error={error} />

      <section className="panel kpis" aria-label="Key figures">
        <div className="kpi">
          <span className="label">Documents processed</span>
          <span className="value">{stats ? total.toLocaleString() : <Skeleton h={34} w={80} />}</span>
          <span className="sub">{stats ? `${stats.pages.total.toLocaleString()} pages, ${stats.pages.ocr} read with OCR` : ""}</span>
        </div>
        <div className="kpi">
          <span className="label">Success rate</span>
          <span className="value" style={{ color: "var(--ok)" }}>{stats ? pct(stats.documents.success_rate) : <Skeleton h={34} w={90} />}</span>
          <span className="sub">{failed ? `${failed} failed; open Documents for the reason` : "No failed documents"}</span>
        </div>
        <div className="kpi">
          <span className="label">Invoices extracted</span>
          <span className="value">{stats ? stats.invoices.total.toLocaleString() : <Skeleton h={34} w={70} />}</span>
          <span className="sub">{stats ? `${stats.invoices.corrected} corrected by a reviewer` : ""}</span>
        </div>
        <Link href="/documents?status=needs_review" className="kpi">
          <span className="label">Waiting for review</span>
          <span className="value" style={{ color: review ? "var(--warn)" : undefined }}>{stats ? review : <Skeleton h={34} w={40} />}</span>
          <span className="sub" style={{ color: "var(--accent)", fontWeight: 600 }}>Open the review queue</span>
        </Link>
      </section>

      <div className="grid-2">
        <section className="panel panel-pad stack">
          <div className="row"><h2 style={{ flex: 1 }}>Documents by status</h2><span className="muted num">{total} total</span></div>
          <div className="bar" role="img" aria-label={STATUS_ORDER.map((s) => `${stats?.documents.by_status[s] ?? 0} ${STATUS_TEXT[s]}`).join(", ")}>
            {STATUS_ORDER.map((s) => {
              const n = stats?.documents.by_status[s] ?? 0;
              return n ? <span key={s} style={{ flex: n, background: STATUS_COLOR[s] }} /> : null;
            })}
          </div>
          <div className="row" style={{ gap: 16, fontSize: 13 }}>
            {STATUS_ORDER.filter((s) => stats?.documents.by_status[s]).map((s) => (
              <span key={s} className="row" style={{ gap: 6 }}>
                <span className="dot" style={{ background: STATUS_COLOR[s], borderRadius: 3 }} />{STATUS_TEXT[s]} <b className="mono">{stats?.documents.by_status[s]}</b>
              </span>
            ))}
          </div>
          <h3 style={{ marginTop: 6 }}>Average processing time by format</h3>
          {Object.keys(stats?.processing_ms_avg_by_type ?? {}).length === 0 ? <p className="muted">No processed documents yet.</p> : (
            <table className="bare">
              <tbody>
                {Object.entries(stats?.processing_ms_avg_by_type ?? {}).sort((a, b) => b[1].count - a[1].count).map(([t, v]) => (
                  <tr key={t}>
                    <td style={{ paddingLeft: 0 }}>{TYPE_LABEL[t] ?? t} <span className="muted">({v.count} {v.count === 1 ? "document" : "documents"})</span></td>
                    <td className="num" style={{ paddingRight: 0 }}>{formatMs(v.avg_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section className="panel panel-pad stack">
          <div className="row"><h2 style={{ flex: 1 }}>Most frequent validation issues</h2><Link href="/documents?status=needs_review">Review queue</Link></div>
          {issues.length === 0 ? <p className="muted">No validation issues yet.</p> : (
            <div className="stack" style={{ gap: 12 }}>
              {issues.map(([code, n]) => (
                <div key={code} style={{ display: "flex", flexDirection: "column", gap: 5 }}>
                  <div className="row"><span className="code" style={{ flex: 1 }}>{code}</span><span className="mono">{n}</span></div>
                  <div className="meter"><span style={{ width: `${Math.max(2, (n / maxIssue) * 100)}%`, background: ERROR_CODES.has(code) ? "var(--err-solid)" : REVIEW_CODES.has(code) ? "var(--warn-solid)" : "#98a2b3" }} /></div>
                </div>
              ))}
            </div>
          )}
          <p className="muted" style={{ fontSize: 12.5 }}>Red: arithmetic errors. Amber: sends the invoice to review. Grey: informational.</p>
        </section>
      </div>

      <section className="panel">
        <div className="panel-head"><h2>Recent documents</h2><Link href="/documents">All documents</Link></div>
        {recent === null ? <div className="panel-pad stack"><Skeleton /><Skeleton /><Skeleton /></div> : recent.length === 0 ? (
          <EmptyState title="No documents yet">
            <span>Upload invoices, scans or spreadsheets to start extracting data.</span>
            <Link href="/upload" className="btn btn-primary">Upload documents</Link>
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Document</th><th>Status</th><th className="num">Pages</th><th className="num">Invoices</th><th className="num">Time</th><th>Uploaded</th></tr></thead>
              <tbody>
                {recent.map((d) => (
                  <tr key={d.id}>
                    <td><div className="row" style={{ flexWrap: "nowrap" }}><FileType type={d.file_type} /><Link href={`/documents/${d.id}`} className="cell-title">{d.original_filename}</Link></div></td>
                    <td><StatusBadge status={d.status} /></td>
                    <td className="num">{d.page_count?.toLocaleString() ?? "—"}</td>
                    <td className="num">{d.invoice_count}</td>
                    <td className="num">{formatMs(d.processing_ms)}</td>
                    <td className="muted">{formatDate(d.created_at)}</td>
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
