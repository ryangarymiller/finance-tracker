"""Bank sync through Plaid: balances, transactions and loan terms.

Run: `python3 -m fintrack sync` (from server/) syncs every connected bank; run it
from cron or a systemd timer a few times a day (see README). The web server uses
the same functions for "Connect a bank" (link token + token exchange) and "Sync now".

SECURITY
- A Plaid access token is a credential (read access to a bank login). It is
  encrypted with the master key before it reaches the database
  (`plaid_item.access_token_enc`, context 'plaid_item.access_token') and only
  decrypted here, in memory. It is never logged, returned or shown.
- PLAID_CLIENT_ID / PLAID_SECRET come from the environment; error messages carry
  Plaid's error code and message only, never the request body.
- Plaid access is read-only: nothing here can move money.
- Database writes go through the signed-in user session (supa.py), never service_role.

Conventions: `txn.amount` is negative for money out (Plaid's sign is the
opposite). `account.balance` is Plaid's "current": for cards and loans that's
the amount owed, so net worth subtracts credit/loan balances.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from . import crypto, moneycat
from .config import today
from .supa import Supabase

log = logging.getLogger("fintrack.plaid")

_TIMEOUT = 60
TOKEN_CONTEXT = "plaid_item.access_token"

# What each "Connect" button asks Plaid for. A login only appears in Link if
# the institution supports the required products; optional ones ride along.
LINK_MODES: dict[str, dict[str, list[str]]] = {
    "bank": {"products": ["transactions"], "optional_products": ["liabilities"]},
    "loan": {"products": ["liabilities"]},
    "invest": {"products": ["investments"]},
}
# Errors that mean "log in to the bank again" rather than "something broke".
_RELINK_CODES = {"ITEM_LOGIN_REQUIRED", "PENDING_EXPIRATION", "PENDING_DISCONNECT", "ACCESS_NOT_GRANTED"}


class PlaidError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 0):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.status = status


class Plaid:
    def __init__(self, client_id: str, secret: str, env: str = "sandbox"):
        if not client_id or not secret:
            raise PlaidError("NOT_CONFIGURED", "PLAID_CLIENT_ID / PLAID_SECRET are not set")
        if env not in ("sandbox", "production", "development"):
            raise PlaidError("NOT_CONFIGURED", f"PLAID_ENV must be sandbox or production (got {env!r})")
        self._auth = {"client_id": client_id, "secret": secret}
        self._base = f"https://{env}.plaid.com"

    @classmethod
    def from_env(cls) -> "Plaid":
        return cls(os.environ.get("PLAID_CLIENT_ID", ""), os.environ.get("PLAID_SECRET", ""),
                   os.environ.get("PLAID_ENV", "").strip() or "sandbox")

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            self._base + path, json.dumps({**self._auth, **body}).encode(),
            {"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            try:
                err = json.load(exc)
            except ValueError:
                err = {}
            raise PlaidError(err.get("error_code") or f"HTTP_{exc.code}",
                             (err.get("display_message") or err.get("error_message") or "")[:300],
                             exc.code) from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise PlaidError("NETWORK", str(getattr(exc, "reason", exc))[:200]) from None


# ---------- connecting ---------------------------------------------------------
def link_token(plaid: Plaid, mode: str = "bank", access_token: str | None = None,
               redirect_uri: str | None = None) -> str:
    countries = [c.strip().upper() for c in os.environ.get("PLAID_COUNTRY_CODES", "US").split(",") if c.strip()]
    body: dict[str, Any] = {
        "client_name": "Finance Tracker",
        "user": {"client_user_id": "fintrack-user"},
        "country_codes": countries or ["US"],
        "language": "en",
    }
    # Banks that log in on their own site (OAuth) need a registered HTTPS redirect URI.
    redirect = redirect_uri or os.environ.get("PLAID_REDIRECT_URI", "").strip()
    if redirect:
        body["redirect_uri"] = redirect
    if access_token:                       # update mode: re-login to an existing bank
        body["access_token"] = access_token
    else:
        if mode not in LINK_MODES:
            raise ValueError(f"unknown link mode {mode!r}")
        body.update(LINK_MODES[mode])
        if "transactions" in body["products"]:
            body["transactions"] = {"days_requested": 730}
    return plaid.post("/link/token/create", body)["link_token"]


def exchange(db: Supabase, plaid: Plaid, key: bytes, public_token: str,
             institution: dict[str, Any] | None) -> dict[str, Any]:
    """Swap Link's one-time public token for an access token and store it encrypted."""
    r = plaid.post("/item/public_token/exchange", {"public_token": public_token})
    access_token, item_id = r["access_token"], r["item_id"]
    item = plaid.post("/item/get", {"access_token": access_token}).get("item", {})
    products = sorted((set(item.get("products") or []) | set(item.get("consented_products") or []))
                      & {"transactions", "liabilities", "investments"})
    inst = institution or {}
    row = db.upsert("plaid_item", {
        "item_id": item_id,
        "institution_id": inst.get("institution_id") or item.get("institution_id"),
        "institution_name": inst.get("name") or item.get("institution_name") or "Bank",
        "access_token_enc": crypto.to_pg_hex(crypto.encrypt(access_token, key, TOKEN_CONTEXT)),
        "products": products,
        "status": "ok",
    }, on_conflict="owner,item_id")
    return {"id": row["id"], "institution_name": row["institution_name"], "products": products}


def remove(db: Supabase, plaid: Plaid, key: bytes, item_row_id: int) -> None:
    """Disconnect a bank at Plaid and here. Its accounts and history stay, archived."""
    rows = db.select("plaid_item", {"select": "id,access_token_enc", "id": f"eq.{item_row_id}"})
    if not rows:
        return
    try:
        plaid.post("/item/remove", {"access_token": access_token_of(rows[0], key)})
    except PlaidError as exc:              # already gone at Plaid: still forget it here
        log.warning("item/remove: %s", exc.code)
    db.update("account", {"plaid_item_id": f"eq.{item_row_id}"}, {"archived": True})
    db.delete("plaid_item", {"id": f"eq.{item_row_id}"})


def access_token_of(row: dict[str, Any], key: bytes) -> str:
    raw = row["access_token_enc"]
    blob = bytes.fromhex(raw[2:]) if isinstance(raw, str) and raw.startswith("\\x") else bytes(raw)
    return crypto.decrypt(blob, key, TOKEN_CONTEXT)


# ---------- syncing --------------------------------------------------------------
_TYPES = {"credit": "credit", "loan": "loan", "investment": "investment", "brokerage": "investment"}


def account_row(a: dict[str, Any], item: dict[str, Any], now: str) -> dict[str, Any]:
    bal = a.get("balances") or {}
    sub = a.get("subtype")
    kind = _TYPES.get(a.get("type") or "") or ("savings" if sub in ("savings", "money market", "cd") else "checking")
    mask = a.get("mask") or ""
    return {
        "plaid_account_id": a["account_id"],
        "plaid_item_id": item["id"],
        # Some banks' names arrive with mangled symbols (®) as U+FFFD; drop them.
        "name": " ".join((a.get("official_name") or a.get("name") or "Account").replace("\ufffd", "").split()),
        "institution": item.get("institution_name"),
        "type": kind,
        "subtype": sub,
        "last4": mask[-4:] if len(mask) >= 4 and mask[-4:].isdigit() else None,
        "currency": bal.get("iso_currency_code") or "USD",
        "balance": bal.get("current"),
        "available": bal.get("available"),
        "credit_limit": bal.get("limit"),
        "balance_at": now,
    }


def category_of(t: dict[str, Any]) -> str | None:
    pfc = t.get("personal_finance_category") or {}
    primary, detailed = pfc.get("primary") or "", pfc.get("detailed") or ""
    # Paying a card from checking isn't spending; the app's totals skip "Transfer".
    # Bank -> Venmo funding too: the Venmo account's own rows carry the payments.
    names = f"{t.get('merchant_name') or ''} {t.get('name') or ''}"
    if "venmo" in names.lower():
        return moneycat.TRANSFER
    return moneycat.plaid_category(primary, detailed, f"{names} {t.get('original_description') or ''}")


_CODE_TAIL = re.compile(r"\s+\S*\d{4,}.*$")


def clean_payee(name: str) -> str:
    """'EXAMPLE BANK EXT TRNSFR 261014~ Tran:' -> 'EXAMPLE BANK EXT TRNSFR':
    banks append date/reference codes (and junk after them), which would make
    every month a different payee. Cut from the first 4+-digit code on."""
    if '"' in name:            # Venmo-style 'Person "note"': the note is the point
        return name
    return _CODE_TAIL.sub("", name).strip() or name


def txn_row(t: dict[str, Any], account_id: int) -> dict[str, Any]:
    name = t.get("name") or t.get("original_description") or "Transaction"
    row = {
        "ext_id": "plaid:" + t["transaction_id"],
        "account_id": account_id,
        "posted": t.get("date"),
        "amount": round(-float(t.get("amount") or 0), 2),
        "description": t.get("original_description") or name,
        "merchant": t.get("merchant_name") or moneycat.nice_case(clean_payee(name)),
        "category": category_of(t),
        "pending": bool(t.get("pending")),
        "source": "plaid",
    }
    venmo = None if t.get("merchant_name") else moneycat.split_venmo(name)
    if venmo:  # Venmo 'Person "note"': the person is the payee, the note says what it was for
        row["merchant"], note = moneycat.nice_case(venmo[0]), venmo[1]
        row["notes"] = moneycat.with_note(None, note)
        row["category"] = moneycat.venmo_category(note)
    return row


_DETAIL_KEYS = {
    "credit": ["last_statement_balance", "minimum_payment_amount", "next_payment_due_date",
               "last_payment_amount", "last_payment_date"],
    "student": ["interest_rate_percentage", "minimum_payment_amount", "next_payment_due_date",
                "expected_payoff_date", "origination_principal_amount", "loan_name", "last_payment_amount",
                "last_payment_date"],
    "mortgage": ["next_monthly_payment", "next_payment_due_date", "maturity_date",
                 "origination_principal_amount", "last_payment_amount", "last_payment_date"],
}


def liability_details(liab: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """account_id -> a small allowlisted set of terms (no addresses or account numbers)."""
    out: dict[str, dict[str, Any]] = {}
    for kind, keys in _DETAIL_KEYS.items():
        for l in liab.get(kind) or []:
            d: dict[str, Any] = {"kind": kind, **{k: l.get(k) for k in keys if l.get(k) is not None}}
            if kind == "credit":
                purchase = next((x for x in l.get("aprs") or [] if x.get("apr_type") == "purchase_apr"), None)
                if purchase:
                    d["apr"] = purchase.get("apr_percentage")
            if kind == "mortgage" and (l.get("interest_rate") or {}).get("percentage") is not None:
                d["interest_rate_percentage"] = l["interest_rate"]["percentage"]
            out[l["account_id"]] = d
    return out


def holding_rows(resp: dict[str, Any], account_ids: dict[str, int], now: str) -> list[dict[str, Any]]:
    """/investments/holdings/get -> `holding` rows (only accounts we know; USD-ish values as reported)."""
    secs = {x["security_id"]: x for x in resp.get("securities") or []}
    rows = []
    for h in resp.get("holdings") or []:
        aid = account_ids.get(h.get("account_id"))
        sec = secs.get(h.get("security_id"), {})
        if aid is None or h.get("institution_value") is None:
            continue
        rows.append({
            "account_id": aid, "security_id": h["security_id"],
            "name": sec.get("name") or sec.get("ticker_symbol") or "Unknown security",
            "ticker": sec.get("ticker_symbol"), "kind": sec.get("type"),
            "is_cash": bool(sec.get("is_cash_equivalent")),
            "quantity": h.get("quantity") or 0, "price": h.get("institution_price"),
            "value": h["institution_value"], "cost_basis": h.get("cost_basis"),
            "currency": h.get("iso_currency_code") or "USD",
            "price_as_of": h.get("institution_price_as_of"), "updated_at": now,
        })
    return rows


# Plaid answers these when an item can't (yet) give holdings; that is not a sync failure.
_HOLDINGS_SOFT = {"PRODUCT_NOT_READY", "PRODUCTS_NOT_SUPPORTED", "NO_INVESTMENT_ACCOUNTS",
                  "INVESTMENTS_NOT_SUPPORTED", "ADDITIONAL_CONSENT_REQUIRED", "INVALID_PRODUCT"}


def sync_holdings(db: Supabase, plaid: Plaid, token: str, account_ids: dict[str, int], now: str) -> int:
    """Replace the positions of this item's accounts. Only called for items linked with
    the `investments` product (calling it on others is an error and may need consent)."""
    resp = plaid.post("/investments/holdings/get", {"access_token": token})
    rows = holding_rows(resp, account_ids, now)
    db.upsert_many("holding", rows, on_conflict="owner,account_id,security_id")
    keep = {(r["account_id"], r["security_id"]) for r in rows}
    mine = ",".join(str(i) for i in account_ids.values())
    for old in db.select("holding", {"select": "id,account_id,security_id", "account_id": f"in.({mine})"}):
        if (old["account_id"], old["security_id"]) not in keep:
            db.delete("holding", {"id": f"eq.{old['id']}"})
    return len(rows)


def apply_rules(rows: list[dict[str, Any]], rules: list[dict[str, Any]], category: bool = True) -> list[dict[str, Any]]:
    """Your payee rules (category_rule) win over the bank's labels."""
    return moneycat.apply_rules(rows, rules, category=category)


def _quoted(ids: list[str]) -> str:
    return "in.(" + ",".join('"' + i.replace('"', "") + '"' for i in ids) + ")"


def sync_item(db: Supabase, plaid: Plaid, key: bytes, item: dict[str, Any]) -> dict[str, Any]:
    """Pull one bank login. Records the outcome on the plaid_item row and returns it."""
    now = datetime.now(timezone.utc).isoformat()
    stats = {"accounts": 0, "added": 0, "modified": 0, "removed": 0}
    try:
        token = access_token_of(item, key)
        products = set(item.get("products") or [])

        accts = plaid.post("/accounts/get", {"access_token": token})["accounts"]
        # A name you changed in the app sticks; only new accounts take the bank's.
        names = {r["plaid_account_id"]: r["name"] for r in db.select(
            "account", {"select": "plaid_account_id,name", "plaid_item_id": f"eq.{item['id']}"})}
        rows = [account_row(a, item, now) for a in accts]
        for r in rows:
            r["name"] = names.get(r["plaid_account_id"]) or r["name"]
        saved = db.upsert_many("account", rows, on_conflict="owner,plaid_account_id")
        ids = {r["plaid_account_id"]: r["id"] for r in saved}
        stats["accounts"] = len(saved)
        day = today().isoformat()
        db.upsert_many("balance_snapshot", [
            {"account_id": r["id"], "day": day, "balance": r["balance"]} for r in saved if r.get("balance") is not None
        ], on_conflict="owner,account_id,day")

        if "investments" in products:
            try:
                stats["holdings"] = sync_holdings(db, plaid, token, ids, now)
            except PlaidError as exc:
                if exc.code not in _HOLDINGS_SOFT:
                    raise
                log.info("holdings unavailable for %s: %s", item.get("institution_name"), exc.code)
            except Exception:  # noqa: BLE001 - holdings are optional; balances/txns must still sync
                log.exception("holdings sync failed for %s", item.get("institution_name"))

        if "liabilities" in products:
            try:
                details = liability_details(plaid.post("/liabilities/get", {"access_token": token}).get("liabilities") or {})
                for pid, d in details.items():
                    if pid in ids:
                        db.update("account", {"id": f"eq.{ids[pid]}"}, {"details": d})
            except PlaidError as exc:
                if exc.code not in ("PRODUCT_NOT_READY", "PRODUCTS_NOT_SUPPORTED", "NO_LIABILITY_ACCOUNTS"):
                    raise

        cursor = item.get("cursor")
        if "transactions" in products:
            cursor, added, modified, removed = _pull_transactions(plaid, token, cursor)
            rules = db.select("category_rule", {"select": "match,match_type,merchant,category"}) if added or modified else []
            add_rows = apply_rules([txn_row(t, ids[t["account_id"]]) for t in added if t.get("account_id") in ids], rules)
            # New rows never overwrite an existing one (its category may have been edited).
            for i in range(0, len(add_rows), 500):
                db.upsert_many("txn", add_rows[i:i + 500], on_conflict="owner,ext_id", ignore_duplicates=True)
            for t in modified:
                if t.get("account_id") not in ids:
                    continue
                # Renames still apply; the category is left alone (you may have edited it).
                r = apply_rules([txn_row(t, ids[t["account_id"]])], rules, category=False)[0]
                db.update("txn", {"ext_id": f"eq.{r['ext_id']}"},
                          {k: r[k] for k in ("posted", "amount", "description", "merchant", "pending")})
            gone = ["plaid:" + t["transaction_id"] for t in removed if t.get("transaction_id")]
            for i in range(0, len(gone), 100):
                db.delete("txn", {"ext_id": _quoted(gone[i:i + 100])})
            stats.update(added=len(add_rows), modified=len(modified), removed=len(gone))

        db.update("plaid_item", {"id": f"eq.{item['id']}"},
                  {"cursor": cursor, "status": "ok", "error": None, "last_sync": now})
        return {"ok": True, **stats}
    except PlaidError as exc:
        status = "relink" if exc.code in _RELINK_CODES else "error"
        log.warning("plaid sync %s (%s): %s", item.get("institution_name"), item["id"], exc)
        db.update("plaid_item", {"id": f"eq.{item['id']}"}, {"status": status, "error": str(exc)[:300]})
        return {"ok": False, "status": status, "error": str(exc)}


def _pull_transactions(plaid: Plaid, token: str, cursor: str | None):
    for _attempt in range(3):
        added: list[dict] = []; modified: list[dict] = []; removed: list[dict] = []
        cur = cursor
        try:
            while True:
                body: dict[str, Any] = {"access_token": token, "count": 500,
                                        "options": {"include_personal_finance_category": True}}
                if cur:
                    body["cursor"] = cur
                r = plaid.post("/transactions/sync", body)
                added += r.get("added") or []
                modified += r.get("modified") or []
                removed += r.get("removed") or []
                cur = r.get("next_cursor") or cur
                if not r.get("has_more"):
                    return cur, added, modified, removed
        except PlaidError as exc:
            # Plaid changed the data mid-page: start again from the saved cursor.
            if exc.code != "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                raise
            time.sleep(2)
    raise PlaidError("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION", "kept changing; try again later")


@contextmanager
def sync_lock() -> Iterator[None]:
    """One sync at a time across the web server and the timer (shared cursor)."""
    path = os.path.join(os.environ.get("FINTRACK_LOCK_DIR") or tempfile.gettempdir(), "fintrack-plaid.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


ITEM_COLUMNS = "id,item_id,institution_name,access_token_enc,products,cursor,status"


def sync_all(db: Supabase, plaid: Plaid, key: bytes, item_row_id: int | None = None) -> list[dict[str, Any]]:
    params = {"select": ITEM_COLUMNS, "order": "id"}
    if item_row_id is not None:
        params["id"] = f"eq.{item_row_id}"
    with sync_lock():
        out = []
        for item in db.select("plaid_item", params):
            out.append({"id": item["id"], "institution": item["institution_name"], **sync_item(db, plaid, key, item)})
        try:                             # receipts saved before their charge posted
            from .receipts import link_pending
            link_pending(db)
        except Exception:                # noqa: BLE001 - never fail the bank sync over it
            log.exception("receipt link failed")
        if item_row_id is None:
            try:
                from .balance_history import snapshot_manual
                snapshot_manual(db)      # manual loans etc. get a daily row too
            except Exception:            # noqa: BLE001 - history must never fail the bank sync
                log.exception("manual balance snapshot failed")
        return out


def main() -> int:
    from .config import Config
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.from_env()
    db = Supabase(cfg.supabase_url, cfg.supabase_anon_key, cfg.email, cfg.password)
    results = sync_all(db, Plaid.from_env(), crypto.load_master_key())
    for r in results:
        print(f"{datetime.now().isoformat(timespec='seconds')} plaid {r['institution']}: "
              + (f"{r['accounts']} accounts, +{r['added']} ~{r['modified']} -{r['removed']}" if r["ok"]
                 else f"{r['status']} {r['error']}"))
    if not results:
        print(f"{datetime.now().isoformat(timespec='seconds')} plaid: no banks connected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
