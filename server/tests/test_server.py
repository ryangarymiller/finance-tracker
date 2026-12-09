import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fintrack import crypto, plaid_sync, receipt_reader, server

KEY = bytes.fromhex(crypto.generate_master_key())


class FakeAuth:
    def authorised(self, header):
        return header == "Bearer good"


class FakePlaid:
    def __init__(self):
        self.calls = []

    def post(self, path, body):
        self.calls.append((path, body))
        return {"link_token": "link-test"}


class FakeDb:
    def select(self, table, params):
        return []


class RecDb:
    def __init__(self):
        self.rows = []

    def select(self, table, params):
        return []

    def insert(self, table, row):
        self.rows.append((table, row))
        return {"id": len(self.rows), **row}

    def delete(self, table, match):
        return [{"id": 1}] if match.get("id") == "eq.1" else []


class AuthTest(unittest.TestCase):
    def _auth(self):
        return server.Auth("https://example.supabase.co/", "anon", "Me@Example.com")

    def _reply(self, email):
        resp = mock.MagicMock()
        resp.__enter__.return_value = mock.MagicMock()
        return mock.patch("urllib.request.urlopen", return_value=resp), mock.patch("json.load", return_value={"email": email})

    def test_only_the_configured_account_is_accepted(self):
        a = self._auth()
        for email, want in (("me@example.com", True), ("other@example.com", False)):
            p1, p2 = self._reply(email)
            with p1, p2:
                self.assertEqual(a.authorised("Bearer t"), want)

    def test_rejects_missing_or_malformed_header(self):
        a = self._auth()
        self.assertFalse(a.authorised(None))
        self.assertFalse(a.authorised("Basic abc"))


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dist = tempfile.TemporaryDirectory()
        Path(cls.dist.name, "index.html").write_text("<html>app</html>")
        cls.plaid = FakePlaid()
        api = server.PlaidApi(FakeDb(), KEY, plaid_sync.Plaid("id", "secret", "sandbox"))
        api.plaid.post = cls.plaid.post
        cls.rdb = RecDb()
        cls.reader = receipt_reader.Reader(None, None, auto=False)
        cls.rapi = server.ReceiptApi(cls.rdb, cls.reader)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(cls.dist.name, FakeAuth(), api, cls.rapi))
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.dist.cleanup()

    def req(self, method, path, body=None, token=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, path, data, headers)
        r = c.getresponse()
        return r.status, r.read(), dict(r.getheaders())

    def test_serves_app_and_oauth_return(self):
        for path in ("/", "/plaid-oauth"):
            status, body, headers = self.req("GET", path)
            self.assertEqual(status, 200)
            self.assertIn(b"app", body)
            self.assertEqual(headers.get("X-Frame-Options"), "DENY")

    def test_health(self):
        status, body, _ = self.req("GET", "/api/health")
        self.assertEqual((status, json.loads(body)), (200, {"ok": True}))

    def test_plaid_requires_a_valid_session(self):
        self.assertEqual(self.req("POST", "/api/plaid/link-token", {})[0], 401)
        self.assertEqual(self.req("POST", "/api/plaid/link-token", {}, token="bad")[0], 401)

    def test_link_token_for_signed_in_user(self):
        status, body, _ = self.req("POST", "/api/plaid/link-token", {"mode": "bank"}, token="good")
        self.assertEqual((status, json.loads(body)), (200, {"link_token": "link-test"}))
        path, sent = self.plaid.calls[-1]
        self.assertEqual(path, "/link/token/create")
        self.assertEqual(sent["products"], ["transactions"])

    def test_exchange_rejects_a_non_public_token(self):
        status, _, _ = self.req("POST", "/api/plaid/exchange", {"public_token": "access-secret"}, token="good")
        self.assertEqual(status, 400)

    def test_unknown_action_and_bad_item(self):
        self.assertEqual(self.req("POST", "/api/plaid/nope", {}, token="good")[0], 404)
        self.assertEqual(self.req("POST", "/api/plaid/link-token", {"item": 5}, token="good")[0], 404)
        self.assertEqual(self.req("POST", "/api/plaid/remove", {"item": "x"}, token="good")[0], 400)


class ReceiptHttpTest(HttpTest):
    GOOD = {"store": "Test Cafe", "day": "2020-01-02", "total": 4.5, "lines": [{"name": "Tea", "price": 4.5}]}

    def test_all_receipt_routes_need_a_session(self):
        for method, path in (("POST", "/api/receipts/read"), ("POST", "/api/receipts"), ("PUT", "/api/receipts/1"),
                             ("DELETE", "/api/receipts/1")):
            self.assertEqual(self.req(method, path, {}, token="bad")[0], 401, path)

    def test_read_without_a_backend_is_a_clear_error_and_manual_save_still_works(self):
        status, body, _ = self.req("POST", "/api/receipts/read", {"text": "x"}, token="good")
        self.assertEqual(status, 503)
        self.assertIn("isn't set up", json.loads(body)["error"])
        status, body, _ = self.req("POST", "/api/receipts", self.GOOD, token="good")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["lines"], 1)

    def test_read_returns_a_draft_and_saves_nothing(self):
        class BE:
            name, default_model = "fake", "m"

            def complete(self, *a, **k):
                return json.dumps({"is_receipt": True, "store": "Test Cafe", "date": "2020-01-02", "total": 4.5,
                                   "lines": [{"name": "Tea", "price": 4.5}]})
        self.reader.backend, self.reader.model = BE(), "m"
        try:
            before = len(self.rdb.rows)
            status, body, _ = self.req("POST", "/api/receipts/read", {"text": "tea 4.50"}, token="good")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["draft"]["store"], "Test Cafe")
            self.assertEqual(len(self.rdb.rows), before)
        finally:
            self.reader.backend = None

    def test_invalid_save_and_delete(self):
        self.assertEqual(self.req("POST", "/api/receipts", {"store": "x"}, token="good")[0], 400)
        self.assertEqual(self.req("DELETE", "/api/receipts/1", token="good")[0], 200)
        self.assertEqual(self.req("DELETE", "/api/receipts/9", token="good")[0], 404)
        self.assertEqual(self.req("DELETE", "/api/receipts/abc", token="good")[0], 404)

    def test_oversized_bodies_are_refused(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/receipts", b"{}", {"Authorization": "Bearer good", "Content-Length": str(10 * 1024 * 1024)})
        self.assertEqual(c.getresponse().status, 413)


if __name__ == "__main__":
    unittest.main()
