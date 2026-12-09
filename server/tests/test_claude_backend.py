import json
import os
import subprocess
import urllib.error
import io
import unittest
from unittest import mock

from fintrack import claude_backend as cb


class SelectTest(unittest.TestCase):
    NAMES = ("FINTRACK_CLAUDE_BACKEND", "ANTHROPIC_API_KEY", "FINTRACK_CLAUDE_BINARY", "FINTRACK_RECEIPT_MODEL")

    def setUp(self):
        self._saved = {k: os.environ.pop(k, None) for k in self.NAMES}
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def test_default_prefers_api_then_cli_then_nothing(self):
        os.environ["ANTHROPIC_API_KEY"] = "k"
        self.assertEqual(cb.select_backend().name, "api")
        del os.environ["ANTHROPIC_API_KEY"]
        with mock.patch.object(cb.CliBackend, "available", return_value=True):
            self.assertEqual(cb.select_backend().name, "cli")
        with mock.patch.object(cb.CliBackend, "available", return_value=False):
            self.assertIsNone(cb.select_backend())

    def test_explicit_choice(self):
        os.environ["FINTRACK_CLAUDE_BACKEND"] = "api"
        self.assertIsNone(cb.select_backend())                 # api chosen but no key
        os.environ["ANTHROPIC_API_KEY"] = "k"
        os.environ["FINTRACK_CLAUDE_BACKEND"] = "cli"
        with mock.patch.object(cb.CliBackend, "available", return_value=True):
            self.assertEqual(cb.select_backend().name, "cli")  # the key does not override an explicit cli
        os.environ["FINTRACK_CLAUDE_BACKEND"] = "gpu"
        with self.assertRaises(cb.BackendError):
            cb.select_backend()

    def test_model_defaults_per_backend_and_override(self):
        self.assertEqual(cb.model_for(cb.ApiBackend("k")), "claude-haiku-5-5")
        self.assertEqual(cb.model_for(cb.CliBackend()), "haiku")
        os.environ["FINTRACK_RECEIPT_MODEL"] = "sonnet"
        self.assertEqual(cb.model_for(cb.CliBackend()), "sonnet")


class ApiTest(unittest.TestCase):
    def test_request_shape(self):
        body = cb.ApiBackend.build_request("sys", "hi", [("image/png", b"\x89PNG"), ("application/pdf", b"%PDF-")],
                                           "claude-haiku-5-5", 100)
        blocks = body["messages"][0]["content"]
        self.assertEqual([b["type"] for b in blocks], ["image", "document", "text"])
        self.assertEqual(blocks[0]["source"]["type"], "base64")
        self.assertEqual(body["system"], "sys")
        self.assertNotIn("temperature", body)
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertNotIn("output_config", cb.ApiBackend.build_request("s", "p", None, "claude-haiku-4-5", 10))

    def test_complete_headers_and_stop_reasons(self):
        be = cb.ApiBackend("secret-key")
        seen = {}

        def fake_open(req, timeout):
            seen["headers"] = {k.lower(): v for k, v in req.header_items()}
            seen["url"] = req.full_url
            resp = mock.MagicMock()
            resp.__enter__.return_value = io.BytesIO(json.dumps(
                {"stop_reason": "end_turn", "content": [{"type": "text", "text": "ok"}]}).encode())
            return resp
        with mock.patch("urllib.request.urlopen", fake_open):
            self.assertEqual(be.complete("s", "p"), "ok")
        self.assertEqual(seen["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(seen["headers"]["x-api-key"], "secret-key")
        self.assertIn("anthropic-version", seen["headers"])
        for stop in ("refusal", "max_tokens"):
            with mock.patch.object(be, "_post", return_value={"stop_reason": stop, "content": []}):
                with self.assertRaises(cb.BackendError):
                    be.complete("s", "p")

    def test_http_errors_do_not_leak_the_body(self):
        err = urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(b'{"error":{"type":"authentication_error","message":"secret text"}}'))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(cb.BackendError) as ctx:
                cb.ApiBackend("k").complete("s", "p")
        self.assertNotIn("secret", ctx.exception.message)

    def test_no_key_means_not_configured(self):
        with self.assertRaises(cb.NotConfigured):
            cb.ApiBackend("")


class CliTest(unittest.TestCase):
    def run_cli(self, files=None, stdout='{"type":"result","result":"hello"}', returncode=0, side_effect=None):
        captured = {}

        def fake_run(cmd, **kw):
            captured["cmd"], captured["kw"] = cmd, kw
            if files:
                d = kw["cwd"]
                captured["listing"] = sorted(os.listdir(d))
                captured["modes"] = {f: oct(os.stat(os.path.join(d, f)).st_mode & 0o777) for f in os.listdir(d)}
                captured["dir"] = d
            if side_effect:
                raise side_effect
            return subprocess.CompletedProcess(cmd, returncode, stdout, "stderr text")
        with mock.patch("subprocess.run", fake_run):
            try:
                out = cb.CliBackend("claude").complete("SYSTEM", "PROMPT", files, model="haiku")
            except cb.BackendError as exc:
                captured["error"] = exc
                out = None
        return out, captured

    def test_text_only_has_no_tools_and_prompt_on_stdin(self):
        out, c = self.run_cli()
        self.assertEqual(out, "hello")
        cmd = c["cmd"]
        self.assertEqual(cmd[:2], ["claude", "-p"])
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "haiku")
        self.assertEqual(cmd[cmd.index("--system-prompt") + 1], "SYSTEM")
        self.assertNotIn("PROMPT", cmd)                      # never on the command line
        self.assertEqual(c["kw"]["input"], "PROMPT")
        self.assertEqual(c["kw"]["env"]["MAX_THINKING_TOKENS"], "0")
        self.assertIn("--no-session-persistence", cmd)

    def test_file_is_private_read_only_scoped_and_deleted(self):
        out, c = self.run_cli(files=[("image/png", b"\x89PNG data")])
        cmd = c["cmd"]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Read")
        allowed = cmd[cmd.index("--allowedTools") + 1]
        self.assertTrue(allowed.startswith("Read(//") and allowed.endswith("/**)"), allowed)
        self.assertEqual(cmd[cmd.index("--add-dir") + 1], c["dir"])
        self.assertEqual(c["listing"], ["file-1.png"])
        self.assertEqual(c["modes"], {"file-1.png": "0o600"})
        self.assertEqual(c["kw"]["cwd"], c["dir"])
        self.assertIn(os.path.join(c["dir"], "file-1.png"), c["kw"]["input"])
        self.assertFalse(os.path.exists(c["dir"]))            # the whole directory is gone afterwards
        self.assertNotIn(os.path.expanduser("~"), c["dir"])   # temp dir, not the home directory

    def test_file_deleted_even_when_the_cli_fails_or_times_out(self):
        for kwargs in ({"returncode": 1}, {"side_effect": subprocess.TimeoutExpired("claude", 1)},
                       {"side_effect": FileNotFoundError()}):
            out, c = self.run_cli(files=[("application/pdf", b"%PDF-1")], **kwargs)
            self.assertIsNone(out)
            self.assertIn("error", c)
            self.assertFalse(os.path.exists(c["dir"]))
        self.assertEqual(c["error"].status, 503)

    def test_child_env_is_scrubbed(self):
        with mock.patch.dict(os.environ, {"PLAID_SECRET": "p", "SUPABASE_ANON_KEY": "s", "FINTRACK_PASSWORD": "x",
                                          "GOOGLE_CLIENT_SECRET": "g", "ANTHROPIC_API_KEY": "a", "HOME": "/h"}):
            env = cb.CliBackend.child_env()
        for k in ("PLAID_SECRET", "SUPABASE_ANON_KEY", "FINTRACK_PASSWORD", "GOOGLE_CLIENT_SECRET", "ANTHROPIC_API_KEY"):
            self.assertNotIn(k, env)
        self.assertEqual(env["HOME"], "/h")

    def test_envelope_parsing(self):
        p = cb.CliBackend.parse_envelope
        self.assertEqual(p('{"type":"result","result":"x"}'), "x")
        self.assertEqual(p('[{"type":"system"},{"type":"result","result":"y"}]'), "y")
        self.assertEqual(p("plain text"), "plain text")
        with self.assertRaises(cb.BackendError):
            p('{"is_error": true, "result": "Not logged in secret"}')
        with self.assertRaises(cb.BackendError):
            p("")


if __name__ == "__main__":
    unittest.main()
