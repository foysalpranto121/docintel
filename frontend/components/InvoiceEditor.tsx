"use client";

import { useEffect, useMemo, useState } from "react";
import { apiSend, type Invoice, type LineItem } from "@/lib/api";
import { formatMoney } from "@/lib/format";
import { Confidence, ErrorBox, IssueList } from "@/components/ui";

const FIELDS: Array<{ key: keyof Invoice & string; label: string; type?: string }> = [
  { key: "invoice_number", label: "Invoice number" },
  { key: "invoice_date", label: "Invoice date", type: "date" },
  { key: "supplier_name", label: "Supplier" },
  { key: "customer_name", label: "Customer" },
  { key: "subtotal", label: "Subtotal" },
  { key: "tax", label: "Tax" },
  { key: "total", label: "Total" },
  { key: "currency", label: "Currency (ISO)" },
];

type Draft = Record<string, string>;
/** "1.0000" -> "1", "1276.4900" -> "1276.49" (DB stores 4 decimal places for qty / unit price). */
const trimNum = (v: string | null) => (v === null || v === "" || !/^-?\d+\.\d+$/.test(v) ? v : v.replace(/\.?0+$/, ""));
const normItems = (items: LineItem[]): LineItem[] =>
  items.map((li) => ({ ...li, quantity: trimNum(li.quantity), unit_price: trimNum(li.unit_price), amount: li.amount }));
const toDraft = (inv: Invoice): Draft => Object.fromEntries(FIELDS.map((f) => [f.key, (inv[f.key] as string | null) ?? ""]));
const itemKey = (li: LineItem) => [li.description, li.quantity, li.unit_price, li.amount].join("|");

export default function InvoiceEditor({ invoice, onSaved }: { invoice: Invoice; onSaved: (inv: Invoice) => void }) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(invoice));
  const [items, setItems] = useState<LineItem[]>(() => normItems(invoice.line_items));
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setDraft(toDraft(invoice));
    setItems(normItems(invoice.line_items));
    setError(null);
  }, [invoice]);

  const original = useMemo(() => toDraft(invoice), [invoice]);
  const dirtyFields = FIELDS.filter((f) => (draft[f.key] ?? "") !== (original[f.key] ?? "")).map((f) => f.key);
  const itemsDirty = items.map(itemKey).join("\n") !== normItems(invoice.line_items).map(itemKey).join("\n");
  const flagged = new Set(invoice.issues.filter((i) => i.severity === "error").map((i) => i.field));
  const itemsSum = items.reduce((s, li) => s + (Number(li.amount) || 0), 0);

  const save = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    const body: Record<string, unknown> = { reason: reason || undefined };
    for (const k of dirtyFields) body[k] = draft[k] === "" ? null : draft[k];
    if (itemsDirty) {
      body.line_items = items.map((li) => ({
        description: li.description || null,
        quantity: li.quantity === "" ? null : li.quantity,
        unit_price: li.unit_price === "" ? null : li.unit_price,
        amount: li.amount === "" ? null : li.amount,
      }));
    }
    try {
      const updated = await apiSend<Invoice>("PATCH", `/invoices/${invoice.id}`, body);
      setReason("");
      setNotice(updated.needs_review ? "Saved. Some issues still need attention." : "Saved. Validation passed.");
      onSaved(updated);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const approve = async () => {
    setSaving(true);
    try {
      onSaved(await apiSend<Invoice>("POST", `/invoices/${invoice.id}/approve`, { note: reason || undefined }));
      setNotice("Approved.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const setItem = (i: number, k: keyof LineItem, v: string) => setItems((prev) => prev.map((li, j) => (j === i ? { ...li, [k]: v } : li)));

  return (
    <div className="stack">
      <div className="card">
        <div className="row" style={{ marginBottom: 12 }}>
          <h2 style={{ margin: 0 }}>{invoice.invoice_number ?? "Invoice (no number found)"}</h2>
          <span className="chip">{invoice.extraction_method}</span>
          {invoice.source_ref && <span className="muted">{invoice.source_ref}</span>}
          <span className="spacer" />
          {invoice.is_corrected && <span className="badge s-processing">corrected</span>}
          {invoice.review_status === "approved" ? <span className="badge s-completed">approved</span> : invoice.needs_review ? <span className="badge s-needs_review">needs review</span> : <span className="badge s-completed">valid</span>}
        </div>
        <div className="fields">
          {FIELDS.map((f) => (
            <div className="f" key={f.key}>
              <div className="lbl">
                <span title={invoice.evidence[f.key] ? `Source: ${invoice.evidence[f.key]}` : undefined}>{f.label}{invoice.evidence[f.key] ? " ⓘ" : ""}</span>
                <Confidence value={invoice.field_confidence[f.key]} />
              </div>
              <input
                type={f.type ?? "text"}
                value={draft[f.key] ?? ""}
                placeholder="not found"
                className={`${dirtyFields.includes(f.key) ? "dirty" : ""} ${flagged.has(f.key) ? "flagged" : ""}`}
                onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                inputMode={["subtotal", "tax", "total"].includes(f.key) ? "decimal" : undefined}
              />
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="row" style={{ marginBottom: 8 }}>
          <h3 style={{ margin: 0 }}>Line items</h3>
          <Confidence value={invoice.field_confidence["line_items"]} />
          <span className="spacer" />
          <span className="muted">Sum {formatMoney(String(itemsSum), invoice.currency)} · Subtotal {formatMoney(draft.subtotal || null, invoice.currency)}</span>
          <button className="btn-sm" onClick={() => setItems([...items, { description: "", quantity: "", unit_price: "", amount: "" }])}>+ Row</button>
        </div>
        <table className="items-table">
          <thead><tr><th>#</th><th>Description</th><th style={{ width: 90 }}>Qty</th><th style={{ width: 120 }}>Unit price</th><th style={{ width: 130 }}>Amount</th><th /></tr></thead>
          <tbody>
            {items.map((li, i) => (
              <tr key={i}>
                <td className="muted">{i + 1}</td>
                <td><input value={li.description ?? ""} onChange={(e) => setItem(i, "description", e.target.value)} /></td>
                <td><input value={li.quantity ?? ""} onChange={(e) => setItem(i, "quantity", e.target.value)} /></td>
                <td><input value={li.unit_price ?? ""} onChange={(e) => setItem(i, "unit_price", e.target.value)} /></td>
                <td><input value={li.amount ?? ""} onChange={(e) => setItem(i, "amount", e.target.value)} /></td>
                <td><button className="btn-sm btn-danger" onClick={() => setItems(items.filter((_, j) => j !== i))} aria-label="Remove row">✕</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length === 0 && <div className="empty">No line items extracted.</div>}
      </div>

      <div className="card">
        <h3>Validation</h3>
        <IssueList issues={invoice.issues} />
        {invoice.extraction_warnings.length > 0 && (
          <details style={{ marginTop: 8 }}>
            <summary className="muted">{invoice.extraction_warnings.length} extraction note(s)</summary>
            <ul>{invoice.extraction_warnings.map((w, i) => <li key={i} className="muted">{w}</li>)}</ul>
          </details>
        )}
      </div>

      <div className="card">
        <ErrorBox error={error} />
        {notice && <div className="alert ok">{notice}</div>}
        <div className="row">
          <input placeholder="Reason / note for the audit log (optional)" value={reason} onChange={(e) => setReason(e.target.value)} style={{ flex: 1, minWidth: 220 }} />
          <button onClick={() => { setDraft(original); setItems(normItems(invoice.line_items)); }} disabled={saving || (!dirtyFields.length && !itemsDirty)}>Reset</button>
          <button className="btn-primary" onClick={save} disabled={saving || (!dirtyFields.length && !itemsDirty)}>Save corrections</button>
          <button onClick={approve} disabled={saving || invoice.review_status === "approved"}>Approve as reviewed</button>
        </div>
      </div>
    </div>
  );
}
