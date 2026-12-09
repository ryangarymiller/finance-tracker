"""Net-worth history: reconstruct past daily balances and snapshot manual accounts.

`balance_snapshot` gets one row per account per day from plaid_sync, but only
from the day sync first ran. This module fills the days before that.

Run once after your first sync (from server/):
    python3 -m fintrack backfill              # dry run: prints what it would write
    python3 -m fintrack backfill --apply      # writes (never overwrites an existing day)

HOW (and where it is only an estimate)
- Depository and credit accounts with transaction history: walk backward from the
  earliest recorded balance. End-of-day balance of day d-1 = balance of day d minus
  that day d's net effect (money in for a bank account; for a card the balance is
  the amount owed, so spending raises it). Rows are `source='backfill'`. This is
  exact only if our txn history is complete for the account and the bank's
  "current" balance leaves out pending items (we skip pending rows for bank accounts
  but keep them for cards, whose "current" includes pending). Fees,
  transactions Plaid never reported, or txns deleted by the bank show up as drift.
- Days before an account's first transaction: the opening balance held constant
  (`source='flat'`). We know nothing earlier; it is a placeholder, not a fact.
- Venmo accounts are held flat too (their transactions are not balance movements).
- Investments, loans and accounts with no transactions: Plaid gives no balance
  history, so the earliest known balance is held flat back to the start of the
  window (`source='flat'`). Real market moves and loan paydown are NOT reflected
  before the first real snapshot, so net worth before then is approximate.
- Existing rows are never overwritten (a real snapshot always wins).
"""

from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable

from .config import today

# Account types whose balance moves with their transactions.
_SIGN = {"checking": 1, "savings": 1, "cash": 1, "credit": -1}


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def _untraceable(a: dict[str, Any]) -> bool:
    """A Venmo account's transactions include payments funded from the bank or a card, which never
    touched the Venmo balance: replaying them backward gives a nonsense balance."""
    return "venmo" in f"{a.get('name') or ''} {a.get('institution') or ''}".lower()


def reconstruct(accounts: list[dict[str, Any]], txns: Iterable[dict[str, Any]],
                anchors: dict[int, tuple[str, float]]) -> list[dict[str, Any]]:
    """Rows {account_id, day, balance, source} for the days BEFORE each account's anchor.

    anchors: account_id -> (day, balance) of the earliest real snapshot.
    Pure: no I/O. Days from the global start to the anchor day (exclusive) are covered
    for every anchored account, so the summed series has no steps from accounts joining late.
    """
    kind = {a["id"]: a.get("type") for a in accounts}
    by_acct: dict[int, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for t in txns:
        # Plaid's credit "current" balance already includes pending items (checked against a
        # card with a pending payment); depository "current" leaves them out.
        if t.get("amount") is None or (t.get("pending") and kind.get(t["account_id"]) != "credit"):
            continue
        by_acct[t["account_id"]][_d(t["posted"])] += float(t["amount"])

    live = [a for a in accounts if a["id"] in anchors and not a.get("archived")]
    traced = [a for a in live if a.get("type") in _SIGN and by_acct.get(a["id"]) and not _untraceable(a)]
    if not traced:
        return []
    start = min(min(by_acct[a["id"]]) for a in traced) - timedelta(days=1)  # include the opening balance

    rows: list[dict[str, Any]] = []
    for a in live:
        aid = a["id"]
        is_traced = a in traced
        first = min(by_acct[aid]) if is_traced else None
        sign = _SIGN.get(a.get("type"), 0)
        bal = float(anchors[aid][1])
        d = _d(anchors[aid][0])
        while d > start:
            # `bal` is the end of day d; step back to the end of day d-1 by undoing day d's txns.
            if first is not None and d >= first:
                bal -= sign * by_acct[aid].get(d, 0.0)
            d -= timedelta(days=1)
            src = "backfill" if first is not None and d >= first else "flat"
            rows.append({"account_id": aid, "day": d.isoformat(), "balance": round(bal, 2), "source": src})
    return rows


def manual_snapshots(accounts: list[dict[str, Any]], today: str) -> list[dict[str, Any]]:
    """Today's snapshot for accounts the bank sync doesn't see (manual loans etc.)."""
    return [{"account_id": a["id"], "day": today, "balance": a["balance"]}
            for a in accounts
            if a.get("plaid_item_id") is None and not a.get("archived") and a.get("balance") is not None]


def snapshot_manual(db: Any) -> int:
    accts = db.select("account", {"select": "id,balance,plaid_item_id,archived", "plaid_item_id": "is.null", "archived": "eq.false"})
    rows = manual_snapshots(accts, today().isoformat())
    db.upsert_many("balance_snapshot", rows, on_conflict="owner,account_id,day")
    return len(rows)


def _all(db: Any, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while True:
        page = db.select(table, {**params, "order": "id", "limit": "1000", "offset": str(len(out))})
        out += page
        if len(page) < 1000:
            return out


def main(argv: list[str]) -> int:
    from .config import Config
    from .supa import Supabase
    apply = "--apply" in argv
    cfg = Config.from_env()
    db = Supabase(cfg.supabase_url, cfg.supabase_anon_key, cfg.email, cfg.password)
    accounts = _all(db, "account", {"select": "id,name,institution,type,balance,archived,currency"})
    snaps = _all(db, "balance_snapshot", {"select": "account_id,day,balance"})
    txns = _all(db, "txn", {"select": "account_id,posted,amount,pending"})
    anchors: dict[int, tuple[str, float]] = {}
    for s in sorted(snaps, key=lambda s: s["day"]):
        if s["balance"] is not None:
            anchors.setdefault(s["account_id"], (s["day"], float(s["balance"])))
    rows = reconstruct(accounts, txns, anchors)
    by_src: dict[str, int] = defaultdict(int)
    for r in rows:
        by_src[r["source"]] += 1
    days = sorted({r["day"] for r in rows})
    print(f"{len(rows)} rows ({dict(by_src)}) over {days[0] if days else '-'} .. {days[-1] if days else '-'}"
          f" for {len({r['account_id'] for r in rows})} accounts")
    if not apply:
        print("dry run; pass --apply to write ")
        return 0
    for i in range(0, len(rows), 500):
        db.upsert_many("balance_snapshot", rows[i:i + 500], on_conflict="owner,account_id,day", ignore_duplicates=True)
    print("written (existing days left untouched)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
