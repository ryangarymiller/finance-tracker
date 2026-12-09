-- Finance Tracker: complete schema (one file; run it once on a fresh Supabase project).
--
-- Every table has an `owner` column that defaults to the signed-in user (auth.uid())
-- and a row-level-security policy that lets a user see and change only their own rows.
-- The browser (anon key + user session) and the Python server (which signs in as the
-- same user) are therefore both subject to RLS; no service_role key is ever needed.
--
-- Conventions
--   * txn.amount is negative for money out, positive for money in.
--   * account.balance is the bank's "current" balance: for credit cards and loans
--     that is the amount OWED, so net worth subtracts them.
--   * (owner, id) is unique on parent tables so children can reference the pair and
--     can never point at another user's row.

-- ---------------------------------------------------------------------------
-- Helper: keep updated_at fresh on any UPDATE.
-- ---------------------------------------------------------------------------
create or replace function public.set_updated_at() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end $$;

-- ---------------------------------------------------------------------------
-- plaid_item: one bank login connected through Plaid.
-- access_token_enc is the Plaid access token, envelope-encrypted by the Python
-- server (FINTRACK_MASTER_KEY) before it is stored. The browser never reads it.
-- ---------------------------------------------------------------------------
create table public.plaid_item (
  id               bigint      generated always as identity primary key,
  owner            uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  item_id          text        not null,                -- Plaid's item id
  institution_id   text,
  institution_name text,
  access_token_enc bytea       not null,
  products         text[]      not null default '{}',   -- what this login can serve
  cursor           text,                                -- /transactions/sync position
  status           text        not null default 'ok' check (status in ('ok', 'relink', 'error')),
  error            text,
  last_sync        timestamptz,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  unique (owner, id),
  unique (owner, item_id)
);
create trigger plaid_item_set_updated_at before update on public.plaid_item
  for each row execute function public.set_updated_at();
alter table public.plaid_item enable row level security;
create policy "own plaid_item" on public.plaid_item
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- account: a checking/savings/credit/investment/cash/loan account, synced or manual.
-- ---------------------------------------------------------------------------
create table public.account (
  id               bigint      generated always as identity primary key,
  owner            uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  name             text        not null,
  institution      text,
  type             text        not null default 'checking',   -- checking/savings/credit/investment/cash/loan
  last4            text        check (last4 is null or last4 ~ '^[0-9]{4}$'),  -- never the full number
  currency         text        not null default 'USD',
  balance          numeric,                                   -- latest known
  balance_at       timestamptz,
  archived         boolean     not null default false,
  -- Set for accounts synced from a bank; null for manual / CSV ones.
  plaid_item_id    bigint,
  plaid_account_id text,
  subtype          text,                                      -- Plaid's: credit card, 401k, auto, student...
  available        numeric,
  credit_limit     numeric,
  details          jsonb,                                     -- loan/card terms: APR, due date, minimum...
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  unique (owner, id),
  -- Disconnecting a bank keeps the account (and its history); only the link is cleared.
  constraint account_plaid_item_fk foreign key (owner, plaid_item_id)
    references public.plaid_item (owner, id) on delete set null (plaid_item_id)
);
create unique index account_owner_plaid_idx on public.account (owner, plaid_account_id);
create index account_plaid_item_idx on public.account (owner, plaid_item_id);
create trigger account_set_updated_at before update on public.account
  for each row execute function public.set_updated_at();
alter table public.account enable row level security;
create policy "own account" on public.account
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- txn: one transaction.
-- ---------------------------------------------------------------------------
create table public.txn (
  id          bigint      generated always as identity primary key,
  owner       uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  account_id  bigint      not null,
  posted      date        not null,
  amount      numeric     not null,                 -- negative = money out
  description text        not null,                 -- raw bank text
  merchant    text,                                 -- cleaned-up name
  category    text,
  notes       text,
  source      text        not null default 'csv',   -- csv / plaid / manual
  import_hash text,                                 -- dedupe key for re-imported CSV statements
  -- The source's own transaction id ('plaid:...'). A plain unique index (nulls are
  -- distinct) so it can be an upsert target, unlike the partial import_hash index.
  ext_id      text,
  pending     boolean     not null default false,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (owner, id),
  foreign key (owner, account_id) references public.account (owner, id) on delete cascade
);
create unique index txn_owner_import_hash_idx on public.txn (owner, import_hash) where import_hash is not null;
create unique index txn_owner_ext_idx on public.txn (owner, ext_id);
create index txn_owner_posted_idx   on public.txn (owner, posted desc);
create index txn_owner_category_idx on public.txn (owner, category);
create index txn_owner_account_idx  on public.txn (owner, account_id);
create trigger txn_set_updated_at before update on public.txn
  for each row execute function public.set_updated_at();
alter table public.txn enable row level security;
create policy "own txn" on public.txn
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- recurring: tracked bills and subscriptions.
-- ---------------------------------------------------------------------------
create table public.recurring (
  id         bigint      generated always as identity primary key,
  owner      uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  name       text        not null,
  kind       text        not null default 'subscription' check (kind in ('bill', 'subscription')),
  amount     numeric     check (amount is null or amount >= 0),
  cadence    text        not null default 'monthly' check (cadence in ('weekly', 'monthly', 'quarterly', 'yearly')),
  next_due   date,
  account_id bigint,
  autopay    boolean     not null default false,
  category   text,
  active     boolean     not null default true,
  notes      text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (owner, account_id) references public.account (owner, id) on delete set null (account_id)
);
create trigger recurring_set_updated_at before update on public.recurring
  for each row execute function public.set_updated_at();
alter table public.recurring enable row level security;
create policy "own recurring" on public.recurring
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- budget: a monthly spending limit per category (one per category, case-insensitive).
-- ---------------------------------------------------------------------------
create table public.budget (
  id            bigint      generated always as identity primary key,
  owner         uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  category      text        not null,
  monthly_limit numeric     not null check (monthly_limit >= 0),
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create unique index budget_owner_category_idx on public.budget (owner, lower(category));
create trigger budget_set_updated_at before update on public.budget
  for each row execute function public.set_updated_at();
alter table public.budget enable row level security;
create policy "own budget" on public.budget
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- category_rule: "every <match> transaction is <category>, shown as <merchant>".
-- Written by "Apply to all" in the app; bank sync applies the rules to new
-- transactions so a relabelled payee stays relabelled next month.
--   exact    the payee name, case-insensitive
--   prefix   the payee or the raw bank text starts with `match`
--   contains `match` appears anywhere in the payee or the raw bank text
-- When several rules match, the longest pattern wins (server/fintrack/moneycat.py).
-- ---------------------------------------------------------------------------
create table public.category_rule (
  id         bigint      generated always as identity primary key,
  owner      uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  match      text        not null,
  match_type text        not null default 'exact' check (match_type in ('exact', 'prefix', 'contains')),
  merchant   text,                                  -- display name to use instead, if any
  category   text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index category_rule_owner_match_idx on public.category_rule (owner, lower(match));
create trigger category_rule_set_updated_at before update on public.category_rule
  for each row execute function public.set_updated_at();
alter table public.category_rule enable row level security;
create policy "own category_rule" on public.category_rule
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- balance_snapshot: one balance per account per day, for net worth over time.
--   sync     recorded from the bank on that day (exact)
--   backfill reconstructed backward from the current balance + transactions
--   flat     no history available: the earliest known balance held constant (an estimate)
-- ---------------------------------------------------------------------------
create table public.balance_snapshot (
  id         bigint      generated always as identity primary key,
  owner      uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  account_id bigint      not null,
  day        date        not null,
  balance    numeric     not null,
  source     text        not null default 'sync' check (source in ('sync', 'backfill', 'flat')),
  created_at timestamptz not null default now(),
  foreign key (owner, account_id) references public.account (owner, id) on delete cascade,
  unique (owner, account_id, day)
);
alter table public.balance_snapshot enable row level security;
create policy "own balance_snapshot" on public.balance_snapshot
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- holding: investment positions from Plaid (one row per account x security).
-- ---------------------------------------------------------------------------
create table public.holding (
  id          bigint      generated always as identity primary key,
  owner       uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  account_id  bigint      not null,
  security_id text        not null,                 -- Plaid's security_id
  name        text        not null,
  ticker      text,
  kind        text,                                 -- equity, etf, mutual fund, cash, ...
  is_cash     boolean     not null default false,
  quantity    numeric     not null,
  price       numeric,                              -- institution price per unit
  value       numeric     not null,                 -- institution value
  cost_basis  numeric,                              -- total cost of the position, if reported
  currency    text        not null default 'USD',
  price_as_of date,
  updated_at  timestamptz not null default now(),
  foreign key (owner, account_id) references public.account (owner, id) on delete cascade,
  unique (owner, account_id, security_id)
);
alter table public.holding enable row level security;
create policy "own holding" on public.holding
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- receipt / receipt_line: what a store receipt said, line by line.
-- A receipt is the itemised side of a card charge (txn); txn_id links the two once the
-- charge has posted (same amount, date within a day, similar merchant name). It is
-- created by the server from a photo, a PDF or pasted text read by an AI model, or
-- typed in by hand. The image itself is never stored.
-- `payment` is a description like "Visa contactless", never a card number.
-- ---------------------------------------------------------------------------
create table public.receipt (
  id         bigint      generated always as identity primary key,
  owner      uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  store      text        not null check (length(btrim(store)) between 1 and 120),
  ts         timestamptz not null,                      -- when the purchase happened
  day        date        not null,                      -- the calendar date of ts, in the configured time zone
  subtotal   numeric,
  tax        numeric,
  tip        numeric     check (tip is null or tip >= 0),
  total      numeric     not null,
  item_count integer,
  currency   text        not null default 'USD' check (currency ~ '^[A-Z]{3}$'),
  kind       text        check (kind is null or kind in
    ('restaurant', 'delivery', 'grocery', 'rideshare', 'subscription', 'travel', 'retail', 'other')),
  source     text        not null default 'manual' check (source in ('photo', 'text', 'manual', 'email')),
  ext_id     text        check (ext_id is null or length(ext_id) <= 120),   -- 'email:<gmail message id>'
  payment    text        check (payment is null or length(payment) <= 80),
  notes      text        check (notes is null or length(notes) <= 1000),
  txn_id     bigint,                                    -- the matching bank transaction, once linked
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (owner, id),
  constraint receipt_txn_fk foreign key (owner, txn_id)
    references public.txn (owner, id) on delete set null (txn_id)
);
create unique index receipt_txn_idx on public.receipt (txn_id) where txn_id is not null;
create unique index receipt_owner_ext_idx on public.receipt (owner, ext_id) where ext_id is not null;
create index receipt_owner_ts_idx on public.receipt (owner, ts desc);
create index receipt_owner_day_idx on public.receipt (owner, day);
create trigger receipt_set_updated_at before update on public.receipt
  for each row execute function public.set_updated_at();
alter table public.receipt enable row level security;
create policy "own receipt" on public.receipt
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

create table public.receipt_line (
  id           bigint      generated always as identity primary key,
  owner        uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  receipt_id   bigint      not null,
  position     integer     not null default 0,
  name         text        not null check (length(btrim(name)) between 1 and 200),   -- raw receipt text
  display_name text        check (display_name is null or length(display_name) <= 200),
  department   text,
  qty          numeric     not null default 1 check (qty > 0),
  unit         text,                                  -- lb, oz, ... (null = each)
  unit_price   numeric,
  price        numeric     not null,                  -- line total (negative = discount)
  taxable      boolean     not null default false,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  foreign key (owner, receipt_id) references public.receipt (owner, id) on delete cascade
);
create index receipt_line_receipt_idx on public.receipt_line (owner, receipt_id, position);
create trigger receipt_line_set_updated_at before update on public.receipt_line
  for each row execute function public.set_updated_at();
alter table public.receipt_line enable row level security;
create policy "own receipt_line" on public.receipt_line
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- email_scan: every Gmail message the optional receipt scanner has judged, so each mail
-- is read by the model only once. It holds the message id, the sender's DOMAIN and the
-- verdict, never a subject, snippet or body.
-- ---------------------------------------------------------------------------
create table public.email_scan (
  id            bigint      generated always as identity primary key,
  owner         uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  msg_id        text        not null check (length(msg_id) <= 80),
  sender_domain text        check (sender_domain is null or length(sender_domain) <= 120),
  verdict       text        not null check (verdict in ('receipt', 'not_receipt', 'duplicate', 'error')),
  attempts      integer     not null default 1,
  receipt_id    bigint,
  scanned_at    timestamptz not null default now(),
  unique (owner, msg_id),
  foreign key (owner, receipt_id) references public.receipt (owner, id) on delete set null (receipt_id)
);
alter table public.email_scan enable row level security;
create policy "own email_scan" on public.email_scan
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- gmail_token: the Google refresh token for the optional receipt scanner (one mailbox),
-- envelope-encrypted by the Python server with FINTRACK_MASTER_KEY like the Plaid tokens.
-- ---------------------------------------------------------------------------
create table public.gmail_token (
  id                bigint      generated always as identity primary key,
  owner             uuid        not null default auth.uid() references auth.users(id) on delete cascade,
  refresh_token_enc bytea       not null,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  unique (owner)
);
create trigger gmail_token_set_updated_at before update on public.gmail_token
  for each row execute function public.set_updated_at();
alter table public.gmail_token enable row level security;
create policy "own gmail_token" on public.gmail_token
  for all using (auth.uid() = owner) with check (auth.uid() = owner);

-- ---------------------------------------------------------------------------
-- Defence in depth: signed-out (anon) requests get no table access at all.
-- ---------------------------------------------------------------------------
revoke all on public.plaid_item, public.account, public.txn, public.recurring, public.budget,
              public.category_rule, public.balance_snapshot, public.holding, public.receipt,
              public.receipt_line, public.email_scan, public.gmail_token from anon;
