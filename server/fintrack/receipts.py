"""Receipts: validate, save, link to the bank charge, delete.

A receipt is the itemised side of a card charge. It is read from a photo, PDF or
pasted text (receipt_reader.py), typed in by hand, or edited afterwards; every path
goes through `validate_receipt` so a receipt behaves the same wherever it comes from:

  1. `validate_receipt` normalises and checks the numbers, and collects a `warning`
     for anything that does not add up (it never trusts its input);
  2. `save_receipt` inserts the receipt and its lines (refusing an exact duplicate);
  3. `link_txn` links the matching Plaid/CSV transaction (posted within a day,
     exactly -total, merchant looks like the store); `link_pending` retries for
     receipts that were saved before their charge posted (called after every sync).

Nothing here logs line text, store names or amounts: only counts.
`payment` is a description ("Visa contactless"); digit groups and "ending in 1234" /
approval codes are stripped on the way in. Card numbers are never stored.
"""

from __future__ import annotations

import difflib
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from . import config

log = logging.getLogger("fintrack.receipts")

MAX_LINES = 150
MONEY_TOL = 0.011
SOURCES = ("photo", "text", "manual", "email")
EMAIL_TXN_DAYS = 3       # an emailed receipt's charge can post a few days after the mail
KINDS = ("restaurant", "delivery", "grocery", "rideshare", "subscription", "travel", "retail", "other")
_STOP = {"a", "an", "the", "some", "more", "new", "my", "of", "for", "to", "and", "extra", "pack", "packs"}


class ReceiptError(ValueError):
    """A receipt the code won't save; the message is shown to the user."""


# ------------------------------------------------------------------- helpers --
def _money(v: Any, name: str, *, required: bool = False, low: float = -100000, high: float = 100000) -> float | None:
    if v is None or v == "":
        if required:
            raise ReceiptError(f"{name} is missing")
        return None
    if isinstance(v, bool):
        raise ReceiptError(f"{name} must be a number")
    if isinstance(v, str):
        v = v.replace("$", "").replace(",", "").strip()
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ReceiptError(f"{name} must be a number") from None
    if n != n or not low <= n <= high:
        raise ReceiptError(f"{name} is out of range")
    return round(n, 2)


def _text(v: Any, limit: int) -> str | None:
    if not isinstance(v, str):
        return None
    t = " ".join(v.split())
    return t[:limit] if t else None


_CODE_WORDS = {"ending", "end", "x", "xx", "xxxx", "acct", "account", "auth", "authorization", "approval",
               "appr", "ref", "code", "no", "no.", "#", "card", "cc", "last", "in", "with", "number"}


def clean_payment(v: Any) -> str | None:
    """"Visa contactless ending 4242 appr 018833" -> "Visa contactless": digit groups, masked numbers
    and the words that introduce them never reach the database."""
    t = _text(v, 120)
    if not t:
        return None
    keep: list[str] = []
    for w in t.split():
        bare = w.strip("*#:.,-xX")
        if re.search(r"\d{2,}", w) or (not bare and w.strip(":.,") and len(w) >= 2):
            while keep and keep[-1].lower().strip(":.,") in _CODE_WORDS:
                keep.pop()
            continue
        keep.append(w)
    while keep and keep[-1].lower().strip(":.,") in _CODE_WORDS:
        keep.pop()
    out = " ".join(keep).strip(" ,:;-")
    return out[:80] or None


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower()).strip()


def _singular(w: str) -> str:
    if len(w) > 3 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _tokens(s: Any) -> list[str]:
    out = []
    for w in _norm(s).split():
        w = _singular(w)
        if w and w not in _STOP:
            out.append(w)
    return out


def title(s: str) -> str:
    """"WHOLE MILK 1GAL" -> "Whole Milk 1gal" (only a fallback display name)."""
    return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in s.split())


def _instant(day: str, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(date.fromisoformat(day), time(h, m), tzinfo=config.zone())


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- validation --
def validate_receipt(raw: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """A model- or user-supplied receipt -> a normalised dict (idempotent: validating its own
    output gives the same output). Raises ReceiptError. `warning` lists anything that doesn't add up.

    Input: store, day (YYYY-MM-DD), at (HH:MM, optional: noon when missing), total, lines
    [{name, display_name?, department?, qty?, unit?, unit_price?, price, taxable?}], and optionally
    subtotal, tax, tip, item_count, currency, kind, source, payment, notes. Days and times are in the
    configured time zone (FINTRACK_TIMEZONE, default UTC)."""
    if not isinstance(raw, dict):
        raise ReceiptError("not a receipt")
    now = now or _now()
    warn: list[str] = []
    store = _text(raw.get("store"), 120)
    if not store:
        raise ReceiptError("the store name is missing")

    day = str(raw.get("day") or "")
    at = str(raw.get("at") or "").strip() or None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ReceiptError("the receipt needs a date (YYYY-MM-DD)")
    if at is not None and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", at):
        raise ReceiptError("the time must be HH:MM")
    today = now.astimezone(config.zone()).date()
    try:
        d = date.fromisoformat(day)
    except ValueError:
        raise ReceiptError("that date doesn't exist") from None
    if d > today:
        raise ReceiptError("that receipt is from the future")
    ts = _instant(day, at or "12:00")
    if ts > now:                         # today, noon not reached yet (or a time a few minutes ahead)
        ts = now.astimezone(config.zone())
    if d.year < 2000:
        raise ReceiptError("that date is too long ago")

    # Dollars stay in a sane range; a foreign currency (VND, IDR, KRW...) can have six-figure unit prices.
    currency = str(raw.get("currency") or "USD").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ReceiptError("currency must be a 3-letter code")
    big = 10_000_000_000 if currency != "USD" else None
    line_max, money_max = big or 10000, big or 100000

    raw_lines = raw.get("lines")
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_lines, list):
        raise ReceiptError("lines must be a list")
    if len(raw_lines) > MAX_LINES:
        raise ReceiptError(f"at most {MAX_LINES} lines")
    lines = []
    for n, rl in enumerate(raw_lines, 1):
        if not isinstance(rl, dict):
            raise ReceiptError(f"line {n} is malformed")
        name = _text(rl.get("name"), 200)
        if not name:
            raise ReceiptError(f"line {n} has no name")
        price = _money(rl.get("price"), f"line {n} price", low=-line_max, high=line_max)
        unit = _text(rl.get("unit"), 12)
        unit = unit.lower() if unit else None
        qty = rl.get("qty")
        try:
            qty = 1.0 if qty in (None, "") else round(float(qty), 3)
        except (TypeError, ValueError):
            raise ReceiptError(f"line {n} qty must be a number") from None
        if isinstance(rl.get("qty"), bool) or not 0 < qty <= 10000:
            raise ReceiptError(f"line {n} qty must be above 0")
        up = _money(rl.get("unit_price"), f"line {n} unit price", low=-line_max, high=line_max)
        if price is None:
            if up is None:
                raise ReceiptError(f"line {n} has no price")
            price = round(qty * up, 2)
        if up is None and qty != 1:
            up = round(price / qty, 4 if unit else 2)
        elif up is None:
            up = price
        if abs(qty * up - price) > 0.025 + 0.005 * qty:
            warn.append(f"line {n}: {qty:g} x {up:.2f} is {qty * up:.2f}, not {price:.2f}")
        taxable = rl.get("taxable")
        if taxable is not None and not isinstance(taxable, bool):
            raise ReceiptError(f"line {n} taxable must be true or false")
        lines.append({"position": n, "name": name, "display_name": _text(rl.get("display_name"), 200) or title(name),
                      "department": _text(rl.get("department", rl.get("dept")), 60), "qty": qty, "unit": unit,
                      "unit_price": up, "price": price, "taxable": bool(taxable)})

    subtotal = _money(raw.get("subtotal"), "subtotal", low=0, high=money_max)
    tax = _money(raw.get("tax"), "tax", low=0, high=money_max)
    total = _money(raw.get("total"), "total", required=True, low=0, high=money_max)
    tip = _money(raw.get("tip"), "tip", low=0, high=money_max)
    asked = raw.get("item_count")
    if asked is not None and (isinstance(asked, bool) or not isinstance(asked, (int, float)) or asked < 0):
        raise ReceiptError("item_count must be a number")
    summed = round(sum(l["price"] for l in lines), 2)
    if lines:
        if subtotal is not None and abs(summed - subtotal) > MONEY_TOL:
            warn.append(f"the lines add up to {summed:.2f} but the subtotal is {subtotal:.2f} "
                        f"({'missing' if summed < subtotal else 'extra'} {abs(summed - subtotal):.2f}): check every line")
        base = subtotal if subtotal is not None else summed
        tipv = tip or 0.0
        if tax is not None and abs(base + tax + tipv - total) > MONEY_TOL:
            warn.append(f"subtotal {base:.2f} + tax {tax:.2f} is {base + tax:.2f}, not the total {total:.2f}")
        elif tax is None and abs(base + tipv - total) > MONEY_TOL:
            warn.append(f"the lines/subtotal are {base:.2f} but the total is {total:.2f}")
    counted = round(sum(1 if l["unit"] else l["qty"] for l in lines))
    count = int(asked) if asked is not None else (counted if lines else None)
    if asked is not None and lines and count != counted:
        warn.append(f"the receipt says {count} items but the lines count {counted}")

    source = raw.get("source") or "manual"
    if source not in SOURCES:
        raise ReceiptError("source must be photo, text, manual or email")
    kind = raw.get("kind")
    if kind in ("", "null"):
        kind = None
    if kind is not None and kind not in KINDS:
        raise ReceiptError("kind isn't one I know")
    local = ts.astimezone(config.zone())
    ext_id = _text(raw.get("ext_id"), 120)
    return {"store": store, "source": source, "ext_id": ext_id, "currency": currency, "tip": tip, "kind": kind,
            "ts": _iso(ts), "day": day, "at": local.strftime("%H:%M"),
            "subtotal": subtotal, "tax": tax, "total": total, "item_count": count,
            "payment": clean_payment(raw.get("payment")), "notes": _text(raw.get("notes"), 1000), "lines": lines,
            "lines_total": summed, **({"warning": "; ".join(warn)} if warn else {})}


# ------------------------------------------------------------------- matching --
def merchant_matches(store: str, txn: dict) -> bool:
    cand = f"{txn.get('merchant') or ''} {txn.get('description') or ''}"
    a = _tokens(store)
    if not a:
        return False
    b = set(_tokens(cand))
    hit = [w for w in a if w in b or any(difflib.SequenceMatcher(None, w, x).ratio() >= 0.85 for x in b)]
    if len(a) == 1:
        return bool(hit)
    return len(hit) >= max(1, len(a) - 1) and len(hit) >= 2 or _norm(store) in _norm(cand)


def name_match(a: str, b: str) -> bool:
    """Same store written two ways: equal, one contains the other as whole words, or very close."""
    x, y = _norm(a), _norm(b)
    if not x or not y:
        return False
    return x == y or f" {x} " in f" {y} " or f" {y} " in f" {x} " or difflib.SequenceMatcher(None, x, y).ratio() >= 0.85


def find_txn(db, receipt: dict, taken: set[int] | None = None, after_days: int = 1) -> dict | None:
    """The bank charge for a receipt: posted within a day of it, exactly -total, and the merchant
    looks like the store. When several fit, the closest in time wins; a tie links nothing."""
    day = date.fromisoformat(str(receipt["day"])[:10])
    lo, hi = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=after_days)).isoformat()
    rows = db.select("txn", {"select": "id,account_id,posted,amount,merchant,description,pending",
                             "and": f"(posted.gte.{lo},posted.lte.{hi})", "limit": "500", "order": "posted"})
    total = float(receipt["total"])
    taken = taken or set()
    good = []
    for t in rows:
        if not lo <= t["posted"] <= hi or t["id"] in taken:
            continue
        if abs(float(t["amount"]) + total) > 0.005 or not merchant_matches(receipt["store"], t):
            continue
        good.append((abs((date.fromisoformat(t["posted"]) - day).days), t))
    if not good:
        return None
    good.sort(key=lambda x: x[0])
    if len(good) > 1 and good[0][0] == good[1][0]:
        return None
    return good[0][1]


def link_txn(db, receipt_id: int) -> int | None:
    """Link one receipt to its bank charge if it is there now. Returns the txn id."""
    rows = db.select("receipt", {"select": "id,store,day,total,txn_id,currency,source", "id": f"eq.{receipt_id}", "limit": "1"})
    if not rows:
        return None
    if rows[0].get("txn_id"):
        return rows[0]["txn_id"]
    if (rows[0].get("currency") or "USD") != "USD":
        return None                      # the bank charge is in dollars; no safe amount match
    taken = {r["txn_id"] for r in db.select("receipt", {"select": "txn_id", "txn_id": "not.is.null", "limit": "5000"})}
    t = find_txn(db, rows[0], taken, EMAIL_TXN_DAYS if rows[0].get("source") == "email" else 1)
    if not t:
        return None
    db.update("receipt", {"id": f"eq.{receipt_id}"}, {"txn_id": t["id"]})
    return t["id"]


def link_pending(db, days: int = 21) -> int:
    """Link receipts that were saved before their charge arrived. Called after each bank sync."""
    since = (_now() - timedelta(days=days)).isoformat()
    n = 0
    for r in db.select("receipt", {"select": "id", "txn_id": "is.null", "ts": f"gte.{since}", "limit": "200"}):
        try:
            if link_txn(db, r["id"]):
                n += 1
        except Exception as exc:  # noqa: BLE001 - one receipt must not stop the sync
            log.warning("receipt %s: link failed: %s", r.get("id"), type(exc).__name__)
    if n:
        log.info("receipts: linked %d to their bank charge", n)
    return n


# ---------------------------------------------------------------------- save --
def find_duplicate(db, r: dict, ignore_id: int | None = None) -> dict | None:
    """The same receipt saved already (same store, minute and total): a double tap must not repeat it."""
    if r.get("ext_id"):
        same = db.select("receipt", {"select": "id,store,ts,total", "ext_id": f"eq.{r['ext_id']}", "limit": "1"})
        if same and same[0]["id"] != ignore_id:
            return same[0]
    rows = db.select("receipt", {"select": "id,store,ts,total", "ts": f"eq.{r['ts']}", "limit": "20"})
    return next((x for x in rows if x["id"] != ignore_id and abs(float(x["total"]) - r["total"]) < 0.005
                 and _norm(x["store"]) == _norm(r["store"])), None)


_HEADER = ("store", "ts", "day", "subtotal", "tax", "tip", "total", "item_count", "currency", "kind", "source",
           "payment", "notes", "ext_id")
_LINE = ("position", "name", "display_name", "department", "qty", "unit", "unit_price", "price", "taxable")


def _insert_lines(db, rid: int, lines: list[dict]) -> list[int]:
    ids = []
    for ln in lines:
        saved = db.insert("receipt_line", {"receipt_id": rid, **{k: ln[k] for k in _LINE}})
        ids.append(saved["id"])
    return ids


def save_receipt(db, raw: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """Validate and write a receipt and its lines, then try to link the bank charge.
    Returns {receipt_id, lines, warning, txn_id}."""
    r = validate_receipt(raw, now=now)
    dup = find_duplicate(db, r)
    if dup:
        raise ReceiptError(f"that receipt is already saved (receipt {dup['id']})")
    row = db.insert("receipt", {k: r[k] for k in _HEADER})
    rid = row["id"]
    _insert_lines(db, rid, r["lines"])
    txn_id = None
    try:
        txn_id = link_txn(db, rid)
    except Exception as exc:  # noqa: BLE001 - link_pending retries after the next sync
        log.warning("receipt %s: link failed: %s", rid, type(exc).__name__)
    log.info("receipt %s saved: %d lines, linked=%s", rid, len(r["lines"]), bool(txn_id))
    return {"receipt_id": rid, "lines": len(r["lines"]), "warning": r.get("warning"), "txn_id": txn_id}


def update_receipt(db, receipt_id: int, raw: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """Replace a saved receipt's fields and lines with a validated edit, then re-link its charge."""
    rows = db.select("receipt", {"select": "id", "id": f"eq.{receipt_id}", "limit": "1"})
    if not rows:
        raise ReceiptError("that receipt isn't there any more")
    r = validate_receipt(raw, now=now)
    if find_duplicate(db, r, ignore_id=receipt_id):
        raise ReceiptError("another receipt with the same store, time and total already exists")
    old = [x["id"] for x in db.select("receipt_line", {"select": "id", "receipt_id": f"eq.{receipt_id}", "limit": "1000"})]
    _insert_lines(db, receipt_id, r["lines"])           # new lines first: a failure never loses the old ones
    if old:
        db.delete("receipt_line", {"id": f"in.({','.join(str(i) for i in old)})"})
    db.update("receipt", {"id": f"eq.{receipt_id}"}, {**{k: r[k] for k in _HEADER}, "txn_id": None})
    txn_id = None
    try:
        txn_id = link_txn(db, receipt_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("receipt %s: link failed: %s", receipt_id, type(exc).__name__)
    return {"receipt_id": receipt_id, "lines": len(r["lines"]), "warning": r.get("warning"), "txn_id": txn_id}


def delete_receipt(db, receipt_id: int) -> None:
    """Delete a receipt; its lines go with it (cascade). The bank transaction is untouched."""
    rows = db.delete("receipt", {"id": f"eq.{receipt_id}"})
    if not rows:
        raise ReceiptError("that receipt isn't there any more")
