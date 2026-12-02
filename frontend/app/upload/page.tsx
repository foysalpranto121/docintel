"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";
import { apiGet, TERMINAL, uploadFile, type DocumentStatusInfo } from "@/lib/api";
import { ALLOWED_EXTENSIONS, formatBytes, validateFile } from "@/lib/format";
import { ProgressBar, StatusBadge, useInterval } from "@/components/ui";

type Item = {
  key: string;
  file: File;
  clientError: string | null;
  upload: number; // 0..1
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
      key: `${Date.now()}-${i}-${file.name}`,
      file,
      clientError: validateFile(file),
      upload: 0,
      phase: "pending",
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
            patch(key, { phase: "uploaded", upload: 1, docId: a.id, message: a.warning ?? (a.duplicate_of_id ? "Identical file uploaded before" : undefined) });
          } else {
            patch(key, { phase: "rejected", message: res.rejected[0]?.message ?? "Rejected" });
          }
        } catch (e) {
          patch(key, { phase: "error", message: (e as Error).message });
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
      /* transient; next tick retries */
    }
  }, [pendingIds.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps
  useInterval(poll, pendingIds.length ? 1500 : null);

  const readyCount = items.filter((i) => i.phase === "pending" && !i.clientError).length;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Upload documents</h1>
          <div className="muted">PDF (incl. scanned, 1,000+ pages), JPG, PNG, TIFF, XLSX, XLS, CSV · up to 200 MB each</div>
        </div>
      </div>

      <div
        className={`dropzone${over ? " over" : ""}`}
        onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); addFiles(e.dataTransfer.files); }}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
      >
        <strong>Drop files here or click to browse</strong>
        <span className="muted">Multiple files supported · {ALLOWED_EXTENSIONS.join(" ")}</span>
        <input ref={input} type="file" multiple hidden accept={ALLOWED_EXTENSIONS.join(",")} onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
      </div>

      {items.length > 0 && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="row" style={{ marginBottom: 10 }}>
            <h2 style={{ margin: 0 }}>{items.length} file(s)</h2>
            <span className="spacer" />
            <button onClick={() => setItems((p) => p.filter((i) => i.phase !== "pending"))} disabled={busy}>Clear pending</button>
            <button className="btn-primary" onClick={start} disabled={busy || readyCount === 0}>
              {busy ? "Uploading…" : `Upload & process ${readyCount}`}
            </button>
          </div>
          <table>
            <thead><tr><th>File</th><th className="num">Size</th><th style={{ width: 170 }}>Upload</th><th>Processing</th><th style={{ width: 170 }}>Progress</th><th /></tr></thead>
            <tbody>
              {items.map((it) => (
                <tr key={it.key}>
                  <td>{it.file.name}{it.message && <div className="muted" style={{ fontSize: 12 }}>{it.message}</div>}{it.clientError && <div style={{ color: "var(--err)", fontSize: 12 }}>{it.clientError}</div>}</td>
                  <td className="num">{formatBytes(it.file.size)}</td>
                  <td>{it.phase === "pending" ? <span className="muted">{it.clientError ? "skipped" : "waiting"}</span> : it.phase === "rejected" || it.phase === "error" ? <span className="badge s-failed">{it.phase}</span> : <ProgressBar value={it.upload * 100} />}</td>
                  <td>{it.doc ? <><StatusBadge status={it.doc.status} /> <span className="muted" style={{ fontSize: 12 }}>{it.doc.stage}</span></> : it.docId ? <StatusBadge status="queued" /> : null}</td>
                  <td>{it.doc ? <ProgressBar value={it.doc.progress} failed={it.doc.status === "failed"} /> : null}{it.doc?.error_message && <div style={{ color: "var(--err)", fontSize: 12 }}>{it.doc.error_message}</div>}</td>
                  <td>{it.docId && <Link href={`/documents/${it.docId}`}>Open →</Link>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
