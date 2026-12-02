"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { API, apiGet, apiSend, TERMINAL, type DocumentInfo, type Paged } from "@/lib/api";
import { formatBytes, formatDate, formatMs } from "@/lib/format";
import Icon from "@/components/Icon";
import { EmptyState, ErrorBox, FileType, ProgressBar, Skeleton, StatusBadge, useInterval } from "@/components/ui";

const PAGE = 25;
const FILTERS: Array<{ value: string; label: string }> = [
  { value: "", label: "All" },
  { value: "processing,queued", label: "In progress" },
  { value: "needs_review", label: "Needs review" },
  { value: "failed", label: "Failed" },
  { value: "completed", label: "Completed" },
];

function DocumentsInner() {
  const router = useRouter();
  const params = useSearchParams();
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [type, setType] = useState(params.get("file_type") ?? "");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<Paged<DocumentInfo> | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => setStatus(params.get("status") ?? ""), [params]);

  const load = useCallback(async () => {
    try {
      const [docs, summary] = await Promise.all([
        apiGet<Paged<DocumentInfo>>("/documents", { status, file_type: type, q, limit: PAGE, offset }),
        apiGet<{ by_status: Record<string, number> }>("/jobs/summary"),
      ]);
      setData(docs);
      setCounts(summary.by_status);
      setError(null);
    } catch (e) {
      setError(`Couldn't load documents: ${(e as Error).message}`);
    }
  }, [status, type, q, offset]);

  useEffect(() => {
    void load();
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    if (type) qs.set("file_type", type);
    if (q) qs.set("q", q);
    router.replace(`/documents${qs.size ? `?${qs}` : ""}`, { scroll: false });
  }, [load]); // eslint-disable-line react-hooks/exhaustive-deps

  const active = data?.items.some((d) => !TERMINAL.includes(d.status)) ?? false;
  useInterval(load, active ? 2000 : 10000);

  const countFor = (v: string) => (v === "" ? Object.values(counts).reduce((a, b) => a + b, 0) : v.split(",").reduce((a, s) => a + (counts[s] ?? 0), 0));
  const inProgress = countFor("processing,queued");

  const retryFailed = async () => {
    try {
      const r = await apiSend<{ requeued: number }>("POST", "/jobs/reprocess-failed");
      setNotice(r.requeued
        ? `Re-queued ${r.requeued} failed ${r.requeued === 1 ? "job" : "jobs"}.`
        : "No failed jobs to retry. Corrupted, encrypted and unsupported files are skipped because they would fail again.");
      void load();
    } catch (e) {
      setError(`Couldn't retry failed jobs: ${(e as Error).message}`);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{status === "needs_review" ? "Review queue" : "Documents"}</h1>
          <p>
            {status === "needs_review"
              ? "Documents with at least one invoice that failed validation or has low-confidence fields."
              : `${countFor("")} documents${inProgress ? `, ${inProgress} in progress` : ""}. The list refreshes automatically.`}
          </p>
        </div>
        <button onClick={retryFailed}><Icon name="retry" size={16} />Retry failed jobs</button>
        <a className="btn" href={`${API}/invoices/export.csv`}><Icon name="export" size={16} />Export invoices (CSV)</a>
      </div>
      <ErrorBox error={error} />
      {notice && <div className="alert info" role="status">{notice}</div>}

      <div className="row" style={{ gap: 10 }}>
        <label className="search-box" style={{ flex: "1 1 240px", maxWidth: 320, height: 38 }}>
          <Icon name="search" size={16} />
          <span className="sr-only">Filter by file name</span>
          <input placeholder="Filter by file name" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        </label>
        <div className="chips" role="group" aria-label="Status">
          {FILTERS.map((f) => (
            <button key={f.label} className={`chip-btn${status === f.value ? " on" : ""}`} aria-pressed={status === f.value}
              onClick={() => { setStatus(f.value); setOffset(0); }}>
              {f.label} <span className="mono">{countFor(f.value)}</span>
            </button>
          ))}
        </div>
        <span className="spacer" />
        <label className="row" style={{ gap: 6, fontSize: 13, color: "var(--ink-2)" }}>
          File type
          <select value={type} onChange={(e) => { setType(e.target.value); setOffset(0); }}>
            <option value="">All types</option>
            <option value="pdf">PDF</option>
            <option value="png,jpg,tiff">Images</option>
            <option value="xlsx,xls,csv">Spreadsheets</option>
          </select>
        </label>
      </div>

      <section className="panel">
        {data === null ? <div className="panel-pad stack"><Skeleton /><Skeleton /><Skeleton /><Skeleton /></div> : data.items.length === 0 ? (
          <EmptyState title={status || q || type ? "No documents match these filters" : "No documents yet"}>
            {status || q || type
              ? <button onClick={() => { setStatus(""); setQ(""); setType(""); }}>Clear filters</button>
              : <Link href="/upload" className="btn btn-primary">Upload documents</Link>}
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table style={{ minWidth: 900 }}>
              <thead>
                <tr><th>Document</th><th>Status</th><th style={{ width: 180 }}>Progress</th><th className="num">Pages</th><th className="num">Invoices</th><th className="num">To review</th><th className="num">Errors</th><th className="num">Time</th></tr>
              </thead>
              <tbody>
                {data.items.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
                        <FileType type={d.file_type} />
                        <div style={{ minWidth: 0 }}>
                          <Link href={`/documents/${d.id}`} className="cell-title">{d.original_filename}</Link>
                          <div className="cell-sub">
                            {formatBytes(d.size_bytes)}, uploaded {formatDate(d.created_at)}
                            {d.error_code && <span className="code" style={{ color: "var(--err)", display: "block" }}>{d.error_code}</span>}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td><StatusBadge status={d.status} /></td>
                    <td>
                      <ProgressBar value={d.progress} status={d.status} />
                      <div className="cell-sub" style={{ marginTop: 4 }}>{d.status === "failed" ? `Failed during ${(d.stage ?? "").replace("failed_at_", "")}` : d.stage === "done" ? "Done" : d.stage ?? "Waiting for a worker"}</div>
                    </td>
                    <td className="num">{d.page_count?.toLocaleString() ?? "—"}{d.ocr_page_count ? <div className="cell-sub">{d.ocr_page_count} OCR</div> : null}</td>
                    <td className="num">{d.invoice_count}</td>
                    <td className="num" style={{ color: d.needs_review_count ? "var(--warn)" : undefined }}>{d.needs_review_count}</td>
                    <td className="num" style={{ color: d.issue_counts.error ? "var(--err)" : undefined }}>{d.issue_counts.error ?? 0}</td>
                    <td className="num">{formatMs(d.processing_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {data && data.total > PAGE && (
        <div className="row">
          <span className="muted">Showing {offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
          <span className="spacer" />
          <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
          <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button>
        </div>
      )}
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense fallback={<div className="page"><Skeleton h={28} w={200} /></div>}>
      <DocumentsInner />
    </Suspense>
  );
}
