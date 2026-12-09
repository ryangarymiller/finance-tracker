import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ACCOUNT_TYPES, MONEY_CATEGORIES, type Account, type Recurring, type Txn, deleteTxn, errText, fetchAccounts,
  fetchRecurring, fetchTxn, fetchTxns, fmtMoney, monthOf, saveAccount, setCategory, setCategoryForMerchant,
  shiftMonth, todayStr,
} from "./moneyData";
import EntityLink from "./EntityLink";
import { to, useHashParts, useScrollTo } from "./links";
import MoneyOverview from "./MoneyOverview";
import MoneyBudgets from "./MoneyBudgets";
import MoneyLoans from "./MoneyLoans";
import MoneyBills from "./MoneyBills";
import MoneyImport from "./MoneyImport";
import MoneyReceipts from "./MoneyReceipts";
import MoneyBanks, { termsText } from "./MoneyBanks";
import { isOAuthReturn } from "./plaidLink";
import { fetchReceiptLinks } from "./receiptData";

const TABS = ["Overview", "Transactions", "Receipts", "Budgets", "Loans", "Bills & subs", "Accounts", "Import"] as const;
type Tab = (typeof TABS)[number];
// #/<tab> and #/<txn|account|merchant|category>/<x> (Transactions, filtered or focused).
const SLUG: Record<Tab, string> = { Overview: "", Transactions: "transactions", Receipts: "receipts", Budgets: "budgets", Loans: "loans", "Bills & subs": "bills", Accounts: "accounts", Import: "import" };
const tabHref = (t: Tab) => (SLUG[t] ? `#/${SLUG[t]}` : "#/");
export type TxnFilter = { txn?: number; account?: number; merchant?: string; category?: string };

export default function Money() {
  // Coming back from a bank's own login page: finish connecting on Accounts.
  const parts = useHashParts();
  const oauth = isOAuthReturn();
  const filter: TxnFilter | null = parts[0] === "txn" && /^\d+$/.test(parts[1] ?? "") ? { txn: Number(parts[1]) }
    : parts[0] === "account" && /^\d+$/.test(parts[1] ?? "") ? { account: Number(parts[1]) }
    : parts[0] === "merchant" && parts[1] ? { merchant: parts[1] }
    : parts[0] === "category" && parts[1] ? { category: parts[1] } : null;
  const receiptId = parts[0] === "receipt" && /^\d+$/.test(parts[1] ?? "") ? Number(parts[1]) : undefined;
  const newReceipt = parts[0] === "receipts" && parts[1] === "new";
  const tab: Tab = filter ? "Transactions" : receiptId != null ? "Receipts" : oauth ? "Accounts" : TABS.find((t) => SLUG[t] && SLUG[t] === parts[0]) ?? "Overview";
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [recurring, setRecurring] = useState<Recurring[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [tick, setTick] = useState(0); // bumps when transactions change so other tabs refetch

  const load = useCallback(async () => {
    try { const [a, r] = await Promise.all([fetchAccounts(), fetchRecurring()]); setAccounts(a); setRecurring(r); }
    catch (e) { setErr(errText(e)); setAccounts((x) => x ?? []); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  if (!accounts) return <p className="text-sm text-muted">Loading…</p>;
  return (
    <div className="mx-auto max-w-2xl">
      <div role="tablist" className="mb-4 flex gap-1 overflow-x-auto border-b border-line">
        {TABS.map((t) => (
          <a key={t} role="tab" aria-selected={tab === t} href={tabHref(t)}
            className={`shrink-0 border-b-2 px-3 py-2 text-sm ${tab === t ? "border-accent font-medium text-accent" : "border-transparent text-muted hover:text-ink"}`}>{t}</a>
        ))}
      </div>
      {err && <p role="alert" className="mb-3 text-sm text-danger">{err}</p>}
      {tab === "Overview" && <MoneyOverview accounts={accounts} recurring={recurring} refreshKey={tick} />}
      {tab === "Transactions" && <TxnEntry filter={filter} accounts={accounts} refreshKey={tick} />}
      {tab === "Receipts" && <MoneyReceipts id={receiptId} isNew={newReceipt} />}
      {tab === "Budgets" && <MoneyBudgets refreshKey={tick} />}
      {tab === "Loans" && <MoneyLoans accounts={accounts} onChange={load} />}
      {tab === "Bills & subs" && <MoneyBills accounts={accounts} recurring={recurring} onChange={load} />}
      {tab === "Accounts" && <Accounts accounts={accounts} onChange={load} />}
      {tab === "Import" && <MoneyImport accounts={accounts} onDone={() => setTick((n) => n + 1)} />}
    </div>
  );
}

// ---------------- Accounts ----------------
type ADraft = { name: string; institution: string; type: string; last4: string; currency: string; balance: string; asOf: string };
const blankA = (): ADraft => ({ name: "", institution: "", type: "checking", last4: "", currency: "USD", balance: "", asOf: todayStr() });

function Accounts(props: { accounts: Account[]; onChange: () => Promise<void> }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [d, setD] = useState<ADraft>(blankA());
  const [err, setErr] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const set = <K extends keyof ADraft>(k: K, v: ADraft[K]) => setD({ ...d, [k]: v });

  function edit(a: Account) {
    setEditing(a.id);
    const asOf = a.balance_at ? (() => { const x = new Date(a.balance_at); return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}-${String(x.getDate()).padStart(2, "0")}`; })() : todayStr();
    setD({ name: a.name, institution: a.institution ?? "", type: a.type, last4: a.last4 ?? "", currency: a.currency, balance: a.balance?.toString() ?? "", asOf });
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!d.name.trim()) return setErr("Name is required.");
    // Only the last four digits are ever accepted.
    if (d.last4 && !/^\d{4}$/.test(d.last4)) return setErr("Last 4 must be exactly 4 digits (never the full account number).");
    const bal = d.balance.trim() ? Number(d.balance.replace(/[$,]/g, "")) : null;
    if (bal != null && !Number.isFinite(bal)) return setErr("Balance must be a number.");
    try {
      await saveAccount(editing === "new" ? null : (editing as number), {
        name: d.name.trim(), institution: d.institution.trim() || null, type: d.type, last4: d.last4 || null,
        currency: d.currency.trim().toUpperCase() || "USD", balance: bal,
        balance_at: bal != null && d.asOf ? new Date(`${d.asOf}T12:00:00`).toISOString() : null,
      });
      setErr(null); setEditing(null); await props.onChange();
    } catch (x) { setErr(errText(x)); }
  }
  async function archive(a: Account) {
    try { await saveAccount(a.id, { archived: !a.archived }); await props.onChange(); } catch (x) { setErr(errText(x)); }
  }

  const list = props.accounts.filter((a) => showArchived || !a.archived);
  return (
    <div className="space-y-4">
      <MoneyBanks onChange={props.onChange} />
      <div className="flex items-center gap-3">
        <label className="flex items-center gap-2 text-sm text-muted"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived</label>
        <button className="btn-primary ml-auto" onClick={() => { setD(blankA()); setEditing("new"); }}>Add account</button>
      </div>
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {editing != null && (
        <form onSubmit={submit} className="grid grid-cols-2 gap-3 rounded-2xl border border-line bg-card p-4">
          <div className="col-span-2"><label className="label" htmlFor="a-name">Name</label>
            <input id="a-name" className="field" value={d.name} onChange={(e) => set("name", e.target.value)} autoFocus /></div>
          <div><label className="label" htmlFor="a-inst">Institution</label>
            <input id="a-inst" className="field" value={d.institution} onChange={(e) => set("institution", e.target.value)} /></div>
          <div><label className="label" htmlFor="a-type">Type</label>
            <select id="a-type" className="field" value={d.type} onChange={(e) => set("type", e.target.value)}>{ACCOUNT_TYPES.map((t) => <option key={t}>{t}</option>)}</select></div>
          <div><label className="label" htmlFor="a-l4">Last 4 digits (optional)</label>
            <input id="a-l4" className="field" inputMode="numeric" maxLength={4} autoComplete="off" value={d.last4} onChange={(e) => set("last4", e.target.value.replace(/\D/g, ""))} /></div>
          <div><label className="label" htmlFor="a-cur">Currency</label>
            <input id="a-cur" className="field" maxLength={3} value={d.currency} onChange={(e) => set("currency", e.target.value)} /></div>
          <div><label className="label" htmlFor="a-bal">Balance</label>
            <input id="a-bal" className="field" inputMode="decimal" value={d.balance} onChange={(e) => set("balance", e.target.value)} /></div>
          <div><label className="label" htmlFor="a-asof">As of</label>
            <input id="a-asof" type="date" className="field" value={d.asOf} onChange={(e) => set("asOf", e.target.value)} /></div>
          <div className="col-span-2 flex gap-2"><button className="btn-primary">Save</button><button type="button" className="btn-ghost" onClick={() => setEditing(null)}>Cancel</button></div>
        </form>
      )}
      {list.length === 0 && editing == null && <p className="py-4 text-center text-sm text-muted">No accounts yet. Connect a bank above, or add one by hand and import its CSV.</p>}
      <ul className="space-y-2">
        {list.map((a) => (
          <li key={a.id} className={`rounded-2xl border border-line bg-card p-4 ${a.archived ? "opacity-60" : ""}`}>
            <div className="flex items-start gap-3">
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium"><EntityLink to={to.account(a.id)}>{a.name}</EntityLink></span>
                <span className="block text-xs text-muted">{[a.institution, a.subtype ?? a.type, a.last4 && `••${a.last4}`, a.plaid_item_id != null && "synced", a.archived && "archived"].filter(Boolean).join(" · ")}</span>
                {a.details && termsText(a.details) && <span className="block text-xs text-muted">{termsText(a.details)}</span>}
              </span>
              <span className="shrink-0 text-right tabular-nums">
                {a.balance != null ? fmtMoney(a.balance, a.currency) : "—"}
                {a.balance_at && <span className="block text-xs text-muted">as of {new Date(a.balance_at).toLocaleDateString()}</span>}
              </span>
            </div>
            <div className="mt-2 flex gap-3 text-xs">
              <button className="text-muted hover:text-ink" onClick={() => edit(a)}>Edit</button>
              <button className="text-muted hover:text-ink" onClick={() => void archive(a)}>{a.archived ? "Unarchive" : "Archive"}</button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------- Transactions ----------------
// A txn deep link needs its month first; every other filter looks at all time.
function TxnEntry(props: { filter: TxnFilter | null; accounts: Account[]; refreshKey: number }) {
  const f = props.filter;
  const [month, setMonth] = useState<string | null | undefined>(f?.txn != null ? undefined : null);
  useEffect(() => {
    if (f?.txn == null) { setMonth(null); return; }
    setMonth(undefined);
    fetchTxn(f.txn).then((t) => setMonth(t ? monthOf(t.posted) : null), () => setMonth(null));
  }, [f?.txn]);
  if (month === undefined) return <p className="text-sm text-muted">Loading…</p>;
  return <Transactions key={JSON.stringify(f)} filter={f} startMonth={month} accounts={props.accounts} refreshKey={props.refreshKey} />;
}

function Transactions(props: { filter: TxnFilter | null; startMonth: string | null; accounts: Account[]; refreshKey: number }) {
  const f = props.filter;
  const [month, setMonth] = useState(props.startMonth ?? (f ? "" : monthOf(todayStr()))); // "" = all time
  const [txns, setTxns] = useState<Txn[] | null>(null);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState(f?.category ?? "");
  const [acct, setAcct] = useState(f?.account != null ? String(f.account) : "");
  const merchant = f?.merchant ?? "";
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [receiptOf, setReceiptOf] = useState<Map<number, number>>(new Map());
  useEffect(() => { fetchReceiptLinks().then(setReceiptOf, () => setReceiptOf(new Map())); }, [props.refreshKey]);

  const load = useCallback(async () => {
    try {
      setTxns(await fetchTxns(month ? { from: `${month}-01`, toExclusive: `${shiftMonth(month, 1)}-01` } : {}));
    } catch (e) { setErr(errText(e)); setTxns([]); }
  }, [month]);
  useEffect(() => { setTxns(null); void load(); }, [load, props.refreshKey]);

  const cats = useMemo(() => [...new Set([...MONEY_CATEGORIES, ...(txns ?? []).map((t) => t.category).filter((c): c is string => !!c)])].sort(), [txns]);
  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return (txns ?? []).filter((t) =>
      (!s || t.description.toLowerCase().includes(s) || (t.merchant ?? "").toLowerCase().includes(s)) &&
      (!merchant || t.merchant === merchant) && (!acct || t.account_id === Number(acct)) &&
      (!cat || (cat === "__none" ? !t.category : t.category === cat)));
  }, [txns, q, cat, acct, merchant]);
  useScrollTo(f?.txn != null ? `txn-${f.txn}` : null, txns !== null);
  const acctOf = (id: number) => props.accounts.find((a) => a.id === id);

  async function run(fn: () => Promise<void>) {
    setErr(null); setNote(null);
    try { await fn(); } catch (e) { setErr(errText(e)); }
  }

  return (
    <div>
      <div className="mb-3 grid grid-cols-2 gap-2">
        <div className="col-span-2 flex items-center gap-2">
          <button className="btn-ghost !px-3" aria-label="Previous month" disabled={!month} onClick={() => setMonth(shiftMonth(month, -1))}>‹</button>
          <input type="month" aria-label="Month" className="field" value={month} onChange={(e) => setMonth(e.target.value)} />
          <button className="btn-ghost !px-3" aria-label="Next month" disabled={!month} onClick={() => setMonth(shiftMonth(month, 1))}>›</button>
          <button className="btn-ghost !px-3 whitespace-nowrap" onClick={() => setMonth(month ? "" : monthOf(todayStr()))}>{month ? "All time" : "This month"}</button>
        </div>
        <input className="field" type="search" aria-label="Search" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
        {(merchant || f?.account != null || f?.txn != null) && (
          <div className="col-span-2 flex flex-wrap items-center gap-2 text-sm">
            {merchant && <span className="rounded-full bg-accent-soft px-3 py-1">Merchant: {merchant}</span>}
            {f?.account != null && <span className="rounded-full bg-accent-soft px-3 py-1">Account: {acct && props.accounts.find((a) => a.id === Number(acct))?.name}</span>}
            <a className="text-accent" href="#/transactions">Clear</a>
          </div>
        )}
        <select className="field" aria-label="Account filter" value={acct} onChange={(e) => setAcct(e.target.value)}>
          <option value="">All accounts</option>
          {props.accounts.filter((a) => !a.archived || String(a.id) === acct).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className="field" aria-label="Category filter" value={cat} onChange={(e) => setCat(e.target.value)}>
          <option value="">All categories</option><option value="__none">Uncategorized</option>
          {cats.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </div>
      {err && <p role="alert" className="mb-2 text-sm text-danger">{err}</p>}
      {note && <p role="status" className="mb-2 text-sm text-accent">{note}</p>}
      {txns === null && <p className="text-sm text-muted">Loading…</p>}
      {txns && shown.length === 0 && <p className="py-6 text-center text-sm text-muted">No transactions.</p>}
      <datalist id="txn-cats">{cats.map((c) => <option key={c} value={c} />)}</datalist>
      <ul className="divide-y divide-line rounded-2xl border border-line bg-card">
        {shown.map((t) => (
          <TxnRow key={t.id} t={t} receiptId={receiptOf.get(t.id)} acctName={acctOf(t.account_id)?.name} focus={t.id === f?.txn}
            onCategory={(c) => run(async () => { await setCategory(t.id, c); await load(); })}
            onApplyAll={(c) => run(async () => { const n = await setCategoryForMerchant(t.merchant!, c); setNote(`Set "${c}" on ${n} transaction${n === 1 ? "" : "s"} from ${t.merchant}.`); await load(); })}
            onDelete={() => { if (confirm("Delete this transaction?")) void run(async () => { await deleteTxn(t.id); await load(); }); }} />
        ))}
      </ul>
    </div>
  );
}

function TxnRow(props: { t: Txn; receiptId?: number; acctName?: string; focus?: boolean; onCategory: (c: string | null) => void; onApplyAll: (c: string) => void; onDelete: () => void }) {
  const { t } = props;
  const [c, setC] = useState(t.category ?? "");
  useEffect(() => setC(t.category ?? ""), [t.category]);
  const commit = () => { const v = c.trim(); if (v !== (t.category ?? "")) props.onCategory(v || null); };
  return (
    <li id={`txn-${t.id}`} className={`p-3 text-sm ${props.focus ? "bg-accent-soft" : ""}`}>
      <div className="flex items-start gap-3">
        <span className="min-w-0 flex-1">
          <span className="block truncate">{t.merchant ? <EntityLink to={to.merchant(t.merchant)}>{t.merchant}</EntityLink> : t.description}</span>
          <span className="block truncate text-xs text-muted">{t.pending && <span className="font-medium text-ink">Pending · </span>}{t.posted} · {t.description}{props.acctName ? <> · <EntityLink to={to.account(t.account_id)}>{props.acctName}</EntityLink></> : null}</span>
        </span>
        <span className={`shrink-0 tabular-nums ${t.amount > 0 ? "text-accent" : ""}`}>{fmtMoney(t.amount)}</span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <input className="field !w-auto min-w-[9rem] flex-1 !py-1" list="txn-cats" aria-label="Category" placeholder="Category" value={c}
          onChange={(e) => setC(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
        {t.merchant && t.category && (
          <button className="shrink-0 text-xs text-accent" title={`Apply "${t.category}" to every ${t.merchant} transaction`} onClick={() => props.onApplyAll(t.category!)}>Apply to all {t.merchant.length > 14 ? t.merchant.slice(0, 13) + "…" : t.merchant}</button>
        )}
        {props.receiptId != null && <a className="shrink-0 text-xs text-accent" href={`#/receipt/${props.receiptId}`}>Receipt</a>}
        <button className="ml-auto shrink-0 text-xs text-danger" aria-label="Delete transaction" onClick={props.onDelete}>Delete</button>
      </div>
    </li>
  );
}
