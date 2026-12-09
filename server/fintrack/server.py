"""The Finance Tracker web server: serves the built web app and the /api/plaid/* actions.

    POST   /api/plaid/{link-token,exchange,sync,remove}   (Accounts -> Connect a bank)
    POST   /api/receipts/read     photo / PDF / pasted text -> a DRAFT receipt (nothing saved)
    POST   /api/receipts          validate + save a receipt, link its bank charge
    PUT    /api/receipts/<id>     replace a saved receipt (validated), re-link
    DELETE /api/receipts/<id>
      Authorization: Bearer <the browser's Supabase access token>  (all of the above)

    GET  /api/health   -> {"ok": true}
    GET  /plaid-oauth  -> the app (banks that log in on their own site send the user back here)

AUTH
Every /api/plaid request must carry the signed-in browser's Supabase access token.
The server asks Supabase Auth who that token belongs to and only accepts the
account named by FINTRACK_EMAIL (the same account the server signs in as for its
own database writes). Sign-ups should be disabled in your Supabase project.

PLAID
The browser only ever holds Link's short-lived link/public tokens. The exchange
happens here; the access token is encrypted with the master key before it is
stored and is never sent back.

RECEIPTS
Reading is optional (ANTHROPIC_API_KEY, or a logged-in `claude` CLI; see claude_backend.py). The
upload is sent to Anthropic for reading, held in memory for that one request, and never stored. Nothing logs receipt content.

Run:  python3 -m fintrack serve [--host 127.0.0.1] [--port 8080] [--dist ../web/dist]
"""

from __future__ import annotations

import argparse
import http.server
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from . import crypto, plaid_sync, receipt_reader, receipts
from .config import Config, REPO_ROOT
from .supa import Supabase, SupabaseError

log = logging.getLogger("fintrack.web")

MAX_BODY = 64 * 1024                 # Link tokens are tiny
MAX_UPLOAD_BODY = 14 * 1024 * 1024   # a base64 receipt photo or PDF
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    # The page's own <meta> CSP covers everything else; frame-ancestors only
    # works as a real header, so it lives here.
    "Content-Security-Policy": "frame-ancestors 'none'",
}


class Auth:
    """Accepts a Supabase access token only if it belongs to the configured account."""

    def __init__(self, supabase_url: str, anon_key: str, email: str) -> None:
        self.url, self.anon_key, self.email = supabase_url.rstrip("/"), anon_key, email.strip().lower()

    def authorised(self, auth_header: str | None) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        req = urllib.request.Request(
            f"{self.url}/auth/v1/user",
            headers={"apikey": self.anon_key, "Authorization": auth_header},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                user = json.load(resp)
        except (urllib.error.URLError, ValueError, TimeoutError):
            return False
        return str(user.get("email", "")).strip().lower() == self.email


class PlaidApi:
    """The /api/plaid/* actions. Syncs run in a background thread so the page
    gets an answer at once; plaid_sync's lock keeps them one at a time."""

    def __init__(self, db: Supabase, key: bytes, plaid: plaid_sync.Plaid | None = None) -> None:
        self.db, self.key = db, key
        if plaid is not None:
            self.plaid: plaid_sync.Plaid | None = plaid
        else:
            try:
                self.plaid = plaid_sync.Plaid.from_env()
            except plaid_sync.PlaidError:
                self.plaid = None

    def _sync_later(self, item_row_id: int | None, again_after: float = 0) -> None:
        def run() -> None:
            try:
                plaid_sync.sync_all(self.db, self.plaid, self.key, item_row_id)
                if again_after:
                    # A brand-new login often has no transactions ready yet.
                    time.sleep(again_after)
                    plaid_sync.sync_all(self.db, self.plaid, self.key, item_row_id)
            except Exception:
                log.exception("plaid background sync failed")
        threading.Thread(target=run, daemon=True).start()

    def handle(self, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if self.plaid is None:
            return 503, {"error": "Plaid keys aren't set up on the server yet (PLAID_CLIENT_ID / PLAID_SECRET)."}
        if action == "link-token":
            item = body.get("item")
            token = None
            if item is not None:            # re-login to a bank that needs it
                rows = self.db.select("plaid_item", {"select": "id,access_token_enc", "id": f"eq.{int(item)}"})
                if not rows:
                    return 404, {"error": "That bank isn't connected."}
                token = plaid_sync.access_token_of(rows[0], self.key)
            return 200, {"link_token": plaid_sync.link_token(self.plaid, str(body.get("mode") or "bank"), token)}
        if action == "exchange":
            public = body.get("public_token")
            if not isinstance(public, str) or not public.startswith("public-"):
                return 400, {"error": "Missing public token."}
            inst = body.get("institution") if isinstance(body.get("institution"), dict) else None
            row = plaid_sync.exchange(self.db, self.plaid, self.key, public, inst)
            self._sync_later(row["id"], again_after=90)
            return 200, row
        if action == "sync":
            item = body.get("item")
            self._sync_later(int(item) if item is not None else None)
            return 202, {"ok": True}
        if action == "remove":
            plaid_sync.remove(self.db, self.plaid, self.key, int(body["item"]))
            return 200, {"ok": True}
        return 404, {"error": "not found"}


class ReceiptApi:
    """The /api/receipts* actions. Reading needs ANTHROPIC_API_KEY; everything else does not."""

    def __init__(self, db: Supabase, reader: receipt_reader.Reader | None = None) -> None:
        self.db = db
        self.reader = reader or receipt_reader.Reader()
        self._busy = threading.Semaphore(2)      # a few reads at once, no more

    def read(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not self.reader.configured:
            return 503, {"error": receipt_reader.NotConfigured().message, "configured": False}
        if not self._busy.acquire(blocking=False):
            return 429, {"error": "Already reading receipts. Try again in a moment."}
        try:
            return 200, {"draft": self.reader.read(body)}
        except receipt_reader.ReaderError as exc:
            return exc.status, {"error": exc.message}
        finally:
            self._busy.release()

    def save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            return 200, receipts.save_receipt(self.db, body)
        except receipts.ReceiptError as exc:
            return 400, {"error": str(exc)}

    def update(self, receipt_id: int, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            return 200, receipts.update_receipt(self.db, receipt_id, body)
        except receipts.ReceiptError as exc:
            return 400, {"error": str(exc)}

    def delete(self, receipt_id: int) -> tuple[int, dict[str, Any]]:
        try:
            receipts.delete_receipt(self.db, receipt_id)
            return 200, {"ok": True}
        except receipts.ReceiptError as exc:
            return 404, {"error": str(exc)}


def make_handler(dist: str, auth: Auth, plaid: PlaidApi, receipt_api: ReceiptApi | None = None):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=dist, **kwargs)

        def end_headers(self) -> None:
            for k, v in _SECURITY_HEADERS.items():
                self.send_header(k, v)
            # Hashed assets can be cached forever; the page itself must not be,
            # or a rebuild wouldn't reach the browser.
            if not self.path.startswith("/assets/"):
                self.send_header("Cache-Control", "no-cache")
            super().end_headers()

        def log_message(self, fmt: str, *args) -> None:
            log.info("%s %s", self.address_string(), fmt % args)

        def _json(self, status: int, payload: Any) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path == "/api/health":
                self._json(200, {"ok": True})
                return
            if path.startswith("/api/"):
                self._json(404, {"error": "not found"})
                return
            # The bank sends the user back here mid-Link; the app finishes it.
            if path == "/plaid-oauth":
                self.path = "/index.html"
            super().do_GET()

        def do_POST(self) -> None:
            path = self.path.split("?")[0]
            if path.startswith("/api/plaid/"):
                self._api(MAX_BODY, "plaid " + path[len("/api/plaid/"):],
                          lambda body: plaid.handle(path[len("/api/plaid/"):], body))
            elif path == "/api/receipts/read" and receipt_api:
                self._api(MAX_UPLOAD_BODY, "receipt read", receipt_api.read)
            elif path == "/api/receipts" and receipt_api:
                self._api(MAX_BODY * 4, "receipt save", receipt_api.save)
            else:
                self._json(404, {"error": "not found"})

        def _receipt_id(self) -> int | None:
            tail = self.path.split("?")[0][len("/api/receipts/"):]
            return int(tail) if self.path.startswith("/api/receipts/") and tail.isdigit() else None

        def do_PUT(self) -> None:
            rid = self._receipt_id()
            if rid is None or not receipt_api:
                self._json(404, {"error": "not found"})
                return
            self._api(MAX_BODY * 4, "receipt update", lambda body: receipt_api.update(rid, body))

        def do_DELETE(self) -> None:
            rid = self._receipt_id()
            if rid is None or not receipt_api:
                self._json(404, {"error": "not found"})
                return
            self._api(MAX_BODY, "receipt delete", lambda body: receipt_api.delete(rid))

        def _api(self, max_body: int, what: str, run) -> None:
            """Auth, read the JSON body (capped), run the action, map errors to a reply."""
            if not auth.authorised(self.headers.get("Authorization")):
                self._json(401, {"error": "Sign in again."})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > max_body:
                self._json(413, {"error": "Request too large."})
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                if not isinstance(body, dict):
                    raise ValueError
                status, payload = run(body)
            except (ValueError, TypeError, KeyError):
                status, payload = 400, {"error": "Bad request."}
            except plaid_sync.PlaidError as exc:
                log.warning("%s: %s", what, exc)
                status, payload = 502, {"error": f"Plaid said: {exc}"}
            except SupabaseError as exc:
                log.warning("%s: database error %s", what, str(exc)[:200])
                status, payload = 502, {"error": "Couldn't save to the database. Try again."}
            except crypto.CryptoError as exc:
                log.warning("%s: %s", what, exc)
                status, payload = 500, {"error": "Couldn't decrypt the stored bank token (wrong FINTRACK_MASTER_KEY?)."}
            self._json(status, payload)

    return Handler


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fintrack serve", description="Serve the web app and /api/plaid/*.")
    ap.add_argument("--host", default=os.environ.get("FINTRACK_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FINTRACK_PORT", "8080")))
    ap.add_argument("--dist", default=os.environ.get("FINTRACK_DIST") or str(REPO_ROOT / "web" / "dist"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    cfg = Config.from_env()
    if not os.path.isfile(os.path.join(args.dist, "index.html")):
        raise SystemExit(f"no built web app at {args.dist}: run `npm run build` in web/ first")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("listening beyond loopback: put this behind an HTTPS reverse proxy "
                    "(Plaid Link and CSV import need HTTPS unless you use localhost)")
    db = Supabase(cfg.supabase_url, cfg.supabase_anon_key, cfg.email, cfg.password)
    api = PlaidApi(db, crypto.load_master_key())
    if api.plaid is None:
        log.warning("PLAID_CLIENT_ID / PLAID_SECRET not set: bank connect is off (manual accounts and CSV import still work)")
    auth = Auth(cfg.supabase_url, cfg.supabase_anon_key, cfg.email)
    receipt_api = ReceiptApi(db)
    if not receipt_api.reader.configured:
        log.info("no Claude backend (ANTHROPIC_API_KEY or the claude CLI): reading receipts is off (adding them by hand still works)")
    else:
        log.info("reading receipts with the %s backend", receipt_api.reader.backend.name)
    server = http.server.ThreadingHTTPServer((args.host, args.port), make_handler(args.dist, auth, api, receipt_api))
    log.info("serving %s and /api/plaid on http://%s:%s", args.dist, args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
