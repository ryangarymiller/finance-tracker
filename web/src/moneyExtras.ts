// Data + math for the Money extras: net worth history, budgets, loan payoff.
import { supabase } from "./supabase";
import { type Account, type Txn, addDays, isDebt, shiftMonth } from "./moneyData";

function ok<T>(r: { data: T | null; error: { message: string } | null }): T {
  if (r.error) throw new Error(r.error.message);
  return r.data as T;
}

// ---------- net worth ----------
/** source: sync = recorded that day; backfill = rebuilt from transactions; flat = earliest balance held constant. */
export type Snap = { account_id: number; day: string; balance: number | null; source?: "sync" | "backfill" | "flat" };
export async function fetchSnapshots(): Promise<Snap[]> {
  const all: Snap[] = [];
  for (let from = 0; from < 100000; from += 1000) {
    const r = await supabase.from("balance_snapshot").select("account_id,day,balance,source")
      .order("day").order("account_id").range(from, from + 999);
    const rows = ok(r as { data: Snap[] | null; error: { message: string } | null });
    all.push(...rows);
    if (rows.length < 1000) break;
  }
  return all;
}

export type Group = "cash" | "investments" | "cards" | "loans";
export const groupOf = (a: Pick<Account, "type">): Group =>
  a.type === "investment" ? "investments" : a.type === "credit" ? "cards" : a.type === "loan" ? "loans" : "cash";
export type NwPoint = {
  day: string; cash: number; investments: number; cards: number; loans: number; net: number;
  assets: number; debts: number;
  /** some balance that day was rebuilt or held flat, not recorded */
  est: boolean;
};

/**
 * One point per day from the first snapshot to today. Each account carries its
 * last known balance forward; before its first snapshot it counts for nothing,
 * and an account with no snapshots at all counts only from today (current balance).
 */
export function netWorthSeries(accounts: Account[], snaps: Snap[], today: string): NwPoint[] {
  const accts = accounts.filter((a) => !a.archived && a.currency === "USD");
  const ids = new Set(accts.map((a) => a.id));
  const byAcct = new Map<number, Map<string, number>>();
  const estDay = new Set<string>();
  let first = today;
  for (const s of snaps) {
    if (!ids.has(s.account_id) || s.balance == null) continue;
    (byAcct.get(s.account_id) ?? byAcct.set(s.account_id, new Map()).get(s.account_id)!).set(s.day, Number(s.balance));
    if (s.source && s.source !== "sync") estDay.add(s.day);
    if (s.day < first) first = s.day;
  }
  const out: NwPoint[] = [];
  const last = new Map<number, number>();
  for (let d = first; d <= today; d = addDays(d, 1)) {
    const p: NwPoint = { day: d, cash: 0, investments: 0, cards: 0, loans: 0, net: 0, assets: 0, debts: 0, est: estDay.has(d) };
    for (const a of accts) {
      const snap = byAcct.get(a.id)?.get(d);
      if (snap != null) last.set(a.id, snap);
      let v = last.get(a.id);
      if (d === today && a.balance != null) v = Number(a.balance); // today = what the bank says now
      if (v == null) continue;
      p[groupOf(a)] += v;
    }
    p.assets = p.cash + p.investments;
    p.debts = p.cards + p.loans;
    p.net = p.assets - p.debts;
    out.push(p);
  }
  return out;
}

// ---------- holdings ----------
export type Holding = {
  id: number; account_id: number; security_id: string; name: string; ticker: string | null; kind: string | null;
  is_cash: boolean; quantity: number; price: number | null; value: number; cost_basis: number | null; updated_at: string;
};
export async function fetchHoldings(): Promise<Holding[]> {
  const r = await supabase.from("holding").select("id,account_id,security_id,name,ticker,kind,is_cash,quantity,price,value,cost_basis,updated_at").order("value", { ascending: false });
  if (r.error) return []; // holdings are optional: no section if they cannot be read
  return (r.data as Holding[]).map((h) => ({ ...h, quantity: Number(h.quantity), value: Number(h.value), price: h.price == null ? null : Number(h.price), cost_basis: h.cost_basis == null ? null : Number(h.cost_basis) }));
}

// ---------- budgets ----------
export type Budget = { id: number; category: string; monthly_limit: number };
export async function fetchBudgets(): Promise<Budget[]> {
  return ok(await supabase.from("budget").select("id,category,monthly_limit").order("category")) as Budget[];
}
export async function saveBudget(category: string, limit: number, existingId: number | null): Promise<void> {
  // The unique index is on lower(category), so PostgREST can't upsert on it: update or insert.
  ok(existingId == null
    ? await supabase.from("budget").insert({ category, monthly_limit: limit })
    : await supabase.from("budget").update({ monthly_limit: limit }).eq("id", existingId));
}
export async function saveBudgets(rows: { category: string; monthly_limit: number }[]): Promise<void> {
  if (rows.length) ok(await supabase.from("budget").insert(rows));
}
export async function deleteBudget(id: number): Promise<void> { ok(await supabase.from("budget").delete().eq("id", id)); }

const isTransfer = (t: Pick<Txn, "category">) => t.category?.toLowerCase() === "transfer";
export const catKey = (c: string | null) => (c || "Uncategorized").trim().toLowerCase();
/** category (lowercase) -> month -> spend, with a display name per category. */
export function spendByCategory(txns: Txn[]): { spend: Map<string, Map<string, number>>; names: Map<string, string> } {
  const spend = new Map<string, Map<string, number>>(), names = new Map<string, string>();
  for (const t of txns) {
    if (t.amount >= 0 || isTransfer(t)) continue;
    const k = catKey(t.category);
    if (!names.has(k)) names.set(k, t.category?.trim() || "Uncategorized");
    const m = spend.get(k) ?? spend.set(k, new Map()).get(k)!;
    const mo = t.posted.slice(0, 7);
    m.set(mo, (m.get(mo) ?? 0) - t.amount);
  }
  return { spend, names };
}
/** Round up to a tidy budget figure. */
export const tidy = (v: number) => (v < 100 ? Math.ceil(v / 5) * 5 : Math.ceil(v / 10) * 10);
export { shiftMonth };

// ---------- loans ----------
export type LoanTerms = { rate: number | null; rateSource: "bank" | "you" | null; payment: number | null; paymentSource: "bank" | "detected" | "you" | null };
export type DetailsX = NonNullable<Account["details"]> & { rate_override?: number; payment_override?: number };

export function loanTerms(a: Account, detected: number | null): LoanTerms {
  const d = (a.details ?? {}) as DetailsX;
  const bankRate = d.interest_rate_percentage ?? d.apr ?? null;
  const rate = d.rate_override ?? bankRate;
  const bankPay = d.next_monthly_payment ?? d.minimum_payment_amount ?? null;
  const payment = d.payment_override ?? bankPay ?? detected;
  return {
    rate, rateSource: d.rate_override != null ? "you" : bankRate != null ? "bank" : null,
    payment, paymentSource: d.payment_override != null ? "you" : bankPay != null ? "bank" : detected != null ? "detected" : null,
  };
}

/** Merge into account.details without clobbering the keys Plaid wrote. */
export async function mergeDetails(accountId: number, patch: Record<string, number | null>): Promise<void> {
  const cur = ok(await supabase.from("account").select("details").eq("id", accountId).single()) as { details: Record<string, unknown> | null };
  const next: Record<string, unknown> = { ...(cur.details ?? {}) };
  for (const [k, v] of Object.entries(patch)) { if (v == null) delete next[k]; else next[k] = v; }
  ok(await supabase.from("account").update({ details: next }).eq("id", accountId));
}

const words = (s: string) => new Set(s.toLowerCase().split(/[^a-z]+/).filter((w) => w.length >= 4 && w !== "account" && !w.startsWith("loan")).map((w) => w.replace(/s$/, "")));
/** Typical monthly payment seen in transactions (median of the last 6 months of matching debits). */
export function detectPayments(loans: Account[], txns: Txn[]): Map<number, { amount: number; merchant: string }> {
  const groups = new Map<string, number[]>();
  for (const t of txns) {
    if (t.amount >= 0 || isTransfer(t)) continue;
    const m = t.merchant || t.description;
    const cat = t.category?.toLowerCase();
    if (!(cat === "car" || cat === "debt payments" || /\bloan\b|loan payment|student/i.test(m))) continue;
    (groups.get(m) ?? groups.set(m, []).get(m)!).push(-t.amount);
  }
  const out = new Map<number, { amount: number; merchant: string }>();
  for (const a of loans) {
    const aw = words(`${a.name} ${a.institution ?? ""} ${a.subtype ?? ""} ${a.details?.loan_name ?? ""}`);
    let best: { score: number; merchant: string; amts: number[] } | null = null;
    for (const [merchant, amts] of groups) {
      let score = 0;
      for (const w of words(merchant)) if (aw.has(w)) score++;
      if (score > 0 && (!best || score > best.score)) best = { score, merchant, amts };
    }
    if (best) {
      const s = [...best.amts].sort((x, y) => x - y);
      const m = s.length >> 1;
      out.set(a.id, { amount: s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2, merchant: best.merchant });
    }
  }
  return out;
}

export type Payoff = { months: number; interest: number } | "never";
/** Months and total interest to clear `balance` at a fixed monthly payment (rate in percent per year). */
export function payoff(balance: number, ratePct: number, payment: number): Payoff {
  if (balance <= 0) return { months: 0, interest: 0 };
  if (payment <= 0) return "never";
  const i = ratePct / 100 / 12;
  if (i === 0) return { months: Math.ceil(balance / payment), interest: 0 };
  if (payment <= balance * i) return "never";
  const months = Math.ceil(-Math.log(1 - (i * balance) / payment) / Math.log(1 + i));
  let b = balance, interest = 0;
  for (let n = 0; n < months; n++) { const x = b * i; interest += x; b = b + x - payment; }
  return { months, interest: Math.max(0, interest) };
}
export function monthsText(n: number): string {
  const y = Math.floor(n / 12), m = n % 12;
  return [y && `${y} yr`, (m || !y) && `${m} mo`].filter(Boolean).join(" ");
}
export const loanAccounts = (accts: Account[]) => accts.filter((a) => a.type === "loan" && !a.archived);
export { isDebt };
