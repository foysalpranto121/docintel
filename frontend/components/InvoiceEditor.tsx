"use client";

import { useEffect, useMemo, useState } from "react";
import { apiSend, type Invoice, type LineItem } from "@/lib/api";
import { formatMoney } from "@/lib/format";
import Icon from "@/components/Icon";
import { Confidence, ErrorBox, IssueList } from "@/components/ui";

const FIELDS: Array<{ key: keyof Invoice & string; label: string; type?: string; money?: boolean }> = [
  { key: "invoice_number", label: "Invoice number" },
  { key: "invoice_date", label: "Invoice date", type: "date" },
  { key: "supplier_name", label: "Supplier" },
  { key: "customer_name", label: "Customer" },
  { key: "subtotal", label: "Subtotal", money: true },
  { key: "tax", label: "Tax", money: true },
  { key: "total", label: "Total", money: true },
  { key: "currency", label: "Currency (ISO code)" },
];

type Draft = Record<string, string>;
/** "1.0000" -> "1", "1276.4900" -> "1276.49" (quantities and unit prices are stored with 4 decimals). */
const trimNum = (v: string | null) => (v === null || v === "" || !/^-?\d+\.\d+$/.test(v) ? v : v.replace(/\.?0+$/, ""));
const normItems = (items: LineItem[]): LineItem[] =>
  items.map((li) => ({ ...li, quantity: trimNum(li.quantity), unit_price: trimNum(li.unit_price) }));
const toDraft = (inv: Invoice): Draft => Object.fromEntries(FIELDS.map((f) => [f.key, (inv[f.key] as string | null) ?? ""]));
const itemKey = (li: LineItem) => [li.description, li.quantity, li.unit_price, li.amount].join("|");

export default function InvoiceEditor({ invoice, onSaved }: { invoice: Invoice; onSaved: (inv: Invoice) => void }) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(invoice));
  const [items, setItems] = useState<LineItem[]>(() => normItems(invoice.line_items));
  const [reason, setReason] = useState("");
  const [focus, setFocus] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setDraft(toDraft(invoice));
    setItems(normItems(invoice.line_items));
    setError(null);
  }, [invoice]);

  const original = useMemo(() => toDraft(invoice), [invoice]);
  const dirty = FIELDS.filter((f) => (draft[f.key] ?? "") !== (original[f.key] ?? "")).map((f) => f.key);
  const itemsDirty = items.map(itemKey).join("\n") !== normItems(invoice.line_items).map(itemKey).join("\n");
  const changed = dirty.length > 0 || itemsDirty;
  const flagged = new Set(invoice.issues.filter((i) => i.severity === "error").map((i) => i.field));
  const itemsSum = items.reduce((s, li) => s + (Number(li.amount) || 0), 0);
  const subtotal = Number(draft.subtotal);
  const sumMatches = draft.subtotal !== "" && Math.abs(itemsSum - subtotal) <= 0.02 * Math.max(1, items.length);

  const save = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    const body: Record<string, unknown> = { reason: reason || undefined };
    for (const k of dirty) body[k] = draft[k] === "" ? null : draft[k];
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
      setNotice(updated.needs_review ? "Changes saved. Some issues still need attention." : "Changes saved. Validation passed.");
      onSaved(updated);
    } catch (e) {
      setError(`Changes not saved: ${(e as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const approve = async () => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await apiSend<Invoice>("POST", `/invoices/${invoice.id}/approve`, { note: reason || undefined }));
      setNotice("Invoice approved.");
    } catch (e) {
      setError(`Couldn't approve: ${(e as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const setItem = (i: number, k: keyof LineItem, v: string) => setItems((prev) => prev.map((li, j) => (j === i ? { ...li, [k]: v } : li)));
  const evidenceFor = (key: string) => invoice.evidence[key];

  return (
    <div className="stack">
      <div className="row" style={{ gap: 8 }}>
        <span className="muted" style={{ fontSize: 13 }}>
          Read by the {invoice.extraction_method} extractor{invoice.source_ref ? ` from ${invoice.source_ref}` : ""}.
        </span>
        <span className="spacer" />
        {invoice.is_corrected && <span className="status s-processing">Corrected</span>}
        {invoice.review_status === "approved" ? <span className="status s-completed">Approved</span>
          : invoice.needs_review ? <span className="status s-needs_review">Needs review</span>
            : <span className="status s-completed">Valid</span>}
      </div>

      <IssueList issues={invoice.issues} />

      <section className="panel panel-pad" aria-label="Invoice fields">
        <div className="fields">
          {FIELDS.map((f) => {
            const isFlagged = flagged.has(f.key);
            return (
              <div className={`field${isFlagged ? " flagged" : ""}`} key={f.key} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <label htmlFor={`f-${f.key}`} className="field-lbl">
                  <span>{f.label}{isFlagged ? ", fails validation" : ""}</span>
                  <Confidence value={invoice.field_confidence[f.key]} />
                </label>
                <input
                  id={`f-${f.key}`}
                  type={f.type ?? "text"}
                  value={draft[f.key] ?? ""}
                  placeholder="Not found in the document"
                  inputMode={f.money ? "decimal" : undefined}
                  className={`${f.money ? "money " : ""}${dirty.includes(f.key) ? "dirty" : ""}`}
                  onFocus={() => setFocus(f.key)}
                  onBlur={() => setFocus(null)}
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                />
                <div className="evidence" title={evidenceFor(f.key)}>
                  {focus === f.key || isFlagged
                    ? evidenceFor(f.key) ? <>Read from <span className="mono">{evidenceFor(f.key)}</span></> : "No source text recorded"
                    : ""}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="panel" aria-label="Line items">
        <div className="panel-head">
          <h2>Line items <Confidence value={invoice.field_confidence["line_items"]} /></h2>
          <span className="muted" style={{ fontSize: 13 }}>
            Sum <span className="mono">{formatMoney(String(itemsSum))}</span>
            {draft.subtotal !== "" && (sumMatches ? " matches the subtotal" : <span style={{ color: "var(--err)" }}> differs from the subtotal {formatMoney(draft.subtotal)}</span>)}
          </span>
          <button className="btn-sm" onClick={() => setItems([...items, { description: "", quantity: "", unit_price: "", amount: "" }])}><Icon name="plus" size={14} />Add line</button>
        </div>
        {items.length === 0 ? <p className="panel-pad muted">No line items were found. Add them here if the document has any.</p> : (
          <div className="table-wrap">
            <table className="items" style={{ minWidth: 520 }}>
              <thead><tr><th>Description</th><th style={{ width: 90 }} className="num">Qty</th><th style={{ width: 130 }} className="num">Unit price</th><th style={{ width: 140 }} className="num">Amount</th><th style={{ width: 44 }}><span className="sr-only">Remove</span></th></tr></thead>
              <tbody>
                {items.map((li, i) => (
                  <tr key={i}>
                    <td><input aria-label={`Line ${i + 1} description`} value={li.description ?? ""} onChange={(e) => setItem(i, "description", e.target.value)} /></td>
                    <td><input aria-label={`Line ${i + 1} quantity`} className="mono" style={{ textAlign: "right" }} value={li.quantity ?? ""} onChange={(e) => setItem(i, "quantity", e.target.value)} /></td>
                    <td><input aria-label={`Line ${i + 1} unit price`} className="mono" style={{ textAlign: "right" }} value={li.unit_price ?? ""} onChange={(e) => setItem(i, "unit_price", e.target.value)} /></td>
                    <td><input aria-label={`Line ${i + 1} amount`} className="mono" style={{ textAlign: "right" }} value={li.amount ?? ""} onChange={(e) => setItem(i, "amount", e.target.value)} /></td>
                    <td><button className="btn-sm btn-icon btn-ghost btn-danger" onClick={() => setItems(items.filter((_, j) => j !== i))} aria-label={`Remove line ${i + 1}`}><Icon name="x" size={16} /></button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {invoice.extraction_warnings.length > 0 && (
        <details className="panel panel-pad">
          <summary style={{ cursor: "pointer", fontWeight: 500 }}>{invoice.extraction_warnings.length} extraction {invoice.extraction_warnings.length === 1 ? "note" : "notes"}</summary>
          <ul style={{ margin: "8px 0 0", paddingLeft: 18 }} className="muted">{invoice.extraction_warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
        </details>
      )}

      <section className="panel panel-pad stack" style={{ gap: 10 }} aria-label="Save or approve">
        <ErrorBox error={error} />
        {notice && <div className="alert ok" role="status"><Icon name="check" />{notice}</div>}
        <div className="row" style={{ alignItems: "flex-end", gap: 10 }}>
          <label className="field" style={{ flex: "1 1 260px" }}>
            Reason, kept in the audit log
            <input placeholder="For example: supplier confirmed the total by email" value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button onClick={() => { setDraft(original); setItems(normItems(invoice.line_items)); }} disabled={saving || !changed}>Discard changes</button>
          <button onClick={approve} disabled={saving || changed || invoice.review_status === "approved"}>Approve as is</button>
          <button className="btn-primary" onClick={save} disabled={saving || !changed}>{saving ? "Saving" : "Save and re-validate"}</button>
        </div>
        <p className="muted" style={{ fontSize: 12.5 }}>Saving records who changed what and why, then runs every validation rule again, including duplicate checks.</p>
      </section>
    </div>
  );
}
