# Finance Tracker

A small, self-hosted personal finance tracker: connect your banks through
[Plaid](https://plaid.com) (or import CSV statements), see spending by category,
budgets, bills and subscriptions, loan payoff, investment holdings and net worth over time.

Your data lives in **your own Supabase project** (Postgres with row-level security).
A small Python server holds the Plaid secrets and talks to Plaid; the web app is a
static React site served by that same server. Nothing is sent to any third party
other than Supabase (your database) and Plaid (your bank connections).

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

Not included: receipt tracking.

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
  real banks need Plaid's Production access)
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

## Serving it beyond your own machine

Plaid Link and CSV import (it hashes rows with the browser's crypto API) need a secure context:
`localhost` works as is, anything else must be **HTTPS**. Keep the server on `127.0.0.1` and put a
reverse proxy with a TLS certificate in front of it (Caddy, nginx, a tunnel, a VPN's HTTPS
proxy...). The server logs a warning if you bind it to anything other than loopback.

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
| `FINTRACK_MASTER_KEY` | server | 64 hex characters; encrypts Plaid tokens |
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
- Receipts are not part of this project.

## License

MIT, see [LICENSE](LICENSE).
