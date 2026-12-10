import unittest

from fintrack import moneycat as mc


class VenmoTest(unittest.TestCase):
    def test_split(self):
        self.assertEqual(mc.split_venmo('Alex Smith "pizza 🍕"'), ("Alex Smith", "pizza 🍕"))
        self.assertEqual(mc.split_venmo('Sam J "Trip 2019"'), ("Sam J", "Trip 2019"))
        self.assertEqual(mc.split_venmo('Sam "she said "hi""'), ("Sam", 'she said "hi"'))
        self.assertEqual(mc.split_venmo('Sam ""'), ("Sam", ""))
        for name in ("Standard transfer", "Venmo", "", None, '"just a note"'):
            self.assertIsNone(mc.split_venmo(name))

    def test_notes_appended_once(self):
        self.assertEqual(mc.with_note(None, "rent"), "rent")
        self.assertEqual(mc.with_note("paid back", "rent"), "paid back\nrent")
        self.assertEqual(mc.with_note("paid back\nrent", "rent"), "paid back\nrent")
        self.assertEqual(mc.with_note("x", "  "), "x")

    def test_category_from_note(self):
        cases = {"🍕": "Dining and drinks", "beers + chips": "Dining and drinks", "🚗 insurance split": "Car",
                 "insurance": "Car", "October rent": "Housing and utilities", "water gas electric": "Housing and utilities",
                 "hotel": "Travel", "groceries": "Groceries", "parking": "Transportation",
                 "movie": "Entertainment and events", "happy birthday ❤️": mc.PERSONAL_VENMO,
                 "barcode scanner": mc.PERSONAL_VENMO}   # 'bar' only as a whole word
        for note, want in cases.items():
            self.assertEqual(mc.venmo_category(note), want, note)


class RuleTest(unittest.TestCase):
    RULES = [
        {"match": "Uber", "match_type": "exact", "merchant": None, "category": "Transportation"},
        {"match": "UBER *ONE", "match_type": "contains", "merchant": "Uber One", "category": "Subscriptions"},
        {"match": "CASH WITHDRAWAL", "match_type": "prefix", "merchant": "Cash withdrawal", "category": "Transfer"},
        {"match": "CASH WITHDRAWAL FEE", "match_type": "prefix", "merchant": "Cash withdrawal fee", "category": "Fees and interest"},
        {"match": "city garage", "merchant": "City Garage", "category": None},          # no match_type = exact
    ]

    def m(self, merchant, description=""):
        r = mc.match_rule(self.RULES, merchant, description)
        return r and (r.get("merchant"), r["category"])

    def test_exact_is_whole_payee_case_insensitive(self):
        self.assertEqual(self.m("UBER"), (None, "Transportation"))
        self.assertIsNone(self.m("Uber Eats"))
        self.assertEqual(self.m("City Garage"), ("City Garage", None))
        self.assertIsNone(self.m("City Garage East"))

    def test_prefix_longest_wins(self):
        self.assertEqual(self.m("CASH WITHDRAWAL Main Street"), ("Cash withdrawal", "Transfer"))
        self.assertEqual(self.m("cash withdrawal fee Main Street"), ("Cash withdrawal fee", "Fees and interest"))
        self.assertIsNone(self.m("ATM CASH WITHDRAWAL"))

    def test_contains_reads_description_and_beats_shorter_exact(self):
        self.assertEqual(self.m("Uber", "UBER *ONE MEMBERSHIP UBER.COM/BILL"), ("Uber One", "Subscriptions"))
        self.assertEqual(self.m("Uber", "UBER *TRIP"), (None, "Transportation"))

    def test_unknown_type_never_matches(self):
        self.assertIsNone(mc.match_rule([{"match": "x", "match_type": "regex", "category": "Car"}], "x"))

    def test_apply_rules_rename_only(self):
        rows = mc.apply_rules([{"merchant": "Uber", "description": "UBER *ONE", "category": "Mine"}], self.RULES,
                              category=False)
        self.assertEqual((rows[0]["merchant"], rows[0]["category"]), ("Uber One", "Mine"))


class CategoryTest(unittest.TestCase):
    def test_plaid_mapping(self):
        self.assertEqual(mc.plaid_category("FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT", "Burger Place"), "Dining and drinks")
        self.assertEqual(mc.plaid_category("FOOD_AND_DRINK", "", "WHOLE FOODS 123"), "Groceries")
        self.assertEqual(mc.plaid_category("LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"), "Transfer")
        self.assertEqual(mc.plaid_category("LOAN_PAYMENTS", "LOAN_PAYMENTS_CAR_PAYMENT"), "Car")
        self.assertEqual(mc.plaid_category("TRANSFER_OUT", ""), "Transfer")
        self.assertIsNone(mc.plaid_category("OTHER", ""))
        for primary in ("INCOME", "ENTERTAINMENT", "GENERAL_MERCHANDISE", "MEDICAL", "TRAVEL", "BANK_FEES"):
            self.assertIn(mc.plaid_category(primary, ""), mc.CATEGORIES)
        self.assertEqual(len(mc.CATEGORIES), 16)

    def test_nice_case(self):
        self.assertEqual(mc.tidy_merchant("12 MAIN ST DINER"), "12 Main St Diner")
        self.assertEqual(mc.tidy_merchant("Acme Services Inc."), "Acme Services")
        self.assertEqual(mc.tidy_merchant("McDonald's"), "McDonald's")
        self.assertEqual(mc.tidy_merchant("IRS TREAS 310"), "IRS Treas 310")


if __name__ == "__main__":
    unittest.main()
