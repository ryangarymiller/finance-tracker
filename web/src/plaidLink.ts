import { supabase } from "./supabase";

// Plaid Link runs in Plaid's own iframe; the browser only ever sees the short-lived
// link and public tokens. The server swaps the public token for the real
// (encrypted-at-rest) access token, so it never reaches the browser.

export type PlaidItem = {
  id: number; institution_name: string | null; products: string[];
  status: "ok" | "relink" | "error"; error: string | null; last_sync: string | null; created_at: string;
};
export type LinkMode = "bank" | "loan" | "invest";

type Handler = { open: () => void; destroy: () => void };
type PlaidGlobal = { create: (cfg: Record<string, unknown>) => Handler };
declare global { interface Window { Plaid?: PlaidGlobal } }

const SCRIPT = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";
const RESUME_KEY = "fintrack-plaid-link";   // link token + mode, kept across a bank's OAuth redirect

export async function fetchItems(): Promise<PlaidItem[]> {
  const { data, error } = await supabase.from("plaid_item")
    .select("id,institution_name,products,status,error,last_sync,created_at").order("id");
  if (error) throw new Error(error.message);
  return (data ?? []) as PlaidItem[];
}

async function api<T>(action: string, body: Record<string, unknown>): Promise<T> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new Error("Signed out. Sign in again.");
  let resp: Response;
  try {
    resp = await fetch(`/api/plaid/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Couldn't reach the Finance Tracker server.");
  }
  const out = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(out.error || `Request failed (${resp.status}).`);
  return out as T;
}

export const syncNow = (item?: number) => api("sync", item == null ? {} : { item });
export const disconnect = (item: number) => api("remove", { item });

let loading: Promise<PlaidGlobal> | null = null;
function loadPlaid(): Promise<PlaidGlobal> {
  if (window.Plaid) return Promise.resolve(window.Plaid);
  loading ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = SCRIPT;
    s.onload = () => (window.Plaid ? resolve(window.Plaid) : reject(new Error("Plaid didn't load.")));
    s.onerror = () => { loading = null; reject(new Error("Couldn't load Plaid. Check the connection.")); };
    document.head.appendChild(s);
  });
  return loading;
}

export type LinkResult = { institution: string } | null;   // null: closed without connecting

// `item` set: update mode (logging back in to a connected bank). Its public
// token needn't be exchanged; the stored access token keeps working.
function run(token: string, item: number | null, receivedRedirectUri?: string): Promise<LinkResult> {
  return loadPlaid().then((Plaid) => new Promise<LinkResult>((resolve, reject) => {
    const h = Plaid.create({
      token,
      ...(receivedRedirectUri ? { receivedRedirectUri } : {}),
      onSuccess: (publicToken: string, meta: { institution?: { name?: string; institution_id?: string } }) => {
        sessionClear();
        h.destroy();
        if (item != null) {
          syncNow(item).then(() => resolve({ institution: meta.institution?.name ?? "Bank" }), reject);
          return;
        }
        api<{ institution_name: string }>("exchange", { public_token: publicToken, institution: meta.institution ?? null })
          .then((r) => resolve({ institution: r.institution_name }), reject);
      },
      onExit: (err: { display_message?: string; error_message?: string } | null) => {
        sessionClear();
        h.destroy();
        if (err) reject(new Error(err.display_message || err.error_message || "Plaid closed with an error."));
        else resolve(null);
      },
    });
    h.open();
  }));
}

function sessionClear() { try { localStorage.removeItem(RESUME_KEY); } catch { /* storage off */ } }

/** Open Link for a new bank (`mode`) or to log back in to `item`. */
export async function connect(mode: LinkMode, item?: number): Promise<LinkResult> {
  const { link_token } = await api<{ link_token: string }>("link-token", item == null ? { mode } : { item });
  try { localStorage.setItem(RESUME_KEY, JSON.stringify({ token: link_token, item: item ?? null })); }
  catch { /* OAuth banks then just restart */ }
  return run(link_token, item ?? null);
}

/** True when a bank's own login page has just sent the user back to this app. */
export const isOAuthReturn = () => window.location.pathname === "/plaid-oauth";

/** Finish a Link session after the bank's OAuth page, then tidy the URL. */
export async function resumeOAuth(): Promise<LinkResult> {
  let saved: { token?: string; item?: number | null } = {};
  try { saved = JSON.parse(localStorage.getItem(RESUME_KEY) || "{}"); } catch { /* none */ }
  const here = window.location.href;
  window.history.replaceState(null, "", "/#/accounts");
  if (!saved.token) throw new Error("The bank login finished, but this browser lost the Plaid session. Start the connection again from this device.");
  return run(saved.token, saved.item ?? null, here);
}
