import base64
import json
import os
import unittest
from datetime import datetime, timezone
from unittest import mock

from fintrack import crypto, gmail, receipt_emails as re_, receipts
from fintrack.claude_backend import BackendError
from test_receipts import FakeDb, charge


def mail(mid, sender, subject, body_html, ms=None):
    ms = ms or int(datetime(2025, 6, 14, 15, 30, tzinfo=timezone.utc).timestamp() * 1000)
    data = base64.urlsafe_b64encode(body_html.encode()).decode()
    return {"id": mid, "internalDate": str(ms),
            "payload": {"headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject},
                                    {"name": "Date", "value": "Sat, 14 Jun 2025 11:30:00 -0400"}],
                        "mimeType": "text/html", "body": {"data": data}}}


BODY = "<html><body><p>Thanks for your order from Acme Coffee</p><table><tr><td>Latte</td><td>$4.50</td></tr></table><p>Total $4.50</p></body></html>"
EXTRACTION = {"is_receipt": True, "store": "Acme Coffee", "kind": "restaurant", "currency": "USD", "date": "2025-06-14",
              "subtotal": 4.5, "tax": 0, "tip": None, "total": 4.5, "payment": "Visa ending 4242",
              "lines": [{"name": "Latte", "qty": 1, "price": 4.5, "type": "item"}]}


class FakeMailbox:
    def __init__(self, mails):
        self.mails = {m["id"]: m for m in mails}
        self.full_reads = 0

    def list_ids(self, days):
        return list(self.mails)

    def meta(self, mid):
        return self.mails[mid]

    def full(self, mid):
        self.full_reads += 1
        return self.mails[mid]


class EmailDb(FakeDb):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.scans = {}

    def select(self, table, params):
        if table == "email_scan":
            return list(self.scans.values())
        if table == "receipt" and params.get("source") == "eq.email":
            return [dict(r) for r in self.receipts.values() if r["source"] == "email"]
        return super().select(table, params)

    def upsert_many(self, table, rows, on_conflict, **kw):
        for r in rows:
            self.scans[r["msg_id"]] = {"id": len(self.scans) + 1, **r}
        return rows


class Backend:
    name = "fake"
    default_model = "m"

    def __init__(self, answer=EXTRACTION):
        self.answer, self.calls = answer, 0

    def complete(self, system, prompt, files=None, **kw):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


class TestPrefilter(unittest.TestCase):
    def test_keep_and_drop(self):
        keep = re_.keep_by_headers
        self.assertTrue(keep("Acme <orders@acme.example>", "Your receipt from Acme"))
        self.assertTrue(keep("Uber Receipts <noreply@uber.com>", "Your Tuesday trip with Uber"))
        self.assertTrue(keep("Spotify <no-reply@spotify.com>", "Your payment was successful"))
        self.assertFalse(keep("Shop <news@shop.example>", "50% off sale: shop now"))
        self.assertFalse(keep("Shop <ship@shop.example>", "Your order has shipped"))
        self.assertFalse(keep("Bank <alerts@chase.com>", "Payment received: your receipt"))
        self.assertFalse(keep("Venmo <venmo@venmo.com>", "You paid Sam"))
        self.assertFalse(keep("Someone <a@person.example>", "hello"))

    def test_sender_domain(self):
        self.assertEqual(re_.sender_domain("Uber <no-reply@mail.uber.com>"), "uber.com")
        self.assertEqual(re_.sender_domain("x <a@shop.example.co.uk>"), "example.co.uk")

    def test_html_to_text(self):
        t = re_.message_text(mail("1", "a", "b", BODY)["payload"])
        self.assertIn("Latte", t)
        self.assertIn("$4.50", t)
        self.assertNotIn("<td>", t)

    def test_generic_lists_only(self):
        for d in re_.KNOWN_SENDERS:
            self.assertRegex(d, r"^[a-z0-9]+\.com$")


class TestExtraction(unittest.TestCase):
    def test_validation_is_strict(self):
        v = re_.validate_extraction
        self.assertIsNone(v({"is_receipt": False}))
        self.assertIsNone(v({"is_receipt": True, "store": "X", "total": 0}))
        self.assertIsNone(v({"is_receipt": True, "total": 5}))
        with self.assertRaises(re_.ExtractError):
            v([1])
        ex = v({**EXTRACTION, "kind": "hax", "date": "yesterday", "currency": "12", "evil": 1,
                "lines": [{"name": "A", "price": "$1.25"}, "junk", {"name": "", "price": 1}]})
        self.assertEqual((ex["kind"], ex["date"], ex["currency"]), ("other", None, "USD"))
        self.assertEqual(ex["lines"], [{"name": "A", "qty": 1.0, "price": 1.25, "type": "item"}])
        self.assertNotIn("evil", ex)

    def test_to_raw(self):
        ex = re_.validate_extraction(EXTRACTION)
        ms = int(datetime(2025, 6, 14, 15, 30, tzinfo=timezone.utc).timestamp() * 1000)
        raw = re_.to_raw(ex, "abc", ms)
        self.assertEqual((raw["source"], raw["ext_id"], raw["day"], raw["at"]), ("email", "email:abc", "2025-06-14", "15:30"))
        r = receipts.validate_receipt(raw, now=datetime(2025, 6, 15, tzinfo=timezone.utc))
        self.assertNotIn("warning", r)
        # no itemised lines: a single synthetic line; subscription senders are flagged
        ex2 = re_.validate_extraction({**EXTRACTION, "store": "Spotify", "lines": []})
        raw2 = re_.to_raw(ex2, "q", ms)
        self.assertEqual((raw2["kind"], len(raw2["lines"])), ("subscription", 1))
        # an earlier printed date wins over the mail's clock
        ex3 = re_.validate_extraction({**EXTRACTION, "date": "2025-05-20"})
        self.assertEqual(re_.to_raw(ex3, "z", ms)["day"], "2025-05-20")


class TestScan(unittest.TestCase):
    def setUp(self):
        self.db = EmailDb([charge(5, "2025-06-14", -4.5, "Acme Coffee")])
        self.mails = [mail("m1", "Acme <orders@acme.example>", "Your receipt from Acme Coffee", BODY),
                      mail("m2", "Deals <news@deals.example>", "50% off everything", BODY),
                      mail("m3", "Friend <f@friend.example>", "Lunch?", "<p>hi</p>")]
        self.now = mock.patch("fintrack.receipts._now", return_value=datetime(2025, 6, 15, 12, tzinfo=timezone.utc))
        self.now.start()
        self.addCleanup(self.now.stop)

    def run_scan(self, backend=None, **kw):
        self.mb = FakeMailbox(self.mails)
        self.be = backend or Backend()
        return re_.scan(self.db, self.mb, 14, self.be, "m", **kw)

    def test_files_a_receipt_links_the_charge_and_judges_each_mail_once(self):
        res = self.run_scan()
        self.assertEqual((res["receipts_created"], res["txns_linked"], res["prefiltered"]), (1, 1, 2))
        rec = next(iter(self.db.receipts.values()))
        self.assertEqual((rec["source"], rec["ext_id"], rec["txn_id"]), ("email", "email:m1", 5))
        self.assertEqual({s["verdict"] for s in self.db.scans.values()}, {"receipt", "not_receipt"})
        self.assertEqual((self.mb.full_reads, self.be.calls), (1, 1))      # only the survivor was read in full
        res2 = self.run_scan()
        self.assertEqual(res2["already_judged"], 3)
        self.assertEqual((self.mb.full_reads, self.be.calls, len(self.db.receipts)), (0, 0, 1))

    def test_dry_run_writes_nothing(self):
        res = self.run_scan(dry_run=True, limit=5)
        self.assertEqual(res["would_create"], 1)
        self.assertEqual((len(self.db.receipts), len(self.db.scans)), (0, 0))

    def test_not_a_receipt_and_errors_are_recorded(self):
        self.run_scan(Backend({"is_receipt": False}))
        self.assertEqual(self.db.scans["m1"]["verdict"], "not_receipt")
        db2 = self.db = EmailDb()
        res = self.run_scan(Backend(BackendError("down")))
        self.assertEqual((res["extract_errors"], db2.scans["m1"]["verdict"], db2.scans["m1"]["attempts"]), (1, "error", 1))

    def test_same_purchase_from_two_mails_is_one_receipt(self):
        self.mails.append(mail("m4", "Acme <orders@acme.example>", "Receipt for your order", BODY,
                               ms=int(datetime(2025, 6, 14, 15, 40, tzinfo=timezone.utc).timestamp() * 1000)))
        res = self.run_scan()
        self.assertEqual((res["receipts_created"], res["duplicates"], len(self.db.receipts)), (1, 1, 1))

    def test_nothing_private_is_logged_or_stored_in_the_scan_table(self):
        with self.assertLogs("fintrack.receipt_emails", level="DEBUG") as cm:
            log = __import__("logging").getLogger("fintrack.receipt_emails")
            log.warning("sentinel")
            self.run_scan(Backend(BackendError("down")))
        out = " ".join(cm.output)
        for word in ("Acme", "Latte", "receipt from", "orders@"):
            self.assertNotIn(word, out)
        for row in self.db.scans.values():
            self.assertEqual(set(row), {"id", "msg_id", "sender_domain", "verdict", "attempts", "receipt_id", "scanned_at"})


class TestGmail(unittest.TestCase):
    def test_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FINTRACK_GMAIL_SCAN", None)
            self.assertFalse(gmail.enabled())
            with self.assertRaises(Exception):
                gmail.require_enabled()
        with mock.patch.dict(os.environ, {"FINTRACK_GMAIL_SCAN": "1"}):
            self.assertTrue(gmail.enabled())

    def test_auth_url_is_read_only_pkce(self):
        v, ch = gmail.pkce()
        url = gmail.auth_url("cid", "st", ch)
        self.assertIn("gmail.readonly", url)
        self.assertNotIn("gmail.modify", url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertNotIn(v, url)

    def test_token_is_stored_encrypted_and_round_trips(self):
        key = bytes.fromhex(crypto.generate_master_key())
        stored = {}

        class Db:
            def upsert(self, table, row, on_conflict):
                stored.update(row)
                return row

            def select(self, table, params):
                return [dict(stored)] if stored else []
        gmail.store_refresh_token(Db(), key, "1//refresh-secret")
        self.assertNotIn("refresh-secret", json.dumps(stored))
        self.assertEqual(gmail.load_refresh_token(Db(), key), "1//refresh-secret")

    def test_client_credentials_required(self):
        with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": ""}):
            with self.assertRaises(Exception):
                gmail.client_credentials()

    def test_http_errors_carry_status_only(self):
        import io, urllib.error
        err = urllib.error.HTTPError("https://gmail.googleapis.com/gmail/v1/users/me/messages/abc?x=1", 403, "x", {},
                                     io.BytesIO(b"private mail text"))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(gmail.GmailError) as ctx:
                gmail.get("tok", "/messages/abc", {})
        self.assertNotIn("private", str(ctx.exception))
        self.assertNotIn("tok", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
