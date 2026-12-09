# Finance Tracker

A small, self-hosted personal finance tracker: connect your banks through
[Plaid](https://plaid.com) (or import CSV statements), see spending by category,
budgets, bills and subscriptions, loan payoff, investment holdings and net worth over time.

Your data lives in **your own Supabase project** (Postgres with row-level security).
A small Python server holds the Plaid secrets and talks to Plaid; the web app is a
static React site served by that same server. Nothing is sent to any third party
other than Supabase (your database) and Plaid (your bank connections).

## Set it up with Claude

If you use [Claude Code](https://claude.com/claude-code): open this folder in it and say
**"set this up for me"**. It reads `CLAUDE.md`, walks through every step below, runs the commands,
and stops to ask you only for the things nobody else can do (creating your Supabase project and
Plaid keys, signing in). Prefer to do it yourself? Follow Setup below.

## Features

- **Overview**: this month vs last month, spending by category, what is due in the next
  14 days, net worth chart (30d / 90d / 1y / all), investment holdings and allocation.
- **Transactions**: month browser, search, filter by account or category, edit categories,
  "apply to all transactions from this merchant" (saved as a rule that bank sync reuses).
- **Budgets**: monthly limits per category with progress, pace and suggested starting points.
- **Loans**: rate and payment (from the bank, detected, or entered by you), payoff date and
  "what if I paid more each month".
- **Bills and subscriptions**: tracked list, mark paid, and suggestions found from your history.
- **Accounts**: connect banks, cards, loans and investment accounts with Plaid Link; or add
  accounts by hand.
- **Import**: load a CSV exported from your bank (column auto-detection, duplicate-safe).

- **Receipts**: photograph a receipt, upload a PDF, or paste an emailed one; Claude reads it into an
  editable draft (store, date, totals, every line) that you check and save. Saved receipts are matched
  to the bank charge (same amount, date within a day, similar merchant) and show on that transaction.
  You can also type a receipt in with no AI at all. Optionally, Finance Tracker can scan your Gmail for
  receipt emails (off by default).

## How it fits together

```
 browser (web/dist)  --- Supabase JS (anon key + your login) ---->  Supabase (Postgres + Auth, RLS)
        |                                                                  ^
        |  POST /api/plaid/*  (your Supabase access token)                 |  signs in as your user
        v                                                                  |
 Python server (server/)  ----------------------------------------------- +
        |        serves web/dist, creates Plaid Link tokens, exchanges and encrypts the access token
        v
      Plaid
 `python3 -m fintrack sync` (cron / systemd timer) pulls balances and transactions.
```

- The server never uses the Supabase `service_role` key. It signs in as your user, so
  row-level security applies to it exactly as it does to the browser.
- Plaid access tokens are encrypted (AES-256-GCM envelope encryption) with
  `FINTRACK_MASTER_KEY` before being stored, and are never sent to the browser.
- This is a **single-user** deployment: one Supabase user owns all the data.

## Requirements

- A free [Supabase](https://supabase.com) project (Postgres 15 or newer, which is the default)
- A [Plaid](https://dashboard.plaid.com/signup) account (the free Sandbox works for trying it out;
  real banks need Production access, which is free on Plaid's Trial plan for up to 10 connected
  institutions: see [What Plaid costs](#what-plaid-costs))
- Node.js 20 or newer (to build the web app)
- Python 3.10 or newer on Linux or macOS, plus the one dependency in `server/requirements.txt`

## Setup

### 1. Create the Supabase project and the database

1. Create a project at supabase.com. Under **Project Settings -> API** note the project URL
   and the `anon` / publishable key.
2. Under **Authentication -> Sign In / Providers**, turn **off** "Allow new users to sign up"
   (this is a single-user app).
3. Under **Authentication -> Users**, click **Add user -> Create new user**, enter an email and
   password, and tick "Auto Confirm User". This is the account you will sign in with.
4. Open the **SQL Editor**, paste the contents of
   `supabase/migrations/20250101000000_finance_tracker.sql`, and run it once.
   (Or, with the [Supabase CLI](https://supabase.com/docs/guides/cli): `supabase link` then `supabase db push`.)

### 2. Get Plaid keys

In the Plaid dashboard, open **Developers -> Keys** and copy your `client_id` and the secret
for the environment you want:

- **Sandbox**: fake banks for testing. In Plaid Link pick "First Platypus Bank" and sign in
  with `user_good` / `pass_good`.
- **Production**: real banks. Requires Plaid to approve your account. Banks that use OAuth
  also need an HTTPS redirect URI registered under **Developers -> API -> Allowed redirect URIs**
  (use `https://YOUR-HOST/plaid-oauth`) and `PLAID_REDIRECT_URI` set to the same value.

#### What Plaid costs

You do not need a paid Plaid plan to use real banks for personal use.

- **Trial plan (free)**: real bank data in Production, capped at **10 connected institutions**
  (Plaid calls each one an "Item"; one bank login with several accounts is one Item). Enough
  for most households.
- **Pay-as-you-go** (no monthly minimum): needed for an 11th institution. The products this app
  uses (Transactions, Liabilities, Investments) are then billed as a monthly fee per connected
  institution, including the ones you already connected. Plaid shows the rates when you request
  the plan; they are not published.
- Removing an institution in **Accounts** removes the Item at Plaid too, so it stops counting.

Plaid changes its plans from time to time: check
[Plaid's billing docs](https://plaid.com/docs/account/billing/) and the plan page in your
dashboard for what applies to your account. To avoid Plaid entirely, add accounts by hand and
use CSV import.

### 3. Configure

```bash
cp .env.example .env
(cd server && python3 -m fintrack genkey)   # prints a value for FINTRACK_MASTER_KEY
```

Edit `.env` and fill in everything the file marks as required. **Back up
`FINTRACK_MASTER_KEY` somewhere other than the database**: without it the stored bank tokens
cannot be decrypted and you would need to reconnect your banks.

### 4. Build the web app

```bash
cd web
npm install
npm run build        # type-checks, then writes web/dist
```

`SUPABASE_URL`, `SUPABASE_ANON_KEY` (and `FINTRACK_TIMEZONE`, if set) are read from the root
`.env` at build time, so rebuild after changing them.

### 5. Run the server

```bash
cd server
pip install -r requirements.txt     # or: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
python3 -m fintrack serve           # http://127.0.0.1:8080
```

Open <http://127.0.0.1:8080>, sign in with the user from step 1, go to **Accounts** and
connect a bank. History (up to two years) is pulled in the background and the page updates itself.

To run it as a service, adapt the unit in `server/systemd/finance-tracker.service`.

### 6. Schedule the sync

Plaid is pulled when you connect, when you press "Sync now", and on a schedule you set up.
Every few hours is plenty.

systemd (edit `User=` and the paths first):

```bash
sudo cp server/systemd/finance-tracker-sync.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now finance-tracker-sync.timer
```

or cron:

```
15 */4 * * *  cd /path/to/finance-tracker/server && /usr/bin/python3 -m fintrack sync >> sync.log 2>&1
```

A sync and the web server's "Sync now" share a lock, so they never run at once.

### 7. Optional: rebuild past net-worth history

Net worth is recorded once per day from your first sync. To estimate the days before that
from your transaction history:

```bash
cd server
python3 -m fintrack backfill            # dry run
python3 -m fintrack backfill --apply    # write (never overwrites a real snapshot)
```

Backfilled and held-flat days are drawn dashed on the chart because they are estimates.

## Receipts (optional AI reading)

Everything about receipts works without AI (you type them in). To have Claude **read** a photo, PDF or
pasted text, give the server one of:

| | API key | Claude Code CLI |
|---|---|---|
| Setup | `ANTHROPIC_API_KEY=...` in `.env` (from console.anthropic.com) | Install Claude Code on the server machine and log in (`claude`) |
| Cost | Pay per use: roughly a fraction of a cent to a few cents per receipt, depending on the model and the receipt | Uses your Claude subscription's usage |
| Works on | Any server | A machine where you can install and log in to Claude Code |
| Pick it with | `FINTRACK_CLAUDE_BACKEND=api` | `FINTRACK_CLAUDE_BACKEND=cli` (and optionally `FINTRACK_CLAUDE_BINARY`) |

With neither set, the "Read" buttons answer that reading isn't set up and manual entry still works. If both
are available, `api` is used unless you set `FINTRACK_CLAUDE_BACKEND=cli`. `FINTRACK_RECEIPT_MODEL` picks the
model (default `claude-haiku-5-5` for the API and the alias `haiku` for the CLI).

Privacy: the photo or text **is sent to Anthropic** to be read, and nothing else. The server holds it in memory
for that one request (the CLI backend writes it to a private temp file that is deleted straight afterwards),
**never stores the image**, and never logs receipt content. You always review the draft before it is saved.
The CLI runs non-interactively in an empty temp folder with only permission to read that one file, and with your
database, Plaid and Google credentials removed from its environment. The model's reply is treated as untrusted:
it is reduced to known fields and validated like anything you type.

Endpoints (all need your signed-in session): `POST /api/receipts/read` (draft only, nothing saved),
`POST /api/receipts`, `PUT /api/receipts/<id>`, `DELETE /api/receipts/<id>`. Receipts saved before their charge
has posted are linked automatically after each bank sync.

### Scan Gmail for receipt emails (optional, off by default)

Only read-only access (`gmail.readonly`) to one mailbox, with **your own** Google Cloud OAuth client; nothing is
shared with anyone else. The scanner searches message *headers* first, drops marketing and shipping mail, reads
only the likely receipts in memory, has Claude (the backend above) extract them, validates the result and saves it
as a receipt with source "email". Each mail is judged once (`email_scan` table). Subjects, bodies and item names are
never logged; logs show counts and sender domains only. It needs a Claude backend (above).

1. In the [Google Cloud console](https://console.cloud.google.com/) create a project (or pick one).
2. **APIs & Services -> Library**: enable the **Gmail API**.
3. **APIs & Services -> OAuth consent screen** (Google Auth platform): choose **External**, fill in an app name and your
   email, and add the scope `.../auth/gmail.readonly`. Leave the publishing status on **Testing** and add **yourself as a
   test user**. (Testing-mode refresh tokens expire after 7 days: either re-run `gmail-auth` weekly, or set the status to
   "In production" for your personal use, which shows an "unverified app" warning you can click through.)
4. **Credentials -> Create credentials -> OAuth client ID -> Application type: Desktop app**. Copy the client ID and secret.
5. In `.env` set `FINTRACK_GMAIL_SCAN=1`, `GOOGLE_CLIENT_ID=...`, `GOOGLE_CLIENT_SECRET=...`.
6. Sign in once: `cd server && python3 -m fintrack gmail-auth`. Open the printed link in a browser **on the same machine**
   (on a remote server, first run `ssh -L 8791:127.0.0.1:8791 your-server` from your own computer). The refresh token is stored
   **encrypted** with `FINTRACK_MASTER_KEY` in your database (table `gmail_token`), like the Plaid tokens.
7. Try it: `python3 -m fintrack receipts-scan --dry-run --limit 5` (counts only, writes nothing), then `python3 -m fintrack receipts-scan`.
   The first run looks back 180 days, later ones 14 (`--days N` overrides).
8. Schedule it every few hours with `server/systemd/finance-tracker-receipts-scan.timer` (same steps as the sync timer) or cron.

## Use it from your phone or anywhere (Tailscale)

[Tailscale](https://tailscale.com) gives your devices a private network (a "tailnet"). Publishing the app inside it
means you can open it from your phone or laptop on any network, over HTTPS, while it stays invisible to the internet.

1. Install Tailscale on the **server machine** and on every device you will use, and sign in to the **same account**
   (tailnet) on all of them.
2. In the [admin console](https://login.tailscale.com/admin/dns) turn on **MagicDNS** and **HTTPS Certificates**.
3. Keep Finance Tracker on loopback (`FINTRACK_HOST=127.0.0.1`, the default) and publish it to your tailnet in the background:

   ```bash
   tailscale serve --bg 8080          # use your FINTRACK_PORT if you changed it
   tailscale serve status             # shows the URL and what it points at
   ```

   The app is then at `https://your-machine.your-tailnet.ts.net` (the name `tailscale serve status` prints), reachable
   only by devices signed in to your tailnet. To turn it off: `tailscale serve reset`.
4. **Never use `tailscale funnel`** for this. Funnel publishes to the public internet; a finance app should not be
   reachable by anyone who finds the address.
5. On your phone open that URL, sign in, and use the browser's **Add to Home Screen** for an app-like icon.

What you need to change for the new URL:

* **Nothing in the app's own config**: the page and the API are served from the same origin, so the Content-Security-Policy
  (`'self'`) and the server need no allowed-origin setting, and nothing in `.env` mentions the address.
* **Supabase**: email + password sign-in involves no redirect, so the Auth "Site URL" / redirect allow-list is not used by
  this app. (Only add the URL there if you later add password-reset or magic-link emails.)
* **Plaid OAuth banks only**: set `PLAID_REDIRECT_URI=https://your-machine.your-tailnet.ts.net/plaid-oauth` in `.env`, restart
  the server, and add the same URL under Plaid dashboard -> Developers -> API -> Allowed redirect URIs. Banks that don't
  use OAuth need neither. Sandbox testing needs neither.
* **Receipt photos and CSV import** need HTTPS or `localhost`; the Tailscale URL is HTTPS, so they work from your phone.

Notes: the server machine must be on, awake and connected for the app to answer (disable sleep). **WSL**: the simplest
setup is Tailscale installed on Windows with the server running in WSL on a loopback port (WSL forwards `localhost` to
Windows), so `tailscale serve --bg 8080` on Windows reaches it; alternatively install Tailscale inside WSL (needs systemd
enabled in WSL). Either way, WSL stops when idle unless something keeps it running, so use a Windows scheduled task or keep
a terminal open, and keep Windows from sleeping.

## Serving it beyond your own machine

Plaid Link, receipt photos and CSV import (it hashes rows with the browser's crypto API) need a secure context:
`localhost` works as is, anything else must be **HTTPS**. Keep the server on `127.0.0.1` and put a
reverse proxy with a TLS certificate in front of it (Caddy, nginx, a tunnel, a VPN's HTTPS
proxy...). The server logs a warning if you bind it to anything other than loopback.

## Commands

```
python3 -m fintrack serve           web app + API
python3 -m fintrack sync            sync every connected bank once
python3 -m fintrack backfill        rebuild past net-worth history (--apply to write)
python3 -m fintrack genkey          print a new FINTRACK_MASTER_KEY
python3 -m fintrack gmail-auth      optional: one-time Gmail sign-in
python3 -m fintrack receipts-scan   optional: Gmail receipts -> receipts (--dry-run, --days N, --limit N)
```
(all run from `server/`)

## Development

```bash
# terminal 1
cd server && python3 -m fintrack serve
# terminal 2
cd web && npm run dev          # http://127.0.0.1:5173, /api is proxied to the server
```

Tests (standard library `unittest`, no network, no database):

```bash
cd server && python3 -m unittest discover -s tests
```

Layout:

```
web/        React 18 + Vite + Tailwind 4 + supabase-js
server/     fintrack/ (Python package), tests/, systemd/ unit examples
supabase/   migrations/ (one file with the whole schema)
.env.example
```

## Configuration reference

| Variable | Used by | Meaning |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | server, web build | Your project's URL and public anon key |
| `FINTRACK_EMAIL`, `FINTRACK_PASSWORD` | server | The Supabase user the server signs in as; only this account may call `/api/plaid/*` |
| `PLAID_CLIENT_ID`, `PLAID_SECRET` | server | Plaid keys |
| `PLAID_ENV` | server, web build | `sandbox` (default) or `production` |
| `PLAID_COUNTRY_CODES` | server | Comma-separated, default `US` |
| `PLAID_REDIRECT_URI` | server | HTTPS redirect URI for OAuth banks (optional) |
| `FINTRACK_MASTER_KEY` | server | 64 hex characters; encrypts Plaid tokens (and the Gmail token) |
| `FINTRACK_CLAUDE_BACKEND` | server | `api` or `cli`; default api if `ANTHROPIC_API_KEY` is set, else cli if `claude` is on PATH |
| `ANTHROPIC_API_KEY` | server | Optional; reads receipts through the Messages API |
| `FINTRACK_CLAUDE_BINARY` | server | Path/name of the Claude Code CLI (default `claude`) |
| `FINTRACK_RECEIPT_MODEL` | server | Model for reading receipts (default `claude-haiku-5-5` API / `haiku` CLI) |
| `FINTRACK_GMAIL_SCAN`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | server | Optional Gmail receipt scanner (off unless `FINTRACK_GMAIL_SCAN=1`) |
| `FINTRACK_TIMEZONE` | server, web build | IANA zone for "today" (server default UTC, web default browser zone). Set it so both agree |
| `FINTRACK_HOST`, `FINTRACK_PORT` | server | Listen address (default `127.0.0.1:8080`) |
| `FINTRACK_ENV_FILE` | server | Path to a `.env` file elsewhere |
| `FINTRACK_LOCK_DIR` | server | Where the sync lock file lives (default: the system temp dir) |

Real environment variables take precedence over the `.env` file.

## Security notes

- Keep `.env` private (it is git-ignored). It contains your Plaid secret and master key.
- Turn off sign-ups in Supabase, and use a strong password for the one user.
- The production web build ships a strict Content-Security-Policy (only this origin, your
  Supabase project and Plaid Link may be contacted).
- Bank access through Plaid is read-only; nothing here can move money.
- Only the last four digits of an account number are ever stored, and only if you enter or
  a bank reports them.
- Row-level security keeps each row private to its owner, but a database administrator
  (you, in the Supabase dashboard) can of course read the data. Plaid tokens are the one
  thing that is additionally encrypted.

## Limitations

- Single user per deployment.
- The sync lock uses `fcntl`, so the server runs on Linux and macOS (use WSL on Windows).
- Amounts are shown in the account's own currency, but totals and net worth only count USD accounts.
- Receipt reading is only as good as the photo; always check the draft. The Gmail scanner reads one mailbox.

## License

MIT, see [LICENSE](LICENSE).
