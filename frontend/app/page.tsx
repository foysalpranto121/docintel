"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiGet, type DocumentInfo, type Paged } from "@/lib/api";
import { formatDate, formatMs, STATUS_LABEL } from "@/lib/format";
import { ErrorBox, ProgressBar, StatusBadge, useInterval } from "@/components/ui";

interface Stats {
  documents: { total: number; by_status: Record<string, number>; by_type: Record<string, number>; success_rate: number | null; failure_rate: number | null };
  pages: { total: number; ocr: number };
  invoices: { total: number; needs_review: number; corrected: number };
  processing_ms_avg_by_type: Record<string, { avg_ms: number; count: number }>;
  issues_by_code: Record<string, number>;
}

const STATUS_COLORS: Record<string, string> = {
  completed: "var(--ok)", needs_review: "var(--warn)", failed: "var(--err)", processing: "var(--info)", queued: "#9aa3b2",
};

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`;
}

export default function Dashboard() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [recent, setRecent] = useState<DocumentInfo[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [s, d] = await Promise.all([apiGet<Stats>("/stats"), apiGet<Paged<DocumentInfo>>("/documents", { limit: 8 })]);
      setStats(s);
      setRecent(d.items);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => void load(), [load]);
  useInterval(load, 5000);

  const total = stats?.documents.total ?? 0;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Dashboard</h1>
          <div className="muted">Processing overview across all uploaded documents</div>
        </div>
        <Link href="/upload" className="btn btn-primary">Upload documents</Link>
      </div>
      <ErrorBox error={error} />
      <div className="grid grid-4" style={{ marginBottom: 14 }}>
        <div className="card stat"><span className="label">Documents</span><span className="value">{total}</span><span className="muted">{stats?.pages.total ?? 0} pages · {stats?.pages.ocr ?? 0} via OCR</span></div>
        <div className="card stat"><span className="label">Success rate</span><span className="value">{pct(stats?.documents.success_rate)}</span><span className="muted">failure rate {pct(stats?.documents.failure_rate)}</span></div>
        <div className="card stat"><span className="label">Invoices extracted</span><span className="value">{stats?.invoices.total ?? 0}</span><span className="muted">{stats?.invoices.corrected ?? 0} manually corrected</span></div>
        <div className="card stat"><span className="label">Needs review</span><span className="value" style={{ color: "var(--warn)" }}>{stats?.invoices.needs_review ?? 0}</span><Link href="/documents?status=needs_review">Open review queue →</Link></div>
      </div>

      <div className="grid grid-2" style={{ marginBottom: 14 }}>
        <div className="card">
          <h3>Documents by status</h3>
          <div className="bar" style={{ marginBottom: 10 }}>
            {Object.entries(stats?.documents.by_status ?? {}).map(([s, n]) => (
              <span key={s} title={`${STATUS_LABEL[s] ?? s}: ${n}`} style={{ width: `${(n / Math.max(total, 1)) * 100}%`, background: STATUS_COLORS[s] }} />
            ))}
          </div>
          <div className="row">
            {Object.entries(stats?.documents.by_status ?? {}).map(([s, n]) => (
              <span key={s} className="row" style={{ gap: 4 }}><StatusBadge status={s} /> <b>{n}</b></span>
            ))}
          </div>
          <h3 style={{ marginTop: 18 }}>Average processing time</h3>
          <table>
            <tbody>
              {Object.entries(stats?.processing_ms_avg_by_type ?? {}).map(([t, v]) => (
                <tr key={t}><td><span className="chip">{t}</span></td><td className="num">{formatMs(v.avg_ms)}</td><td className="num muted">{v.count} docs</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h3>Most frequent validation issues</h3>
          {Object.keys(stats?.issues_by_code ?? {}).length === 0 ? <div className="empty">No issues yet</div> : (
            <table>
              <tbody>
                {Object.entries(stats?.issues_by_code ?? {}).map(([code, n]) => (
                  <tr key={code}><td className="mono">{code}</td><td className="num">{n}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      <div className="card">
        <div className="row" style={{ marginBottom: 10 }}><h2 style={{ margin: 0 }}>Recent documents</h2><span className="spacer" /><Link href="/documents">View all →</Link></div>
        {recent.length === 0 ? <div className="empty">Nothing uploaded yet. <Link href="/upload">Upload your first documents</Link>.</div> : (
          <table>
            <thead><tr><th>File</th><th>Status</th><th>Progress</th><th className="num">Invoices</th><th>Uploaded</th></tr></thead>
            <tbody>
              {recent.map((d) => (
                <tr key={d.id}>
                  <td><Link href={`/documents/${d.id}`}>{d.original_filename}</Link> <span className="chip">{d.file_type}</span></td>
                  <td><StatusBadge status={d.status} /></td>
                  <td style={{ width: 160 }}><ProgressBar value={d.progress} failed={d.status === "failed"} /></td>
                  <td className="num">{d.invoice_count}</td>
                  <td className="muted">{formatDate(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
