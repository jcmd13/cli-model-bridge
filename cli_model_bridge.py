#!/usr/bin/env python3
"""
CLI Model Bridge - a local Ollama- and OpenAI-compatible API server that runs Claude Code (`claude -p`).

Use it from apps that can only talk to an Ollama or OpenAI-style endpoint (PowerToys Advanced Paste,
chat front-ends, editor plugins, scripts). Each request is answered by one run of the Claude Code CLI,
signed in with your own account, on your own computer.

    python cli_model_bridge.py                       # http://localhost:11435/, default model haiku
    python cli_model_bridge.py --default-model sonnet

    Ollama clients:  http://localhost:11435       model: haiku | sonnet | opus | fable | claude-...
    OpenAI clients:  http://localhost:11435/v1    any API key

Standard library only. https://github.com/jcmd13/cli-model-bridge
Independent project; not affiliated with or endorsed by Anthropic, Microsoft or Ollama.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__version__ = "1.2.0"
NAME = "cli-model-bridge"

ALIASES = ["haiku", "sonnet", "opus", "fable"]
DEFAULT_PORT = 11435
DEFAULT_SYSTEM = "Reply with only the requested output. No preamble, no explanation, no code fences unless asked."
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\]]{0,99}$")  # also keeps names safe on a command line
MAX_BODY = 64 * 1024 * 1024  # big enough for screenshots sent as base64
MAX_SCHEMA = 16000           # JSON schemas go on the command line (Windows limit is ~32K)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flash per request on Windows

# Tools to block on old Claude Code versions that lack `--tools ""`.
FALLBACK_DISALLOWED = "Bash,PowerShell,Edit,Write,MultiEdit,NotebookEdit,Read,Glob,Grep,WebFetch,WebSearch,Task"

CFG = argparse.Namespace(logfile=None)
FEATURES: dict = {}
SLOTS = threading.BoundedSemaphore(4)
_log_lock = threading.Lock()


class BadRequest(ValueError):
    """The client sent something we can't use (HTTP 400)."""


class TooLarge(ValueError):
    """Request body over MAX_BODY (HTTP 413)."""


class NotSupported(ValueError):
    """A feature this bridge can't provide, such as embeddings (HTTP 400, so clients don't retry)."""


class ClientGone(Exception):
    """The client disconnected while we were streaming."""


# --------------------------------------------------------------------------- helpers

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    with _log_lock:
        if sys.stdout is not None:  # None under pythonw
            try:
                print(line, flush=True)
            except OSError:
                pass
        if CFG.logfile:  # always kept, so a windowless run can be checked; never contains prompt text
            try:
                with open(CFG.logfile, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass


def env_setting(name: str, default: str) -> str:
    for key in (f"CLI_BRIDGE_{name}", f"CLAUDE_BRIDGE_{name}"):  # CLAUDE_BRIDGE_* = v1.1 names
        if os.environ.get(key):
            return os.environ[key]
    return default


def child_env() -> dict:
    # Don't let a bridge started from inside a Claude Code session look like a nested session.
    return {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}


def resolve_model(name: str | None) -> str:
    """Map the model name a client sends to something `claude --model` accepts."""
    base = (name or "").strip().split(":", 1)[0]  # Ollama clients append tags like ":latest"
    low = base.lower()
    if low in ALIASES:
        return low
    if low.startswith("claude") and MODEL_RE.match(base):
        return base
    # Anything else (PowerToys' "llama3" placeholder, "gpt-4o", junk, odd characters) uses the default.
    return CFG.default_model


def sniff_media_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_block(b64: str) -> dict:
    if b64.startswith("data:"):
        b64 = b64.split(",", 1)[-1]
    b64 = "".join(b64.split())
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest("An image was not valid base64.")
    media = sniff_media_type(raw)
    if not media:
        raise BadRequest("Unsupported image format. Claude accepts PNG, JPEG, GIF or WebP.")
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}}


def build_turn(messages) -> tuple[str, list[dict]]:
    """Turn Ollama- or OpenAI-style messages into (system prompt, Claude content blocks)."""
    if not isinstance(messages, list):
        raise BadRequest("'messages' must be a list.")
    system_parts, convo = [], []
    for m in messages:
        if not isinstance(m, dict):
            raise BadRequest("Each message must be an object.")
        role = str(m.get("role") or "user")
        content = m.get("content") or ""
        if isinstance(content, list):  # OpenAI-style content parts
            text = "\n".join(str(p.get("text", "")) for p in content
                             if isinstance(p, dict) and p.get("type") in ("text", "input_text"))
            images = []
            for p in content:
                if isinstance(p, dict) and p.get("type") == "image_url":
                    url = p.get("image_url")
                    url = url.get("url") if isinstance(url, dict) else url
                    if isinstance(url, str):
                        if not url.startswith("data:"):
                            raise BadRequest("Only inline (data: URL) images are supported.")
                        images.append(url)
        else:
            text, images = str(content), list(m.get("images") or [])
        if role in ("system", "developer"):
            system_parts.append(text)
        else:
            convo.append((role, text, images))

    blocks: list[dict] = []
    multi_turn = len(convo) > 1
    for role, text, images in convo:
        if text:
            # `claude -p` takes one user turn, so earlier turns are passed as a labelled transcript.
            blocks.append({"type": "text", "text": f"[{role}]\n{text}" if multi_turn else text})
        blocks.extend(image_block(i) for i in images)
    if not blocks:
        raise BadRequest("The request had no user content.")
    return "\n\n".join(p for p in system_parts if p.strip()) or DEFAULT_SYSTEM, blocks


def requested_schema(req: dict, openai: bool) -> dict | None:
    """The JSON schema a client asked for (Ollama `format`, OpenAI `response_format`), if any."""
    if openai:
        rf = req.get("response_format")
        if not rf:
            return None
        kind = rf.get("type") if isinstance(rf, dict) else None
        if kind in (None, "text"):
            return None
        if kind == "json_object":
            return {"type": "object"}
        if kind == "json_schema":
            js = rf.get("json_schema")
            schema = js.get("schema") if isinstance(js, dict) else None
            if not isinstance(schema, dict):
                raise BadRequest("response_format.json_schema.schema must be a JSON object.")
            return schema
        raise BadRequest(f"Unsupported response_format type: {kind!r}.")
    fmt = req.get("format")
    if not fmt:
        return None
    if fmt == "json":
        return {"type": "object"}
    if isinstance(fmt, dict):
        return fmt
    raise BadRequest("'format' must be \"json\" or a JSON schema object.")


# --------------------------------------------------------------------------- claude

def find_claude(explicit: str | None) -> list[str]:
    if explicit:
        path = explicit
    else:
        path = shutil.which("claude")
        if not path:
            home = os.path.expanduser("~")
            for cand in (os.path.join(home, ".local", "bin", "claude.exe"),
                         os.path.join(home, ".local", "bin", "claude"),
                         os.path.join(home, ".claude", "local", "claude")):
                if os.path.exists(cand):
                    path = cand
                    break
    if not path or not os.path.exists(path):
        raise SystemExit("Could not find the Claude Code CLI ('claude'). Install it, or pass --claude <path>.")
    if path.lower().endswith(".py"):  # lets the test suite use a fake claude script
        return [sys.executable, path]
    return [path]


def has_flag(help_text: str, flag: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_text) is not None


def detect_features() -> None:
    """Check which flags this Claude Code version supports, so older versions still work."""
    def run(*args):
        return subprocess.run(CFG.claude_cmd + list(args), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60, env=child_env(), creationflags=NO_WINDOW,
                              stdin=subprocess.DEVNULL)
    try:
        out = run("--help")
        help_text = (out.stdout or "") + (out.stderr or "")
        CFG.claude_version = ((run("--version").stdout or "").strip().splitlines() or ["unknown"])[0]
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SystemExit(f"Could not run the Claude Code CLI ({CFG.claude_cmd[-1]}): {e}")
    for flag in ("--safe-mode", "--tools", "--no-session-persistence", "--input-format", "--effort",
                 "--strict-mcp-config", "--disallowedTools", "--include-partial-messages", "--json-schema"):
        FEATURES[flag] = has_flag(help_text, flag)
    FEATURES["--system-prompt-file"] = has_flag(help_text, "--system-prompt-file") or "--system-prompt[-file]" in help_text
    if not FEATURES["--input-format"]:
        raise SystemExit("This Claude Code version is too old (no --input-format). Run `claude update`.")
    # Windows .cmd/.bat shims (npm installs) go through cmd.exe, which can't take arbitrary JSON arguments.
    CFG.claude_is_shim = CFG.claude_cmd[0].lower().endswith((".cmd", ".bat"))

    flags = []
    if FEATURES["--safe-mode"]:
        flags.append("--safe-mode")  # no CLAUDE.md, plugins, hooks or MCP servers: fast and clean
    elif FEATURES["--strict-mcp-config"]:
        flags.append("--strict-mcp-config")
        log("Note: this Claude Code has no --safe-mode; your CLAUDE.md, hooks and plugins may apply. Consider `claude update`.")
    if FEATURES["--tools"]:
        flags += ["--tools", ""]  # pure text in, text out: no file, shell or web tools
    elif FEATURES["--disallowedTools"]:
        flags += ["--disallowedTools", FALLBACK_DISALLOWED]
    if FEATURES["--no-session-persistence"]:
        flags.append("--no-session-persistence")  # don't fill /resume with bridge requests
    CFG.isolation_flags = flags
    missing = [f for f in ("--include-partial-messages", "--json-schema") if not FEATURES[f]]
    if missing:
        log(f"Note: this Claude Code lacks {', '.join(missing)}; streaming arrives in one piece / JSON schema is off.")


def _kill(proc) -> None:
    if proc is not None and proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def run_claude(model: str, system: str, blocks: list[dict], schema: dict | None = None,
               on_delta=None) -> tuple[str, dict]:
    """Run one `claude -p` turn and return (text, usage). `on_delta(text)` gets text as it streams."""
    schema_arg = None
    if schema is not None:
        if not FEATURES.get("--json-schema"):
            raise NotSupported("This Claude Code version has no --json-schema. Run `claude update`.")
        if CFG.claude_is_shim:
            raise NotSupported("JSON schema output needs the native Claude Code install (the npm claude.cmd "
                               "shim can't pass JSON arguments safely).")
        schema_arg = json.dumps(schema, separators=(",", ":"))
        if len(schema_arg) > MAX_SCHEMA:
            raise BadRequest(f"JSON schema too large ({len(schema_arg)} characters; limit {MAX_SCHEMA}).")
        on_delta = None  # structured output isn't produced as streamed text
    stream_partial = on_delta is not None and FEATURES.get("--include-partial-messages", False)

    cmd = CFG.claude_cmd + ["-p", *CFG.isolation_flags, "--model", model,
                            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    if stream_partial:
        cmd.append("--include-partial-messages")
    if schema_arg:
        cmd += ["--json-schema", schema_arg]
    if CFG.effort and FEATURES.get("--effort"):
        cmd += ["--effort", CFG.effort]
    sp_path = None
    if FEATURES.get("--system-prompt-file"):
        # A file keeps arbitrary prompt text off the command line (length limits, quoting, .cmd shims).
        fd, sp_path = tempfile.mkstemp(prefix="system-", suffix=".txt", dir=CFG.workdir)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(system)
        cmd += ["--system-prompt-file", sp_path]
    else:
        if len(system) > 8000:
            blocks = [{"type": "text", "text": f"System instructions:\n{system}"}] + blocks
            system = DEFAULT_SYSTEM
        cmd += ["--system-prompt", system]
    stdin_data = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"

    proc = None
    err_reader = None
    timed_out = threading.Event()
    stderr_parts: list[str] = []
    result = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", cwd=CFG.workdir, env=child_env(),
                                creationflags=NO_WINDOW)
        err_reader = threading.Thread(target=lambda: stderr_parts.append(proc.stderr.read() or ""), daemon=True)
        err_reader.start()
        timer = threading.Timer(CFG.timeout, lambda: (timed_out.set(), _kill(proc)))
        timer.daemon = True
        timer.start()
        try:
            try:
                proc.stdin.write(stdin_data)
                proc.stdin.close()
            except OSError:
                pass  # claude exited early; its output says why
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = obj.get("type") if isinstance(obj, dict) else None
                if kind == "stream_event" and stream_partial:
                    event = obj.get("event") or {}
                    delta = event.get("delta") or {}
                    if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
                        on_delta(delta["text"])  # raises ClientGone if the app hung up
                elif kind == "result":
                    result = obj
            proc.wait()
        finally:
            timer.cancel()
    finally:
        _kill(proc)  # no-op unless we're bailing out early (client gone, error)
        if proc is not None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            if err_reader is not None:
                err_reader.join(timeout=5)
            # Close the pipes ourselves so a long-running bridge doesn't leak handles.
            # (Only close stderr once its reader thread is done, to avoid blocking on its lock.)
            for pipe, safe in ((proc.stdin, True), (proc.stdout, True),
                               (proc.stderr, err_reader is None or not err_reader.is_alive())):
                if pipe is not None and safe:
                    try:
                        pipe.close()
                    except OSError:
                        pass
        if sp_path:
            try:
                os.remove(sp_path)
            except OSError:
                pass
    if timed_out.is_set():
        raise subprocess.TimeoutExpired(cmd, CFG.timeout)
    if result is None:
        err = ("".join(stderr_parts) or "no output").strip()[-500:]
        raise RuntimeError(f"claude exited with code {proc.returncode}: {err}")
    if result.get("is_error") or result.get("subtype") != "success":
        msg = str(result.get("result") or result.get("subtype") or "unknown error")
        if "login" in msg.lower() or "api key" in msg.lower():
            msg += " (Run `claude` in a terminal and log in, then try again.)"
        raise RuntimeError(f"claude error: {msg}")
    text = result.get("result")
    if schema is not None and result.get("structured_output") is not None:
        text = json.dumps(result["structured_output"])
    return str(text or ""), result.get("usage") or {}


# --------------------------------------------------------------------------- HTTP

def host_only(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if h.startswith("["):  # [::1]:11435
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


class Handler(BaseHTTPRequestHandler):
    server_version = f"{NAME}/{__version__}"
    protocol_version = "HTTP/1.0"  # one request per connection; streams end when the connection closes

    def log_message(self, *args):  # no default access log (it would go to stderr)
        pass

    # --- plumbing
    def _guard(self) -> bool:
        self._streaming = False
        if host_only(self.headers.get("Host", "")) not in ALLOWED_HOSTS:
            self._send(403, {"error": "Host not allowed (the bridge only answers on localhost)."})
            return False
        if self.headers.get("Origin"):  # browsers send Origin; desktop apps and scripts don't
            self._send(403, {"error": "Requests from web pages are not allowed."})
            return False
        return True

    def _send(self, code: int, body, content_type: str = "application/json"):
        if isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = json.dumps(body).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # client gave up (e.g. user cancelled)

    def _start_stream(self, content_type: str):
        try:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise ClientGone()
        self._streaming = True

    def _write(self, text: str):
        try:
            self.wfile.write(text.encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise ClientGone()

    def _json_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BadRequest("Bad Content-Length.")
        if n > MAX_BODY:
            raise TooLarge(f"Request too large ({n} bytes; limit {MAX_BODY}).")
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise BadRequest("Request body is not valid JSON.")
        if not isinstance(body, dict):
            raise BadRequest("Request body must be a JSON object.")
        return body

    def _run(self, path: str, req: dict, messages, schema, on_delta):
        model = resolve_model(req.get("model"))
        system, blocks = build_turn(messages)  # validation errors surface before any response starts
        if req.get("tools"):
            log(f"{path}: ignoring 'tools' (tool calling isn't supported)")
        t0 = time.time()
        with SLOTS:  # cap concurrent claude processes
            text, usage = run_claude(model, system, blocks, schema, on_delta)
        secs = time.time() - t0
        tokens_in = sum(usage.get(k, 0) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        flags = "".join([" stream" if on_delta else "", " json" if schema is not None else ""])
        log(f"{path} model={model}{flags} in={tokens_in}tok out={usage.get('output_tokens', 0)}tok {secs:.1f}s")
        return model, text, usage, tokens_in, secs

    # --- routes
    def do_HEAD(self):
        if self._guard():
            self._send(200, b"", "text/plain")

    def do_OPTIONS(self):  # CORS preflight: never allowed
        self._send(403, {"error": "Requests from web pages are not allowed."})

    def do_GET(self):
        if not self._guard():
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "":
            self._send(200, "Ollama is running", "text/plain")  # what Ollama clients probe for
        elif path == "/api/version":
            self._send(200, {"version": "0.12.0"})
        elif path in ("/api/tags", "/api/ps"):
            self._send(200, {"models": [
                {"name": a, "model": a, "modified_at": now_iso(), "size": 0, "digest": a,
                 "details": {"format": "api", "family": "claude", "families": ["claude"],
                             "parameter_size": "", "quantization_level": ""}} for a in ALIASES]})
        elif path == "/v1/models":
            self._send(200, {"object": "list",
                             "data": [{"id": a, "object": "model", "created": 0, "owned_by": "anthropic"} for a in ALIASES]})
        else:
            self._send(404, {"error": f"Not found: {path}"})

    def do_POST(self):
        if not self._guard():
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        openai = path.startswith("/v1/")
        try:
            req = self._json_body()
            if path == "/api/show":
                self._send(200, {"modelfile": "", "parameters": "", "template": "",
                                 "details": {"format": "api", "family": "claude", "families": ["claude"]},
                                 "model_info": {}, "capabilities": ["completion", "vision"]})
            elif path in ("/api/chat", "/api/generate"):
                self._ollama(path, req)
            elif path == "/v1/chat/completions":
                self._openai(path, req)
            elif path in ("/api/embed", "/api/embeddings", "/v1/embeddings"):
                raise NotSupported("Embeddings aren't available: Claude has no embedding model.")
            else:
                self._send(404, {"error": f"Not found: {path}" + (" (use /v1/chat/completions)" if openai else "")})
        except ClientGone:
            log(f"{path}: client disconnected; stopped claude")
        except Exception as e:
            if isinstance(e, subprocess.TimeoutExpired):
                code, msg = 504, f"claude -p timed out after {CFG.timeout}s"
            elif isinstance(e, TooLarge):
                code, msg = 413, str(e)
            elif isinstance(e, BadRequest):
                code, msg = 400, str(e)
            elif isinstance(e, NotSupported):
                code, msg = 400, str(e)
            elif isinstance(e, RuntimeError):
                code, msg = 502, str(e)
            else:
                code, msg = 500, f"internal error: {e}"
                log(traceback.format_exc().strip())
            log(f"{path} failed ({code}): {msg}")
            if self._streaming:  # headers already sent: report the error in-stream, like Ollama/OpenAI do
                try:
                    if openai:
                        self._write(f"data: {json.dumps({'error': {'message': msg, 'type': 'server_error'}})}\n\n")
                    else:
                        self._write(json.dumps({"error": msg}) + "\n")
                except ClientGone:
                    pass
            elif openai:
                kind = "invalid_request_error" if code < 500 else "server_error"
                self._send(code, {"error": {"message": msg, "type": kind}})
            else:
                # OllamaSharp (used by PowerToys) only shows the error text from HTTP 400 responses.
                self._send(413 if code == 413 else 400, {"error": msg})

    def _ollama(self, path: str, req: dict):
        if path == "/api/generate":
            messages = ([{"role": "system", "content": req["system"]}] if req.get("system") else []) + \
                       [{"role": "user", "content": req.get("prompt", ""), "images": req.get("images") or []}]
            msg = lambda t: {"response": t}
        else:
            messages = req.get("messages")
            msg = lambda t: {"message": {"role": "assistant", "content": t}}
        stream = req.get("stream", True)  # Ollama streams unless told not to
        schema = requested_schema(req, openai=False)
        head = {"model": req.get("model") or CFG.default_model, "created_at": now_iso()}

        def on_delta(t):
            if not self._streaming:
                self._start_stream("application/x-ndjson")
            self._write(json.dumps({**head, **msg(t), "done": False}) + "\n")

        model, text, usage, tokens_in, secs = self._run(path, req, messages, schema, on_delta if stream else None)
        stats = {"done": True, "done_reason": "stop", "total_duration": int(secs * 1e9), "load_duration": 0,
                 "prompt_eval_count": tokens_in, "prompt_eval_duration": 0,
                 "eval_count": usage.get("output_tokens", 0), "eval_duration": int(secs * 1e9)}
        if stream:
            if not self._streaming:  # nothing streamed (JSON mode, or an older CLI): send it in one piece
                on_delta(text)
            self._write(json.dumps({**head, **msg(""), **stats}) + "\n")
        else:
            self._send(200, {**head, **msg(text), **stats})

    def _openai(self, path: str, req: dict):
        stream = bool(req.get("stream"))
        schema = requested_schema(req, openai=True)
        cid, created = f"chatcmpl-{int(time.time() * 1000)}", int(time.time())
        base = {"id": cid, "object": "chat.completion.chunk", "created": created,
                "model": resolve_model(req.get("model"))}
        first = [True]

        def on_delta(t):
            if not self._streaming:
                self._start_stream("text/event-stream")
            delta = {"role": "assistant", "content": t} if first[0] else {"content": t}
            first[0] = False
            self._write(f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]})}\n\n")

        model, text, usage, _, _ = self._run(path, req, req.get("messages"), schema, on_delta if stream else None)
        p_tok, c_tok = usage.get("input_tokens", 0) or 0, usage.get("output_tokens", 0) or 0
        usage_obj = {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": p_tok + c_tok}
        if stream:
            if not self._streaming:
                on_delta(text)
            self._write(f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n")
            if (req.get("stream_options") or {}).get("include_usage"):
                self._write(f"data: {json.dumps({**base, 'choices': [], 'usage': usage_obj})}\n\n")
            self._write("data: [DONE]\n\n")
        else:
            self._send(200, {"id": cid, "object": "chat.completion", "created": created, "model": model,
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                          "finish_reason": "stop"}],
                             "usage": usage_obj})


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, SO_REUSEADDR would let a second copy bind the same port and steal requests.
    # Ask for exclusive use instead, so a second copy fails fast with "port busy".
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        log("request handler crashed:\n" + traceback.format_exc().strip())


class BridgeServer6(BridgeServer):
    # "localhost" resolves to ::1 first on Windows. Without an IPv6 listener every new connection
    # waits ~2 s for the refused ::1 attempt before falling back to 127.0.0.1.
    address_family = socket.AF_INET6


# --------------------------------------------------------------------------- startup

def build_server(argv=None) -> BridgeServer:
    global SLOTS
    ap = argparse.ArgumentParser(
        prog=NAME,
        description="Local Ollama- and OpenAI-compatible API that answers each request by running "
                    "Claude Code (claude -p). For apps that can only talk to Ollama or OpenAI.")
    ap.add_argument("--port", type=int, default=int(env_setting("PORT", str(DEFAULT_PORT))),
                    help=f"port on localhost (default {DEFAULT_PORT}; real Ollama uses 11434). Env: CLI_BRIDGE_PORT")
    ap.add_argument("--default-model", default=env_setting("MODEL", "haiku"),
                    help="model used when a client sends an unknown name such as 'llama3' or 'gpt-4o' "
                         "(default haiku). Env: CLI_BRIDGE_MODEL")
    ap.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], help="pass --effort to claude")
    ap.add_argument("--timeout", type=int, default=180, help="seconds to wait for each claude -p run (default 180)")
    ap.add_argument("--max-concurrent", type=int, default=4, help="most claude -p runs at once (default 4)")
    ap.add_argument("--claude", help="path to the claude executable (default: found on PATH)")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.parse_args(argv, namespace=CFG)

    # Run claude from an empty folder so no project files or CLAUDE.md come along. The log lives there too.
    CFG.workdir = os.path.join(tempfile.gettempdir(), NAME)
    os.makedirs(CFG.workdir, exist_ok=True)
    CFG.logfile = os.path.join(CFG.workdir, "bridge.log")
    try:
        if os.path.getsize(CFG.logfile) > 1_000_000:
            os.replace(CFG.logfile, CFG.logfile + ".old")
    except OSError:
        pass

    try:
        if CFG.default_model.lower() in ALIASES:
            CFG.default_model = CFG.default_model.lower()
        elif not (CFG.default_model.lower().startswith("claude") and MODEL_RE.match(CFG.default_model)):
            raise SystemExit(f"--default-model must be one of {', '.join(ALIASES)} or a claude-... model ID.")
        if not 1 <= CFG.max_concurrent <= 64:
            raise SystemExit("--max-concurrent must be between 1 and 64.")
        if CFG.timeout < 1:
            raise SystemExit("--timeout must be at least 1 second.")
        SLOTS = threading.BoundedSemaphore(CFG.max_concurrent)
        CFG.claude_cmd = find_claude(CFG.claude)
        detect_features()
        try:
            srv = BridgeServer(("127.0.0.1", CFG.port), Handler)
        except OSError as e:
            raise SystemExit(f"Port {CFG.port} is busy ({e}). Is the bridge already running?")
    except SystemExit as e:
        log(str(e))  # pythonw has no console, so make sure the reason lands in the log
        raise
    port = srv.server_address[1]
    srv.ipv6 = None
    if socket.has_ipv6:
        try:
            srv.ipv6 = BridgeServer6(("::1", port), Handler)
        except OSError as e:  # IPv6 off or ::1 port taken: IPv4 still works, just slower via "localhost"
            log(f"Note: not listening on [::1]:{port} ({e}); use http://127.0.0.1:{port}/ for the fastest connection.")
    log(f"{NAME} {__version__} listening on http://localhost:{port}/ "
        f"(IPv4{' + IPv6' if srv.ipv6 else ''}; claude {CFG.claude_version} at {CFG.claude_cmd[-1]}, "
        f"default model {CFG.default_model}, pid {os.getpid()})")
    return srv


def main(argv=None):
    srv = build_server(argv)
    if srv.ipv6:
        threading.Thread(target=srv.ipv6.serve_forever, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("Stopped.")
    finally:
        srv.server_close()
        if srv.ipv6:
            srv.ipv6.server_close()


if __name__ == "__main__":
    main()
