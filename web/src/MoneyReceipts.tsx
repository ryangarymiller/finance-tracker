import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  KINDS, SOURCE_LABEL, type Draft, type Receipt, type ReceiptKind, type ReceiptLine, type ReceiptPayload, type ReceiptSource,
  deleteReceipt, fileBody, gmailStatus, loadReceipt, loadReceipts, parseNum, readReceipt, saveReceipt, updateReceipt,
} from "./receiptData";
import { errText, fmtMoney, monthOf, shiftMonth, todayStr } from "./moneyData";
import { clockHHMM, dayLabel } from "./localDay";
import EntityLink from "./EntityLink";
import { to } from "./links";

/** Receipts: the list (#/receipts), a new one (#/receipts/new) and one receipt (#/receipt/<id>). */
export default function MoneyReceipts(props: { id?: number; isNew?: boolean }) {
  if (props.isNew) return <NewReceipt />;
  return props.id != null ? <ReceiptDetail id={props.id} /> : <ReceiptList />;
}

function ReceiptList() {
  const [month, setMonth] = useState(monthOf(todayStr()));
  const [rows, setRows] = useState<Receipt[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [gmail, setGmail] = useState<{ connected: boolean; lastScan: string | null } | null>(null);
  useEffect(() => { gmailStatus().then(setGmail, () => setGmail(null)); }, []);
  useEffect(() => {
    setRows(null);
    loadReceipts(month ? `${month}-01` : undefined, month ? `${shiftMonth(month, 1)}-01` : undefined)
      .then(setRows, (e) => { setErr(errText(e)); setRows([]); });
  }, [month]);
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <button className="btn-ghost !px-3" aria-label="Previous month" disabled={!month} onClick={() => setMonth(shiftMonth(month, -1))}>‹</button>
        <input type="month" aria-label="Month" className="field" value={month} onChange={(e) => setMonth(e.target.value)} />
        <button className="btn-ghost !px-3" aria-label="Next month" disabled={!month} onClick={() => setMonth(shiftMonth(month, 1))}>›</button>
        <button className="btn-ghost !px-3 whitespace-nowrap" onClick={() => setMonth(month ? "" : monthOf(todayStr()))}>{month ? "All time" : "This month"}</button>
        <a className="btn-primary ml-auto whitespace-nowrap" href="#/receipts/new">Add receipt</a>
      </div>
      {gmail?.connected && (
        <p className="text-xs text-muted">Gmail scanning: connected{gmail.lastScan ? `, last run ${new Date(gmail.lastScan).toLocaleString()}` : ", no scan yet"}.</p>
      )}
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {!rows && <p className="text-sm text-muted">Loading…</p>}
      {rows && rows.length === 0 && <p className="py-6 text-center text-sm text-muted">No receipts{month ? " this month" : ""}. Photograph one, paste an emailed one, or type it in.</p>}
      {rows && rows.length > 0 && (
        <ul className="divide-y divide-line rounded-2xl border border-line bg-card">
          {rows.map((r) => (
            <li key={r.id}>
              <a href={`#/receipt/${r.id}`} className="flex items-center gap-3 p-3 text-sm hover:bg-paper">
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{r.store}{r.kind === "subscription" && <span className="ml-2 rounded bg-paper px-1.5 text-xs text-muted">subscription</span>}</span>
                  <span className="block truncate text-xs text-muted">{dayLabel(r.day)} · {SOURCE_LABEL[r.source]}{r.item_count != null ? ` · ${r.item_count} items` : ""}{r.txn_id ? " · matched to a bank charge" : ""}</span>
                </span>
                <span className="shrink-0 tabular-nums">{fmtMoney(r.total, r.currency)}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- new --
function NewReceipt() {
  const [draft, setDraft] = useState<(FormState & { warning?: string }) | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function go(f: () => Promise<Draft>) {
    setBusy(true); setErr(null);
    try { const d = await f(); setDraft({ ...fromDraft(d), warning: d.warning }); } catch (e) { setErr(errText(e)); }
    setBusy(false);
  }
  const pick = (f: File | undefined) => { if (f) void go(async () => readReceipt(await fileBody(f))); };

  if (draft) {
    return (
      <div className="space-y-3">
        <p className="text-sm"><a className="text-accent" href="#/receipts">← Receipts</a></p>
        <p className="rounded-xl bg-accent-soft p-3 text-sm">Check this against the receipt, fix anything that is off, then Save. Nothing is saved yet.</p>
        {draft.warning && <p role="status" className="text-sm text-danger">{draft.warning}</p>}
        <ReceiptForm initial={draft} />
      </div>
    );
  }
  return (
    <div className="space-y-4">
      <p className="text-sm"><a className="text-accent" href="#/receipts">← Receipts</a></p>
      <section className="rounded-2xl border border-line bg-card p-4">
        <h2 className="font-semibold">Read a receipt</h2>
        <p className="mb-3 text-sm text-muted">The photo or text is sent to Claude to be read. It is not stored; you review the result before anything is saved.</p>
        <div className="flex flex-wrap gap-2">
          <label className={`btn-primary cursor-pointer ${busy ? "opacity-50" : ""}`}>Take a photo
            <input type="file" accept="image/*" capture="environment" className="sr-only" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; pick(f); }} />
          </label>
          <label className={`btn-ghost cursor-pointer ${busy ? "opacity-50" : ""}`}>Upload photo or PDF
            <input type="file" accept="image/*,application/pdf" className="sr-only" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; pick(f); }} />
          </label>
        </div>
        <label className="label mt-4" htmlFor="rc-text">Or paste the text of an emailed receipt</label>
        <textarea id="rc-text" className="field min-h-28" value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn-ghost mt-2" disabled={busy || !text.trim()} onClick={() => void go(() => readReceipt({ text }))}>Read text</button>
        {busy && <p className="mt-3 text-sm text-muted">Reading…</p>}
        {err && <p role="alert" className="mt-3 text-sm text-danger">{err}</p>}
      </section>
      <section className="rounded-2xl border border-line bg-card p-4">
        <h2 className="font-semibold">No AI needed</h2>
        <p className="mb-2 text-sm text-muted">Type a receipt in yourself.</p>
        <button className="btn-ghost" onClick={() => setDraft(blankForm())}>Enter by hand</button>
      </section>
    </div>
  );
}

// -------------------------------------------------------------- detail --
function ReceiptDetail({ id }: { id: number }) {
  const [data, setData] = useState<{ receipt: Receipt; lines: ReceiptLine[] } | null>(null);
  const [missing, setMissing] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    loadReceipt(id).then((r) => (r ? setData(r) : setMissing(true)), (e) => setErr(errText(e)));
  }, [id]);
  if (missing) return <p className="text-sm text-muted">That receipt isn't there. <a className="text-accent" href="#/receipts">All receipts</a></p>;
  if (!data) return err ? <p role="alert" className="text-sm text-danger">{err}</p> : <p className="text-sm text-muted">Loading…</p>;
  const r = data.receipt;
  return (
    <div className="space-y-3">
      <p className="text-sm"><a className="text-accent" href="#/receipts">← Receipts</a></p>
      <p className="text-xs text-muted">
        {SOURCE_LABEL[r.source]}{r.source === "email" ? " (read from an email: check it against the original)" : r.source === "photo" ? " (read from a photo)" : ""}
        {r.txn_id != null ? <> · <EntityLink to={to.txn(r.txn_id)}>matched bank charge</EntityLink></> : " · bank charge not matched yet (it is retried after each sync)"}
      </p>
      <ReceiptForm initial={fromReceipt(r, data.lines)} id={id} />
    </div>
  );
}

// ---------------------------------------------------------------- form --
type LineState = { name: string; qty: string; price: string; extra: { display_name?: string | null; department?: string | null; unit?: string | null; unit_price?: number | null; taxable?: boolean } };
type FormState = {
  store: string; day: string; at: string; kind: ReceiptKind | ""; currency: string; subtotal: string; tax: string; tip: string;
  total: string; payment: string; notes: string; source: ReceiptSource; lines: LineState[];
};
const s = (n: number | null | undefined) => (n == null ? "" : String(n));
const blankForm = (): FormState => ({ store: "", day: todayStr(), at: "", kind: "", currency: "USD", subtotal: "", tax: "", tip: "", total: "", payment: "", notes: "", source: "manual", lines: [] });
const fromDraft = (d: Draft): FormState => ({
  store: d.store, day: d.day, at: d.at ?? "", kind: d.kind ?? "", currency: d.currency ?? "USD", subtotal: s(d.subtotal), tax: s(d.tax), tip: s(d.tip),
  total: s(d.total), payment: d.payment ?? "", notes: d.notes ?? "", source: d.source ?? "photo",
  lines: d.lines.map((l) => ({ name: l.name, qty: s(l.qty ?? 1), price: s(l.price),
    extra: { display_name: l.display_name, department: l.department, unit: l.unit, unit_price: l.unit_price, taxable: l.taxable } })),
});
const fromReceipt = (r: Receipt, lines: ReceiptLine[]): FormState => ({
  store: r.store, day: r.day, at: clockHHMM(r.ts), kind: r.kind ?? "", currency: r.currency, subtotal: s(r.subtotal), tax: s(r.tax), tip: s(r.tip),
  total: s(r.total), payment: r.payment ?? "", notes: r.notes ?? "", source: r.source,
  lines: lines.map((l) => ({ name: l.name, qty: s(l.qty), price: s(l.price),
    extra: { display_name: l.display_name, department: l.department, unit: l.unit, unit_price: l.unit_price, taxable: l.taxable } })),
});

function toPayload(f: FormState): ReceiptPayload {
  const n = (label: string, v: string) => { const x = parseNum(v); if (x === undefined) throw new Error(`${label} must be a number.`); return x; };
  return {
    store: f.store.trim(), day: f.day, at: f.at || null, total: n("Total", f.total), subtotal: n("Subtotal", f.subtotal), tax: n("Tax", f.tax), tip: n("Tip", f.tip),
    currency: f.currency.trim().toUpperCase() || "USD", kind: f.kind || null, source: f.source, payment: f.payment.trim() || null, notes: f.notes.trim() || null,
    lines: f.lines.filter((l) => l.name.trim() || l.price.trim()).map((l, i) => ({
      name: l.name.trim(), qty: n(`Line ${i + 1} quantity`, l.qty) ?? 1, price: n(`Line ${i + 1} price`, l.price),
      display_name: l.extra.display_name, department: l.extra.department, unit: l.extra.unit, unit_price: l.extra.unit_price, taxable: l.extra.taxable,
    })),
  };
}

function ReceiptForm(props: { initial: FormState; id?: number }) {
  const [f, setF] = useState<FormState>(props.initial);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setF((x) => ({ ...x, [k]: v }));
  const setLine = (i: number, patch: Partial<LineState>) => setF((x) => ({ ...x, lines: x.lines.map((l, j) => (j === i ? { ...l, ...patch } : l)) }));
  const sum = useMemo(() => f.lines.reduce((t, l) => t + (parseNum(l.price) ?? 0), 0), [f.lines]);
  const subtotal = parseNum(f.subtotal);
  const off = f.lines.length > 0 && subtotal != null && Math.abs(sum - subtotal) > 0.011;

  const submit = useCallback(async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null); setNote(null);
    try {
      const p = toPayload(f);
      if (!p.store) throw new Error("Store is required.");
      if (p.total == null) throw new Error("Total is required.");
      const r = props.id != null ? await updateReceipt(props.id, p) : await saveReceipt(p);
      if (props.id == null) { window.location.hash = `#/receipt/${r.receipt_id}`; return; }
      setNote(`Saved${r.warning ? `. Heads up: ${r.warning}` : ""}${r.txn_id ? " · matched to a bank charge" : ""}.`);
    } catch (x) { setErr(errText(x)); }
    setBusy(false);
  }, [f, props.id]);

  async function remove() {
    if (props.id == null || !confirm("Delete this receipt and its lines? The bank transaction stays.")) return;
    try { await deleteReceipt(props.id); window.location.hash = "#/receipts"; } catch (x) { setErr(errText(x)); }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <section className="grid grid-cols-2 gap-3 rounded-2xl border border-line bg-card p-4">
        <div className="col-span-2"><label className="label" htmlFor="rc-store">Store</label>
          <input id="rc-store" className="field" value={f.store} onChange={(e) => set("store", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-day">Date</label>
          <input id="rc-day" type="date" className="field" value={f.day} onChange={(e) => set("day", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-at">Time (optional)</label>
          <input id="rc-at" type="time" className="field" value={f.at} onChange={(e) => set("at", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-sub">Subtotal</label>
          <input id="rc-sub" className="field" inputMode="decimal" value={f.subtotal} onChange={(e) => set("subtotal", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-tax">Tax</label>
          <input id="rc-tax" className="field" inputMode="decimal" value={f.tax} onChange={(e) => set("tax", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-tip">Tip</label>
          <input id="rc-tip" className="field" inputMode="decimal" value={f.tip} onChange={(e) => set("tip", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-total">Total</label>
          <input id="rc-total" className="field" inputMode="decimal" value={f.total} onChange={(e) => set("total", e.target.value)} /></div>
        <div><label className="label" htmlFor="rc-kind">Kind</label>
          <select id="rc-kind" className="field" value={f.kind} onChange={(e) => set("kind", e.target.value as ReceiptKind | "")}>
            <option value="">—</option>{KINDS.map((k) => <option key={k} value={k}>{k}</option>)}</select></div>
        <div><label className="label" htmlFor="rc-cur">Currency</label>
          <input id="rc-cur" className="field" maxLength={3} value={f.currency} onChange={(e) => set("currency", e.target.value)} /></div>
        <div className="col-span-2"><label className="label" htmlFor="rc-pay">Paid with (never card numbers)</label>
          <input id="rc-pay" className="field" placeholder="Visa contactless" value={f.payment} onChange={(e) => set("payment", e.target.value)} /></div>
        <div className="col-span-2"><label className="label" htmlFor="rc-notes">Notes</label>
          <input id="rc-notes" className="field" value={f.notes} onChange={(e) => set("notes", e.target.value)} /></div>
      </section>

      <section className="rounded-2xl border border-line bg-card p-4">
        <div className="mb-2 flex items-baseline justify-between">
          <h2 className="font-semibold">Lines</h2>
          <span className={`text-xs tabular-nums ${off ? "text-danger" : "text-muted"}`}>
            {f.lines.length} lines · {fmtMoney(Math.round(sum * 100) / 100, f.currency || "USD")}{subtotal != null ? ` of ${fmtMoney(subtotal, f.currency || "USD")} subtotal` : ""}
          </span>
        </div>
        {off && <p role="alert" className="mb-2 text-sm text-danger">The lines don't add up to the subtotal. Check each one.</p>}
        <ul className="space-y-2">
          {f.lines.map((l, i) => (
            <li key={i} className="flex flex-wrap items-center gap-2">
              <input className="field !w-auto min-w-[10rem] flex-1" aria-label={`Line ${i + 1} name`} placeholder="Item" value={l.name} onChange={(e) => setLine(i, { name: e.target.value })} />
              <input className="field !w-16 tabular-nums" aria-label={`Line ${i + 1} quantity`} inputMode="decimal" value={l.qty} onChange={(e) => setLine(i, { qty: e.target.value })} />
              <input className="field !w-24 tabular-nums" aria-label={`Line ${i + 1} price`} inputMode="decimal" placeholder="Price" value={l.price} onChange={(e) => setLine(i, { price: e.target.value })} />
              <button type="button" className="text-xs text-danger" aria-label={`Delete line ${i + 1}`} onClick={() => setF((x) => ({ ...x, lines: x.lines.filter((_, j) => j !== i) }))}>Delete</button>
            </li>
          ))}
        </ul>
        <button type="button" className="btn-ghost mt-3 text-sm" onClick={() => setF((x) => ({ ...x, lines: [...x.lines, { name: "", qty: "1", price: "", extra: {} }] }))}>Add line</button>
      </section>

      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {note && <p role="status" className="text-sm text-accent">{note}</p>}
      <div className="flex items-center gap-3">
        <button className="btn-primary" disabled={busy}>{busy ? "Saving…" : props.id != null ? "Save changes" : "Save receipt"}</button>
        {props.id != null && <button type="button" className="ml-auto text-xs text-danger" onClick={() => void remove()}>Delete receipt</button>}
      </div>
    </form>
  );
}
