// Typed client for the DocIntel API (via the same-origin /api/backend proxy).

export const API = "/api/backend";

export type DocStatus = "queued" | "processing" | "completed" | "needs_review" | "failed";
export const TERMINAL: DocStatus[] = ["completed", "needs_review", "failed"];

export interface Issue {
  id: string;
  invoice_id: string | null;
  code: string;
  severity: "error" | "warning";
  field: string | null;
  message: string;
  details: Record<string, unknown> | null;
}

export interface LineItem {
  id?: string;
  position?: number;
  description: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
}

export interface Invoice {
  id: string;
  document_id: string;
  segment_index: number;
  page_start: number | null;
  page_end: number | null;
  source_ref: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  supplier_name: string | null;
  customer_name: string | null;
  subtotal: string | null;
  tax: string | null;
  total: string | null;
  currency: string | null;
  field_confidence: Record<string, number>;
  evidence: Record<string, string>;
  extraction_method: string;
  extraction_warnings: string[];
  needs_review: boolean;
  review_status: string;
  is_corrected: boolean;
  line_items: LineItem[];
  issues: Issue[];
}

export interface DocumentStatusInfo {
  id: string;
  status: DocStatus;
  stage: string | null;
  progress: number;
  attempts: number;
  error_code: string | null;
  error_message: string | null;
  invoice_count: number;
  page_count: number | null;
  updated_at: string;
}

export interface DocumentInfo extends DocumentStatusInfo {
  original_filename: string;
  file_type: string;
  size_bytes: number;
  sha256: string;
  ocr_page_count: number | null;
  warnings: string[] | null;
  duplicate_of_id: string | null;
  processing_ms: number | null;
  created_at: string;
  completed_at: string | null;
  needs_review_count: number;
  issue_counts: Record<string, number>;
}

export interface DocumentDetail extends DocumentInfo {
  invoices: Invoice[];
  document_issues: Issue[];
}

export interface Paged<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
}

export interface PageText {
  page_number: number;
  sheet_name: string | null;
  method: string;
  ocr_confidence: number | null;
  char_count: number;
  text: string;
}

export interface HistoryEvent {
  id: string;
  attempt: number;
  stage: string;
  status: string;
  message: string | null;
  duration_ms: number | null;
  created_at: string;
}

export interface CorrectionEntry {
  id: string;
  invoice_number: string | null;
  field: string;
  old_value: string | null;
  new_value: string | null;
  corrected_by: string | null;
  reason: string | null;
  created_at: string;
}

export interface SearchResult {
  document_id: string;
  filename: string;
  file_type: string;
  status: DocStatus;
  score: number;
  match: string;
  page_number: number;
  snippet: string | null;
  invoice_count: number;
  invoices: Array<Pick<Invoice, "id" | "invoice_number" | "supplier_name" | "customer_name" | "invoice_date" | "total" | "currency" | "needs_review">>;
}

export interface ReconciliationRow {
  status: "matched" | "mismatch" | "missing_in_target" | "missing_in_source";
  match_method?: string;
  source: { invoice_number: string | null; supplier_name: string | null; total: string | null; currency: string | null; invoice_date: string | null } | null;
  target: { invoice_number: string | null; supplier_name: string | null; total: string | null; currency: string | null; invoice_date: string | null } | null;
  differences: Array<{ field: string; source: unknown; target: unknown }>;
}

export interface Reconciliation {
  id: string;
  source_document_id: string;
  target_document_id: string;
  kind: string;
  summary: Record<string, number | null | string[]>;
  results: ReconciliationRow[];
  created_at: string;
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

async function parse<T>(res: Response): Promise<T> {
  if (res.ok) {
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }
  let message = `${res.status} ${res.statusText}`;
  let code: string | undefined;
  try {
    const body = await res.json();
    if (body?.error) {
      code = body.error.code;
      message = typeof body.error.message === "string" ? body.error.message : JSON.stringify(body.error.message);
      if (Array.isArray(body.error.details) && body.error.details.length) {
        message += ": " + body.error.details.map((d: { msg: string; loc: string[] }) => `${d.loc.slice(-1)[0]} ${d.msg}`).join("; ");
      }
    }
  } catch {
    /* non-JSON error */
  }
  throw new ApiError(res.status, message, code);
}

export async function apiGet<T>(path: string, params?: Record<string, string | number | boolean | undefined | null>): Promise<T> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  }
  const res = await fetch(`${API}${path}${qs.size ? `?${qs}` : ""}`, { cache: "no-store" });
  return parse<T>(res);
}

export async function apiSend<T>(method: "POST" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return parse<T>(res);
}

export interface UploadResult {
  accepted: Array<{ id: string; filename: string; status: DocStatus; file_type: string | null; warning: string | null; duplicate_of_id: string | null }>;
  rejected: Array<{ filename: string; code: string; message: string }>;
}

/** Upload one file with progress reporting (XHR is still the only way to observe upload progress). */
export function uploadFile(file: File, onProgress: (fraction: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const form = new FormData();
    form.append("files", file, file.name);
    xhr.open("POST", `${API}/documents`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      try {
        const body = JSON.parse(xhr.responseText);
        if (xhr.status === 202 || xhr.status === 400) resolve(body as UploadResult);
        else reject(new ApiError(xhr.status, body?.error?.message ?? xhr.statusText));
      } catch {
        reject(new ApiError(xhr.status, xhr.statusText || "Upload failed"));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Network error during upload"));
    xhr.send(form);
  });
}
