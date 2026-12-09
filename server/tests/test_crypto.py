"""Tests for the Plaid-token envelope encryption (no network, no DB)."""

import os
import unittest

from fintrack import crypto


class TestEnvelopeCrypto(unittest.TestCase):
    def setUp(self):
        self.key = bytes.fromhex(crypto.generate_master_key())
        self.ctx = "plaid_item.access_token"

    def test_roundtrip(self):
        blob = crypto.encrypt("access-sandbox-123", self.key, self.ctx)
        self.assertEqual(crypto.decrypt(blob, self.key, self.ctx), "access-sandbox-123")

    def test_ciphertext_does_not_leak_plaintext(self):
        secret = "SUPER-SECRET-TOKEN"
        blob = crypto.encrypt(secret, self.key, self.ctx)
        self.assertNotIn(secret.encode(), blob)

    def test_nondeterministic(self):
        """Same plaintext must not produce identical ciphertext (fresh DEK + nonce)."""
        a = crypto.encrypt("same", self.key, self.ctx)
        b = crypto.encrypt("same", self.key, self.ctx)
        self.assertNotEqual(a, b)

    def test_wrong_key_fails(self):
        blob = crypto.encrypt("x", self.key, self.ctx)
        other = bytes.fromhex(crypto.generate_master_key())
        with self.assertRaises(crypto.CryptoError):
            crypto.decrypt(blob, other, self.ctx)

    def test_context_binding_blocks_transplant(self):
        """Ciphertext moved to another column must fail, not silently decrypt."""
        blob = crypto.encrypt("secret", self.key, "other.column")
        with self.assertRaises(crypto.CryptoError):
            crypto.decrypt(blob, self.key, self.ctx)

    def test_tamper_detected(self):
        blob = bytearray(crypto.encrypt("x", self.key, self.ctx))
        blob[-1] ^= 0x01
        with self.assertRaises(crypto.CryptoError):
            crypto.decrypt(bytes(blob), self.key, self.ctx)

    def test_truncated_detected(self):
        blob = crypto.encrypt("x", self.key, self.ctx)
        with self.assertRaises(crypto.CryptoError):
            crypto.decrypt(blob[:10], self.key, self.ctx)

    def test_unsupported_version(self):
        blob = b"\x99" + crypto.encrypt("x", self.key, self.ctx)[1:]
        with self.assertRaises(crypto.CryptoError):
            crypto.decrypt(blob, self.key, self.ctx)

    def test_unicode(self):
        blob = crypto.encrypt("série–✓", self.key, self.ctx)
        self.assertEqual(crypto.decrypt(blob, self.key, self.ctx), "série–✓")

    def test_load_master_key_validation(self):
        name = "FINTRACK_TEST_KEY"
        self.addCleanup(os.environ.pop, name, None)
        os.environ.pop(name, None)
        with self.assertRaises(crypto.CryptoError):
            crypto.load_master_key(name)
        os.environ[name] = "not-hex!"
        with self.assertRaises(crypto.CryptoError):
            crypto.load_master_key(name)
        os.environ[name] = "aabb"  # right hex, wrong length
        with self.assertRaises(crypto.CryptoError):
            crypto.load_master_key(name)
        good = crypto.generate_master_key()
        os.environ[name] = good
        self.assertEqual(crypto.load_master_key(name), bytes.fromhex(good))

    def test_default_env_var_name(self):
        good = crypto.generate_master_key()
        saved = os.environ.get("FINTRACK_MASTER_KEY")
        os.environ["FINTRACK_MASTER_KEY"] = good
        try:
            self.assertEqual(crypto.load_master_key(), bytes.fromhex(good))
        finally:
            if saved is None:
                os.environ.pop("FINTRACK_MASTER_KEY")
            else:
                os.environ["FINTRACK_MASTER_KEY"] = saved

    def test_to_pg_hex(self):
        self.assertEqual(crypto.to_pg_hex(b"\x00\xff"), "\\x00ff")


if __name__ == "__main__":
    unittest.main()
