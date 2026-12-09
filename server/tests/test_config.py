import os
import tempfile
import unittest
from datetime import date

from fintrack import config


class EnvFileTest(unittest.TestCase):
    def test_parse(self):
        text = '''
# comment
SUPABASE_URL=https://example.supabase.co
export FINTRACK_EMAIL="me@example.com"
FINTRACK_PASSWORD='p#ss word'
PLAID_ENV=sandbox   # trailing comment
EMPTY=
not a line
'''
        got = config.parse_env_text(text)
        self.assertEqual(got["SUPABASE_URL"], "https://example.supabase.co")
        self.assertEqual(got["FINTRACK_EMAIL"], "me@example.com")
        self.assertEqual(got["FINTRACK_PASSWORD"], "p#ss word")
        self.assertEqual(got["PLAID_ENV"], "sandbox")
        self.assertEqual(got["EMPTY"], "")
        self.assertNotIn("not a line", got)

    def test_real_environment_wins_over_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("FT_TEST_A=from-file\nFT_TEST_B=from-file\n")
        self.addCleanup(os.unlink, f.name)
        self.addCleanup(os.environ.pop, "FT_TEST_A", None)
        self.addCleanup(os.environ.pop, "FT_TEST_B", None)
        os.environ["FT_TEST_A"] = "from-env"
        config.load_env_file(f.name)
        self.assertEqual(os.environ["FT_TEST_A"], "from-env")
        self.assertEqual(os.environ["FT_TEST_B"], "from-file")


class ConfigTest(unittest.TestCase):
    NAMES = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "FINTRACK_EMAIL", "FINTRACK_PASSWORD",
             "SUPABASE_SERVICE_ROLE_KEY", "FINTRACK_ENV_FILE", "FINTRACK_TIMEZONE")

    def setUp(self):
        self._saved = {k: os.environ.pop(k, None) for k in self.NAMES}
        # Point at an empty env file so a developer's real .env is never read.
        self._tmp = tempfile.NamedTemporaryFile("w", suffix=".env", delete=False)
        self._tmp.close()
        os.environ["FINTRACK_ENV_FILE"] = self._tmp.name
        self._cwd = os.getcwd()
        self._dir = tempfile.TemporaryDirectory()
        os.chdir(self._dir.name)
        self._root_env = config.REPO_ROOT / ".env"

    def tearDown(self):
        os.chdir(self._cwd)
        self._dir.cleanup()
        os.unlink(self._tmp.name)
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_missing_variable_is_named(self):
        if self._root_env.exists():
            self.skipTest("a real .env exists at the repository root")
        with self.assertRaises(config.ConfigError) as ctx:
            config.Config.from_env()
        self.assertIn("SUPABASE_URL", str(ctx.exception))

    def test_service_role_key_refused(self):
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "x"
        with self.assertRaises(config.ConfigError):
            config.Config.from_env()

    def test_loads_and_strips_trailing_slash(self):
        os.environ.update(SUPABASE_URL="https://example.supabase.co/", SUPABASE_ANON_KEY="anon",
                          FINTRACK_EMAIL="me@example.com", FINTRACK_PASSWORD="pw")
        cfg = config.Config.from_env()
        self.assertEqual(cfg.supabase_url, "https://example.supabase.co")
        self.assertEqual(cfg.email, "me@example.com")

    def test_timezone_default_utc_and_validation(self):
        self.assertEqual(config.timezone_name(), "UTC")
        self.assertIsInstance(config.today(), date)
        os.environ["FINTRACK_TIMEZONE"] = "Europe/Berlin"
        self.assertIsInstance(config.today(), date)
        os.environ["FINTRACK_TIMEZONE"] = "Nowhere/Land"
        with self.assertRaises(config.ConfigError):
            config.today()


if __name__ == "__main__":
    unittest.main()
