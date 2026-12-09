"""Money categories, payee rules and the Venmo person/note split.

One place for the category set so bank sync and the tests agree. The web app
keeps the same list in `web/src/moneyData.ts` (MONEY_CATEGORIES).

- `CATEGORIES`: the 16 buckets. "Transfer" is money moving between your own
  accounts (card payments, brokerage funding, Venmo funding, cash); the app's
  totals leave it (and Income) out of spending.
- `plaid_category`: Plaid's personal_finance_category -> one of the 16.
- `split_venmo`: Venmo payees arrive as `Person "note"`; the person is the
  merchant and the note belongs in txn.notes. `venmo_category` reads the note.
- `match_rule` / `apply_rules`: category_rule rows with match_type exact|prefix|contains.
  The longest matching pattern wins; ties go exact > prefix > contains.
"""

from __future__ import annotations

import re
from typing import Any

TRANSFER = "Transfer"
PERSONAL_VENMO = "Personal (Venmo)"
CATEGORIES = [
    "Income", TRANSFER, PERSONAL_VENMO, "Groceries", "Dining and drinks", "Transportation",
    "Car", "Housing and utilities", "Subscriptions", "Shopping", "Entertainment and events",
    "Travel", "Health and personal care", "Debt payments", "Fees and interest", "Government and giving",
]

# Food and drink that is a shop, not a meal out. Plaid sometimes files supermarkets
# under restaurants; these words in the payee text correct that.
GROCERY_STORES = ("grocery", "groceries", "supermarket", "whole foods", "trader joe", "kroger", "safeway",
                  "publix", "aldi", "costco", "walmart", "target", "instacart", "liquor")

_PLAID_PRIMARY = {
    "INCOME": "Income",
    "BANK_FEES": "Fees and interest",
    "ENTERTAINMENT": "Entertainment and events",
    "FOOD_AND_DRINK": "Dining and drinks",
    "GENERAL_MERCHANDISE": "Shopping",
    "GENERAL_SERVICES": "Shopping",
    "HOME_IMPROVEMENT": "Housing and utilities",
    "RENT_AND_UTILITIES": "Housing and utilities",
    "MEDICAL": "Health and personal care",
    "PERSONAL_CARE": "Health and personal care",
    "GOVERNMENT_AND_NON_PROFIT": "Government and giving",
    "TRANSPORTATION": "Transportation",
    "TRAVEL": "Travel",
    "LOAN_PAYMENTS": "Debt payments",
}
_PLAID_DETAILED = {
    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT": TRANSFER,
    "LOAN_PAYMENTS_CAR_PAYMENT": "Car",
    "FOOD_AND_DRINK_GROCERIES": "Groceries",
    "FOOD_AND_DRINK_BEER_WINE_AND_LIQUOR": "Groceries",
    "GENERAL_SERVICES_AUTOMOTIVE": "Car",
    "GENERAL_SERVICES_INSURANCE": "Car",
    "BANK_FEES_INTEREST_CHARGE": "Fees and interest",
}


def plaid_category(primary: str, detailed: str, text: str = "") -> str | None:
    """Plaid's labels -> our set. `text` (payee + description) spots grocery stores
    Plaid filed under restaurants. Unknown/OTHER -> None (uncategorised)."""
    if primary.startswith("TRANSFER"):
        return TRANSFER
    cat = _PLAID_DETAILED.get(detailed) or _PLAID_PRIMARY.get(primary)
    if cat == "Dining and drinks" and any(g in text.lower() for g in GROCERY_STORES):
        return "Groceries"
    return cat


# ---------- Venmo ----------

_VENMO = re.compile(r'^\s*(?P<who>[^"]+?)\s*"(?P<note>.*)"\s*$', re.S)


def split_venmo(name: str | None) -> tuple[str, str] | None:
    """'Alex B "pizza 🍕"' -> ('Alex B', 'pizza 🍕'); anything else -> None."""
    m = _VENMO.match(name or "")
    if not m or not m.group("who").strip():
        return None
    return m.group("who").strip(), m.group("note").strip()


def with_note(notes: str | None, note: str) -> str | None:
    """Append the Venmo note to existing notes (once)."""
    note = note.strip()
    if not note:
        return notes or None
    cur = (notes or "").strip()
    if not cur:
        return note
    return cur if note in cur else f"{cur}\n{note}"


# Checked in order: the first bucket with a hit wins. Words match whole words;
# emoji anywhere in the note.
_VENMO_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("Housing and utilities", ("rent", "electric", "utilities", "internet", "wifi", "apt", "🏠")),
    ("Car", ("insurance", "🚗")),
    ("Travel", ("trip", "hotel", "airbnb", "flight", "flights", "✈", "✈️")),
    ("Groceries", ("groceries", "grocery")),
    ("Dining and drinks", ("food", "pizza", "burger", "burgers", "dinner", "lunch", "breakfast", "brunch",
                           "beer", "beers", "drinks", "coffee", "wings", "steak", "tacos", "sushi", "bar",
                           "brewery", "🍕", "🍔", "🍟", "🌮", "🍣", "🍺", "🍻", "🍷", "🍸", "☕", "🍩", "🍗", "🌯")),
    ("Transportation", ("parking", "gas", "uber", "lyft", "toll", "tolls", "⛽")),
    ("Entertainment and events", ("movie", "movies", "ticket", "tickets", "concert", "golf", "show",
                                  "🎟", "🎬")),
]


def venmo_category(note: str) -> str:
    low = note.lower()
    words = set(re.findall(r"[a-z]+", low))
    for cat, keys in _VENMO_KEYWORDS:
        for k in keys:
            if (k in words) if k.isascii() else (k in note):
                return cat
    return PERSONAL_VENMO


# ---------- payee rules ----------

_TYPE_RANK = {"exact": 0, "prefix": 1, "contains": 2}


def rule_matches(rule: dict[str, Any], merchant: str, description: str = "") -> bool:
    """exact: the payee, case-insensitive. prefix/contains: the payee or the raw bank text."""
    pat = (rule.get("match") or "").strip().lower()
    if not pat:
        return False
    kind = rule.get("match_type") or "exact"
    texts = [merchant.strip().lower()]
    if kind == "exact":
        return texts[0] == pat
    texts.append(description.strip().lower())
    if kind == "prefix":
        return any(t.startswith(pat) for t in texts)
    if kind == "contains":
        return any(pat in t for t in texts)
    return False


def match_rule(rules: list[dict[str, Any]], merchant: str | None, description: str | None = "") -> dict[str, Any] | None:
    """The most specific rule for a payee: longest pattern, then exact > prefix > contains."""
    hits = [r for r in rules if rule_matches(r, merchant or "", description or "")]
    if not hits:
        return None
    return min(hits, key=lambda r: (-len(r["match"].strip()), _TYPE_RANK.get(r.get("match_type") or "exact", 9)))


def apply_rules(rows: list[dict[str, Any]], rules: list[dict[str, Any]],
                category: bool = True) -> list[dict[str, Any]]:
    """Your payee rules (category_rule) win over the bank's labels.
    `category=False` only renames (for rows whose category may have been edited)."""
    for row in rows:
        r = match_rule(rules, row.get("merchant"), row.get("description"))
        if r:
            row["merchant"] = r.get("merchant") or row.get("merchant")
            if category:
                row["category"] = r.get("category") or row.get("category")
    return rows


# ---------- display names ----------

_KEEP_UPPER = {"ATM", "ACH", "IRS", "US", "USA", "BP", "CVS", "REI", "LLC", "AMC", "UPS", "USPS", "DMV",
               "TJX", "HSA", "II", "III"}


def nice_case(name: str) -> str:
    """Title-case ALL-CAPS (or all-lowercase) bank text ('12 MAIN ST DINER' ->
    '12 Main St Diner'); leave anything already in mixed case alone."""
    letters = [c for c in name if c.isalpha()]
    if len(letters) < 3 or (any(c.islower() for c in letters) and any(c.isupper() for c in letters)):
        return name

    def word(w: str) -> str:
        if w.upper() in _KEEP_UPPER and w.isupper() or not any(c.isalpha() for c in w):
            return w
        return w[0].upper() + w[1:].lower() if w[0].isalpha() else w[0] + w[1:2].upper() + w[2:].lower()
    return " ".join(word(w) for w in name.split(" "))


_TAIL = re.compile(r"\s+(?:inc\.?|& more|food truck)$", re.I)


def tidy_merchant(name: str) -> str:
    """Display name for a payee no rule renamed: nice case, minus trailing 'Inc.',
    '& More', 'Food Truck' (so 'Acme Pizza & More' and 'Acme Pizza' are one payee)."""
    return _TAIL.sub("", nice_case(name.strip())).strip() or name
