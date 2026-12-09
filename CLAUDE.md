# Finance Tracker: instructions for an AI agent setting this up

You are helping a person who may not be technical install **Finance Tracker** on their own machine and
get it working. Work through the runbook below in order, run the commands yourself, check each step's
verification, and stop and ask the human only where a step says **HUMAN**. Explain what you are doing in plain
language. Do not skip verifications.

## What this project is

A self-hosted personal finance tracker for one user. Data lives in the user's own Supabase project (Postgres with
row-level security). A small Python server (standard library plus `cryptography`) serves the built React web app and
talks to Plaid (bank connections) and, optionally, Claude (reading receipts) and Gmail (receipt emails).

```
web/        React 18 + Vite + Tailwind 4 + supabase-js   (npm run build -> web/dist)
server/     fintrack/ (python3 -m fintrack ...), tests/, systemd/ unit examples, requirements.txt
supabase/   migrations/20250101000000_finance_tracker.sql   (the whole schema, one file)
.env.example  -> copy to .env (git-ignored); one file configures the server and the web build
README.md   the human-facing guide (more detail on each option)
```

Commands (run from `server/`): `python3 -m fintrack serve | sync | backfill | genkey | gmail-auth | receipts-scan`.

## Safety rules (always)

- **Never print, log, paste into chat, or commit secrets**: `.env`, `FINTRACK_PASSWORD`, `FINTRACK_MASTER_KEY`, the Plaid
  secret, `ANTHROPIC_API_KEY`, Google client secret, tokens. When you need to check that a variable is set, test for presence
  (`grep -c '^PLAID_SECRET=.' .env`) rather than showing the value. Never `cat .env`.
- **Never use or ask for the Supabase `service_role` key**, and never put it anywhere. Only the public `anon` / publishable
  key belongs in `.env`. The server refuses to start if `SUPABASE_SERVICE_ROLE_KEY` is set.
- **Never log or display financial data** (transactions, balances, receipt text, store names, amounts). Check results by counts
  and status, not contents.
- **Do not weaken row-level security** or edit the migration to loosen policies. Do not turn on sign-ups in Supabase.
- **Keep the server bound to loopback** (`FINTRACK_HOST=127.0.0.1`). To reach it from other devices use Tailscale Serve (step 11),
  **never** `tailscale funnel` and never bind to `0.0.0.0` without an HTTPS reverse proxy the user chose.
- **Ask before anything destructive or hard to undo**: deleting data, resetting the database, overwriting `.env`, `--apply` on
  `backfill`, changing the master key (that makes stored bank tokens unreadable), `tailscale serve reset`.
- Never commit. If the user asks you to, check `git status` first and make sure `.env` is not staged.
- Tell the user to store it somewhere other than this machine's database (a password manager).

## Who does what

**HUMAN-only steps** (ask for exactly these, one at a time, and tell them where to click):

| Step | Ask the human for |
|---|---|
| Supabase project | Create a free project at supabase.com. Then **Project Settings -> API**: paste the **Project URL** and the **anon / publishable key** (NOT service_role). Also: Authentication -> turn **off** "Allow new users to sign up". Authentication -> Users -> Add user -> Create new user (email + password, tick **Auto Confirm User**); ask for that email and password. |
| Run the migration | Either they paste `supabase/migrations/20250101000000_finance_tracker.sql` into the Supabase **SQL Editor** and press Run, or (if they have the Postgres connection string from Project Settings -> Database) you run it with `psql`. |
| Plaid keys | plaid.com dashboard -> Developers -> Keys: `client_id` and the secret for the environment they want. Start with **sandbox** (fake banks). Production (real banks) needs Plaid approval but not a paid plan: Plaid's free Trial plan covers up to 10 connected institutions (README, "What Plaid costs"). |
| Optional: receipt reading | Either an Anthropic API key (console.anthropic.com), or they install Claude Code on this machine and log in (`claude`). |
| Optional: Gmail receipts | Their own Google Cloud OAuth "Desktop app" client (README section "Scan Gmail for receipt emails"), then they approve the sign-in in their browser. |
| Optional: Tailscale | Install Tailscale on this machine and their phone, sign in to the same tailnet, enable MagicDNS + HTTPS certificates in the admin console. |

Collect secrets by asking the human to **paste them into `.env` themselves** when practical (open the file for them). If they
paste a value into the chat, put it in `.env` without echoing it back.

## Runbook

Work from the repository root unless a step says otherwise. After each step, run its **Verify** and fix problems before moving on.

### 1. Prerequisites
```bash
python3 --version          # needs 3.10 or newer
node --version             # needs 20 or newer
npm --version
git --version
```
Verify: versions are as required. If Python or Node is missing, help them install it for their OS (on macOS `brew install python node`;
on Debian/Ubuntu `sudo apt install python3 python3-venv python3-pip nodejs npm`, and install Node 20+ from nodesource if apt's is older).
This server uses `fcntl`: it runs on Linux and macOS (on Windows use WSL).

### 2. Python dependencies
```bash
cd server
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -c "import cryptography; print('cryptography ok')"
```
Verify: prints `cryptography ok`. Use `.venv/bin/python` instead of `python3` in every later command (or `source .venv/bin/activate`).
If pip says the environment is "externally managed", the venv above is the fix.

### 3. Create `.env`
```bash
cp -n .env.example .env
chmod 600 .env
```
Run `genkey` from `server/` (`cd server && .venv/bin/python -m fintrack genkey`) and put the 64-hex-character output in `.env` as
`FINTRACK_MASTER_KEY=` yourself, without showing it to the user in your summary. Then tell the user to back it up.
Verify: `grep -c '^FINTRACK_MASTER_KEY=.\{64\}$' .env` prints `1`.
**HUMAN**: Supabase project and user (table above). Fill `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `FINTRACK_EMAIL`, `FINTRACK_PASSWORD`.
Verify (presence only): `grep -c '^SUPABASE_URL=https://' .env` is `1`, and the other three have a non-empty value.
Timezone: set `FINTRACK_TIMEZONE` (e.g. `America/Chicago`) so the server and the web app agree on "today"; empty means UTC on the server and
the browser's zone in the web app.

### 4. Apply the database migration (**HUMAN** or `psql`)
Option A (default): ask the human to open Supabase -> SQL Editor, paste the file `supabase/migrations/20250101000000_finance_tracker.sql`, Run.
Option B: if they gave you the database connection string, `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f supabase/migrations/20250101000000_finance_tracker.sql`
(keep the string in an environment variable, not in a file or in chat). The migration is meant to run **once** on a fresh project; running it again
errors because the tables exist; do not "fix" that by dropping tables without asking.
Verify: in the Supabase **Table Editor** the tables `account`, `txn`, `receipt`, `plaid_item`, ... exist; or (if you have `psql`)
`psql "$DATABASE_URL" -c '\dt public.*'`.

### 5. Plaid keys (**HUMAN**)
Fill `PLAID_CLIENT_ID`, `PLAID_SECRET`, `PLAID_ENV` (`sandbox` unless they have production access) in `.env`. The secret must match the environment
(sandbox secret with `PLAID_ENV=sandbox`). Skip this step if they only want CSV import and manual accounts: the app then runs with bank connect off.
Verify: presence check as above.

### 6. Build the web app
```bash
cd web
npm install
npx tsc --noEmit
npm run build
```
Verify: `web/dist/index.html` exists. The build reads `SUPABASE_URL`/`SUPABASE_ANON_KEY` from the root `.env`; if it prints "SUPABASE_URL / SUPABASE_ANON_KEY are
not set", fix `.env` and rebuild (the Supabase URL and key are baked in at build time, so rebuild after changing them).

### 7. Run the tests
```bash
cd server && .venv/bin/python -m unittest discover -s tests
```
Verify: ends with `OK` (about 120 tests, no network, no database).

### 8. Start the server and check health
```bash
cd server
.venv/bin/python -m fintrack serve        # foreground; use a second terminal or step 10 for a background service
curl -s http://127.0.0.1:8080/api/health  # expect {"ok": true}
```
Verify: the health call prints `{"ok": true}` and the log says it is serving. Ask the human to open <http://127.0.0.1:8080>, sign in with the
user from step 3, and confirm they see the Overview. If bank connect is configured, **Accounts -> + Bank or card** opens Plaid Link; in sandbox pick
"First Platypus Bank" and sign in with `user_good` / `pass_good`.

### 9. First bank sync
After a bank is connected (the page pulls history in the background), run once:
```bash
cd server && .venv/bin/python -m fintrack sync
```
Verify: prints one line per bank with counts (`... accounts, +N ~N -N`) or `plaid: no banks connected`. Do not print the data itself. Optionally, later:
`python3 -m fintrack backfill` (dry run) then `--apply` after asking the user.

### 10. Keep it running and schedule the sync
- **Linux with systemd**: copy `server/systemd/finance-tracker.service`, `finance-tracker-sync.service`, `finance-tracker-sync.timer` to
  `/etc/systemd/system/`, edit `User=`, `WorkingDirectory=` and `ExecStart=` (use the venv's python: `<repo>/server/.venv/bin/python`), then
  `sudo systemctl daemon-reload && sudo systemctl enable --now finance-tracker.service finance-tracker-sync.timer`.
  Verify: `systemctl status finance-tracker.service` is active and the health call still works; `systemctl list-timers | grep finance`.
  (If you use sudo, tell the user what you are about to do first.)
- **macOS (launchd)**: create `~/Library/LaunchAgents/com.example.finance-tracker.plist` with `ProgramArguments` = `[<repo>/server/.venv/bin/python, -m, fintrack, serve]`,
  `WorkingDirectory` = `<repo>/server`, `RunAtLoad` and `KeepAlive` true; and a second agent for sync with `ProgramArguments` ending `sync` and `StartInterval` 14400.
  Load with `launchctl load ~/Library/LaunchAgents/<file>.plist`. Verify with the health call and `launchctl list | grep finance`.
- **No service manager (or the user prefers simple)**: document the manual run: keep a terminal open with `python -m fintrack serve`, and add a cron line
  `15 */4 * * * cd <repo>/server && .venv/bin/python -m fintrack sync >> sync.log 2>&1` (`crontab -e`; never write the log somewhere world-readable).

### 11. Optional: use it from the phone / anywhere with Tailscale (**HUMAN** for sign-in)
1. Check Tailscale is installed and signed in: `tailscale status` (do not log in or out on the user's behalf; ask them to). If it is not installed, tell them to install it
   from tailscale.com/download on this machine and on their phone, and sign in to the same account.
2. **HUMAN**: in the Tailscale admin console (login.tailscale.com/admin/dns) enable **MagicDNS** and **HTTPS Certificates**.
3. Publish privately inside the tailnet (the app stays on 127.0.0.1):
   ```bash
   tailscale serve --bg 8080
   tailscale serve status
   ```
   Verify: `tailscale serve status` shows an `https://<machine>.<tailnet>.ts.net` URL proxying to `http://127.0.0.1:8080`, and it says "(tailnet only)", not "Funnel on".
   Turn off with `tailscale serve reset` (ask first).
4. **Never run `tailscale funnel`.** It exposes the app to the public internet.
5. Config for the new URL: normally **none** (same origin; no allowed-origin setting; Supabase email+password login needs no redirect URL). Only for banks that use OAuth: set
   `PLAID_REDIRECT_URI=https://<that host>/plaid-oauth` in `.env`, restart the server, and have the user add the same URL under Plaid dashboard -> Developers -> API -> Allowed redirect URIs.
6. On the phone: open the URL, sign in, Add to Home Screen. The server machine must stay on and awake. On WSL see the README section (Tailscale on Windows is simplest).

### 12. Optional: reading receipts with Claude
Either set `ANTHROPIC_API_KEY` in `.env`, or have the user install Claude Code and log in (`claude`) on this machine and set `FINTRACK_CLAUDE_BACKEND=cli`.
Restart the server. Verify: the server log says `reading receipts with the api backend` (or `cli`); in the app **Receipts -> Add receipt -> paste text** a
made-up receipt (invent one: do not use the user's real data) returns a draft. Without any of this, manual receipts still work and the Read buttons say reading is not set up.

### 13. Optional: Gmail receipt scanning
Follow README "Scan Gmail for receipt emails". Set `FINTRACK_GMAIL_SCAN=1`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` in `.env` (the human creates the client),
then `python -m fintrack gmail-auth` (the human approves in a browser on this machine; for a remote server, `ssh -L 8791:127.0.0.1:8791`), then
`python -m fintrack receipts-scan --dry-run --limit 5`. Verify: it prints counts and sender domains only. Schedule it with `server/systemd/finance-tracker-receipts-scan.*` (or cron).
Never print subjects, bodies or item names.

## Everyday commands

```bash
cd server && .venv/bin/python -m unittest discover -s tests     # tests
cd web && npx tsc --noEmit && npm run build                      # type-check + build
cd web && npm run dev                                            # hot-reload UI on :5173 (needs the server running for /api)
```

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Server exits: `missing required environment variable` | `.env` not filled in, or run from a different place: the server reads `.env` at the repo root (or `FINTRACK_ENV_FILE`). |
| Server exits: `SUPABASE_SERVICE_ROLE_KEY is set` | It must not be set anywhere in the environment. Unset it; use the anon key. |
| Login says "Invalid login credentials" | Wrong email/password, or the user was created without **Auto Confirm User** (confirm it in Supabase -> Authentication -> Users). The email in `.env` `FINTRACK_EMAIL` must be that same user. |
| The app shows "Finance Tracker is not configured" | The web build had no Supabase values. Fill `.env` and run `npm run build` again. |
| Sign-in works but pages show database errors / empty | The migration was not applied (step 4), or the anon key is from a different project. |
| "Sign in again" from `/api/...` | The browser's session belongs to a different account than `FINTRACK_EMAIL`, or the Supabase URL/key differ between server and build. |
| Plaid Link fails / `INVALID_API_KEYS` / `INVALID_FIELD` | `PLAID_ENV` does not match the secret (sandbox secret vs production). Fix `.env`, restart. |
| Bank needs OAuth and returns an error about redirect | Set `PLAID_REDIRECT_URI` to an HTTPS URL registered in the Plaid dashboard (see step 11). |
| "Plaid keys aren't set up on the server yet" | `PLAID_CLIENT_ID` / `PLAID_SECRET` missing; restart after editing `.env`. |
| `ModuleNotFoundError: cryptography` | Dependencies not installed in the Python you run: use `server/.venv/bin/python` (step 2). |
| `Address already in use` | Port 8080 is taken. Change `FINTRACK_PORT` in `.env` (and `tailscale serve --bg <port>`), or stop the other process. |
| "Couldn't decrypt the stored bank token" | `FINTRACK_MASTER_KEY` changed since the bank was connected. Restore the old key, or disconnect and reconnect the bank. |
| Dates/"this month" look off by a day | Server and browser disagree on the zone: set `FINTRACK_TIMEZONE` (then rebuild the web app and restart). |
| CSV import / receipt photo does nothing on a non-localhost address | Those need HTTPS (browser crypto and camera rules): use the Tailscale URL, not a plain `http://` LAN address. |
| "Receipt reading isn't set up" | No `ANTHROPIC_API_KEY` and no `claude` on PATH. Set one (step 12) and restart. |
| CLI backend errors | `claude` is not installed or not logged in for the user running the server (run `claude` once interactively). The server strips API keys from its environment, so it uses the login. |
| `gmail-auth` says no refresh token / scan stops working after a week | Testing-mode Google tokens expire in 7 days: re-run `gmail-auth`, or move the OAuth consent screen to "In production". |
| `npm install` fails | Node older than 20, or no network. |

When something fails, read the error, fix the cause, and re-run that step's verification. If you cannot tell whether a fix is safe, ask the human.
