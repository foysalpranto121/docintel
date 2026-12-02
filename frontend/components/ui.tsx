"use client";

import { useEffect, useRef } from "react";
import type { Issue } from "@/lib/api";
import { confidenceLevel, STATUS_LABEL } from "@/lib/format";
import Icon from "@/components/Icon";

export function StatusBadge({ status }: { status: string }) {
  return <span className={`status s-${status}`}>{STATUS_LABEL[status] ?? status}</span>;
}

const SHEETS = ["xlsx", "xls", "csv"];
const IMAGES = ["png", "jpg", "tiff"];
export function FileType({ type }: { type: string }) {
  const cls = SHEETS.includes(type) ? "ft-sheet" : IMAGES.includes(type) ? "ft-img" : "ft-pdf";
  return <span className={`ftype ${cls}`}>{type}</span>;
}

export function ProgressBar({ value, status }: { value: number; status?: string }) {
  const cls = status === "failed" ? " failed" : status === "completed" || status === "needs_review" ? " done" : "";
  return (
    <div className={`progress${cls}`} role="progressbar" aria-valuenow={value} aria-valuemin={0} aria-valuemax={100} aria-label="Processing progress">
      <span style={{ width: `${Math.max(value > 0 ? 3 : 0, Math.min(100, value))}%` }} />
    </div>
  );
}

export function Confidence({ value }: { value?: number | null }) {
  const level = confidenceLevel(value);
  const text = value === undefined || value === null ? "no score" : `${Math.round(value * 100)}%`;
  return <span className={`conf conf-${level}`} title="Extraction confidence">{text}</span>;
}

export function IssueList({ issues, empty = "Validation passed: no issues found." }: { issues: Issue[]; empty?: string }) {
  if (!issues.length) {
    return <div className="alert ok"><Icon name="check" />{empty}</div>;
  }
  const sorted = [...issues].sort((a, b) => (a.severity === b.severity ? 0 : a.severity === "error" ? -1 : 1));
  return (
    <div className="issue-list">
      {sorted.map((i) => (
        <div key={i.id} className={`alert ${i.severity === "error" ? "error" : "warn"}`} role={i.severity === "error" ? "alert" : undefined}>
          <Icon name="alert" />
          <div>
            <div className="code">{i.code}{i.field ? `, ${i.field}` : ""}</div>
            <div>{i.message}</div>
          </div>
        </div>
      ))}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return <div className="empty"><strong>{title}</strong>{children}</div>;
}

export function Skeleton({ h = 16, w = "100%" }: { h?: number; w?: number | string }) {
  return <div className="skeleton" style={{ height: h, width: w }} aria-hidden="true" />;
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
  return error ? <div className="alert error" role="alert"><Icon name="alert" />{error}</div> : null;
}
