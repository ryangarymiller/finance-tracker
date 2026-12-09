import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// One shared .env at the repository root configures both the server and this build.
// SUPABASE_URL and SUPABASE_ANON_KEY (the public "anon" key, never a service key) are
// baked into the bundle; FINTRACK_TIMEZONE is optional (default: the browser's zone).
const ROOT = fileURLToPath(new URL("..", import.meta.url));

// Production builds ship a strict Content-Security-Policy: only this origin, the
// Supabase project and Plaid Link. Dev mode skips it (hot reload needs inline scripts).
function csp(supabaseUrl: string, plaidApi: string): Plugin {
  const host = supabaseUrl ? new URL(supabaseUrl).host : "*.supabase.co";
  const policy = [
    "default-src 'self'",
    "script-src 'self' https://cdn.plaid.com",
    "frame-src https://cdn.plaid.com",
    "style-src 'self'",
    `img-src 'self' blob: data: https://${host}`,
    `connect-src 'self' https://${host} wss://${host} ${plaidApi}`,
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
  ].join("; ");
  return {
    name: "fintrack-csp",
    apply: "build",
    transformIndexHtml: (html) =>
      html.replace("<!--CSP-->", `<meta http-equiv="Content-Security-Policy" content="${policy}" />`),
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ROOT, "");
  const url = (env.SUPABASE_URL || env.VITE_SUPABASE_URL || "").trim().replace(/\/+$/, "");
  const key = (env.SUPABASE_ANON_KEY || env.VITE_SUPABASE_ANON_KEY || "").trim();
  if (!url || !key) {
    console.warn("\n[finance-tracker] SUPABASE_URL / SUPABASE_ANON_KEY are not set in .env: the build will run but show a setup message instead of the app.\n");
  }
  const plaidApi = `https://${env.PLAID_ENV === "sandbox" || !env.PLAID_ENV ? "sandbox" : env.PLAID_ENV}.plaid.com`;
  return {
    plugins: [react(), tailwindcss(), csp(url, plaidApi)],
    define: {
      "import.meta.env.VITE_SUPABASE_URL": JSON.stringify(url),
      "import.meta.env.VITE_SUPABASE_ANON_KEY": JSON.stringify(key),
      "import.meta.env.VITE_TIMEZONE": JSON.stringify((env.FINTRACK_TIMEZONE || "").trim()),
    },
    // `npm run dev` runs beside the Python server (default port 8080), which owns /api.
    server: { host: "127.0.0.1", port: 5173, proxy: { "/api": "http://127.0.0.1:8080" } },
  };
});
