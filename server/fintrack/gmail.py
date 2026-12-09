"""Optional Gmail access for the receipt scanner: read-only, one mailbox, your own Google OAuth client.

OFF unless FINTRACK_GMAIL_SCAN=1. You create a Google Cloud OAuth client of type "Desktop app"
(see the README) and put GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env; nothing is shipped with
this project. `python3 -m fintrack gmail-auth` signs in once (loopback redirect, PKCE) and stores the
refresh token ENCRYPTED with FINTRACK_MASTER_KEY in the `gmail_token` table, the same way Plaid access
tokens are stored. Only the `gmail.readonly` scope is requested.

Nothing here logs message content; error text carries status codes only.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import logging
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import crypto
from .config import ConfigError, Config
from .supa import Supabase

log = logging.getLogger("fintrack.gmail")

TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
IDENTITY = "openid email"          # only so we can say which account was authorised
TOKEN_CONTEXT = "gmail_token.refresh_token"
PORT = 8791                        # any free loopback port works for a Desktop-app client
REDIRECT = f"http://127.0.0.1:{PORT}/"
_TIMEOUT = 30


class GmailError(RuntimeError):
    pass


def enabled() -> bool:
    return os.environ.get("FINTRACK_GMAIL_SCAN", "").strip().lower() in ("1", "true", "yes", "on")


def require_enabled() -> None:
    if not enabled():
        raise ConfigError("Gmail scanning is off. Set FINTRACK_GMAIL_SCAN=1 in .env to enable it (see the README).")


def client_credentials() -> tuple[str, str]:
    cid, secret = os.environ.get("GOOGLE_CLIENT_ID", "").strip(), os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        raise ConfigError("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are not set (create your own OAuth client; see the README)")
    return cid, secret


def _http(req: urllib.request.Request) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        # Status only: requests carry tokens, responses can carry mail.
        raise GmailError(f"{req.get_method()} {req.full_url.split('?')[0].rsplit('/', 1)[0]}/... -> {exc.code}") from None
    except urllib.error.URLError as exc:
        raise GmailError(f"request failed: {exc.reason}") from None


def access_token(refresh: str) -> str:
    cid, secret = client_credentials()
    body = urllib.parse.urlencode({"client_id": cid, "client_secret": secret, "refresh_token": refresh,
                                   "grant_type": "refresh_token"}).encode()
    return _http(urllib.request.Request(TOKEN_URL, body, method="POST"))["access_token"]


def get(token: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
    url = f"{API}{path}?{urllib.parse.urlencode(params, doseq=True)}"
    # Gmail allows ~15k quota units per user per minute (a message read is 5): pace reads and
    # wait out the limit if a big first scan still hits it.
    for attempt in range(8):
        time.sleep(0.03)
        try:
            return _http(urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}))
        except GmailError as exc:
            if attempt == 7 or "-> 429" not in str(exc):
                raise
            time.sleep(min(60, 5 * 2 ** attempt))
    raise AssertionError("unreachable")


# ------------------------------------------------------------ stored token --
def store_refresh_token(db: Supabase, key: bytes, refresh: str) -> None:
    db.upsert("gmail_token", {"refresh_token_enc": crypto.to_pg_hex(crypto.encrypt(refresh, key, TOKEN_CONTEXT))},
              on_conflict="owner")


def load_refresh_token(db: Supabase, key: bytes) -> str | None:
    rows = db.select("gmail_token", {"select": "refresh_token_enc", "limit": "1"})
    if not rows:
        return None
    raw = rows[0]["refresh_token_enc"]
    blob = bytes.fromhex(raw[2:]) if isinstance(raw, str) and raw.startswith("\\x") else bytes(raw)
    return crypto.decrypt(blob, key, TOKEN_CONTEXT)


# ----------------------------------------------------------------- sign-in --
def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def auth_url(client_id: str, state: str, challenge: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": f"{SCOPE} {IDENTITY}",
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def exchange_code(client_id: str, secret: str, code: str, verifier: str) -> dict[str, Any]:
    body = urllib.parse.urlencode({"client_id": client_id, "client_secret": secret, "code": code,
                                   "code_verifier": verifier, "redirect_uri": REDIRECT,
                                   "grant_type": "authorization_code"}).encode()
    return _http(urllib.request.Request(TOKEN_URL, body, method="POST"))


def account_email(access: str) -> str:
    try:
        return _http(urllib.request.Request("https://openidconnect.googleapis.com/v1/userinfo",
                                            headers={"Authorization": f"Bearer {access}"})).get("email", "(unknown)")
    except GmailError:
        return "(could not read the address)"


def main(argv: list[str] | None = None) -> int:
    """One-time sign-in. Open the printed link in a browser ON THIS MACHINE (or tunnel port 8791)."""
    require_enabled()
    cid, secret = client_credentials()
    cfg = Config.from_env()
    key = crypto.load_master_key()
    db = Supabase(cfg.supabase_url, cfg.supabase_anon_key, cfg.email, cfg.password)
    state, (verifier, challenge) = secrets.token_urlsafe(24), pkce()
    got: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            ok = q.get("state") == state and "code" in q
            if ok:
                got["code"] = q["code"]
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Finance Tracker is connected. You can close this tab." if ok
                             else b"That didn't work: " + q.get("error", "unexpected reply").encode()[:80])

        def log_message(self, *args) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    print("Open this link in a browser on this machine and allow read-only access to Gmail:\n\n"
          + auth_url(cid, state, challenge)
          + f"\n\n(On a remote server, first run: ssh -L {PORT}:127.0.0.1:{PORT} <server>, then open the link on your own computer.)\n",
          flush=True)
    while "code" not in got:
        server.handle_request()
    server.server_close()
    tokens = exchange_code(cid, secret, got["code"], verifier)
    refresh = tokens.get("refresh_token")
    if not refresh:
        raise GmailError("Google sent no refresh token. Remove this app at myaccount.google.com -> Security -> "
                         "Third-party access, then run gmail-auth again.")
    if SCOPE not in (tokens.get("scope") or "").split():
        raise GmailError("Gmail read access was not granted.")
    store_refresh_token(db, key, refresh)
    print(f"Signed in {account_email(tokens.get('access_token', ''))}; the refresh token is stored encrypted. "
          "Now try: python3 -m fintrack receipts-scan --dry-run")
    return 0
