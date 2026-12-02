"use client";

import { useEffect, useRef } from "react";
import type { Issue } from "@/lib/api";
import { confidenceLevel, STATUS_LABEL } from "@/lib/format";

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge s-${status}`}>{STATUS_LABEL[status] ?? status}</span>;
}

export function ProgressBar({ value, failed }: { value: number; failed?: boolean }) {
  return (
    <div className={`progress${failed ? " failed" : ""}`} role="progressbar" aria-valuenow={value} aria-valuemin={0} aria-valuemax={100}>
      <span style={{ width: `${Math.max(2, Math.min(100, value))}%` }} />
    </div>
  );
}

export function Confidence({ value }: { value?: number | null }) {
  const level = confidenceLevel(value);
  return (
    <span className={`conf conf-${level}`} title="Extraction confidence">
      {value === undefined || value === null ? "n/a" : `${Math.round(value * 100)}%`}
    </span>
  );
}

export function IssueList({ issues, empty = "No validation issues" }: { issues: Issue[]; empty?: string }) {
  if (!issues.length) return <div className="alert ok">{empty}</div>;
  const sorted = [...issues].sort((a, b) => (a.severity === b.severity ? 0 : a.severity === "error" ? -1 : 1));
  return (
    <div>
      {sorted.map((i) => (
        <div key={i.id} className={`issue ${i.severity}`}>
          <span className="code">{i.code}</span>
          <span>
            {i.field ? <span className="chip" style={{ marginRight: 6 }}>{i.field}</span> : null}
            {i.message}
          </span>
        </div>
      ))}
    </div>
  );
}

/** setInterval that always calls the latest callback; pauses while the tab is hidden. */
export function useInterval(callback: () => void, ms: number | null) {
  const saved = useRef(callback);
  useEffect(() => {
    saved.current = callback;
  }, [callback]);
  useEffect(() => {
    if (ms === null) return;
    const id = setInterval(() => {
      if (!document.hidden) saved.current();
    }, ms);
    return () => clearInterval(id);
  }, [ms]);
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? <div className="alert error">{error}</div> : null;
}
