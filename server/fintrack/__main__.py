"""`python3 -m fintrack <command>`: serve | sync | backfill | genkey."""

from __future__ import annotations

import sys

USAGE = """usage: python3 -m fintrack <command>

  serve      serve the built web app and the /api/plaid endpoints
  sync       sync every connected bank once (run this from cron or a systemd timer)
  backfill   rebuild past net-worth history from transactions (dry run; add --apply to write)
  genkey     print a new random FINTRACK_MASTER_KEY
"""


def main(argv: list[str]) -> int:
    from .config import ConfigError
    from .crypto import CryptoError
    from .plaid_sync import PlaidError
    try:
        return _run(argv)
    except (ConfigError, CryptoError, PlaidError) as exc:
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
    if cmd == "genkey":
        from . import crypto
        print(crypto.generate_master_key())
        return 0
    sys.stderr.write(USAGE)
    return 0 if cmd in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
