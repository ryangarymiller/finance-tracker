import unittest

from fintrack import balance_history as bh, plaid_sync


def tx(aid, day, amt, pending=False):
    return {"account_id": aid, "posted": day, "amount": amt, "pending": pending}


class ReconstructTest(unittest.TestCase):
    def setUp(self):
        self.accts = [
            {"id": 1, "type": "checking"}, {"id": 2, "type": "credit"},
            {"id": 3, "type": "investment"}, {"id": 4, "type": "loan"},
        ]
        self.anchors = {1: ("2025-10-10", 100.0), 2: ("2025-10-10", 50.0),
                        3: ("2025-10-10", 1000.0), 4: ("2025-10-10", 500.0)}

    def rows(self, txns):
        out = {}
        for r in bh.reconstruct(self.accts, txns, self.anchors):
            out[(r["account_id"], r["day"])] = r
        return out

    def test_checking_walks_back(self):
        r = self.rows([tx(1, "2025-10-08", -30), tx(1, "2025-10-10", 20)])
        self.assertEqual(r[(1, "2025-10-09")]["balance"], 80.0)    # undo +20 on the 10th
        self.assertEqual(r[(1, "2025-10-09")]["source"], "backfill")
        self.assertEqual(r[(1, "2025-10-08")]["balance"], 80.0)    # end of the 8th (after -30)
        self.assertEqual(r[(1, "2025-10-07")]["balance"], 110.0)   # opening balance
        self.assertEqual(r[(1, "2025-10-07")]["source"], "flat")

    def test_credit_balance_is_amount_owed(self):
        r = self.rows([tx(1, "2025-10-01", 0), tx(2, "2025-10-09", -40)])  # a 40 purchase on the 9th
        self.assertEqual(r[(2, "2025-10-08")]["balance"], 50.0 - 40)       # owed 10 before it
        self.assertEqual(r[(2, "2025-10-09")]["balance"], 50.0)

    def test_pending_ignored_and_others_flat(self):
        r = self.rows([tx(1, "2025-10-05", -10), tx(1, "2025-10-09", -999, pending=True)])
        self.assertEqual(r[(1, "2025-10-09")]["balance"], 100.0)
        for acct, bal in ((3, 1000.0), (4, 500.0)):
            self.assertEqual(r[(acct, "2025-10-05")], {"account_id": acct, "day": "2025-10-05", "balance": bal, "source": "flat"})
        # window starts at the earliest transaction and ends the day before the anchor
        self.assertEqual(min(k[1] for k in r), "2025-10-04")
        self.assertEqual(max(k[1] for k in r), "2025-10-09")

    def test_credit_counts_pending(self):
        r = self.rows([tx(1, "2025-10-01", 0), tx(2, "2025-10-10", 25, pending=True)])  # pending payment
        self.assertEqual(r[(2, "2025-10-09")]["balance"], 75.0)

    def test_no_transactions_no_rows(self):
        self.assertEqual(bh.reconstruct(self.accts, [], self.anchors), [])

    def test_manual_snapshots_only_unlinked(self):
        rows = bh.manual_snapshots([
            {"id": 9, "plaid_item_id": None, "balance": 870.5, "archived": False},
            {"id": 8, "plaid_item_id": 3, "balance": 1, "archived": False},
            {"id": 7, "plaid_item_id": None, "balance": None, "archived": False}], "2025-10-27")
        self.assertEqual(rows, [{"account_id": 9, "day": "2025-10-27", "balance": 870.5}])


class HoldingsTest(unittest.TestCase):
    def test_rows(self):
        resp = {"securities": [{"security_id": "s", "name": "Acme", "ticker_symbol": "ACM", "type": "equity", "is_cash_equivalent": False}],
                "holdings": [{"account_id": "P", "security_id": "s", "quantity": 2, "institution_price": 5,
                              "institution_value": 10, "cost_basis": 8, "iso_currency_code": "USD",
                              "institution_price_as_of": "2025-10-26"},
                             {"account_id": "other", "security_id": "s", "quantity": 1, "institution_value": 1}]}
        rows = plaid_sync.holding_rows(resp, {"P": 30}, "now")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["account_id"], rows[0]["ticker"], rows[0]["value"], rows[0]["cost_basis"]), (30, "ACM", 10, 8))


if __name__ == "__main__":
    unittest.main()


class VenmoTest(unittest.TestCase):
    def test_venmo_flat(self):
        accts = [{"id": 1, "type": "checking", "name": "Chk"}, {"id": 2, "type": "checking", "name": "Venmo"}]
        rows = bh.reconstruct(accts, [tx(1, "2025-10-05", -10), tx(2, "2025-10-05", -500)],
                              {1: ("2025-10-10", 100.0), 2: ("2025-10-10", 5.0)})
        self.assertTrue(all(r["balance"] == 5.0 and r["source"] == "flat" for r in rows if r["account_id"] == 2))
