"""Minimal Supabase client (stdlib HTTP only): PostgREST as the signed-in user.

WHY SIGN IN INSTEAD OF USING service_role
-----------------------------------------
A server process has no browser session, so `auth.uid()` is NULL and every
insert would fail the `auth.uid() = owner` row-level-security policy. The easy
fix, the `service_role` key, bypasses RLS entirely and turns the server into a
universal key over the whole database.

Instead the server performs a normal password sign-in as the single Finance
Tracker user and uses that JWT. Consequences, all good:
  * `auth.uid()` is the real user id, so RLS applies normally: no bypass, no
    special-case policies, no `owner` spoofing (the DB default fills it in).
  * A leaked server credential is exactly one user's access, revocable by a
    password reset, not a master key over the database.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_TIMEOUT = 30
# Refresh a bit before expiry so a long upload never races the token.
_REFRESH_SKEW = 120


class SupabaseError(RuntimeError):
    pass


def _request(method: str, url: str, headers: dict[str, str],
             body: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise SupabaseError(f"{method} {url} -> {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise SupabaseError(f"{method} {url} failed: {exc.reason}") from exc


class Supabase:
    """Authenticated-as-the-user Supabase client (PostgREST + Storage)."""

    def __init__(self, url: str, anon_key: str, email: str, password: str):
        self._url = url.rstrip("/")
        self._anon = anon_key
        self._email = email
        self._password = password
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at: float = 0.0
        self.user_id: str | None = None

    # ---------- auth ----------
    def sign_in(self) -> str:
        payload = json.dumps({"email": self._email, "password": self._password}).encode()
        status, raw = _request(
            "POST",
            f"{self._url}/auth/v1/token?grant_type=password",
            {"apikey": self._anon, "Content-Type": "application/json"},
            payload,
        )
        return self._store_session(json.loads(raw))

    def _refresh(self) -> str:
        if not self._refresh_token:
            return self.sign_in()
        payload = json.dumps({"refresh_token": self._refresh_token}).encode()
        try:
            _, raw = _request(
                "POST",
                f"{self._url}/auth/v1/token?grant_type=refresh_token",
                {"apikey": self._anon, "Content-Type": "application/json"},
                payload,
            )
            return self._store_session(json.loads(raw))
        except SupabaseError:
            # Refresh tokens rotate and can be invalidated; fall back to sign-in.
            return self.sign_in()

    def _store_session(self, data: dict[str, Any]) -> str:
        token = data.get("access_token")
        if not token:
            raise SupabaseError("sign-in response contained no access_token")
        self._access_token = token
        self._refresh_token = data.get("refresh_token")
        self._expires_at = time.time() + float(data.get("expires_in", 3600))
        self.user_id = (data.get("user") or {}).get("id")
        if not self.user_id:
            raise SupabaseError("sign-in response contained no user id")
        return token

    def token(self) -> str:
        if not self._access_token:
            return self.sign_in()
        if time.time() >= self._expires_at - _REFRESH_SKEW:
            return self._refresh()
        return self._access_token

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"apikey": self._anon, "Authorization": f"Bearer {self.token()}"}
        if extra:
            headers.update(extra)
        return headers

    # ---------- PostgREST ----------
    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        """Insert one row and return it. `owner` is deliberately never sent —
        the column default (auth.uid()) fills it, so the bot cannot write rows
        owned by anyone else even if its input were manipulated."""
        row = {k: v for k, v in row.items() if v is not None and k != "owner"}
        _, raw = _request(
            "POST",
            f"{self._url}/rest/v1/{table}",
            self._headers({"Content-Type": "application/json",
                           "Prefer": "return=representation"}),
            json.dumps(row).encode(),
        )
        result = json.loads(raw)
        return result[0] if isinstance(result, list) and result else result

    def select(self, table: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode(params or {})
        url = f"{self._url}/rest/v1/{table}" + (f"?{query}" if query else "")
        _, raw = _request("GET", url, self._headers())
        return json.loads(raw)

    def upsert(self, table: str, row: dict[str, Any], on_conflict: str) -> dict[str, Any]:
        """Insert-or-merge one row on the `on_conflict` columns (comma-separated).
        Only the columns sent are overwritten. `owner` is never sent, as in insert()."""
        row = {k: v for k, v in row.items() if v is not None and k != "owner"}
        query = urllib.parse.urlencode({"on_conflict": on_conflict})
        _, raw = _request(
            "POST",
            f"{self._url}/rest/v1/{table}?{query}",
            self._headers({"Content-Type": "application/json",
                           "Prefer": "resolution=merge-duplicates,return=representation"}),
            json.dumps(row).encode(),
        )
        result = json.loads(raw)
        return result[0] if isinstance(result, list) and result else result

    def upsert_many(self, table: str, rows: list[dict[str, Any]], on_conflict: str,
                    ignore_duplicates: bool = False) -> list[dict[str, Any]]:
        """Batch insert-or-merge in ONE request. With ignore_duplicates, rows that
        hit the conflict key are skipped instead of merged, and only the rows that
        were actually inserted come back. `owner` is never sent, as in insert().
        Every row is padded to the same keys: PostgREST needs uniform objects."""
        if not rows:
            return []
        rows = [{k: v for k, v in r.items() if k != "owner"} for r in rows]
        keys = sorted({k for r in rows for k in r})
        rows = [{k: r.get(k) for k in keys} for r in rows]
        query = urllib.parse.urlencode({"on_conflict": on_conflict})
        resolution = "ignore-duplicates" if ignore_duplicates else "merge-duplicates"
        _, raw = _request(
            "POST",
            f"{self._url}/rest/v1/{table}?{query}",
            self._headers({"Content-Type": "application/json",
                           "Prefer": f"resolution={resolution},return=representation"}),
            json.dumps(rows).encode(),
        )
        return json.loads(raw)

    def update(self, table: str, match: dict[str, str],
               patch: dict[str, Any]) -> list[dict[str, Any]]:
        """PATCH the rows matching the PostgREST filters in `match` (e.g.
        {"id": "eq.5"}); None values in `patch` set the column to null. A filter
        is mandatory so a bug can never rewrite a whole table."""
        if not match:
            raise ValueError("update needs at least one filter")
        patch = {k: v for k, v in patch.items() if k != "owner"}
        _, raw = _request(
            "PATCH",
            f"{self._url}/rest/v1/{table}?{urllib.parse.urlencode(match)}",
            self._headers({"Content-Type": "application/json",
                           "Prefer": "return=representation"}),
            json.dumps(patch).encode(),
        )
        return json.loads(raw)

    def delete(self, table: str, match: dict[str, str]) -> list[dict[str, Any]]:
        """DELETE the rows matching `match`; returns the deleted rows."""
        if not match:
            raise ValueError("delete needs at least one filter")
        _, raw = _request(
            "DELETE",
            f"{self._url}/rest/v1/{table}?{urllib.parse.urlencode(match)}",
            self._headers({"Prefer": "return=representation"}),
        )
        return json.loads(raw)

    def rpc(self, fn: str, args: dict[str, Any]) -> Any:
        _, raw = _request(
            "POST",
            f"{self._url}/rest/v1/rpc/{fn}",
            self._headers({"Content-Type": "application/json"}),
            json.dumps(args).encode(),
        )
        return json.loads(raw)
