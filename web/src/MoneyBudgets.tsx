import { useCallback, useEffect, useMemo, useState } from "react";
import EntityLink from "./EntityLink";
import { to } from "./links";
import { MONEY_CATEGORIES, type Txn, errText, fetchTxns, fmtMoney, monthOf, todayStr } from "./moneyData";
import {
  type Budget, catKey, deleteBudget, fetchBudgets, saveBudget, saveBudgets, shiftMonth, spendByCategory, tidy,
} from "./moneyExtras";

const monthName = (ym: string) => new Date(`${ym}-15T12:00:00Z`).toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });

export default function MoneyBudgets(props: { refreshKey: number }) {
  const today = todayStr(), cur = monthOf(today);
  const [budgets, setBudgets] = useState<Budget[] | null>(null);
  const [txns, setTxns] = useState<Txn[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [cat, setCat] = useState("");
  const [lim, setLim] = useState("");

  const load = useCallback(async () => {
    try {
      const [b, t] = await Promise.all([fetchBudgets(), fetchTxns({ from: `${shiftMonth(cur, -3)}-01`, toExclusive: `${shiftMonth(cur, 1)}-01`, negativeOnly: true })]);
      setBudgets(b); setTxns(t);
    } catch (e) { setErr(errText(e)); }
  }, [cur]);
  useEffect(() => { void load(); }, [load, props.refreshKey]);

  const { spend, names } = useMemo(() => spendByCategory(txns ?? []), [txns]);
  if (err && !budgets) return <p role="alert" className="text-sm text-danger">{err}</p>;
  if (!budgets || !txns) return <p className="text-sm text-muted">Loading…</p>;

  const prior = [shiftMonth(cur, -3), shiftMonth(cur, -2), shiftMonth(cur, -1)];
  const [y, m] = cur.split("-").map(Number);
  const dim = new Date(y, m, 0).getDate();
  const daysLeft = dim - Number(today.slice(8)) ;
  const monthSpend = (k: string, mo: string) => spend.get(k)?.get(mo) ?? 0;
  const have = new Set(budgets.map((b) => catKey(b.category)));
  const open = [...names.keys()].filter((k) => !have.has(k) && k !== "uncategorized").sort((a, b) => names.get(a)!.localeCompare(names.get(b)!));

  // Spending categories you have no budget for yet: the standard set plus any custom ones in use.
  const pickable = [...new Set([...MONEY_CATEGORIES.filter((c) => c !== "Transfer" && c !== "Income"), ...open.map((k) => names.get(k)!)])]
    .filter((c) => !have.has(catKey(c))).sort();

  // Starting points: average of the last 3 full months that have any spending; this month's pace if none do.
  const histMonths = prior.filter((mo) => [...spend.values()].some((s) => (s.get(mo) ?? 0) > 0));
  const suggestions = open.map((k) => {
    const avg = histMonths.length
      ? histMonths.reduce((s, mo) => s + monthSpend(k, mo), 0) / histMonths.length
      : monthSpend(k, cur) / Math.max(1, Number(today.slice(8))) * dim;
    return { cat: names.get(k)!, limit: tidy(avg) };
  }).filter((s) => s.limit >= 20).sort((a, b) => b.limit - a.limit);

  async function run(fn: () => Promise<void>) {
    setErr(null);
    try { await fn(); await load(); } catch (e) { setErr(errText(e)); }
  }
  function startEdit(id: number | "new", c: string, l: string) { setEditing(id); setCat(c); setLim(l); }
  function submit(existing: number | null) {
    const v = Number(lim.replace(/[$,]/g, ""));
    if (!cat.trim() || !Number.isFinite(v) || v < 0 || lim.trim() === "") return setErr("Pick a category and enter a limit of 0 or more.");
    void run(async () => { await saveBudget(cat.trim(), v, existing); setEditing(null); });
  }

  const editor = (existing: number | null) => (
    <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); submit(existing); }}>
      {existing == null && (
        <div className="min-w-[10rem] flex-1">
          <label className="label" htmlFor="b-cat">Category</label>
          <input id="b-cat" className="field" list="b-cats" value={cat} onChange={(e) => setCat(e.target.value)} placeholder="Pick or type" />
          <datalist id="b-cats">{pickable.map((c) => <option key={c} value={c} />)}</datalist>
        </div>
      )}
      <div className="w-32">
        <label className="label" htmlFor="b-lim">Monthly limit</label>
        <input id="b-lim" className="field" inputMode="decimal" value={lim} autoFocus onChange={(e) => setLim(e.target.value)} />
      </div>
      <button className="btn-primary">Save</button>
      <button type="button" className="btn-ghost" onClick={() => setEditing(null)}>Cancel</button>
    </form>
  );

  const rows = budgets.map((b) => {
    const k = catKey(b.category), spent = monthSpend(k, cur), limit = Number(b.monthly_limit);
    return { b, k, spent, limit, pct: limit > 0 ? spent / limit : spent > 0 ? 2 : 0 };
  }).sort((a, b) => b.pct - a.pct);
  const totalLimit = rows.reduce((s, r) => s + r.limit, 0), totalSpent = rows.reduce((s, r) => s + r.spent, 0);

  return (
    <div className="space-y-4">
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {rows.length > 0 && (
        <p className="text-sm text-muted">Budgeted spending this month: <span className="font-medium text-ink tabular-nums">{fmtMoney(totalSpent)}</span> of <span className="tabular-nums">{fmtMoney(totalLimit)}</span> · {daysLeft} day{daysLeft === 1 ? "" : "s"} left</p>
      )}
      <ul className="space-y-2">
        {rows.map(({ b, k, spent, limit, pct }) => {
          const over = pct > 1, warn = !over && pct >= 0.8;
          const left = limit - spent;
          return (
            <li key={b.id} className="rounded-2xl border border-line bg-card p-4">
              <div className="flex items-baseline justify-between gap-2 text-sm">
                <span className="truncate font-medium"><EntityLink to={to.category(b.category)}>{b.category}</EntityLink></span>
                <span className="shrink-0 tabular-nums">{fmtMoney(spent)} <span className="text-muted">/ {fmtMoney(limit)}</span></span>
              </div>
              <div className="mt-2 h-2 rounded-full bg-accent-soft" role="progressbar" aria-label={`${b.category} budget used`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.round(pct * 100))}>
                <div className={`h-2 rounded-full ${over ? "bg-danger" : warn ? "bg-amber-500" : "bg-accent"}`} style={{ width: `${Math.min(100, pct * 100)}%` }} />
              </div>
              <p className={`mt-1 text-xs ${over ? "text-danger" : warn ? "text-amber-700 dark:text-amber-400" : "text-muted"}`}>
                {over ? `${fmtMoney(-left)} over` : `${fmtMoney(left)} left`} · {daysLeft} day{daysLeft === 1 ? "" : "s"} left{!over && daysLeft > 0 && left > 0 ? ` · about ${fmtMoney(left / daysLeft)}/day` : ""}
              </p>
              <p className="mt-1 text-xs text-muted tabular-nums">Before: {prior.map((mo) => `${monthName(mo)} ${fmtMoney(monthSpend(k, mo))}`).join(" · ")}</p>
              {editing === b.id ? editor(b.id) : (
                <div className="mt-2 flex gap-3 text-xs">
                  <button className="text-muted hover:text-ink" onClick={() => startEdit(b.id, b.category, String(limit))}>Edit limit</button>
                  <button className="text-danger" onClick={() => { if (confirm(`Remove the ${b.category} budget?`)) void run(() => deleteBudget(b.id)); }}>Remove</button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {rows.length === 0 && editing !== "new" && <p className="rounded-2xl border border-line bg-card p-4 text-sm text-muted">No budgets yet. Add one below, or start from what you have been spending.</p>}

      {editing === "new"
        ? <div className="rounded-2xl border border-line bg-card p-4"><h2 className="text-sm font-semibold">New budget</h2>{editor(null)}</div>
        : <button className="btn-primary" disabled={open.length === 0 && names.size === 0} onClick={() => startEdit("new", "", "")}>Add budget</button>}

      {suggestions.length > 0 && (
        <section className="rounded-2xl border border-line bg-card p-4">
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold">Suggested starting budgets</h2>
              <p className="text-xs text-muted">{histMonths.length ? `Average of the last ${histMonths.length} month${histMonths.length === 1 ? "" : "s"} with spending` : "No earlier months yet, so this is this month's pace"}, rounded up.</p>
            </div>
            <button className="btn-ghost shrink-0 !px-3 text-xs" onClick={() => void run(() => saveBudgets(suggestions.map((s) => ({ category: s.cat, monthly_limit: s.limit }))))}>Add all {suggestions.length}</button>
          </div>
          <ul className="mt-2 divide-y divide-line">
            {suggestions.map((s) => (
              <li key={s.cat} className="flex items-center gap-3 py-2 text-sm">
                <span className="min-w-0 flex-1 truncate">{s.cat}</span>
                <span className="shrink-0 tabular-nums">{fmtMoney(s.limit)}</span>
                <button className="shrink-0 text-xs text-accent" aria-label={`Add ${s.cat} budget of ${fmtMoney(s.limit)}`} onClick={() => void run(() => saveBudgets([{ category: s.cat, monthly_limit: s.limit }]))}>Add</button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
