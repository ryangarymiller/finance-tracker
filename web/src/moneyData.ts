import { supabase } from "./supabase";
import { today } from "./localDay";

export const ACCOUNT_TYPES = ["checking", "savings", "credit", "investment", "cash", "loan"] as const;
export type Account = {
  id: number; name: string; institution: string | null; type: string; last4: string | null;
  currency: string; balance: number | null; balance_at: string | null; archived: boolean;
  // Set for accounts synced from a bank (Plaid); null for manual/CSV ones.
  plaid_item_id: number | null; subtype: string | null; available: number | null; credit_limit: number | null;
  details: AccountDetails | null;
};
/** Loan and card terms from the bank (server/fintrack/plaid_sync.py liability_details). */
export type AccountDetails = {
  kind?: "credit" | "student" | "mortgage"; apr?: number; interest_rate_percentage?: number;
  minimum_payment_amount?: number; next_payment_due_date?: string; last_statement_balance?: number;
  expected_payoff_date?: string; next_monthly_payment?: number; loan_name?: string;
};
/** The category set (same list as server/fintrack/moneycat.py CATEGORIES). "Transfer" = between your own accounts. */
export const MONEY_CATEGORIES = [
  "Income", "Transfer", "Personal (Venmo)", "Groceries", "Dining and drinks", "Transportation",
  "Car", "Housing and utilities", "Subscriptions", "Shopping", "Entertainment and events",
  "Travel", "Health and personal care", "Debt payments", "Fees and interest", "Government and giving",
] as const;
/** Cards and loans: their balance is what's owed. */
export const isDebt = (a: Pick<Account, "type">) => a.type === "credit" || a.type === "loan";
export type Txn = {
  id: number; account_id: number; posted: string; amount: number; description: string;
  merchant: string | null; category: string | null; notes: string | null; pending: boolean;
};
export type Cadence = "weekly" | "monthly" | "quarterly" | "yearly";
export type Recurring = {
  id: number; name: string; kind: "bill" | "subscription"; amount: number | null; cadence: Cadence;
  next_due: string | null; account_id: number | null; autopay: boolean; category: string | null;
  active: boolean; notes: string | null;
};

function ok<T>(r: { data: T | null; error: { message: string } | null }): T {
  if (r.error) throw new Error(r.error.message);
  return r.data as T;
}
export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

const fmtCache = new Map<string, Intl.NumberFormat>();
export function fmtMoney(n: number, currency = "USD"): string {
  let f = fmtCache.get(currency);
  if (!f) {
    try { f = new Intl.NumberFormat(undefined, { style: "currency", currency }); }
    catch { f = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }); }
    fmtCache.set(currency, f);
  }
  return f.format(n);
}

// ---- dates (plain YYYY-MM-DD strings; avoids timezone drift) ----
export const pad = (n: number) => String(n).padStart(2, "0");
/** Today's calendar date (browser zone, or FINTRACK_TIMEZONE if set at build time). */
export function todayStr(): string { return today(); }
export const monthOf = (d: string) => d.slice(0, 7);
export function shiftMonth(ym: string, delta: number): string {
  const [y, m] = ym.split("-").map(Number);
  const t = y * 12 + (m - 1) + delta;
  return `${Math.floor(t / 12)}-${pad((t % 12) + 1)}`;
}
export function addDays(d: string, n: number): string {
  const [y, m, dd] = d.split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1, dd + n));
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
}
export const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 86400000);
export function addMonths(d: string, n: number): string {
  const [y, m, dd] = d.split("-").map(Number);
  const ym = shiftMonth(`${y}-${pad(m)}`, n);
  const [ny, nm] = ym.split("-").map(Number);
  const last = new Date(Date.UTC(ny, nm, 0)).getUTCDate();
  return `${ym}-${pad(Math.min(dd, last))}`;
}
export function advance(d: string, c: Cadence): string {
  return c === "weekly" ? addDays(d, 7) : addMonths(d, c === "monthly" ? 1 : c === "quarterly" ? 3 : 12);
}
export const monthlyEquiv = (amount: number, c: Cadence) =>
  c === "weekly" ? (amount * 52) / 12 : c === "monthly" ? amount : c === "quarterly" ? amount / 3 : amount / 12;

// ---- accounts ----
export async function fetchAccounts(): Promise<Account[]> {
  return ok(await supabase.from("account").select("*").order("archived").order("name"));
}
export async function saveAccount(id: number | null, v: Partial<Account>): Promise<void> {
  const r = id == null ? await supabase.from("account").insert(v) : await supabase.from("account").update(v).eq("id", id);
  ok(r);
}

// ---- transactions ----
const PAGE = 1000;
async function paged<T>(build: (from: number, to: number) => PromiseLike<{ data: T[] | null; error: { message: string } | null }>, cap = 20000): Promise<T[]> {
  const all: T[] = [];
  for (let from = 0; from < cap; from += PAGE) {
    const rows = ok(await build(from, from + PAGE - 1));
    all.push(...rows);
    if (rows.length < PAGE) break;
  }
  return all;
}
const TCOLS = "id,account_id,posted,amount,description,merchant,category,notes,pending";
export function fetchTxns(opts: { from?: string; toExclusive?: string; negativeOnly?: boolean }): Promise<Txn[]> {
  return paged<Txn>((a, b) => {
    let q = supabase.from("txn").select(TCOLS);
    if (opts.from) q = q.gte("posted", opts.from);
    if (opts.toExclusive) q = q.lt("posted", opts.toExclusive);
    if (opts.negativeOnly) q = q.lt("amount", 0);
    return q.order("posted", { ascending: false }).order("id", { ascending: false }).range(a, b);
  });
}
export async function fetchTxn(id: number): Promise<Txn | null> {
  const r = ok(await supabase.from("txn").select(TCOLS).eq("id", id).maybeSingle());
  return (r as Txn | null) ?? null;
}
export async function setCategory(id: number, category: string | null) {
  ok(await supabase.from("txn").update({ category }).eq("id", id));
}
export async function setCategoryForMerchant(merchant: string, category: string | null): Promise<number> {
  const r = ok(await supabase.from("txn").update({ category }).eq("merchant", merchant).select("id"));
  // Remember it, so bank sync files next month's ones the same way. A renamed
  // payee's rule is found by its display name.
  const rules = ok(await supabase.from("category_rule").select("id")
    .or(`match.eq."${merchant.replace(/"/g, "")}",merchant.eq."${merchant.replace(/"/g, "")}"`)) as { id: number }[];
  if (rules.length) ok(await supabase.from("category_rule").update({ category }).in("id", rules.map((x) => x.id)));
  else ok(await supabase.from("category_rule").insert({ match: merchant, category }));
  return r.length;
}
export async function deleteTxn(id: number) { ok(await supabase.from("txn").delete().eq("id", id)); }

// Why not upsert(on_conflict owner,import_hash): the unique index is partial (where import_hash is
// not null) and Postgres only infers partial indexes when the predicate is repeated, which PostgREST's
// on_conflict can't express. So we read existing hashes for the date range and filter client-side.
export async function existingHashes(accountId: number, from: string, to: string): Promise<Set<string>> {
  const rows = await paged<{ import_hash: string | null }>((a, b) =>
    supabase.from("txn").select("import_hash").eq("account_id", accountId)
      .gte("posted", from).lte("posted", to).not("import_hash", "is", null).order("id").range(a, b));
  return new Set(rows.map((r) => r.import_hash as string));
}
export async function insertTxns(rows: Record<string, unknown>[]) {
  for (let i = 0; i < rows.length; i += 500) ok(await supabase.from("txn").insert(rows.slice(i, i + 500)));
}

// ---- recurring ----
export async function fetchRecurring(): Promise<Recurring[]> {
  return ok(await supabase.from("recurring").select("*").order("next_due", { nullsFirst: false }).order("name"));
}
export async function saveRecurring(id: number | null, v: Partial<Recurring>) {
  ok(id == null ? await supabase.from("recurring").insert(v) : await supabase.from("recurring").update(v).eq("id", id));
}
export async function deleteRecurring(id: number) { ok(await supabase.from("recurring").delete().eq("id", id)); }

// ---- subscription suggestions ----
export type Suggestion = { merchant: string; amount: number; cadence: Cadence; next_due: string; count: number; category: string | null; account_id: number };
const CADENCE_DAYS: [Cadence, number][] = [["weekly", 7], ["monthly", 30.5], ["quarterly", 91], ["yearly", 365]];
const median = (a: number[]) => { const s = [...a].sort((x, y) => x - y); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

export function suggest(txns: Txn[], tracked: Recurring[], today: string): Suggestion[] {
  const have = new Set(tracked.map((r) => r.name.trim().toLowerCase()));
  const by = new Map<string, Txn[]>();
  for (const t of txns) {
    if (t.amount >= 0 || !t.merchant) continue;
    if (t.category?.toLowerCase() === "transfer") continue;
    (by.get(t.merchant) ?? by.set(t.merchant, []).get(t.merchant)!).push(t);
  }
  const out: Suggestion[] = [];
  for (const [merchant, list] of by) {
    if (list.length < 3 || have.has(merchant.toLowerCase())) continue;
    const s = [...list].sort((a, b) => a.posted.localeCompare(b.posted));
    const amt = median(s.map((t) => -t.amount));
    if (!s.every((t) => Math.abs(-t.amount - amt) <= amt * 0.1)) continue;
    const gaps = s.slice(1).map((t, i) => daysBetween(s[i].posted, t.posted));
    const g = median(gaps);
    const hit = CADENCE_DAYS.find(([, d]) => Math.abs(g - d) <= d * 0.2);
    if (!hit) continue;
    const cadence = hit[0];
    const last = s[s.length - 1];
    let next = advance(last.posted, cadence);
    for (let n = 0; next < today && n < 60; n++) next = advance(next, cadence);
    out.push({ merchant, amount: Math.round(amt * 100) / 100, cadence, next_due: next, count: s.length, category: last.category, account_id: last.account_id });
  }
  return out.sort((a, b) => b.amount - a.amount);
}
