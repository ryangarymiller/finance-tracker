import { useEffect, useState } from "react";
import { type Account, fmtMoney } from "./moneyData";
import { type Holding, fetchHoldings } from "./moneyExtras";

const KIND: Record<string, string> = { equity: "Stocks", etf: "ETFs", "mutual fund": "Mutual funds", cash: "Cash", "fixed income": "Bonds", derivative: "Derivatives", cryptocurrency: "Crypto", loan: "Loans", other: "Other" };
const kindOf = (h: Holding) => (h.is_cash ? "Cash" : KIND[h.kind ?? "other"] ?? "Other");
const pct = (v: number, t: number) => (t > 0 ? Math.round((v / t) * 100) : 0);

function Bar(props: { frac: number }) {
  return (
    <div className="h-1.5 w-full rounded-full bg-paper" aria-hidden="true">
      <div className="h-1.5 rounded-full bg-accent" style={{ width: `${Math.max(2, Math.min(100, props.frac * 100))}%` }} />
    </div>
  );
}

/** Investment positions from Plaid. Hidden until holdings exist (many institutions report positions for brokerage accounts only). */
export default function MoneyHoldings(props: { accounts: Account[] }) {
  const [rows, setRows] = useState<Holding[] | null>(null);
  useEffect(() => { fetchHoldings().then(setRows).catch(() => setRows([])); }, []);
  if (!rows || rows.length === 0) return null;

  const total = rows.reduce((s, h) => s + h.value, 0);
  const invested = props.accounts.filter((a) => a.type === "investment" && !a.archived).reduce((s, a) => s + Number(a.balance ?? 0), 0);
  const withBasis = rows.filter((h) => h.cost_basis != null && h.cost_basis > 0);
  const basis = withBasis.reduce((s, h) => s + (h.cost_basis ?? 0), 0);
  const gain = withBasis.reduce((s, h) => s + h.value, 0) - basis;
  const alloc = new Map<string, number>();
  for (const h of rows) alloc.set(kindOf(h), (alloc.get(kindOf(h)) ?? 0) + h.value);
  const acctName = (id: number) => props.accounts.find((a) => a.id === id)?.name ?? "";

  return (
    <section className="rounded-2xl border border-line bg-card p-4">
      <h2 className="text-sm font-semibold">Holdings</h2>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{fmtMoney(total)}</p>
      {basis > 0 && (
        <p className={`text-xs tabular-nums ${gain >= 0 ? "text-accent" : "text-danger"}`}>
          {gain >= 0 ? "+" : "−"}{fmtMoney(Math.abs(gain))} vs cost basis ({gain >= 0 ? "+" : "−"}{Math.abs(Math.round((gain / basis) * 100))}%)
        </p>
      )}
      {invested > total + 1 && (
        <p className="mt-1 text-xs text-muted">
          Positions cover {fmtMoney(total)} of {fmtMoney(invested)} in investment accounts; the rest (such as workplace plans) reports a balance only.
        </p>
      )}

      <h3 className="mt-3 text-xs font-medium text-muted">Allocation</h3>
      <ul className="mt-1 space-y-2">
        {[...alloc].sort((a, b) => b[1] - a[1]).map(([k, v]) => (
          <li key={k}>
            <div className="flex justify-between text-sm"><span>{k}</span><span className="tabular-nums">{pct(v, total)}% · {fmtMoney(v)}</span></div>
            <Bar frac={v / total} />
          </li>
        ))}
      </ul>

      <h3 className="mt-3 text-xs font-medium text-muted">Positions</h3>
      <ul className="mt-1 divide-y divide-line">
        {rows.map((h) => {
          const g = h.cost_basis != null && h.cost_basis > 0 ? h.value - h.cost_basis : null;
          return (
            <li key={h.id} className="py-2 text-sm">
              <div className="flex items-baseline justify-between gap-2">
                <span className="min-w-0 truncate font-medium">{h.ticker || h.name}</span>
                <span className="shrink-0 tabular-nums">{fmtMoney(h.value)}</span>
              </div>
              <div className="flex items-baseline justify-between gap-2 text-xs text-muted">
                <span className="min-w-0 truncate">{h.ticker ? `${h.name} · ` : ""}{h.quantity.toLocaleString(undefined, { maximumFractionDigits: 4 })} sh{h.price != null ? ` @ ${fmtMoney(h.price)}` : ""} · {acctName(h.account_id)}</span>
                <span className={`shrink-0 tabular-nums ${g == null ? "" : g >= 0 ? "text-accent" : "text-danger"}`}>
                  {g == null ? "no cost basis" : `${g >= 0 ? "+" : "−"}${fmtMoney(Math.abs(g))}`}
                </span>
              </div>
              <div className="mt-1"><Bar frac={h.value / total} /></div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
