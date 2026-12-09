import { useMemo, useState } from "react";
import { type Account, errText, existingHashes, fmtMoney, insertTxns } from "./moneyData";
import { type DateFmt, type Mapping, detectColumns, detectDateFmt, parseCsv, parseRows, withHashes } from "./csvImport";

const NONE = -1;
type Result = { imported: number; dupes: number; bad: { line: number; reason: string }[] };

export default function MoneyImport(props: { accounts: Account[]; onDone: () => void }) {
  const accounts = props.accounts.filter((a) => !a.archived);
  const [accountId, setAccountId] = useState<number | "">(accounts[0]?.id ?? "");
  const [fileName, setFileName] = useState("");
  const [rows, setRows] = useState<string[][] | null>(null);
  const [hasHeader, setHasHeader] = useState(true);
  const [map, setMap] = useState<Mapping>({ date: NONE, desc: NONE, amount: NONE, debit: NONE, credit: NONE, category: NONE });
  const [fmt, setFmt] = useState<DateFmt>("mdy");
  const [flip, setFlip] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);

  async function pick(f: File | undefined) {
    setErr(null); setResult(null);
    if (!f) return;
    try {
      const parsed = parseCsv(await f.text());
      if (parsed.length < 2) throw new Error("That file has no data rows.");
      setFileName(f.name); setRows(parsed);
      const m = detectColumns(parsed[0]);
      setMap(m);
      setFmt(detectDateFmt(parsed.slice(1, 50).map((r) => r[m.date] ?? "")));
    } catch (e) { setRows(null); setErr(errText(e)); }
  }
  function setHeader(v: boolean) {
    setHasHeader(v);
    if (rows && v) setMap(detectColumns(rows[0]));
  }

  const usesSplit = map.amount === NONE;
  const ready = map.date >= 0 && map.desc >= 0 && (map.amount >= 0 || map.debit >= 0 || map.credit >= 0);
  const parsed = useMemo(() => (rows && ready ? parseRows(rows, hasHeader, map, fmt, flip) : null), [rows, ready, hasHeader, map, fmt, flip]);
  const cols = rows ? Math.max(...rows.slice(0, 20).map((r) => r.length)) : 0;
  const colName = (i: number) => (hasHeader && rows?.[0][i] ? rows[0][i] : `Column ${i + 1}`);

  async function run() {
    if (!parsed || accountId === "") return;
    setBusy(true); setErr(null);
    try {
      const hashed = await withHashes(accountId, parsed.good);
      let dupes = 0, imported = 0;
      if (hashed.length) {
        const dates = hashed.map((t) => t.posted).sort();
        const have = await existingHashes(accountId, dates[0], dates[dates.length - 1]);
        const fresh = hashed.filter((t) => !have.has(t.import_hash));
        dupes = hashed.length - fresh.length; imported = fresh.length;
        await insertTxns(fresh.map((t) => ({
          account_id: accountId, posted: t.posted, amount: t.amount, description: t.description,
          merchant: t.merchant, category: t.category, source: "csv", import_hash: t.import_hash,
        })));
      }
      setResult({ imported, dupes, bad: parsed.bad });
      setRows(null); setFileName("");
      props.onDone();
    } catch (e) { setErr(errText(e)); }
    setBusy(false);
  }

  const sel = (label: string, key: keyof Mapping, optional = true) => (
    <div>
      <label className="label" htmlFor={`m-${key}`}>{label}</label>
      <select id={`m-${key}`} className="field" value={map[key]} onChange={(e) => setMap({ ...map, [key]: Number(e.target.value) })}>
        {optional && <option value={NONE}>(none)</option>}
        {!optional && map[key] === NONE && <option value={NONE}>Choose…</option>}
        {Array.from({ length: cols }, (_, i) => <option key={i} value={i}>{colName(i)}</option>)}
      </select>
    </div>
  );

  if (accounts.length === 0) return <p className="text-sm text-muted">Add an account first (Accounts tab), then import its CSV here.</p>;

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-line bg-card p-4">
        <p className="mb-3 text-sm text-muted">Download a CSV from your bank and load it here. It is read in your browser; only the parsed transactions are saved.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="label" htmlFor="imp-acct">Account</label>
            <select id="imp-acct" className="field" value={accountId} onChange={(e) => setAccountId(Number(e.target.value))}>
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}{a.last4 ? ` ••${a.last4}` : ""}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="imp-file">CSV file</label>
            <input id="imp-file" type="file" accept=".csv,text/csv,text/plain" className="field" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; void pick(f); }} />
          </div>
        </div>
      </div>

      {err && <p role="alert" className="text-sm text-danger">{err}</p>}

      {result && (
        <div className="rounded-2xl border border-line bg-accent-soft p-4 text-sm" role="status">
          <p className="font-medium">Imported {result.imported}, skipped {result.dupes} duplicate{result.dupes === 1 ? "" : "s"}.</p>
          {result.bad.length > 0 && <BadList bad={result.bad} />}
        </div>
      )}

      {rows && (
        <div className="rounded-2xl border border-line bg-card p-4">
          <p className="mb-3 text-sm"><span className="font-medium">{fileName}</span> <span className="text-muted">· {rows.length - (hasHeader ? 1 : 0)} rows</span></p>
          <label className="mb-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={hasHeader} onChange={(e) => setHeader(e.target.checked)} /> First row is a header</label>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {sel("Date", "date", false)}
            {sel("Description", "desc", false)}
            {sel("Amount", "amount")}
            {usesSplit && sel("Debit (out)", "debit")}
            {usesSplit && sel("Credit (in)", "credit")}
            {sel("Category", "category")}
            <div>
              <label className="label" htmlFor="m-fmt">Date format</label>
              <select id="m-fmt" className="field" value={fmt} onChange={(e) => setFmt(e.target.value as DateFmt)}>
                <option value="mdy">MM/DD/YYYY or M/D/YY</option>
                <option value="dmy">DD/MM/YYYY</option>
                <option value="iso">YYYY-MM-DD</option>
              </select>
            </div>
          </div>
          {!usesSplit && (
            <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={flip} onChange={(e) => setFlip(e.target.checked)} /> Amounts are positive for spending (flip sign)</label>
          )}
          {!ready && <p className="mt-3 text-sm text-muted">Pick the date, description and amount columns to see a preview.</p>}
        </div>
      )}

      {parsed && (
        <div className="rounded-2xl border border-line bg-card p-4">
          <p className="mb-2 text-sm font-medium">Preview <span className="font-normal text-muted">(first {Math.min(20, parsed.good.length)} of {parsed.good.length} as they will be saved)</span></p>
          <ul className="divide-y divide-line">
            {parsed.good.slice(0, 20).map((t) => (
              <li key={t.line} className="flex items-start gap-3 py-2 text-sm">
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{t.merchant}</span>
                  <span className="block truncate text-xs text-muted">{t.posted} · {t.description}{t.category ? ` · ${t.category}` : ""}</span>
                </span>
                <span className={`shrink-0 tabular-nums ${t.amount < 0 ? "" : "text-accent"}`}>{fmtMoney(t.amount)}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted">Negative = money out. If spending shows as positive, tick the flip option.</p>
          {parsed.bad.length > 0 && (
            <div className="mt-3 text-sm"><p className="text-danger">{parsed.bad.length} row{parsed.bad.length === 1 ? "" : "s"} can't be read and will be skipped:</p><BadList bad={parsed.bad} /></div>
          )}
          <button className="btn-primary mt-4" disabled={busy || parsed.good.length === 0} onClick={() => void run()}>
            {busy ? "Importing…" : `Import ${parsed.good.length} transactions`}
          </button>
        </div>
      )}
    </div>
  );
}

function BadList({ bad }: { bad: { line: number; reason: string }[] }) {
  return (
    <ul className="mt-1 max-h-40 list-disc overflow-auto pl-5 text-xs text-muted">
      {bad.slice(0, 100).map((b) => <li key={b.line}>Line {b.line}: {b.reason}</li>)}
      {bad.length > 100 && <li>…and {bad.length - 100} more</li>}
    </ul>
  );
}
