import os
import unittest

from fintrack import crypto, plaid_sync
from fintrack.plaid_sync import PlaidError

KEY = os.urandom(32)


class FakePlaid:
    def __init__(self, pages=None, fail=None):
        self.pages = list(pages or [])
        self.fail = fail
        self.calls = []

    def post(self, path, body):
        self.calls.append((path, body))
        if self.fail and path == self.fail[0]:
            raise PlaidError(self.fail[1], "nope")
        if path == "/accounts/get":
            return {"accounts": [
                {"account_id": "A1", "name": "Checking", "official_name": None, "mask": "1234",
                 "type": "depository", "subtype": "checking",
                 "balances": {"current": 100.5, "available": 90, "limit": None, "iso_currency_code": "USD"}},
                {"account_id": "C1", "name": "Card", "mask": "9876", "type": "credit", "subtype": "credit card",
                 "balances": {"current": 250, "available": 750, "limit": 1000, "iso_currency_code": "USD"}},
            ]}
        if path == "/transactions/sync":
            return self.pages.pop(0)
        if path == "/liabilities/get":
            return {"liabilities": {"credit": [{"account_id": "C1", "minimum_payment_amount": 35,
                                                "next_payment_due_date": "2025-11-12",
                                                "aprs": [{"apr_type": "purchase_apr", "apr_percentage": 24.99}]}]}}
        raise AssertionError(path)


class FakeDb:
    def __init__(self):
        self.accounts, self.txns, self.snaps, self.item_updates, self.deleted = {}, {}, [], [], []
        self.next_id = 1

    rules = []

    def select(self, table, params):
        if table == "category_rule":
            return self.rules
        return [{"plaid_account_id": k, "name": v["name"]} for k, v in self.accounts.items() if "renamed" in v]

    def upsert_many(self, table, rows, on_conflict, ignore_duplicates=False):
        out = []
        for r in rows:
            if table == "account":
                cur = self.accounts.setdefault(r["plaid_account_id"], {"id": len(self.accounts) + 1})
                cur.update(r); out.append(cur)
            elif table == "txn":
                if r["ext_id"] in self.txns and ignore_duplicates:
                    continue
                self.txns[r["ext_id"]] = dict(r); out.append(r)
            elif table == "balance_snapshot":
                self.snaps.append(r)
        return out

    def update(self, table, match, patch):
        if table == "plaid_item":
            self.item_updates.append(patch)
        elif table == "txn":
            self.txns[match["ext_id"][3:]].update(patch)
        elif table == "account":
            aid = int(match["id"][3:])
            next(a for a in self.accounts.values() if a["id"] == aid).update(patch)
        return []

    def delete(self, table, match):
        ids = [x.strip('"') for x in match["ext_id"][4:-1].split(",")]
        for i in ids:
            self.txns.pop(i, None)
        self.deleted += ids
        return []


def item(products=("transactions", "liabilities"), cursor=None):
    return {"id": 7, "institution_name": "Test Bank", "products": list(products), "cursor": cursor,
            "access_token_enc": crypto.to_pg_hex(crypto.encrypt("access-xyz", KEY, plaid_sync.TOKEN_CONTEXT))}


def txn(tid, amount, acct="A1", pending=False, cat="FOOD_AND_DRINK", detailed=""):
    return {"transaction_id": tid, "account_id": acct, "date": "2025-10-20", "amount": amount,
            "name": "SQ *COFFEE", "merchant_name": "Coffee", "pending": pending,
            "personal_finance_category": {"primary": cat, "detailed": detailed}}


class SyncTest(unittest.TestCase):
    def test_full_sync(self):
        db = FakeDb()
        plaid = FakePlaid(pages=[
            {"added": [txn("t1", 4.5)], "modified": [], "removed": [], "next_cursor": "c1", "has_more": True},
            {"added": [txn("t2", -1000, cat="INCOME"), txn("t3", 250, acct="C1", cat="LOAN_PAYMENTS",
                                                           detailed="LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")],
             "modified": [], "removed": [], "next_cursor": "c2", "has_more": False},
        ])
        r = plaid_sync.sync_item(db, plaid, KEY, item())
        self.assertTrue(r["ok"])
        self.assertEqual(r["added"], 3)
        # Token decrypted and sent; sign flipped; card payment counted as a transfer.
        self.assertEqual(plaid.calls[0][1]["access_token"], "access-xyz")
        self.assertEqual(db.txns["plaid:t1"]["amount"], -4.5)
        self.assertEqual(db.txns["plaid:t1"]["category"], "Dining and drinks")
        self.assertEqual(db.txns["plaid:t2"]["amount"], 1000)
        self.assertEqual(db.txns["plaid:t3"]["category"], "Transfer")
        self.assertEqual(db.accounts["C1"]["type"], "credit")
        self.assertEqual(db.accounts["A1"]["last4"], "1234")
        self.assertEqual(db.accounts["C1"]["details"]["apr"], 24.99)
        self.assertEqual(len(db.snaps), 2)
        self.assertEqual(db.item_updates[-1]["cursor"], "c2")
        self.assertEqual(db.item_updates[-1]["status"], "ok")

    def test_modified_keeps_category_and_removed_deletes(self):
        db = FakeDb()
        db.txns["plaid:t1"] = {"ext_id": "plaid:t1", "category": "My own", "amount": -4.5, "pending": True}
        db.txns["plaid:old"] = {"ext_id": "plaid:old"}
        plaid = FakePlaid(pages=[{"added": [txn("t1", 9)], "modified": [txn("t1", 5)],
                                  "removed": [{"transaction_id": "old"}], "next_cursor": "c9", "has_more": False}])
        plaid_sync.sync_item(db, plaid, KEY, item(products=("transactions",), cursor="c8"))
        self.assertEqual(db.txns["plaid:t1"]["category"], "My own")
        self.assertEqual(db.txns["plaid:t1"]["amount"], -5)
        self.assertNotIn("plaid:old", db.txns)
        self.assertEqual(plaid.calls[1][1]["cursor"], "c8")

    def test_payee_codes_stripped_and_rules_applied(self):
        self.assertEqual(plaid_sync.clean_payee("EXAMPLE BANK EXT TRNSFR 2610"), "EXAMPLE BANK EXT TRNSFR")
        self.assertEqual(plaid_sync.clean_payee("CARD AUTOPAY PAYMENT 260924"), "CARD AUTOPAY PAYMENT")
        self.assertEqual(plaid_sync.clean_payee("EXAMPLE BANK EXT TRNSFR 261014~ Tran:"), "EXAMPLE BANK EXT TRNSFR")
        self.assertEqual(plaid_sync.clean_payee("Highway 9 Diner"), "Highway 9 Diner")
        self.assertEqual(plaid_sync.clean_payee("7-Eleven"), "7-Eleven")
        self.assertEqual(plaid_sync.clean_payee('Sam J "Trip 2019"'), 'Sam J "Trip 2019"')
        db = FakeDb()
        db.rules = [{"match": "example bank ext trnsfr", "merchant": "Auto loan", "category": "Car"}]
        t = txn("p1", 415.71, cat="TRANSFER_OUT")
        t.update(name="EXAMPLE BANK EXT TRNSFR 2611", merchant_name=None)
        plaid_sync.sync_item(db, FakePlaid(pages=[{"added": [t], "modified": [], "removed": [], "next_cursor": "c", "has_more": False}]),
                             KEY, item(products=("transactions",)))
        self.assertEqual((db.txns["plaid:p1"]["merchant"], db.txns["plaid:p1"]["category"]), ("Auto loan", "Car"))

    def test_venmo_payee_split_and_prefix_rule(self):
        db = FakeDb()
        db.rules = [{"match": "ACME PAYROLL", "match_type": "prefix", "merchant": "Acme (pay)", "category": "Income"}]
        v = txn("v1", 12, acct="A1", cat="TRANSFER_OUT")
        v.update(name='Alex B "pizza 🍕"', merchant_name=None)
        p = txn("p2", -2000, cat="INCOME")
        p.update(name="ACME PAYROLL 261015", merchant_name=None)
        plaid_sync.sync_item(db, FakePlaid(pages=[{"added": [v, p], "modified": [], "removed": [], "next_cursor": "c",
                                                   "has_more": False}]), KEY, item(products=("transactions",)))
        row = db.txns["plaid:v1"]
        self.assertEqual((row["merchant"], row["notes"], row["category"]), ("Alex B", "pizza 🍕", "Dining and drinks"))
        self.assertEqual((db.txns["plaid:p2"]["merchant"], db.txns["plaid:p2"]["category"]), ("Acme (pay)", "Income"))

    def test_modified_row_keeps_rule_name_not_category(self):
        db = FakeDb()
        db.rules = [{"match": "Coffee", "match_type": "exact", "merchant": "Corner coffee", "category": "Groceries"}]
        db.txns["plaid:t1"] = {"ext_id": "plaid:t1", "merchant": "Corner coffee", "category": "Mine", "amount": -4.5}
        plaid_sync.sync_item(db, FakePlaid(pages=[{"added": [], "modified": [txn("t1", 5)], "removed": [],
                                                   "next_cursor": "c", "has_more": False}]), KEY, item(products=("transactions",)))
        self.assertEqual((db.txns["plaid:t1"]["merchant"], db.txns["plaid:t1"]["category"]), ("Corner coffee", "Mine"))

    def test_owner_rename_survives_sync(self):
        db = FakeDb()
        db.accounts["A1"] = {"id": 1, "name": "My checking", "renamed": True}
        plaid_sync.sync_item(db, FakePlaid(), KEY, item(products=()))
        self.assertEqual(db.accounts["A1"]["name"], "My checking")
        self.assertEqual(db.accounts["C1"]["name"], "Card")

    def test_login_required_marks_relink(self):
        db = FakeDb()
        r = plaid_sync.sync_item(db, FakePlaid(fail=("/accounts/get", "ITEM_LOGIN_REQUIRED")), KEY, item())
        self.assertFalse(r["ok"])
        self.assertEqual(db.item_updates[-1]["status"], "relink")

    def test_other_error_keeps_cursor(self):
        db = FakeDb()
        plaid_sync.sync_item(db, FakePlaid(fail=("/transactions/sync", "INTERNAL_SERVER_ERROR")), KEY, item(cursor="keep"))
        self.assertEqual(db.item_updates[-1]["status"], "error")
        self.assertNotIn("cursor", db.item_updates[-1])

    def test_loan_only_item_skips_transactions(self):
        db = FakeDb()
        plaid = FakePlaid()
        r = plaid_sync.sync_item(db, plaid, KEY, item(products=("liabilities",)))
        self.assertTrue(r["ok"])
        self.assertNotIn("/transactions/sync", [c[0] for c in plaid.calls])

    def test_link_modes(self):
        p = FakePlaid()
        p.post = lambda path, body: p.calls.append(body) or {"link_token": "link-x"}
        self.assertEqual(plaid_sync.link_token(p, "bank"), "link-x")
        self.assertEqual(p.calls[-1]["products"], ["transactions"])
        self.assertEqual(p.calls[-1]["transactions"], {"days_requested": 730})
        plaid_sync.link_token(p, "loan")
        self.assertEqual(p.calls[-1]["products"], ["liabilities"])
        plaid_sync.link_token(p, "bank", access_token="access-1")
        self.assertNotIn("products", p.calls[-1])
        with self.assertRaises(ValueError):
            plaid_sync.link_token(p, "nonsense")


if __name__ == "__main__":
    unittest.main()
