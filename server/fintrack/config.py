"""Configuration from environment variables, optionally seeded from a `.env` file.

The `.env` file is looked up at $FINTRACK_ENV_FILE, else `.env` in the repository
root (the folder holding server/ and web/), else `.env` in the working directory.
Real environment variables always win over the file. Nothing here is committed:
copy `.env.example` to `.env` and fill it in.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[2]


class ConfigError(RuntimeError):
    pass


def parse_env_text(text: str) -> dict[str, str]:
    """KEY=VALUE lines; `#` comments, blank lines, optional `export `, optional quotes."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[key] = value
    return out


def load_env_file(path: str | os.PathLike[str] | None = None) -> None:
    """Populate os.environ from the .env file (never overriding real variables)."""
    candidates = [Path(path)] if path else [
        Path(p) for p in (os.environ.get("FINTRACK_ENV_FILE"), REPO_ROOT / ".env", Path.cwd() / ".env") if p
    ]
    for cand in candidates:
        if cand.is_file():
            for key, value in parse_env_text(cand.read_text(encoding="utf-8")).items():
                os.environ.setdefault(key, value)
            return


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"missing required environment variable: {name} (see .env.example)")
    return value


def timezone_name() -> str:
    return os.environ.get("FINTRACK_TIMEZONE", "").strip() or "UTC"


def zone() -> timezone | ZoneInfo:
    name = timezone_name()
    if name.upper() == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"FINTRACK_TIMEZONE {name!r} is not a known IANA time zone (install `tzdata` if needed)") from None


def today() -> date:
    """Today's calendar date in the configured time zone (default UTC)."""
    return datetime.now(zone()).date()


@dataclass(frozen=True)
class Config:
    supabase_url: str
    supabase_anon_key: str
    # The server signs IN as this single user rather than using a service_role
    # key (see supa.py). Only this account may call /api/plaid/*.
    email: str
    password: str

    @classmethod
    def from_env(cls) -> "Config":
        load_env_file()
        if os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
            # Loud, because reaching for it is the easy wrong turn: service_role
            # bypasses RLS entirely and would make this server a universal key.
            raise ConfigError(
                "SUPABASE_SERVICE_ROLE_KEY is set. The server must authenticate as the user "
                "(anon key + sign-in), never with service_role, which bypasses RLS. Unset it."
            )
        return cls(
            supabase_url=_require("SUPABASE_URL").rstrip("/"),
            supabase_anon_key=_require("SUPABASE_ANON_KEY"),
            email=_require("FINTRACK_EMAIL"),
            password=_require("FINTRACK_PASSWORD"),
        )
