import { useEffect, useState, type FormEvent } from "react";
import EntityLink from "./EntityLink";
import { to } from "./links";
import {
  type Account, type Cadence, type Recurring, type Suggestion, advance, deleteRecurring, errText,
  fetchTxns, fmtMoney, monthlyEquiv, saveRecurring, suggest, todayStr, addDays,
} from "./moneyData";

const CADENCES: Cadence[] = ["weekly", "monthly", "quarterly", "yearly"];
type Draft = { name: string; kind: string; amount: string; cadence: Cadence; next_due: string; account_id: string; autopay: boolean; category: string; active: boolean };
const blank = (): Draft => ({ name: "", kind: "subscription", amount: "", cadence: "monthly", next_due: "", account_id: "", autopay: false, category: "", active: true });

export default function MoneyBills(props: { accounts: Account[]; recurring: Recurring[]; onChange: () => void }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [draft, setDraft] = useState<Draft>(blank());
  const [err, setErr] = useState<string | null>(null);
  const [sugs, setSugs] = useState<Suggestion[]>([]);
  const today = todayStr();

  useEffect(() => {
    fetchTxns({ from: addDays(today, -430), negativeOnly: true })
      .then((t) => setSugs(suggest(t, props.recurring, today))).catch((e) => setErr(errText(e)));
  }, [props.recurring, today]);

  async function run(fn: () => Promise<void>) {
    setErr(null);
    try { await fn(); props.onChange(); } catch (e) { setErr(errText(e)); }
  }
  function edit(r: Recurring) {
    setEditing(r.id);
    setDraft({ name: r.name, kind: r.kind, amount: r.amount?.toString() ?? "", cadence: r.cadence, next_due: r.next_due ?? "", account_id: r.account_id?.toString() ?? "", autopay: r.autopay, category: r.category ?? "", active: r.active });
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    const amount = draft.amount.trim() ? Number(draft.amount.replace(/[$,]/g, "")) : null;
    if (!draft.name.trim()) return setErr("Name is required.");
    if (amount != null && (!Number.isFinite(amount) || amount < 0)) return setErr("Amount must be a positive number.");
    await run(async () => {
      await saveRecurring(editing === "new" ? null : (editing as number), {
        name: draft.name.trim(), kind: draft.kind as Recurring["kind"], amount, cadence: draft.cadence,
        next_due: draft.next_due || null, account_id: draft.account_id ? Number(draft.account_id) : null,
        autopay: draft.autopay, category: draft.category.trim() || null, active: draft.active,
      });
      setEditing(null);
    });
  }

  const active = props.recurring.filter((r) => r.active);
  const monthly = active.reduce((s, r) => s + (r.amount != null ? monthlyEquiv(r.amount, r.cadence) : 0), 0);
  const acctName = (id: number | null) => props.accounts.find((a) => a.id === id)?.name;
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft({ ...draft, [k]: v });

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <p className="text-sm text-muted">About <span className="font-semibold text-ink">{fmtMoney(monthly)}</span> / month across {active.length} active</p>
        <button className="btn-primary ml-auto" onClick={() => { setDraft(blank()); setEditing("new"); }}>Add</button>
      </div>
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}

      {editing != null && (
        <form onSubmit={submit} className="grid grid-cols-2 gap-3 rounded-2xl border border-line bg-card p-4">
          <div className="col-span-2"><label className="label" htmlFor="r-name">Name</label>
            <input id="r-name" className="field" value={draft.name} onChange={(e) => set("name", e.target.value)} autoFocus /></div>
          <div><label className="label" htmlFor="r-kind">Kind</label>
            <select id="r-kind" className="field" value={draft.kind} onChange={(e) => set("kind", e.target.value)}><option value="subscription">Subscription</option><option value="bill">Bill</option></select></div>
          <div><label className="label" htmlFor="r-amt">Amount</label>
            <input id="r-amt" className="field" inputMode="decimal" value={draft.amount} onChange={(e) => set("amount", e.target.value)} /></div>
          <div><label className="label" htmlFor="r-cad">Repeats</label>
            <select id="r-cad" className="field" value={draft.cadence} onChange={(e) => set("cadence", e.target.value as Cadence)}>{CADENCES.map((c) => <option key={c}>{c}</option>)}</select></div>
          <div><label className="label" htmlFor="r-due">Next due</label>
            <input id="r-due" type="date" className="field" value={draft.next_due} onChange={(e) => set("next_due", e.target.value)} /></div>
          <div><label className="label" htmlFor="r-acct">Account</label>
            <select id="r-acct" className="field" value={draft.account_id} onChange={(e) => set("account_id", e.target.value)}>
              <option value="">(none)</option>{props.accounts.filter((a) => !a.archived).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></div>
          <div><label className="label" htmlFor="r-cat">Category</label>
            <input id="r-cat" className="field" value={draft.category} onChange={(e) => set("category", e.target.value)} /></div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.autopay} onChange={(e) => set("autopay", e.target.checked)} /> Autopay</label>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.active} onChange={(e) => set("active", e.target.checked)} /> Active</label>
          <div className="col-span-2 flex gap-2"><button className="btn-primary">Save</button><button type="button" className="btn-ghost" onClick={() => setEditing(null)}>Cancel</button></div>
        </form>
      )}

      {props.recurring.length === 0 && editing == null && <p className="py-4 text-center text-sm text-muted">Nothing tracked yet.</p>}
      <ul className="divide-y divide-line rounded-2xl border border-line bg-card">
        {props.recurring.map((r) => (
          <li key={r.id} className={`p-3 text-sm ${r.active ? "" : "opacity-60"}`}>
            <div className="flex items-start gap-3">
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{r.name}</span>
                <span className="block text-xs text-muted">
                  {r.kind} · {r.cadence}{r.autopay ? " · autopay" : ""}{r.next_due ? ` · due ${r.next_due}` : ""}{r.account_id != null && acctName(r.account_id) ? <> · <EntityLink to={to.account(r.account_id)}>{acctName(r.account_id)}</EntityLink></> : null}{r.active ? "" : " · paused"}
                </span>
              </span>
              <span className="shrink-0 text-right tabular-nums">
                {r.amount != null ? fmtMoney(r.amount) : "—"}
                {r.amount != null && r.cadence !== "monthly" && <span className="block text-xs text-muted">{fmtMoney(monthlyEquiv(r.amount, r.cadence))}/mo</span>}
              </span>
            </div>
            <div className="mt-2 flex gap-3 text-xs">
              {r.next_due && <button className="text-accent" onClick={() => run(() => saveRecurring(r.id, { next_due: advance(r.next_due!, r.cadence) }))}>Mark paid</button>}
              <button className="text-muted hover:text-ink" onClick={() => edit(r)}>Edit</button>
              <button className="text-danger" onClick={() => { if (confirm(`Delete "${r.name}"?`)) void run(() => deleteRecurring(r.id)); }}>Delete</button>
            </div>
          </li>
        ))}
      </ul>

      {sugs.length > 0 && (
        <section className="rounded-2xl border border-line bg-card p-4">
          <h2 className="mb-1 text-sm font-semibold">Looks like a subscription</h2>
          <p className="mb-2 text-xs text-muted">Regular charges found in your transactions.</p>
          <ul className="divide-y divide-line">
            {sugs.map((s) => (
              <li key={s.merchant} className="flex items-center gap-3 py-2 text-sm">
                <span className="min-w-0 flex-1">
                  <span className="block truncate"><EntityLink to={to.merchant(s.merchant)}>{s.merchant}</EntityLink></span>
                  <span className="block text-xs text-muted">{fmtMoney(s.amount)} {s.cadence} · {s.count} charges · next ~{s.next_due}</span>
                </span>
                <button className="btn-ghost !px-3 !py-1" onClick={() => run(() => saveRecurring(null, { name: s.merchant, kind: "subscription", amount: s.amount, cadence: s.cadence, next_due: s.next_due, account_id: s.account_id, category: s.category }))}>Track this</button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
