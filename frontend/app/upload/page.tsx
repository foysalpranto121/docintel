"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";
import { apiGet, TERMINAL, uploadFile, type DocumentStatusInfo } from "@/lib/api";
import { ALLOWED_EXTENSIONS, formatBytes, validateFile } from "@/lib/format";
import Icon from "@/components/Icon";
import { ProgressBar, StatusBadge, useInterval } from "@/components/ui";

type Item = {
  key: string;
  file: File;
  clientError: string | null;
  upload: number;
  phase: "pending" | "uploading" | "uploaded" | "rejected" | "error";
  message?: string;
  docId?: string;
  doc?: DocumentStatusInfo;
};

const CONCURRENCY = 3;

export default function UploadPage() {
  const [items, setItems] = useState<Item[]>([]);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const patch = (key: string, p: Partial<Item>) => setItems((prev) => prev.map((it) => (it.key === key ? { ...it, ...p } : it)));

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    const added: Item[] = Array.from(list).map((file, i) => ({
      key: `${Date.now()}-${i}-${file.name}`, file, clientError: validateFile(file), upload: 0, phase: "pending",
    }));
    setItems((prev) => [...prev, ...added]);
  };

  const start = async () => {
    setBusy(true);
    const queue = items.filter((i) => i.phase === "pending" && !i.clientError);
    const worker = async () => {
      for (let it = queue.shift(); it; it = queue.shift()) {
        const key = it.key;
        patch(key, { phase: "uploading" });
        try {
          const res = await uploadFile(it.file, (f) => patch(key, { upload: f }));
          if (res.accepted.length) {
            const a = res.accepted[0];
            patch(key, { phase: "uploaded", upload: 1, docId: a.id, message: a.warning ?? (a.duplicate_of_id ? "An identical file was uploaded before." : undefined) });
          } else {
            patch(key, { phase: "rejected", message: res.rejected[0]?.message ?? "The server rejected this file." });
          }
        } catch (e) {
          patch(key, { phase: "error", message: `Upload failed: ${(e as Error).message}. Check your connection and try again.` });
        }
      }
    };
    await Promise.all(Array.from({ length: CONCURRENCY }, worker));
    setBusy(false);
  };

  const pendingIds = items.filter((i) => i.docId && !(i.doc && TERMINAL.includes(i.doc.status))).map((i) => i.docId!);
  const poll = useCallback(async () => {
    if (!pendingIds.length) return;
    try {
      const statuses = await apiGet<DocumentStatusInfo[]>("/documents/status", { ids: pendingIds.join(",") });
      const byId = new Map(statuses.map((s) => [s.id, s]));
      setItems((prev) => prev.map((it) => (it.docId && byId.has(it.docId) ? { ...it, doc: byId.get(it.docId) } : it)));
    } catch {
      /* transient; the next tick retries */
    }
  }, [pendingIds.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps
  useInterval(poll, pendingIds.length ? 1500 : null);

  const ready = items.filter((i) => i.phase === "pending" && !i.clientError).length;
  const done = items.filter((i) => i.doc && TERMINAL.includes(i.doc.status)).length;
  const uploaded = items.filter((i) => i.docId).length;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Upload documents</h1>
          <p>Files are checked by content, stored, and processed in the background. You can leave this page; progress continues.</p>
        </div>
      </div>

      <div
        className={`dropzone${over ? " over" : ""}`}
        onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); addFiles(e.dataTransfer.files); }}
      >
        <div className="drop-icon"><Icon name="upload" size={22} /></div>
        <div style={{ flex: "1 1 280px" }}>
          <div style={{ fontWeight: 600 }}>Drop invoices, receipts, scans or spreadsheets here</div>
          <div className="muted" style={{ fontSize: 13 }}>PDF up to 3,000 pages, JPG, PNG, TIFF, XLSX, XLS and CSV, up to 200 MB per file.</div>
        </div>
        <button className="btn-primary" type="button" onClick={(e) => { e.stopPropagation(); input.current?.click(); }}>Choose files</button>
        <input ref={input} type="file" multiple hidden accept={ALLOWED_EXTENSIONS.join(",")} onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
      </div>

      {items.length > 0 && (
        <section className="panel">
          <div className="panel-head">
            <h2>{items.length} {items.length === 1 ? "file" : "files"}{uploaded ? `, ${done} of ${uploaded} processed` : ""}</h2>
            <button className="btn-sm" onClick={() => setItems((p) => p.filter((i) => i.phase !== "pending"))} disabled={busy || ready === 0}>Remove pending</button>
            <button className="btn-primary" onClick={start} disabled={busy || ready === 0}>
              {busy ? "Uploading" : `Upload and process ${ready} ${ready === 1 ? "file" : "files"}`}
            </button>
          </div>
          <div className="table-wrap">
            <table style={{ minWidth: 820 }}>
              <thead><tr><th>File</th><th className="num">Size</th><th style={{ width: 160 }}>Upload</th><th>Processing</th><th style={{ width: 170 }}>Progress</th><th /></tr></thead>
              <tbody>
                {items.map((it) => (
                  <tr key={it.key}>
                    <td>
                      <div className="cell-title">{it.file.name}</div>
                      {it.clientError && <div className="cell-sub" style={{ color: "var(--err)" }}>{it.clientError}, so it will be skipped</div>}
                      {it.message && <div className="cell-sub" style={{ color: it.phase === "rejected" || it.phase === "error" ? "var(--err)" : undefined }}>{it.message}</div>}
                    </td>
                    <td className="num">{formatBytes(it.file.size)}</td>
                    <td>
                      {it.phase === "pending" ? <span className="muted">{it.clientError ? "Skipped" : "Ready"}</span>
                        : it.phase === "rejected" || it.phase === "error" ? <span className="status s-failed">{it.phase === "rejected" ? "Rejected" : "Failed"}</span>
                          : <ProgressBar value={it.upload * 100} status={it.phase === "uploaded" ? "completed" : undefined} />}
                    </td>
                    <td>{it.doc ? <div className="row" style={{ gap: 6 }}><StatusBadge status={it.doc.status} /><span className="cell-sub">{it.doc.stage === "done" ? "" : it.doc.stage}</span></div> : it.docId ? <StatusBadge status="queued" /> : null}</td>
                    <td>
                      {it.doc && <ProgressBar value={it.doc.progress} status={it.doc.status} />}
                      {it.doc?.error_message && <div className="cell-sub" style={{ color: "var(--err)" }}>{it.doc.error_message}</div>}
                    </td>
                    <td>{it.docId && <Link href={`/documents/${it.docId}`}>Open</Link>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
