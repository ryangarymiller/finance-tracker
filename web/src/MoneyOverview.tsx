import { useEffect, useState } from "react";
import EntityLink from "./EntityLink";
import { to } from "./links";
import MoneyNetWorth from "./MoneyNetWorth";
import MoneyHoldings from "./MoneyHoldings";
import {
  type Account, type Recurring, type Txn, addDays, daysBetween, errText, fetchTxns, fmtMoney, isDebt,
  monthOf, monthlyEquiv, shiftMonth, todayStr,
} from "./moneyData";

const isTransfer = (t: Txn) => t.category?.toLowerCase() === "transfer";
function totals(ts: Txn[]) {
  let spend = 0, income = 0;
  const cats = new Map<string, number>();
  for (const t of ts) {
    if (isTransfer(t)) continue; // moving money between your own accounts isn't spending
    if (t.amount < 0) { spend -= t.amount; const c = t.category || "Uncategorized"; cats.set(c, (cats.get(c) ?? 0) - t.amount); }
    else income += t.amount;
  }
  return { spend, income, net: income - spend, cats };
}

export default function MoneyOverview(props: { accounts: Account[]; recurring: Recurring[]; refreshKey: number }) {
  const [txns, setTxns] = useState<Txn[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const today = todayStr(), cur = monthOf(today), prev = shiftMonth(cur, -1);

  useEffect(() => {
    fetchTxns({ from: `${prev}-01`, toExclusive: `${shiftMonth(cur, 1)}-01` })
      .then(setTxns).catch((e) => setErr(errText(e)));
  }, [prev, cur, props.refreshKey]);

  if (err) return <p role="alert" className="text-sm text-danger">{err}</p>;
  if (!txns) return <p className="text-sm text-muted">Loading…</p>;

  const a = totals(txns.filter((t) => monthOf(t.posted) === cur));
  const b = totals(txns.filter((t) => monthOf(t.posted) === prev));
  const cats = [...a.cats.entries()].sort((x, y) => y[1] - x[1]);
  const max = Math.max(1, ...cats.map((c) => c[1]), ...[...b.cats.values()]);
  const horizon = addDays(today, 14);
  const upcoming = props.recurring.filter((r) => r.active && r.next_due && r.next_due <= horizon)
    .sort((x, y) => x.next_due!.localeCompare(y.next_due!));
  const accts = props.accounts.filter((x) => !x.archived);
  // Only USD accounts with a known balance count; cards and loans subtract.
  const counted = accts.filter((x) => x.balance != null && x.currency === "USD");
  const assets = counted.filter((x) => !isDebt(x)).reduce((s, x) => s + x.balance!, 0);
  const debts = counted.filter(isDebt).reduce((s, x) => s + x.balance!, 0);
  const acctName = (id: number | null) => props.accounts.find((x) => x.id === id)?.name;

  const stat = (label: string, cv: number, pv: number, goodWhenUp: boolean) => {
    const d = cv - pv;
    return (
      <div className="rounded-2xl border border-line bg-card p-3">
        <p className="text-xs uppercase tracking-wide text-muted">{label}</p>
        <p className="mt-1 text-lg font-semibold tabular-nums">{fmtMoney(cv)}</p>
        <p className={`text-xs tabular-nums ${d === 0 ? "text-muted" : (d > 0) === goodWhenUp ? "text-accent" : "text-danger"}`}>
          {d === 0 ? "same as" : `${d > 0 ? "+" : "−"}${fmtMoney(Math.abs(d))} vs`} last month
        </p>
      </div>
    );
  };

  return (
    <div className="space-y-4">
      <MoneyNetWorth accounts={props.accounts} />
      <MoneyHoldings accounts={props.accounts} />
      <div className="grid grid-cols-3 gap-2">
        {stat("Spending", a.spend, b.spend, false)}
        {stat("Income", a.income, b.income, true)}
        {stat("Net", a.net, b.net, true)}
      </div>

      <section className="rounded-2xl border border-line bg-card p-4">
        <h2 className="mb-3 text-sm font-semibold">Spending by category · this month</h2>
        {cats.length === 0 && <p className="text-sm text-muted">No spending recorded this month.</p>}
        <ul className="space-y-3">
          {cats.map(([c, v]) => (
            <li key={c}>
              <div className="flex justify-between gap-2 text-sm">
                <span className="truncate"><EntityLink to={to.category(c === "Uncategorized" ? "__none" : c)}>{c}</EntityLink></span>
                <span className="shrink-0 tabular-nums">{fmtMoney(v)} <span className="text-xs text-muted">(last {fmtMoney(b.cats.get(c) ?? 0)})</span></span>
              </div>
              <div className="mt-1 h-2 rounded-full bg-accent-soft" role="img" aria-label={`${c} ${fmtMoney(v)}`}>
                <div className="h-2 rounded-full bg-accent" style={{ width: `${(v / max) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      </section>

      <section className="rounded-2xl border border-line bg-card p-4">
        <h2 className="mb-2 text-sm font-semibold">Due in the next 14 days</h2>
        {upcoming.length === 0 && <p className="text-sm text-muted">Nothing due.</p>}
        <ul className="divide-y divide-line">
          {upcoming.map((r) => {
            const d = daysBetween(today, r.next_due!);
            return (
              <li key={r.id} className="flex items-center gap-3 py-2 text-sm">
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{r.name}{r.autopay && <span className="ml-2 text-xs text-muted">autopay</span>}</span>
                  <span className={`block text-xs ${d < 0 ? "text-danger" : "text-muted"}`}>
                    {d < 0 ? `${-d} day${d === -1 ? "" : "s"} overdue` : d === 0 ? "today" : `in ${d} day${d === 1 ? "" : "s"}`} · {r.next_due}{r.account_id != null && acctName(r.account_id) ? <> · <EntityLink to={to.account(r.account_id)}>{acctName(r.account_id)}</EntityLink></> : null}
                  </span>
                </span>
                <span className="shrink-0 tabular-nums">{r.amount != null ? fmtMoney(r.amount) : "—"}</span>
              </li>
            );
          })}
        </ul>
        {props.recurring.some((r) => r.active && r.amount != null) && (
          <p className="mt-2 text-xs text-muted">All tracked bills and subscriptions: about {fmtMoney(props.recurring.filter((r) => r.active && r.amount != null).reduce((s, r) => s + monthlyEquiv(r.amount!, r.cadence), 0))} / month.</p>
        )}
      </section>

      <section className="rounded-2xl border border-line bg-card p-4">
        <h2 className="mb-2 text-sm font-semibold">Accounts</h2>
        {accts.length === 0 && <p className="text-sm text-muted">No accounts yet.</p>}
        {counted.length > 0 && (
          <dl className="mb-2 grid grid-cols-3 gap-2 text-center">
            <div className="rounded-xl bg-paper px-2 py-2"><dt className="text-xs text-muted">Have</dt><dd className="font-semibold tabular-nums">{fmtMoney(assets)}</dd></div>
            <div className="rounded-xl bg-paper px-2 py-2"><dt className="text-xs text-muted">Owe</dt><dd className="font-semibold tabular-nums">{fmtMoney(debts)}</dd></div>
            <div className="rounded-xl bg-paper px-2 py-2"><dt className="text-xs text-muted">Net worth</dt><dd className={`font-semibold tabular-nums ${assets - debts < 0 ? "text-danger" : ""}`}>{fmtMoney(assets - debts)}</dd></div>
          </dl>
        )}
        <ul className="divide-y divide-line">
          {accts.map((x) => (
            <li key={x.id} className="flex items-center gap-3 py-2 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block truncate"><EntityLink to={to.account(x.id)}>{x.name}</EntityLink></span>
                <span className="block text-xs text-muted">{x.type}{x.balance_at ? ` · as of ${new Date(x.balance_at).toLocaleDateString()}` : ""}</span>
              </span>
              <span className={`shrink-0 tabular-nums ${isDebt(x) && x.balance ? "text-danger" : ""}`}>{x.balance != null ? `${isDebt(x) && x.balance ? "−" : ""}${fmtMoney(x.balance, x.currency)}` : "—"}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
