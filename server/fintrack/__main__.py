"""`python3 -m fintrack <command>`: serve | sync | backfill | genkey | gmail-auth | receipts-scan."""

from __future__ import annotations

import sys

USAGE = """usage: python3 -m fintrack <command>

  serve      serve the built web app and the /api/plaid endpoints
  sync       sync every connected bank once (run this from cron or a systemd timer)
  backfill   rebuild past net-worth history from transactions (dry run; add --apply to write)
  genkey     print a new random FINTRACK_MASTER_KEY
  gmail-auth     (optional, needs FINTRACK_GMAIL_SCAN=1) one-time Google sign-in for the receipt email scanner
  receipts-scan  (optional) turn receipt emails into receipts: [--days N] [--dry-run] [--limit N]
"""


def main(argv: list[str]) -> int:
    from .config import ConfigError
    from .crypto import CryptoError
    from .claude_backend import BackendError
    from .plaid_sync import PlaidError
    try:
        return _run(argv)
    except (ConfigError, CryptoError, PlaidError, BackendError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1


def _run(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "serve":
        from . import server
        return server.main(rest)
    if cmd == "sync":
        from . import plaid_sync
        return plaid_sync.main()
    if cmd == "backfill":
        from . import balance_history
        return balance_history.main(rest)
    if cmd == "gmail-auth":
        from . import gmail
        return gmail.main(rest)
    if cmd == "receipts-scan":
        from . import receipt_emails
        return receipt_emails.main(rest)
    if cmd == "genkey":
        from . import crypto
        print(crypto.generate_master_key())
        return 0
    sys.stderr.write(USAGE)
    return 0 if cmd in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
