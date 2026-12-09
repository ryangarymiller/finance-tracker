import { useCallback, useEffect, useRef, useState } from "react";
import { connect, disconnect, fetchItems, isOAuthReturn, resumeOAuth, syncNow, type LinkMode, type LinkResult, type PlaidItem } from "./plaidLink";
import { errText, fmtMoney, type AccountDetails } from "./moneyData";

const MODES: { mode: LinkMode; label: string }[] = [
  { mode: "bank", label: "Bank or card" },
  { mode: "loan", label: "Loan" },
  { mode: "invest", label: "401k or investments" },
];
const POLL_MS = 10_000, POLL_FOR_MS = 4 * 60_000;

/** "APR 24.99% · min $35 due 2025-11-12" for a card or loan. */
export function termsText(d: AccountDetails): string {
  const rate = d.apr ?? d.interest_rate_percentage;
  const min = d.minimum_payment_amount ?? d.next_monthly_payment;
  return [
    rate != null && `${d.apr != null ? "APR " : ""}${rate}%`,
    min != null && `min ${fmtMoney(min)}${d.next_payment_due_date ? ` due ${d.next_payment_due_date}` : ""}`,
    min == null && d.next_payment_due_date && `due ${d.next_payment_due_date}`,
    d.expected_payoff_date && `payoff ${d.expected_payoff_date}`,
  ].filter(Boolean).join(" · ");
}

function ago(iso: string | null): string {
  if (!iso) return "not synced yet";
  const m = Math.round((Date.now() - Date.parse(iso)) / 60000);
  return m < 1 ? "synced just now" : m < 60 ? `synced ${m} min ago` : m < 48 * 60 ? `synced ${Math.round(m / 60)} h ago` : `synced ${Math.round(m / 1440)} days ago`;
}

/** Banks connected through Plaid: connect, re-login, sync, disconnect. */
export default function MoneyBanks(props: { onChange: () => Promise<void> }) {
  const [items, setItems] = useState<PlaidItem[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<number | null>(null);
  const pollUntil = useRef(0);
  const onChange = useRef(props.onChange);
  onChange.current = props.onChange;

  const refresh = useCallback(async () => {
    try { setItems(await fetchItems()); await onChange.current(); } catch (e) { setErr(errText(e)); setItems((x) => x ?? []); }
  }, []);

  // While a sync runs in the background on the server, refresh every few seconds.
  const poll = useCallback(() => { pollUntil.current = Date.now() + POLL_FOR_MS; }, []);
  useEffect(() => {
    const t = window.setInterval(() => { if (Date.now() < pollUntil.current) void refresh(); }, POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);

  const finished = useCallback((r: LinkResult) => {
    if (!r) return;
    setNote(`Connected ${r.institution}. Pulling accounts and up to 2 years of history. This page updates on its own over the next few minutes.`);
    poll();
    void refresh();
  }, [poll, refresh]);

  useEffect(() => {
    void refresh();
    if (isOAuthReturn()) {
      setBusy("connect");
      resumeOAuth().then(finished, (e) => setErr(errText(e))).finally(() => setBusy(null));
    }
  }, [refresh, finished]);

  async function act(key: string, f: () => Promise<void>) {
    setBusy(key); setErr(null); setNote(null);
    try { await f(); } catch (e) { setErr(errText(e)); } finally { setBusy(null); }
  }

  return (
    <section className="grid gap-3 rounded-2xl border border-line bg-card p-4">
      <div>
        <h2 className="font-semibold">Connected banks</h2>
        <p className="text-sm text-muted">Read-only through Plaid. Syncs a few times a day. Your bank password goes to the bank, never to this app.</p>
      </div>

      {items && items.length > 0 && (
        <ul className="divide-y divide-line">
          {items.map((it) => (
            <li key={it.id} className="grid gap-1 py-2 text-sm">
              <div className="flex items-start gap-2">
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{it.institution_name ?? "Bank"}</span>
                  <span className={`block text-xs ${it.status === "ok" ? "text-muted" : "text-danger"}`}>
                    {it.status === "relink" ? "Needs you to log in again" : it.status === "error" ? `Sync failed: ${it.error ?? "unknown error"}` : ago(it.last_sync)}
                  </span>
                </span>
                {it.status === "relink"
                  ? <button className="btn-primary shrink-0 !py-1 text-xs" disabled={busy != null}
                      onClick={() => void act(`relink-${it.id}`, async () => finished(await connect("bank", it.id)))}>Log in again</button>
                  : <button className="btn-ghost shrink-0 !py-1 text-xs" disabled={busy != null}
                      onClick={() => void act(`sync-${it.id}`, async () => { await syncNow(it.id); setNote("Syncing…"); poll(); })}>
                      {busy === `sync-${it.id}` ? "Starting…" : "Sync now"}</button>}
              </div>
              {confirm === it.id ? (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span>Disconnect {it.institution_name}? Its accounts and history stay, archived.</span>
                  <button className="text-danger underline" onClick={() => void act(`rm-${it.id}`, async () => { setConfirm(null); await disconnect(it.id); await refresh(); })}>Disconnect</button>
                  <button className="text-muted underline" onClick={() => setConfirm(null)}>Keep</button>
                </div>
              ) : (
                <button className="w-fit text-xs text-muted hover:text-ink" onClick={() => setConfirm(it.id)}>Disconnect</button>
              )}
            </li>
          ))}
        </ul>
      )}

      <div>
        <div className="label">Connect</div>
        <div className="flex flex-wrap gap-2">
          {MODES.map((m) => (
            <button key={m.mode} type="button" className="btn-ghost" disabled={busy != null}
              onClick={() => void act("connect", async () => finished(await connect(m.mode)))}>
              + {m.label}
            </button>
          ))}
        </div>
        <p className="mt-1 text-xs text-muted">Student loans and mortgages: pick your lender under Loan. Retirement accounts: use 401k or investments.</p>
      </div>
      {busy === "connect" && <p className="text-sm text-muted">Opening Plaid…</p>}
      {note && <p className="text-sm text-accent">{note}</p>}
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
    </section>
  );
}
