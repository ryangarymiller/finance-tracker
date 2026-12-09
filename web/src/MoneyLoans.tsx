import { useCallback, useEffect, useState } from "react";
import { type Account, type Txn, addDays, errText, fetchTxns, fmtMoney, todayStr } from "./moneyData";
import { type DetailsX, detectPayments, loanAccounts, loanTerms, mergeDetails, monthsText, payoff } from "./moneyExtras";

export default function MoneyLoans(props: { accounts: Account[]; onChange: () => Promise<void> }) {
  const [txns, setTxns] = useState<Txn[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    fetchTxns({ from: addDays(todayStr(), -190), negativeOnly: true }).then(setTxns).catch((e) => { setErr(errText(e)); setTxns([]); });
  }, []);
  if (!txns) return <p className="text-sm text-muted">Loading…</p>;
  const loans = loanAccounts(props.accounts);
  const detected = detectPayments(loans, txns);
  const total = loans.reduce((s, a) => s + (a.balance ?? 0), 0);
  return (
    <div className="space-y-3">
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {loans.length === 0 && <p className="rounded-2xl border border-line bg-card p-4 text-sm text-muted">No loan accounts. Connect a lender, or add an account of type loan on the Accounts tab.</p>}
      {loans.length > 1 && <p className="text-sm text-muted">Total owed: <span className="font-medium tabular-nums text-ink">{fmtMoney(total)}</span></p>}
      {loans.map((a) => <Loan key={a.id} a={a} det={detected.get(a.id) ?? null} onChange={props.onChange} />)}
    </div>
  );
}

function Loan(props: { a: Account; det: { amount: number; merchant: string } | null; onChange: () => Promise<void> }) {
  const { a } = props;
  const t = loanTerms(a, props.det?.amount ?? null);
  const bal = a.balance ?? 0;
  const [extra, setExtra] = useState(() => String(Math.max(25, Math.round((t.payment ?? 100) * 0.25 / 25) * 25)));
  const [edit, setEdit] = useState(false);
  const [rate, setRate] = useState(""), [pay, setPay] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const d = (a.details ?? {}) as DetailsX;
  const startEdit = useCallback(() => { setRate(d.rate_override != null ? String(d.rate_override) : t.rate != null ? String(t.rate) : ""); setPay(d.payment_override != null ? String(d.payment_override) : t.payment != null ? String(t.payment) : ""); setEdit(true); }, [d, t.rate, t.payment]);

  async function save() {
    const parse = (s: string) => (s.trim() === "" ? null : Number(s.replace(/[$,%]/g, "")));
    const r = parse(rate), p = parse(pay);
    if ((r != null && (!Number.isFinite(r) || r < 0 || r > 100)) || (p != null && (!Number.isFinite(p) || p < 0))) return setErr("Enter plain numbers: rate in percent, payment in dollars.");
    try { await mergeDetails(a.id, { rate_override: r, payment_override: p }); setErr(null); setEdit(false); await props.onChange(); }
    catch (e) { setErr(errText(e)); }
  }

  const rateKnown = t.rate != null;
  const base = t.payment != null ? payoff(bal, t.rate ?? 0, t.payment) : null;
  const x = Number(extra.replace(/[$,]/g, ""));
  const faster = t.payment != null && Number.isFinite(x) && x > 0 ? payoff(bal, t.rate ?? 0, t.payment + x) : null;
  const src = (s: string | null) => (s === "you" ? "set by you" : s === "bank" ? "from the bank" : s === "detected" ? "detected" : "");

  return (
    <section className="rounded-2xl border border-line bg-card p-4">
      <div className="flex items-start gap-3">
        <span className="min-w-0 flex-1">
          <h2 className="truncate font-medium">{a.name}</h2>
          <p className="text-xs text-muted">{[a.institution, a.subtype].filter(Boolean).join(" · ")}</p>
        </span>
        <span className="shrink-0 text-lg font-semibold tabular-nums">{fmtMoney(bal, a.currency)}</span>
      </div>

      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
        <div className="rounded-xl bg-paper px-3 py-2">
          <dt className="text-xs text-muted">Interest rate</dt>
          <dd className="font-semibold tabular-nums">{rateKnown ? `${t.rate}%` : "unknown"}</dd>
          {t.rateSource && <dd className="text-xs text-muted">{src(t.rateSource)}</dd>}
        </div>
        <div className="rounded-xl bg-paper px-3 py-2">
          <dt className="text-xs text-muted">Monthly payment</dt>
          <dd className="font-semibold tabular-nums">{t.payment != null ? fmtMoney(t.payment) : "unknown"}</dd>
          {t.paymentSource && <dd className="truncate text-xs text-muted">{src(t.paymentSource)}{t.paymentSource === "detected" && props.det ? ` · ${props.det.merchant}` : ""}</dd>}
        </div>
      </dl>
      {d.next_payment_due_date && <p className="mt-2 text-xs text-muted">Next payment due {d.next_payment_due_date}{d.expected_payoff_date ? ` · bank expects payoff ${d.expected_payoff_date}` : ""}</p>}

      {base === null && <p className="mt-3 text-sm text-muted">Enter a monthly payment to see a payoff projection.</p>}
      {base === "never" && <p className="mt-3 text-sm text-danger">At {fmtMoney(t.payment!)} a month the payment does not cover the interest, so the balance would not shrink.</p>}
      {base && base !== "never" && (
        <div className="mt-3 rounded-xl bg-accent-soft p-3 text-sm">
          <p>Paid off in <span className="font-semibold">{monthsText(base.months)}</span> ({new Date(Date.UTC(+todayStr().slice(0, 4), +todayStr().slice(5, 7) - 1 + base.months, 15)).toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" })}) at the current payment{rateKnown ? `, about ${fmtMoney(base.interest)} in interest` : ""}.</p>
          {!rateKnown && <p className="mt-1 text-xs text-muted">No rate known, so this assumes 0% interest. Add the rate for a real figure.</p>}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <label htmlFor={`x-${a.id}`} className="text-xs text-muted">Add</label>
            <span className="flex items-center gap-1"><span className="text-muted">$</span>
              <input id={`x-${a.id}`} className="field !w-20 !py-1" inputMode="decimal" value={extra} onChange={(e) => setExtra(e.target.value)} /></span>
            <span className="text-xs text-muted">per month</span>
          </div>
          {faster && faster !== "never" && (
            <p className="mt-2">Pay off <span className="font-semibold">{monthsText(base.months - faster.months) || "0 mo"} sooner</span>
              {rateKnown && base.interest - faster.interest > 0.5 ? <>, saving about <span className="font-semibold">{fmtMoney(base.interest - faster.interest)}</span> interest</> : null}.</p>
          )}
        </div>
      )}

      {edit ? (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <div className="w-28"><label className="label" htmlFor={`r-${a.id}`}>Rate %</label>
            <input id={`r-${a.id}`} className="field" inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} autoFocus /></div>
          <div className="w-32"><label className="label" htmlFor={`p-${a.id}`}>Payment / month</label>
            <input id={`p-${a.id}`} className="field" inputMode="decimal" value={pay} onChange={(e) => setPay(e.target.value)} /></div>
          <button className="btn-primary">Save</button>
          <button type="button" className="btn-ghost" onClick={() => setEdit(false)}>Cancel</button>
          <p className="w-full text-xs text-muted">Leave a box empty to go back to the bank's or detected figure.</p>
        </form>
      ) : <button className="mt-3 text-xs text-accent" onClick={startEdit}>{rateKnown ? "Edit rate or payment" : "Enter the rate"}</button>}
      {err && <p role="alert" className="mt-2 text-sm text-danger">{err}</p>}
    </section>
  );
}
