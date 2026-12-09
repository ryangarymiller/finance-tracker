import { useEffect, useState } from "react";
import type { Session } from "@supabase/supabase-js";
import { configured, supabase } from "./supabase";
import Login from "./Login";
import Money from "./Money";
import ThemePicker from "./ThemePicker";

export default function App() {
  const [session, setSession] = useState<Session | null | undefined>(configured ? undefined : null);
  const [themeOpen, setThemeOpen] = useState(false);

  useEffect(() => {
    if (!configured) return;
    supabase.auth.getSession().then(({ data }) => setSession(data.session));
    const { data } = supabase.auth.onAuthStateChange((_e, s) => setSession(s));
    return () => data.subscription.unsubscribe();
  }, []);

  if (!configured) {
    return (
      <div className="mx-auto max-w-md px-4 py-16">
        <h1 className="mb-2 text-lg font-semibold">Finance Tracker is not configured</h1>
        <p className="text-sm text-muted">
          This build has no Supabase connection. Set <code>SUPABASE_URL</code> and <code>SUPABASE_ANON_KEY</code> in
          the <code>.env</code> file at the repository root, then run <code>npm run build</code> again.
        </p>
      </div>
    );
  }
  if (session === undefined) return null;
  if (!session) return <Login />;

  return (
    <div className="mx-auto max-w-5xl px-4 pb-16">
      <header className="flex items-center justify-between gap-3 py-4">
        <div className="text-lg font-semibold">Finance Tracker</div>
        <div className="flex items-center gap-2">
          <button className="btn-ghost" aria-expanded={themeOpen} onClick={() => setThemeOpen((v) => !v)}>Theme</button>
          <button className="btn-ghost" onClick={() => supabase.auth.signOut()}>Sign out</button>
        </div>
      </header>
      {themeOpen && <div className="mb-4 rounded-2xl border border-line bg-card px-4 pb-3"><ThemePicker /></div>}
      <Money />
    </div>
  );
}
