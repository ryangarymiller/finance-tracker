"""How the server talks to Claude: the Messages API, or a locally installed Claude Code CLI.

    FINTRACK_CLAUDE_BACKEND=api   needs ANTHROPIC_API_KEY; pay per use; works on any server
    FINTRACK_CLAUDE_BACKEND=cli   runs the `claude` CLI (Claude Code) that is installed and logged
                                  in on the server machine, so a Claude subscription needs no API key
    (unset)  api if ANTHROPIC_API_KEY is set, else cli if `claude` is on PATH, else not configured

Both backends answer one question: `complete(system, prompt, files=...) -> reply text`, where
`files` are (media_type, bytes) pairs (images or PDFs) to look at. The reply is UNTRUSTED text;
callers allowlist and validate it. Nothing here logs prompts, replies or file contents, and files
are never written anywhere permanent:

* api: urllib only (no SDK). Files go in the request as base64 blocks.
* cli: non-interactive `claude -p` in an empty private temp directory, with no tools except Read
  confined to that directory (and no tools at all when there is no file). Files are written there
  (0600), and the whole directory is deleted in a `finally`. Extended thinking is off
  (MAX_THINKING_TOKENS=0). The child process gets a scrubbed environment: no Supabase, Plaid, Google
  or Anthropic API credentials, so it uses the CLI's own login.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from typing import Any, Protocol

log = logging.getLogger("fintrack.claude")

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
API_DEFAULT_MODEL = "claude-haiku-5-5"
CLI_DEFAULT_MODEL = "haiku"          # an alias the CLI resolves itself
API_TIMEOUT_S = 90
CLI_TIMEOUT_S = 180
_EFFORT_MODELS = ("claude-haiku-5", "claude-sonnet-5", "claude-opus-5")
_FILE_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf"}
_SCRUB_ENV = ("FINTRACK_", "PLAID_", "SUPABASE_", "GOOGLE_", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


class BackendError(RuntimeError):
    """A Claude call failed; `message` is safe to show to the user, `status` is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message, self.status = message, status


class NotConfigured(BackendError):
    def __init__(self) -> None:
        super().__init__("Reading isn't set up on the server: set ANTHROPIC_API_KEY, or install and log in to the "
                         "Claude Code CLI (`claude`) on the server machine. You can still add receipts by hand.", 503)


class Backend(Protocol):
    name: str
    default_model: str

    def complete(self, system: str, prompt: str, files: list[tuple[str, bytes]] | None = None, *,
                 model: str | None = None, max_tokens: int = 8192, timeout: int | None = None) -> str: ...


# ------------------------------------------------------------------------ api --
class ApiBackend:
    name = "api"
    default_model = API_DEFAULT_MODEL

    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise NotConfigured()
        self._key = api_key

    @staticmethod
    def build_request(system: str, prompt: str, files: list[tuple[str, bytes]] | None, model: str,
                      max_tokens: int) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for media, data in files or []:
            content.append({"type": "document" if media == "application/pdf" else "image",
                            "source": {"type": "base64", "media_type": media,
                                       "data": base64.b64encode(data).decode()}})
        content.append({"type": "text", "text": prompt})
        body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                                "messages": [{"role": "user", "content": content}]}
        if model.startswith(_EFFORT_MODELS):     # extraction needs little reasoning; older models reject the field
            body["output_config"] = {"effort": "low"}
        return body

    def _post(self, body: dict[str, Any], timeout: int) -> dict[str, Any]:
        req = urllib.request.Request(
            API_URL, json.dumps(body).encode(),
            {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            try:
                err = (json.load(exc).get("error") or {}).get("type") or ""
            except (ValueError, AttributeError):
                err = ""
            log.warning("anthropic: HTTP %s %s", exc.code, err[:60])
            if exc.code in (401, 403):
                raise BackendError("Anthropic rejected the API key. Check ANTHROPIC_API_KEY on the server.") from None
            if exc.code in (429, 529):
                raise BackendError("Anthropic is busy or rate-limited. Try again in a minute.", 503) from None
            if exc.code == 400 and err == "invalid_request_error":
                raise BackendError("Anthropic couldn't accept that input. Try a clearer photo or paste the text.", 422) from None
            raise BackendError(f"Anthropic returned an error (HTTP {exc.code}).") from None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            log.warning("anthropic: %s", type(exc).__name__)
            raise BackendError("Couldn't reach Anthropic. Try again.") from None

    def complete(self, system, prompt, files=None, *, model=None, max_tokens=8192, timeout=None) -> str:
        reply = self._post(self.build_request(system, prompt, files, model or self.default_model, max_tokens),
                           timeout or API_TIMEOUT_S)
        if reply.get("stop_reason") == "refusal":
            raise BackendError("The model declined to read that.", 422)
        if reply.get("stop_reason") == "max_tokens":
            raise BackendError("That is too long to read in one go.", 422)
        return "".join(b.get("text", "") for b in reply.get("content") or []
                       if isinstance(b, dict) and b.get("type") == "text")


# ------------------------------------------------------------------------ cli --
class CliBackend:
    name = "cli"
    default_model = CLI_DEFAULT_MODEL

    def __init__(self, binary: str = "claude") -> None:
        self.binary = binary

    @staticmethod
    def available(binary: str) -> bool:
        return bool(shutil.which(binary)) or os.path.isfile(binary)

    def build_command(self, system: str, model: str, read_dir: str | None) -> list[str]:
        """`claude -p` (prompt on stdin): no tools, or only Read confined to `read_dir`; nothing from
        the user's settings, MCP servers or hooks; no session saved."""
        # A leading "//" marks an absolute path in a permission rule; reads elsewhere are refused.
        tools = (["--tools", "Read", "--allowedTools", f"Read(/{read_dir.rstrip('/')}/**)",
                  "--permission-mode", "default", "--add-dir", read_dir] if read_dir else ["--tools", ""])
        return [self.binary, "-p", "--output-format", "json", "--model", model, *tools,
                "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "",
                "--settings", '{"disableAllHooks":true}', "--system-prompt", system]

    @staticmethod
    def child_env() -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(_SCRUB_ENV)}
        env["MAX_THINKING_TOKENS"] = "0"         # extended thinking off: much faster and cheaper for plain JSON jobs
        return env

    @staticmethod
    def parse_envelope(stdout: str) -> str:
        """The assistant's text out of `claude --output-format json` ({"type":"result","result":"..."})."""
        stdout = (stdout or "").strip()
        if not stdout:
            raise BackendError("The claude CLI returned nothing.")
        try:
            envelope = json.loads(stdout)
        except json.JSONDecodeError:
            return stdout                      # not the JSON envelope; the caller will try to parse it
        if isinstance(envelope, dict):
            if envelope.get("is_error"):
                raise BackendError("The claude CLI reported an error. Is Claude Code logged in on the server?")
            if isinstance(envelope.get("result"), str):
                return envelope["result"]
        elif isinstance(envelope, list):
            for entry in reversed(envelope):
                if isinstance(entry, dict) and isinstance(entry.get("result"), str):
                    return entry["result"]
        return stdout

    def complete(self, system, prompt, files=None, *, model=None, max_tokens=8192, timeout=None) -> str:
        model = model or self.default_model
        with tempfile.TemporaryDirectory(prefix="fintrack-claude-") as scratch:   # mkdtemp: private (0700)
            try:
                full, read_dir = prompt, None
                if files:
                    paths = []
                    for i, (media, data) in enumerate(files, 1):
                        path = os.path.join(scratch, f"file-{i}{_FILE_SUFFIX.get(media, '.bin')}")
                        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(data)
                        paths.append(path)
                    read_dir = scratch
                    full = (prompt + "\n\nAttached file(s) (part of the request): " + ", ".join(paths)
                            + ". Read each one before answering.")
                try:
                    proc = subprocess.run(self.build_command(system, model, read_dir), input=full,
                                          capture_output=True, text=True, timeout=timeout or CLI_TIMEOUT_S,
                                          check=False, cwd=scratch, env=self.child_env())
                except FileNotFoundError:
                    raise BackendError(f"`{self.binary}` was not found. Is Claude Code installed on the server?", 503) from None
                except subprocess.TimeoutExpired:
                    raise BackendError("Claude took too long to answer. Try again.", 504) from None
                if proc.returncode != 0:
                    log.warning("claude CLI exited %s", proc.returncode)    # never its output: it may quote the input
                    raise BackendError("The claude CLI failed. Is Claude Code logged in on the server?")
                return self.parse_envelope(proc.stdout)
            finally:
                pass                           # the TemporaryDirectory context removes the files, success or not


# ------------------------------------------------------------------ selection --
def select_backend() -> Backend | None:
    """The backend the environment asks for; None when nothing is usable (reading is then switched off)."""
    choice = os.environ.get("FINTRACK_CLAUDE_BACKEND", "").strip().lower()
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    binary = os.environ.get("FINTRACK_CLAUDE_BINARY", "").strip() or "claude"
    if choice not in ("", "api", "cli"):
        raise BackendError(f"FINTRACK_CLAUDE_BACKEND must be api or cli (got {choice!r})", 500)
    if choice == "api" or (not choice and key):
        return ApiBackend(key) if key else None
    if choice == "cli" or CliBackend.available(binary):
        return CliBackend(binary) if CliBackend.available(binary) else None
    return None


def model_for(backend: Backend) -> str:
    """FINTRACK_RECEIPT_MODEL if set (an API id like claude-haiku-5-5, or a CLI alias like haiku), else the backend's default."""
    return os.environ.get("FINTRACK_RECEIPT_MODEL", "").strip() or backend.default_model
