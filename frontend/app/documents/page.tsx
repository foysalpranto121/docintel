"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { apiGet, apiSend, TERMINAL, type DocumentInfo, type Paged } from "@/lib/api";
import { formatBytes, formatDate, formatMs } from "@/lib/format";
import { ErrorBox, ProgressBar, StatusBadge, useInterval } from "@/components/ui";

const PAGE = 25;

function DocumentsInner() {
  const router = useRouter();
  const params = useSearchParams();
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [type, setType] = useState(params.get("file_type") ?? "");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<Paged<DocumentInfo> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await apiGet<Paged<DocumentInfo>>("/documents", { status, file_type: type, q, limit: PAGE, offset }));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [status, type, q, offset]);

  useEffect(() => {
    void load();
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    if (type) qs.set("file_type", type);
    if (q) qs.set("q", q);
    router.replace(`/documents${qs.size ? `?${qs}` : ""}`);
  }, [load]); // eslint-disable-line react-hooks/exhaustive-deps

  const active = data?.items.some((d) => !TERMINAL.includes(d.status)) ?? false;
  useInterval(load, active ? 2000 : 10000);

  const reprocessFailed = async () => {
    try {
      const r = await apiSend<{ requeued: number }>("POST", "/jobs/reprocess-failed");
      setNotice(`${r.requeued} failed job(s) re-queued (corrupted/encrypted files are skipped).`);
      void load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Documents</h1>
          <div className="muted">{data?.total ?? 0} document(s)</div>
        </div>
        <div className="row">
          <button onClick={reprocessFailed}>Reprocess failed jobs</button>
          <Link href="/upload" className="btn btn-primary">Upload</Link>
        </div>
      </div>
      <ErrorBox error={error} />
      {notice && <div className="alert info">{notice}</div>}
      <div className="row" style={{ marginBottom: 12 }}>
        <input placeholder="Filename contains…" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} style={{ width: 240 }} />
        <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
          <option value="">All statuses</option>
          <option value="queued">Queued</option>
          <option value="processing">Processing</option>
          <option value="completed">Completed</option>
          <option value="needs_review">Needs review</option>
          <option value="failed">Failed</option>
        </select>
        <select value={type} onChange={(e) => { setType(e.target.value); setOffset(0); }}>
          <option value="">All types</option>
          {["pdf", "png", "jpg", "tiff", "xlsx", "xls", "csv"].map((t) => <option key={t} value={t}>{t.toUpperCase()}</option>)}
        </select>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>File</th><th>Status</th><th style={{ width: 150 }}>Progress</th><th className="num">Pages</th><th className="num">Invoices</th><th className="num">To review</th><th className="num">Errors / warnings</th><th className="num">Time</th><th>Uploaded</th></tr>
          </thead>
          <tbody>
            {data?.items.map((d) => (
              <tr key={d.id}>
                <td>
                  <Link href={`/documents/${d.id}`}>{d.original_filename}</Link>{" "}
                  <span className="chip">{d.file_type}</span>
                  <div className="muted" style={{ fontSize: 12 }}>{formatBytes(d.size_bytes)}{d.error_message ? ` · ${d.error_code}` : ""}</div>
                </td>
                <td><StatusBadge status={d.status} /></td>
                <td><ProgressBar value={d.progress} failed={d.status === "failed"} /><div className="muted" style={{ fontSize: 11.5 }}>{d.stage}</div></td>
                <td className="num">{d.page_count ?? "—"}{d.ocr_page_count ? <span className="muted"> ({d.ocr_page_count} OCR)</span> : null}</td>
                <td className="num">{d.invoice_count}</td>
                <td className="num" style={{ color: d.needs_review_count ? "var(--warn)" : undefined }}>{d.needs_review_count}</td>
                <td className="num"><span style={{ color: "var(--err)" }}>{d.issue_counts.error ?? 0}</span> / <span style={{ color: "var(--warn)" }}>{d.issue_counts.warning ?? 0}</span></td>
                <td className="num">{formatMs(d.processing_ms)}</td>
                <td className="muted">{formatDate(d.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && data.items.length === 0 && <div className="empty">No documents match these filters.</div>}
      </div>
      {data && data.total > PAGE && (
        <div className="row" style={{ marginTop: 12 }}>
          <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Previous</button>
          <span className="muted">{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
          <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next →</button>
        </div>
      )}
    </>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense fallback={<div className="empty">Loading…</div>}>
      <DocumentsInner />
    </Suspense>
  );
}
