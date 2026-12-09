"""Envelope encryption for the Plaid access tokens stored in the database.

A Plaid access token is a credential (read access to a bank login), so it is
encrypted *before* it reaches Supabase, with a master key that only lives in the
server's environment. A full database compromise therefore yields ciphertext.

Envelope scheme, per value:
    DEK      = fresh random 256-bit data key
    payload  = AES-256-GCM(DEK, plaintext, aad=context)
    wrapped  = AES-256-GCM(KEK, DEK,       aad=context)
    stored   = VERSION | wrapped_nonce | wrapped_dek+tag | payload_nonce | payload+tag

A fresh DEK per value means one leaked DEK exposes exactly one value, and the
KEK never directly encrypts user data.

`context` is bound as AES-GCM additional-authenticated-data, so ciphertext moved
between columns or rows fails to decrypt instead of silently succeeding.

Requires the `cryptography` package (see requirements.txt); everything else in
the server is standard library.
"""

from __future__ import annotations

import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = b"\x01"
_KEY_LEN = 32
_NONCE_LEN = 12
# AES-GCM wrapping of a 32-byte DEK yields 32 + 16 (tag) = 48 bytes.
_WRAPPED_DEK_LEN = _KEY_LEN + 16


class CryptoError(RuntimeError):
    """Raised when a key is missing/malformed or a value fails to decrypt."""


def load_master_key(env_var: str = "FINTRACK_MASTER_KEY") -> bytes:
    """Load the key-encryption key (KEK) from the environment (hex, 32 bytes).

    Never hardcoded, never committed, never sent to Supabase. Generate one with
    `python3 -m fintrack genkey`.
    """
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        raise CryptoError(
            f"no master key: {env_var} is unset. Generate one with "
            "`python3 -m fintrack genkey` and put it in .env."
        )
    try:
        key = bytes.fromhex(raw)
    except ValueError as exc:
        raise CryptoError(f"{env_var} must be hex-encoded") from exc
    if len(key) != _KEY_LEN:
        raise CryptoError(f"{env_var} must decode to {_KEY_LEN} bytes, got {len(key)}")
    return key


def generate_master_key() -> str:
    """Hex master key for first-time setup. Back it up separately from the
    database: losing it makes every stored Plaid token unreadable (you would
    reconnect your banks)."""
    return secrets.token_bytes(_KEY_LEN).hex()


def encrypt(plaintext: str, master_key: bytes, context: str) -> bytes:
    """Encrypt a secret value. `context` identifies the column, e.g. 'plaid_item.access_token'."""
    if not isinstance(plaintext, str):
        raise CryptoError("plaintext must be str")
    aad = context.encode()

    dek = secrets.token_bytes(_KEY_LEN)
    payload_nonce = secrets.token_bytes(_NONCE_LEN)
    payload = AESGCM(dek).encrypt(payload_nonce, plaintext.encode(), aad)

    wrap_nonce = secrets.token_bytes(_NONCE_LEN)
    wrapped_dek = AESGCM(master_key).encrypt(wrap_nonce, dek, aad)

    return VERSION + wrap_nonce + wrapped_dek + payload_nonce + payload


def decrypt(blob: bytes, master_key: bytes, context: str) -> str:
    """Reverse of `encrypt`. Raises CryptoError on tampering or wrong context."""
    if not blob:
        raise CryptoError("empty ciphertext")
    if blob[:1] != VERSION:
        raise CryptoError(f"unsupported envelope version {blob[:1]!r}")
    aad = context.encode()

    pos = len(VERSION)
    wrap_nonce = blob[pos:pos + _NONCE_LEN]; pos += _NONCE_LEN
    wrapped_dek = blob[pos:pos + _WRAPPED_DEK_LEN]; pos += _WRAPPED_DEK_LEN
    payload_nonce = blob[pos:pos + _NONCE_LEN]; pos += _NONCE_LEN
    payload = blob[pos:]
    if len(wrap_nonce) != _NONCE_LEN or len(wrapped_dek) != _WRAPPED_DEK_LEN \
            or len(payload_nonce) != _NONCE_LEN or not payload:
        raise CryptoError("malformed ciphertext")

    try:
        dek = AESGCM(master_key).decrypt(wrap_nonce, wrapped_dek, aad)
        return AESGCM(dek).decrypt(payload_nonce, payload, aad).decode()
    except InvalidTag as exc:
        raise CryptoError(
            "decryption failed — wrong master key, wrong context, or tampering"
        ) from exc


def to_pg_hex(blob: bytes) -> str:
    r"""Render bytes for PostgREST as a Postgres bytea hex literal (`\x...`)."""
    return "\\x" + blob.hex()


if __name__ == "__main__":
    print(generate_master_key())
