import { createClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL as string;
const key = import.meta.env.VITE_SUPABASE_ANON_KEY as string;

/** False when the build was made without SUPABASE_URL / SUPABASE_ANON_KEY in .env. */
export const configured = Boolean(url && key);

export const supabase = createClient(
  url || "http://localhost:54321",
  key || "missing-anon-key",
  { auth: { persistSession: configured, autoRefreshToken: configured } },
);
